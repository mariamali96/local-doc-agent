"""
Review screen for the local document agent.

    pip install streamlit
    streamlit run app.py

One screen per document: the original pages, the steps the pipeline went through, the values it extracted,
and the person's decision. Every decision is saved to results/decisions.csv, and the Metrics tab measures
how well the agent is doing from those decisions (not from the model's own opinion of itself).
The model is not called here: the screen reads the JSON files written by run.py.
"""

import base64
import csv
import tempfile
import json
import time
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from common.reading import page_images

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"
DECISIONS = RESULTS / "decisions.csv"
STATIC = ROOT / "static"  # served at /app/static/ (enableStaticServing in .streamlit/config.toml)
PARTS = ("bills", "orders")
KIND_NAMES = {"energy": "Energy bill", "travel": "Travel bill", "order": "Order confirmation"}
RECORDS = {"energy": "supplier master data", "travel": "our travel policy", "order": "our purchase order"}
DEFAULT_KIND = {"bills": "energy", "orders": "order"}  # results made before bills had kinds

# Flags that come from comparing with our own records start with the record's name
MATCH_PREFIXES = ("master data:", "po:", "policy:")


def is_match_flag(flag: str) -> bool:
    return flag.lower().startswith(MATCH_PREFIXES)


def runs() -> list:
    """One run = one results folder written by run.py, newest first."""
    return sorted((d for d in RESULTS.glob("*/") if d.name.split("_")[0] in PARTS), reverse=True)


SHOWCASE = ROOT / "showcase.txt"  # optional: which runs to show, in order, as "run folder | label"; "*" marks the best


def showcase(found: list) -> tuple:
    """Only the runs listed in showcase.txt (best first), with readable labels. Without the file: every run."""
    if not SHOWCASE.exists():
        return found, {}, None
    labels, best = {}, None
    for line in SHOWCASE.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name, _, label = (part.strip() for part in line.partition("|"))
        if name.startswith("*"):
            name = name[1:].strip()
            best = best or name
            label = f"\u2605 {label or name} (best)"
        labels[name] = label or name
    shown = [RESULTS / n for n in labels if (RESULTS / n).is_dir()]
    return (shown or found), labels, best


def documents(run: Path) -> dict:
    out = {}
    for f in sorted(run.glob("*.json")):
        res = json.loads(f.read_text(encoding="utf-8"))
        kind = res.get("kind", DEFAULT_KIND[run.name.split("_")[0]])
        out[f"{f.stem} · {KIND_NAMES.get(kind, kind or 'unknown')}"] = f
    return out


