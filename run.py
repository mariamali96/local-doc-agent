"""
Run bills or orders on one document or on the whole document list.

    python run.py bills  data/bills/iren-02.jpg data/bills/iren-04.jpg    # one document (several files = its pages)
    python run.py bills  data/bills/trenitalia.pdf --pages 1              # one PDF, chosen pages
    python run.py orders --all                                            # every document in data/orders/documents.csv

Bills come in several kinds (energy, travel). The model first decides the kind from page 1,
then the pages are read with that kind's schema. Orders have one kind, so there is no first decision.

documents.csv columns: doc_id,files,pages[,expected_kind]
    files separated by ';', pages like 1,2 or empty = all, expected_kind (bills only) to measure the first decision
Results: results/<part>_<model>_<time>/<doc_id>.json and summary.md
"""

import argparse
import csv
import json
from datetime import datetime
from pathlib import Path

from bills import classify, energy, travel
from common.reading import DEFAULT_MODEL, merge_pages, page_images, read_page
from orders import order

PARTS = {
    "bills": {
        "energy": dict(schema=energy.EnergyBill, prompt=energy.PROMPT, items="line_items",
                       normalise=energy.normalise, checks=energy.checks,
                       checked=("total_net", "vat_amount", "total_gross", "invoice_number")),
        "travel": dict(schema=travel.TravelReceipt, prompt=travel.PROMPT, items="segments",
                       normalise=travel.normalise, checks=travel.checks,
                       checked=("document_number", "total_amount")),
    },
    "orders": {
        "order": dict(schema=order.OrderConfirmation, prompt=order.PROMPT, items="lines",
                      normalise=order.normalise, checks=order.checks,
                      checked=("customer_po_number", "confirmation_number", "total")),
    },
}
ROOT = Path(__file__).resolve().parent


def decide_kind(kinds: dict, first_page: str, model: str):
    """One kind: nothing to decide. Several: the model picks one from page 1."""
    if len(kinds) == 1:
        return next(iter(kinds)), None, 0.0
    answer, s, _, _ = read_page(first_page, classify.BillKind, classify.PROMPT, model)
    if answer is None:
        return None, "the model gave no valid answer", s
    return answer.kind, answer.reason, s


def run_document(kinds: dict, doc_id: str, files: list, pages, model: str, expected_kind=None) -> dict:
    images = [img for f in files for img in page_images(Path(f), pages)]
    # where the document came from, so the review screen can show the original pages
    source = {"files": [str(Path(f).resolve()) for f in files], "page_numbers": pages, "model": model}

    kind, reason, kind_seconds = decide_kind(kinds, images[0], model)
    decision = {"kind": kind, "kind_reason": reason, "kind_seconds": round(kind_seconds), "expected_kind": expected_kind}
    if len(kinds) > 1:
        print(f"   kind: {kind} ({reason}) {kind_seconds:.0f} s")
    if kind not in kinds:
        return {"doc_id": doc_id, **source, **decision, "seconds": round(kind_seconds),
                "error": f"not a supported bill (model said: {kind}, {reason})"}
    part = kinds[kind]

    results, seconds, tin, tout, page_log = [], kind_seconds, 0, 0, []
    for i, image in enumerate(images, 1):
        parsed, s, a, b = read_page(image, part["schema"], part["prompt"], model)
        seconds, tin, tout = seconds + s, tin + a, tout + b
        print(f"   page {i}/{len(images)}: {s:.0f} s")
        page_log.append({"page": i, "seconds": round(s), "read": parsed is not None})
        if parsed:
            results.append(parsed)
    source["page_log"] = page_log
    if not results:
        return {"doc_id": doc_id, **source, **decision, "error": "no page could be read", "seconds": round(seconds)}
    merged, conflicts = merge_pages(results, part["schema"], part["items"], part["checked"])
    row = part["normalise"](merged)
    return {"doc_id": doc_id, **source, **decision, "pages": len(images), "seconds": round(seconds),
            "input_tokens": tin, "output_tokens": tout, "read": merged.model_dump(), "values": row,
            "flags": conflicts + part["checks"](row)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("part", choices=PARTS)
    ap.add_argument("files", nargs="*")
    ap.add_argument("--pages", default="", help="e.g. 1,2 (PDF only); empty = all pages")
    ap.add_argument("--all", action="store_true", help="run every document in data/<part>/documents.csv")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    args = ap.parse_args()
    kinds = PARTS[args.part]

    if args.all:
        with open(ROOT / "data" / args.part / "documents.csv", newline="", encoding="utf-8") as f:
            docs = [(r["doc_id"], [str(ROOT / "data" / args.part / x.strip()) for x in r["files"].split(";")],
                     [int(p) for p in r["pages"].split(",")] if r.get("pages") else None,
                     (r.get("expected_kind") or "").strip() or None)
                    for r in csv.DictReader(f)]
    else:
        if not args.files:
            ap.error("give files or --all")
        docs = [(Path(args.files[0]).stem, args.files,
                 [int(p) for p in args.pages.split(",")] if args.pages else None, None)]

    out = ROOT / "results" / f"{args.part}_{args.model.replace(':', '-')}_{datetime.now():%Y%m%d_%H%M}"
    out.mkdir(parents=True, exist_ok=True)
    lines = [f"# {args.part}: {args.model}", "", "| Document | Kind | Pages | Time (s) | Flags |", "|---|---|---|---|---|"]
    right = judged = 0
    for doc_id, files, pages, expected in docs:
        print(f"{doc_id}")
        res = run_document(kinds, doc_id, files, pages, args.model, expected)
        (out / f"{doc_id}.json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
        flags = res.get("flags", [res.get("error")])
        kind = res["kind"] or "?"
        if expected:
            judged += 1
            right += kind == expected
            kind += "" if kind == expected else f" (expected {expected})"
        lines.append(f"| {doc_id} | {kind} | {res.get('pages', '')} | {res['seconds']} | {'<br>'.join(flags) or 'none'} |")
        print(json.dumps(res.get("values"), indent=2, ensure_ascii=False))
        for fl in flags:
            print("   FLAG:", fl)
    if judged:
        lines += ["", f"Kind decided correctly: {right}/{judged}"]
        print(f"\nKind decided correctly: {right}/{judged}")
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nResults: {out}")


if __name__ == "__main__":
    main()
