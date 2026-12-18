"""
Score a run against known answers, field by field. No model call.

    python score.py results/bills_qwen3-vl-8b-instruct_20261213_1454
    python score.py results/orders_<model>_<time>

Bills: data/bills/expected.csv holds the true values, checked by a person against each document.
Orders: data/orders/expected.csv and expected_lines.csv come from tools/make_test_orders.py (synthetic documents).
An empty expected value means "not printed on the document": the field is not scored.
Writes score.md next to the results and prints the same tables.
"""

import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EXPECTED = ROOT / "data" / "bills" / "expected.csv"
FIELDS = ["kind", "supplier_name", "invoice_number", "invoice_date", "period_start", "period_end",
          "currency", "total_net", "vat_amount", "total_gross", "kwh"]
NUMBERS = {"total_net", "vat_amount", "total_gross", "kwh"}


def _text(v) -> str:
    return "".join(ch for ch in str(v or "").lower() if ch.isalnum())


def same(field: str, expected: str, got) -> bool:
    if got in (None, ""):
        return False
    if field in NUMBERS:
        try:
            return abs(float(expected) - float(got)) <= max(0.01, 0.005 * abs(float(expected)))
        except (TypeError, ValueError):
            return False
    if field == "supplier_name":  # 'Essent' and 'Essent Retail Energie B.V.' are the same supplier
        e, g = _text(expected), _text(got)
        return bool(e and g) and (e in g or g in e or e[:6] == g[:6])
    return _text(expected) == _text(got)


def model_answers(res: dict) -> dict:
    v = res.get("values") or {}
    kwh = [line.get("kwh") for line in v.get("line_items", []) if line.get("kwh") is not None]
    out = {f: v.get(f) for f in FIELDS}
    out["kind"] = res.get("kind")
    out["kwh"] = v.get("kwh_total") if v.get("kwh_total") is not None else (round(sum(kwh), 3) if kwh else None)
    return out


ORDER_FIELDS = ["supplier_name", "confirmation_number", "customer_po_number", "order_date", "currency", "total", "incoterms"]
LINE_FIELDS = {"quantity": "quantity", "unit": "unit", "unit_price": "unit_price", "first_delivery": "delivery_date",
               "schedule": "schedule", "replaces_part_number": "replaces_part_number",
               "country_of_origin": "country_of_origin"}


def _schedule(sched) -> str:
    return ";".join(f"{d.get('date')}:{d.get('quantity'):g}" if d.get("quantity") is not None else f"{d.get('date')}:"
                    for d in sched or [])