def save_decision(row: dict) -> None:
    """Append a decision. If the file has older columns, it is rewritten with the new ones."""
    DECISIONS.parent.mkdir(exist_ok=True)
    rows, fields = [], list(row)
    if DECISIONS.exists():
        with open(DECISIONS, newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            rows = list(reader)
            fields = list(dict.fromkeys((reader.fieldnames or []) + list(row)))
    with open(DECISIONS, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, restval="")
        w.writeheader()
        w.writerows(rows + [row])


def wide(fn, *args, **kwargs):
    """Full-width element on both newer (width="stretch") and older (use_container_width) Streamlit."""
    try:
        return fn(*args, width="stretch", **kwargs)
    except TypeError:
        return fn(*args, use_container_width=True, **kwargs)


LIST_TITLES = {"lines": "Result"}  # heading shown above a list of values (the order lines)

BLUE, ORANGE, INK, MUTED, PANEL, LINE = "#026792", "#FF7524", "#0B1A24", "#516E82", "#F3F6F8", "#D5DEE4"

CSS = f"""
<style>
h1, h2, h3 {{ color: {INK}; letter-spacing: -0.01em; }}
.block-container {{ padding-top: 2.2rem; max-width: 1500px; }}
.doc-head {{ display:flex; align-items:center; gap:14px; flex-wrap:wrap; margin: 2px 0 2px 0; }}
.doc-title {{ font-size: 1.7rem; font-weight: 600; color: {INK}; }}
.doc-sub {{ color: {MUTED}; margin: 0 0 14px 0; }}
.pill {{ border-radius: 999px; padding: 3px 12px; font-size: .85rem; font-weight: 600; color: white; }}
.pill.ok {{ background: {BLUE}; }} .pill.flag {{ background: {ORANGE}; }}
.step {{ margin: 10px 0 2px 0; color: {INK}; font-weight: 600; }}
.step .dot {{ display:inline-block; width:10px; height:10px; border-radius:50%; margin-right:8px; }}
.step-detail {{ color: {MUTED}; margin-left: 18px; font-size: .92rem; }}
.section {{ color: {INK}; font-weight: 600; font-size: 1.1rem; margin-bottom: 4px; }}
</style>
"""


def step(title: str, ok: bool, detail: str) -> None:
    colour = BLUE if ok else ORANGE
    st.markdown(f"<div class='step'><span class='dot' style='background:{colour}'></span>{title}</div>"
                f"<div class='step-detail'>{detail}</div>", unsafe_allow_html=True)


def section(title: str) -> None:
    st.markdown(f"<div class='section'>{title}</div>", unsafe_allow_html=True)


def looked_again(sl: dict) -> str:
    """One line on what the second look re-read and what the rules accepted."""
    acc = sl.get("values") or {}
    lines = acc.get("lines", {})
    got = []
    if any("quantity" in f for f in lines.values()):
        got.append(f"{sum('quantity' in f for f in lines.values())} line(s) with quantity x price = line total")
    if any("schedule" in f for f in lines.values()):
        got.append(f"{sum('schedule' in f for f in lines.values())} split delivery(ies)")
    if "total" in acc:
        got.append("the order total")
    for k in ("total_before_vat", "vat", "total_including_vat", "kwh_total"):
        if k in acc:
            got.append(nice(k))
    return (f"re-read in {sl.get('seconds', '?')} s, the rules accepted: " + ", ".join(got)) if got \
        else f"re-read in {sl.get('seconds', '?')} s, nothing new accepted"


def nice(field: str) -> str:
    return field.replace("_", " ").replace("vat", "VAT")


def split_flags(flags: list):
    """Missing fields (grouped into one line) and the other problems."""
    missing = [f[: -len(" missing")] for f in flags if f.endswith(" missing") and " " not in f[: -len(" missing")]]
    others = [f for f in flags if not (f.endswith(" missing") and f[: -len(" missing")] in missing)]
    return missing, others


def to_check(flags: list) -> str:
    missing, others = split_flags(flags)
    n = len(others) + (1 if missing else 0)
    return f"{n} thing{'s' if n > 1 else ''} to check:"


def explain(flags: list) -> None:
    """Under a step: missing fields in one line with what to do, other problems one per line, in plain words."""
    missing, others = split_flags(flags)
    if missing:
        st.markdown(f"- **Not found on the page:** {', '.join(nice(m) for m in missing)}. "
                    "Look for them in the document and fill in *Value*, or *Reject* if this is not "
                    + ("an order confirmation." if part == "orders" else "a bill."))
    for f in others:
        f = f.split(":", 1)[1].strip() if is_match_flag(f) else f
        if ": pages disagree" in f:
            field, rest = f.split(": pages disagree", 1)
            f = f"The pages show different values for {nice(field)}{rest}: check which one is right"
        st.markdown(f"- {f[0].upper() + f[1:]}")


def flagged_fields(flags: list, fields: list) -> set:
    return {k for k in fields if any(f.startswith(k + " ") or f"{k}:" in f or f" {k} " in f for f in flags)}


def short(text, n: int = 70) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def show_page(image: str, zoom: int = 100, max_height: int = 0) -> None:
    """A page at the chosen zoom, in a box that scrolls when the page is bigger than the window."""
    data = base64.b64encode(Path(image).read_bytes()).decode()
    mime = "image/png" if image.lower().endswith(".png") else "image/jpeg"
    limit = f"max-height:{max_height}px;overflow-y:auto;" if max_height else ""
    st.markdown(f"<div style='overflow-x:auto;{limit}'><img src='data:{mime};base64,{data}' "
                f"style='width:{zoom}%;max-width:none;display:block;border:1px solid #D5DEE4;border-radius:6px'></div>",
                unsafe_allow_html=True)


def served_pdf(pdf: Path) -> str:
    """Copy a PDF into static/ so the browser's own PDF viewer can open it (search, zoom, all pages)."""
    STATIC.mkdir(exist_ok=True)
    target = STATIC / pdf.name
    if not target.exists() or target.stat().st_mtime < pdf.stat().st_mtime:
        target.write_bytes(pdf.read_bytes())
    return f"app/static/{target.name}"


def highlighted_pages(pdf: Path, pages, term: str):
    """Render the PDF pages with every match of `term` highlighted. Returns (images, {page: matches})."""
    import fitz  # pymupdf

    doc = fitz.open(pdf)
    numbers = pages or list(range(1, len(doc) + 1))
    out, hits = [], {}
    for n in numbers:
        page = doc[n - 1]
        if term:
            rects = page.search_for(term)
            for r in rects:
                page.add_highlight_annot(r)
            if rects:
                hits[n] = len(rects)
        zoom = 1600 / max(page.rect.width, page.rect.height)
        file = Path(tempfile.gettempdir()) / f"{pdf.stem}_view_p{n}.png"
        page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), annots=True).save(file)
        out.append(str(file))
    return out, hits


