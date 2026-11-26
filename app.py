"""
Review screen for the local document agent.

    pip install streamlit
    streamlit run app.py

One screen per document: the original pages, the steps the pipeline went through, the values it extracted,
and the person's decision. Every decision is saved to results/decisions.csv, and the Metrics tab measures
how well the agent is doing from those decisions (not from the model's own opinion of itself).
The model is not called here: the screen reads the JSON files written by run.py.
"""

import csv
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
PARTS = ("bills", "orders")
KIND_NAMES = {"energy": "Energy bill", "travel": "Travel bill", "order": "Order confirmation"}
RECORDS = {"energy": "supplier master data", "travel": "our travel policy", "order": "our purchase order"}
DEFAULT_KIND = {"bills": "energy", "orders": "order"}  # results made before bills had kinds

# Flags that come from comparing with our own records (supplier master data, purchase order, travel policy)
MATCH_WORDS = ("master data", "purchase order", "not on po", "on po", "confirmed", "ordered", "late", "price ", "policy:")


def is_match_flag(flag: str) -> bool:
    return any(w in flag.lower() for w in MATCH_WORDS)


def load_results():
    docs = []
    for f in sorted(RESULTS.glob("*/*.json")):
        part = f.parent.name.split("_")[0]
        if part in PARTS:
            kind = json.loads(f.read_text(encoding="utf-8")).get("kind", DEFAULT_KIND[part])
            docs.append((f"{KIND_NAMES.get(kind, kind or 'Unknown')} · {f.stem} · {f.parent.name}", part, f))
    return docs