def score_orders(run: Path) -> None:
    """Orders: header fields, then each expected line found by part number (quantity, price, first delivery)."""
    from orders.order import _key
    base = ROOT / "data" / "orders"
    with open(base / "expected.csv", newline="", encoding="utf-8") as f:
        expected = {r["doc_id"]: r for r in csv.DictReader(f)}
    with open(base / "expected_lines.csv", newline="", encoding="utf-8") as f:
        exp_lines = list(csv.DictReader(f))
    tally = {f: [0, 0] for f in ORDER_FIELDS + ["line found"] + list(LINE_FIELDS)}
    caught, clean = [0, 0], [0, 0]
    lines = [f"# Score: {run.name}", "",
             "| Document | Right | Wrong (expected / model) | Planted problem | Caught | Flags raised |",
             "|---|---|---|---|---|---|"]
    for path in sorted(run.glob("*.json")):
        res = json.loads(path.read_text(encoding="utf-8"))
        exp = expected.get(res["doc_id"])
        if exp is None:
            continue
        v = res.get("values") or {}
        wrong, right, n = [], 0, 0
        for f in ORDER_FIELDS:
            if not exp.get(f):
                continue  # not printed on this document
            ok = same("total_net" if f == "total" else f, exp[f], v.get(f))
            tally[f][0] += ok; tally[f][1] += 1; right += ok; n += 1
            if not ok:
                wrong.append(f"{f}: {exp[f]} / {v.get(f)}")
        got = {_key(l.get("part_number")): l for l in v.get("lines", []) if l.get("part_number")}
        for el in (l for l in exp_lines if l["doc_id"] == res["doc_id"]):
            line = got.get(_key(el["part_number"]))
            tally["line found"][0] += line is not None; tally["line found"][1] += 1; right += line is not None; n += 1
            if line is None:
                wrong.append(f"line {el['part_number']}: not read")
                continue
            for ef, mf in LINE_FIELDS.items():
                if not el.get(ef):
                    continue  # not printed for this line
                kind = "kwh" if ef in ("quantity", "unit_price") else "text"
                got_value = _schedule(line.get(mf)) if ef == "schedule" else line.get(mf)
                ok = same(kind, el[ef], got_value)
                tally[ef][0] += ok; tally[ef][1] += 1; right += ok; n += 1
                if not ok:
                    wrong.append(f"{el['part_number']} {ef}: {el[ef]} / {line.get(mf)}")
        flags = [f for f in res.get("flags", [res.get("error")]) if f]
        must = [m for m in exp.get("must_flag", "").split(";") if m]
        hit = [m for m in must if any(m.lower() in f.lower() for f in flags)]
        caught[0] += len(hit); caught[1] += len(must)
        if not must:
            clean[1] += 1
            clean[0] += not flags  # a clean document should raise nothing
        mark = f"{len(hit)}/{len(must)} caught" if must else ("clean: no flags" if not flags else "clean: FALSE ALARM")
        lines.append(f"| {res['doc_id']} | {right}/{n} | {'<br>'.join(wrong) or '-'} | {exp['planted']} | {mark} | "
                     f"{'<br>'.join(flags) or 'none'} |")
    lines += ["", "| Field | Right | Scored | Accuracy |", "|---|---|---|---|"]
    for f, (r, k) in tally.items():
        if k:
            lines.append(f"| {f} | {r} | {k} | {r / k:.0%} |")
    tr, tk = sum(r for r, _ in tally.values()), sum(k for _, k in tally.values())
    if tk:
        lines += ["", f"**All: {tr}/{tk} = {tr / tk:.0%}**"]
    if caught[1]:
        lines += [f"**Planted problems caught: {caught[0]}/{caught[1]}**"]
    if clean[1]:
        lines += [f"**Clean documents with no flag (straight through): {clean[0]}/{clean[1]}**"]
    text = "\n".join(lines) + "\n"
    (run / "score.md").write_text(text, encoding="utf-8")
    print(text)


def main(run: Path) -> None:
    if run.name.startswith("orders"):
        return score_orders(run)
    with open(EXPECTED, newline="", encoding="utf-8") as f:
        expected = {r["doc_id"]: r for r in csv.DictReader(f)}
    per_field = {f: [0, 0] for f in FIELDS}  # right, scored
    lines = [f"# Score: {run.name}", "", "| Document | Right | Wrong fields (expected / model) |", "|---|---|---|"]
    for path in sorted(run.glob("*.json")):
        res = json.loads(path.read_text(encoding="utf-8"))
        exp = expected.get(res["doc_id"])
        if exp is None:
            continue
        got = model_answers(res)
        wrong, right, scored = [], 0, 0
        for f in FIELDS:
            want = exp["expected_kind"] if f == "kind" else exp.get(f, "")
            if not want:
                continue
            if exp["expected_kind"] == "not_supported" and f != "kind":
                continue  # not a bill: only the kind decision counts
            ok = same(f, want, got.get(f))
            per_field[f][0] += ok
            per_field[f][1] += 1
            right, scored = right + ok, scored + 1
            if not ok:
                wrong.append(f"{f}: {want} / {got.get(f)}")
        lines.append(f"| {res['doc_id']} | {right}/{scored} | {'<br>'.join(wrong) or '-'} |")
    lines += ["", "| Field | Right | Scored | Accuracy |", "|---|---|---|---|"]
    for f, (r, n) in per_field.items():
        if n:
            lines.append(f"| {f} | {r} | {n} | {r / n:.0%} |")
    total_r, total_n = sum(r for r, _ in per_field.values()), sum(n for _, n in per_field.values())
    if total_n:
        lines += ["", f"**All fields: {total_r}/{total_n} = {total_r / total_n:.0%}**"]
    text = "\n".join(lines) + "\n"
    (run / "score.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python score.py results/<bills run folder>")
    main(Path(sys.argv[1]))