@st.dialog("Original document", width="large")
def open_document(files: list, images: list, pages) -> None:
    pdfs = [Path(f) for f in files if Path(f).suffix.lower() == ".pdf" and Path(f).exists()]
    c1, c2 = st.columns([2, 1])
    term = c1.text_input("Search in the document", key="dialog_search", disabled=not pdfs,
                         placeholder="e.g. total, IVA, 96,34" if pdfs else "only PDFs have searchable text")
    zoom = c2.slider("Zoom (%)", 50, 300, 100, step=25, key="dialog_zoom")
    if pdfs:
        images, found = [], {}
        for pdf in pdfs:
            imgs, hits = highlighted_pages(pdf, pages, term.strip())
            images += imgs
            found.update(hits)
            st.markdown(f"[Open {pdf.name} in a new browser tab](/{served_pdf(pdf)})")
        if term.strip():
            if found:
                st.success(f"'{term}' found on page(s) " + ", ".join(f"{p} ({n}x)" for p, n in found.items()))
            else:
                st.warning(f"'{term}' not found. Scanned pages have no text, so search cannot find words there.")
    for n, image in enumerate(images, 1):
        st.caption(f"Page {n} of {len(images)}")
        show_page(image, zoom)


st.set_page_config(page_title="Document review", layout="wide")
st.markdown(CSS, unsafe_allow_html=True)

all_runs = runs()
if not all_runs:
    st.info("No results yet. Run `python run.py bills ...` or `python run.py orders ...` first.")
    st.stop()
all_runs, run_labels, best_run = showcase(all_runs)
run = st.sidebar.selectbox("Run", all_runs, format_func=lambda d: run_labels.get(d.name, d.name),
                           index=next((i for i, d in enumerate(all_runs) if d.name == best_run), 0))
if best_run:
    st.sidebar.caption("\u2605 = best result so far")
docs = documents(run)
label = st.sidebar.radio("Document", list(docs), key=f"doc_{run.name}")
st.sidebar.caption(f"{len(docs)} documents in this run")

review_tab, metrics_tab = st.tabs(["Review", "Metrics"])