def save_decision(row: dict) -> None:
    DECISIONS.parent.mkdir(exist_ok=True)
    new = not DECISIONS.exists()
    with open(DECISIONS, "a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(row))
        if new:
            w.writeheader()
        w.writerow(row)


def wide(fn, *args, **kwargs):
    """Full-width element on both newer (width="stretch") and older (use_container_width) Streamlit."""
    try:
        return fn(*args, width="stretch", **kwargs)
    except TypeError:
        return fn(*args, use_container_width=True, **kwargs)


def step(title: str, ok: bool, detail: str) -> None:
    icon = "🟢" if ok else "🔴"
    st.markdown(f"{icon} **{title}**  \n<span style='color:gray'>{detail}</span>", unsafe_allow_html=True)


st.set_page_config(page_title="Document review", layout="wide")
review_tab, metrics_tab = st.tabs(["Review", "Metrics"])

# ---------------------------------------------------------------- review
with review_tab:
    docs = load_results()
    if not docs:
        st.info("No results yet. Run `python run.py bills ...` or `python run.py orders ...` first.")
        st.stop()
    label = st.sidebar.selectbox("Document", [d[0] for d in docs])
    _, part, path = next(d for d in docs if d[0] == label)
    res = json.loads(path.read_text(encoding="utf-8"))
    if st.session_state.get("opened") != label:  # start the review clock when a document is opened
        st.session_state.opened, st.session_state.started = label, time.time()

    flags = res.get("flags", [res["error"]] if "error" in res else [])
    values = res.get("values") or {}
    read = res.get("read") or {}
    kind = res.get("kind", DEFAULT_KIND[part])

    left, middle, right = st.columns([1.2, 0.8, 1.2])

    with left:
        st.subheader("Original document")
        files = res.get("files", [])
        if not files:
            st.warning("This result has no source files saved. Re-run it with the current run.py.")
        for f in files:
            p = Path(f)
            if not p.exists():
                st.warning(f"File not found: {p.name}")
                continue
            for img in page_images(p, res.get("page_numbers")):
                wide(st.image, img)

    with middle:
        st.subheader("What happened")
        if part == "bills":
            expected = res.get("expected_kind")
            step("0. Model decided the kind", kind in KIND_NAMES and (not expected or kind == expected),
                 f"{kind}: \"{res.get('kind_reason') or ''}\", {res.get('kind_seconds', '?')} s"
                 + (f" (expected {expected})" if expected and kind != expected else ""))
        pages = res.get("page_log", [])
        read_ok = bool(read) and all(p["read"] for p in pages)
        step("1. Model read the pages", read_ok,
             f"{res.get('model', '')}: {sum(p['read'] for p in pages)}/{len(pages)} pages, "
             f"{res.get('seconds', '?')} s, {res.get('output_tokens', '?')} output tokens")
        scalar = {k: v for k, v in values.items() if not isinstance(v, list)}
        filled = sum(v is not None for v in scalar.values())
        step("2. Values parsed by code", filled > 0,
             f"{filled}/{len(scalar)} fields filled; numbers and dates converted in code, not by the model")
        doc_flags = [f for f in flags if not is_match_flag(f)]
        step("3. Checks on the document itself", not doc_flags,
             "totals add up, dates in order, nothing missing" if not doc_flags else f"{len(doc_flags)} issue(s)")
        match_flags = [f for f in flags if is_match_flag(f)]
        record = RECORDS.get(kind, "our records")
        step(f"4. Match against {record}", not match_flags,
             "matches" if not match_flags else f"{len(match_flags)} difference(s)")
        if flags:
            st.markdown("**Needs a person:**")
            for f in flags:
                st.markdown(f"- {f}")
        else:
            st.success("No flags: this document could go straight through.")

    with right:
        st.subheader("Extracted values")
        rows = [{"field": k, "as printed": read.get(k), "value": "" if v is None else str(v)}
                for k, v in scalar.items()]
        if part == "bills":  # the kind is a field like any other: a person can correct the model's decision
            rows.insert(0, {"field": "kind", "as printed": kind, "value": kind or ""})
        edited = wide(st.data_editor, pd.DataFrame(rows), disabled=["field", "as printed"], hide_index=True,
                      key=f"edit_{label}")
        lists = {k: v for k, v in values.items() if isinstance(v, list)}
        for k, items in lists.items():
            st.markdown(f"**{k.replace('_', ' ')}**")
            wide(st.dataframe, pd.DataFrame(items), hide_index=True)

        changed = [r["field"] for r, o in zip(edited.to_dict("records"), rows) if r["value"] != o["value"]]
        note = st.text_input("Note (optional)", key=f"note_{label}")
        b1, b2 = st.columns(2)
        decision = None
        if wide(b1.button, "Approve" + (" with corrections" if changed else ""), type="primary"):
            decision = "approved_with_corrections" if changed else "approved"
        if wide(b2.button, "Reject"):
            decision = "rejected"
        if decision:
            save_decision({
                "time": datetime.now().isoformat(timespec="seconds"), "part": part, "doc_id": res["doc_id"],
                "model": res.get("model", ""), "decision": decision, "flags": len(flags),
                "corrected_fields": ";".join(changed), "model_seconds": res.get("seconds", ""),
                "review_seconds": round(time.time() - st.session_state.started), "note": note,
            })
            st.success(f"Saved: {decision.replace('_', ' ')}")

# ---------------------------------------------------------------- metrics
with metrics_tab:
    st.subheader("How well is the agent doing?")
    st.caption("Measured from people's decisions, not from the model's confidence.")
    if not DECISIONS.exists():
        st.info("No decisions yet. Review a few documents first.")
    else:
        d = pd.read_csv(DECISIONS, dtype={"corrected_fields": str, "note": str}).fillna({"corrected_fields": ""}).drop_duplicates(["part", "doc_id", "model"], keep="last")
        n = len(d)
        straight = ((d.decision == "approved") & (d["flags"] == 0)).mean()
        override = d.decision.isin(["approved_with_corrections", "rejected"]).mean()
        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("Documents reviewed", n)
        c2.metric("Straight-through", f"{straight:.0%}", help="Approved as is, with no flags")
        c3.metric("Override rate", f"{override:.0%}", help="Corrected or rejected by a person")
        c4.metric("Median review time", f"{d.review_seconds.median():.0f} s")
        bills = d[d.part == "bills"]
        kind_right = (~bills.corrected_fields.str.split(";").apply(lambda f: "kind" in f)).mean() if len(bills) else None
        c5.metric("Bill kind right", "-" if kind_right is None else f"{kind_right:.0%}",
                  help="Bills where the person did not correct the kind the model decided")
        st.markdown("**By model**")
        st.dataframe(d.groupby("model").agg(documents=("doc_id", "count"),
                                            median_model_seconds=("model_seconds", "median"),
                                            overrides=("decision", lambda s: (s != "approved").sum())))
        fields = d.corrected_fields.str.split(";").explode()
        fields = fields[fields != ""]
        if len(fields):
            st.markdown("**Fields people correct most**")
            st.bar_chart(fields.value_counts())
        st.markdown("**All decisions**")
        wide(st.dataframe, d, hide_index=True)