# ---------------------------------------------------------------- review
with review_tab:
    path = docs[label]
    part = run.name.split("_")[0]
    res = json.loads(path.read_text(encoding="utf-8"))
    opened = f"{run.name}/{path.stem}"
    if st.session_state.get("opened") != opened:  # start the review clock when a document is opened
        st.session_state.opened, st.session_state.started = opened, time.time()

    flags = res.get("flags", [res["error"]] if "error" in res else [])
    values = res.get("values") or {}
    read = res.get("read") or {}
    kind = res.get("kind", DEFAULT_KIND[part])

    scalar = {k: v for k, v in values.items() if not isinstance(v, list) and k != "second_look"}
    n_flags = len(flags)
    sub = " · ".join(x for x in [values.get("supplier_name"),
                                 f"PO {values['customer_po_number']}" if values.get("customer_po_number") else None,
                                 f"{len(values.get('lines', []))} lines" if values.get("lines") else None] if x)
    pill = (f"<span class='pill flag'>{n_flags} thing{'s' if n_flags > 1 else ''} to check</span>" if n_flags
            else "<span class='pill ok'>No flags</span>")
    st.markdown(f"<div class='doc-head'><span class='doc-title'>{res.get('doc_id', path.stem)} · "
                f"{KIND_NAMES.get(kind, kind or '')}</span>{pill}</div><div class='doc-sub'>{sub}</div>",
                unsafe_allow_html=True)

    left, right = st.columns([1, 1], gap="large")

    with left:
        with st.container(border=True):
            section("Original document")
            images = []
            for f in res.get("files", []):
                p = Path(f)
                if p.exists():
                    images += page_images(p, res.get("page_numbers"))
                else:
                    st.warning(f"File not found: {p.name}")
            if not res.get("files"):
                st.warning("This result has no source files saved. Re-run it with the current run.py.")
            if images:
                if wide(st.button, f"Open document ({len(images)} page{'s' if len(images) > 1 else ''})",
                        icon=":material/open_in_full:", key=f"open_{opened}"):
                    open_document(res.get("files", []), images, res.get("page_numbers"))
                for n, image in enumerate(images, 1):
                    if len(images) > 1:
                        st.caption(f"Page {n} of {len(images)}")
                    show_page(image, max_height=420)

    with right:
        with st.container(border=True):
            section("What happened")
            if part == "bills":
                expected = res.get("expected_kind")
                step("Model decided the kind", kind in KIND_NAMES and (not expected or kind == expected),
                     f"{kind}, in {res.get('kind_seconds', '?')} s: \"{short(res.get('kind_reason'))}\""
                     + (f" (expected {expected})" if expected and kind != expected else ""))
            pages = res.get("page_log", [])
            read_seconds = sum(p.get("seconds", 0) for p in pages)
            read_ok = bool(read) and all(p["read"] for p in pages)
            step("1. The agent read the page", read_ok,
                 f"{sum(p['read'] for p in pages)}/{len(pages)} pages in {read_seconds} s ({res.get('model', '')})")
            filled = sum(v is not None for v in scalar.values())
            step("2. Values converted by code", filled > 0, f"{filled} of {len(scalar)} fields filled")
            n = 3
            if res.get("second_look"):
                sl = res["second_look"]
                step("3. Second look", bool(sl.get("values")), looked_again(sl))
                n = 4
            doc_flags = [f for f in flags if not is_match_flag(f)]
            step(f"{n}. Checks on the document itself", not doc_flags,
                 "totals add up, dates in order, nothing missing" if not doc_flags else to_check(doc_flags))
            explain(doc_flags)
            match_flags = [f for f in flags if is_match_flag(f)]
            step(f"{n + 1}. Match against {RECORDS.get(kind, 'our records')}", not match_flags,
                 "everything matches" if not match_flags else to_check(match_flags))
            explain(match_flags)
            if not flags:
                st.success("No flags: this document could go straight through. Still, compare a few values with the page.")

    with st.container(border=True):
        section("Extracted values")
        st.caption("**As printed**: what the model copied from the page. "
                   "**Value**: what will be saved, correct it here if it is wrong. ⚠ = a check is about this field.")
        to_check = flagged_fields(flags, list(scalar))
        rows = [{"check": "⚠" if k in to_check else "", "field": nice(k),
                 "as printed": "" if read.get(k) is None else str(read.get(k)),
                 "value": "" if v is None else str(v)} for k, v in scalar.items()]
        if part == "bills":  # the kind is a field like any other: a person can correct the model's decision
            rows.insert(0, {"check": "", "field": "kind", "as printed": kind or "", "value": kind or ""})
        lists = {k: v for k, v in values.items() if isinstance(v, list)}
        head_col, lines_col = st.container(), st.container()
        with head_col:
            edited = wide(st.data_editor, pd.DataFrame(rows), disabled=["check", "field", "as printed"],
                          hide_index=True, height=38 + 35 * len(rows), key=f"edit_{opened}",
                          column_config={"check": st.column_config.TextColumn("", width="small"),
                                         "field": st.column_config.TextColumn("field", width="medium")})
        held = []  # order lines a person does not accept (the rest of the confirmation can still be approved)
        line_changes = []  # corrections a person made in the order lines
        for k, items in lists.items():
            with lines_col:
                st.markdown(f"**{LIST_TITLES.get(k, nice(k))}**")
                if items:
                    # a nested list (e.g. an order line's part deliveries) is shown as one readable cell
                    flat = [{c: ("; ".join(f"{d.get('quantity', '') if d.get('quantity') is not None else ''} on {d.get('date')}"
                                           if isinstance(d, dict) else str(d) for d in cell) if isinstance(cell, list) else cell)
                             for c, cell in item.items()} if isinstance(item, dict) else item for item in items]
                    flat = [{c: ("" if cell is None else cell) for c, cell in f.items() if c != "unit_printed"}
                            if isinstance(f, dict) else f for f in flat]  # an empty cell, not "None"
                    if all(isinstance(f, dict) for f in flat):
                        table = pd.DataFrame(flat)
                        # a column that is empty on every line (e.g. no line numbers printed) is left out
                        table = table[[c for c in table.columns
                                       if c == "part_number" or (table[c].astype(str).str.strip() != "").any()]]
                    else:
                        table = pd.DataFrame(flat)
                    labels = {c: nice(c) for c in table.columns}
                    if k == "lines" and all(isinstance(f, dict) for f in flat):
                        # one tick per line: a line with a policy flag starts unticked, a person decides the rest
                        policy = [f for f in flags if str(f).lower().startswith("policy")]
                        table.insert(0, "accept", [not (str(r.get("part_number") or "") and
                                                        any(str(r.get("part_number")) in str(p) for p in policy))
                                                   for r in table.to_dict("records")])
                        st.caption("Double-click a value to correct it. Untick a line to stop it, "
                                   "the other lines can still be approved.")
                        # every line value can be corrected, except the delivery schedule (shown as one text cell)
                        ticked = wide(st.data_editor, table, hide_index=True, key=f"lines_{opened}",
                                      disabled=[c for c in table.columns if c == "schedule"],
                                      column_config={**labels, "accept": st.column_config.CheckboxColumn("accept", width="small")})
                        held = [str(r.get("part_number") or f"line {i + 1}")
                                for i, r in enumerate(ticked.to_dict("records")) if not r["accept"]]
                        before_rows = table.to_dict("records")
                        line_changes = [f"line {i + 1} {nice(c)}"
                                        for i, (a, b) in enumerate(zip(ticked.to_dict("records"), before_rows))
                                        for c in table.columns if c != "accept" and str(a.get(c)) != str(b.get(c))]
                    else:
                        wide(st.dataframe, table, hide_index=True, column_config=labels)
                else:
                    st.caption(f"No {nice(k)} read.")

    with st.container(border=True):
        section("Decision")
        changed = [r["field"] for r, o in zip(edited.to_dict("records"), rows) if r["value"] != o["value"]] + line_changes
        note = st.text_input("Note (optional)", key=f"note_{opened}")
        b1, b2 = st.columns(2)
        decision = None
        label = "Approve" + (f" without {len(held)} line{'s' if len(held) > 1 else ''}" if held else "") \
            + (" with corrections" if changed else "")
        if wide(b1.button, label, type="primary"):
            decision = "approved_with_corrections" if changed else "approved"
            if held:
                decision = "approved_without_lines" + ("_with_corrections" if changed else "")
        if wide(b2.button, "Reject"):
            decision = "rejected"
        if decision:
            save_decision({
                "time": datetime.now().isoformat(timespec="seconds"), "part": part, "doc_id": res["doc_id"],
                "model": res.get("model", ""), "decision": decision, "flags": len(flags),
                "corrected_fields": ";".join(changed), "held_lines": ";".join(held) if decision != "rejected" else "",
                "model_seconds": res.get("seconds", ""),
                "review_seconds": round(time.time() - st.session_state.started), "note": note, "run": run.name,
            })
            st.success(f"Saved: {decision.replace('_', ' ')}" + (f" (stopped: {', '.join(held)})" if held and decision != "rejected" else ""))

# ---------------------------------------------------------------- metrics
with metrics_tab:
    st.subheader("How well is the agent doing?")
    st.caption("Measured from people's decisions, not from the model's confidence.")
    if not DECISIONS.exists():
        st.info("No decisions yet. Review a few documents first.")
    else:
        d = pd.read_csv(DECISIONS, dtype={"corrected_fields": str, "note": str, "run": str})
        if "run" not in d.columns:  # decisions saved before runs were recorded
            d["run"] = None
        d = d.fillna({"corrected_fields": "", "run": "(earlier, no run saved)"})
        scope = st.radio("Show", ["This run", "All runs"], horizontal=True, key="scope")
        if scope == "This run":
            d = d[d["run"] == run.name]
            st.caption(f"Run: {run.name}")
        d = d.drop_duplicates(["run", "part", "doc_id", "model"], keep="last")
        if d.empty:
            st.info("No decisions for this run yet.")
        else:
            reviewed, total = len(d), len(docs) if scope == "This run" else None
            straight = ((d.decision == "approved") & (d["flags"] == 0)).mean()
            override = (d.decision != "approved").mean()  # corrected, lines stopped or rejected
            c1, c2, c3, c4, c5 = st.columns(5)
            c1.metric("Documents reviewed", f"{reviewed}" + (f" of {total}" if total else ""))
            c2.metric("Straight-through", f"{straight:.0%}", help="Approved as is, with no flags")
            c3.metric("Override rate", f"{override:.0%}", help="Corrected, lines stopped or rejected by a person")
            c4.metric("Median review time", f"{d.review_seconds.median():.0f} s",
                      help="From opening a document to the decision: breaks count too")
            bills = d[d.part == "bills"]
            kind_right = (~bills.corrected_fields.str.split(";").apply(lambda f: "kind" in f)).mean() if len(bills) else None
            c5.metric("Bill kind right", "-" if kind_right is None else f"{kind_right:.0%}",
                      help="Bills where the person did not correct the kind the model decided")
            if d.model.nunique() > 1:
                st.markdown("**By model**")
                st.dataframe(d.groupby("model").agg(documents=("doc_id", "count"),
                                                    median_model_seconds=("model_seconds", "median"),
                                                    overrides=("decision", lambda s: (s != "approved").sum())))
            st.markdown("**Decisions**")
            st.bar_chart(d.decision.value_counts())
            fields = d.corrected_fields.str.split(";").explode()
            fields = fields[fields != ""]
            if len(fields):
                st.markdown("**Fields people correct most**")
                st.bar_chart(fields.value_counts())
            st.markdown("**All decisions**")
            wide(st.dataframe, d, hide_index=True)
