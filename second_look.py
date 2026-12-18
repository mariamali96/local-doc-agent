"""
Second look on a finished run: only the documents whose checks call for it are read again.

    python second_look.py results/bills_qwen3-vl-8b-instruct_20261214_1436
    python second_look.py results/orders_qwen3-vl-4b-instruct_20261215_1143

Bills (bills/second_look.py): a total missing, net + VAT != gross, or no consumption in kWh found.
Orders (orders/second_look.py): a line without quantity or price, or quantity x price != its line total;
delivery dates are always asked again, so a split delivery is not missed.
The model reads at most MAX_PAGES pages with a narrow question, stopping when everything asked for is accepted.
The rules decide what is accepted. Writes a NEW folder <run>_second_look with every document, so score.py can compare.
"""

import copy
import json
import shutil
import sys
import time
from pathlib import Path

from bills import second_look as bills_look
from common.reading import DEFAULT_MODEL, page_images, read_page
from orders import second_look as orders_look
from run import PARTS

MAX_PAGES = 3


def main(run: Path) -> None:
    part = run.name.split("_")[0]
    SL = orders_look if part == "orders" else bills_look
    out = run.parent / f"{run.name}_second_look"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir()
    log = [f"# Second look: {run.name}", "", "| Document | Asked | Accepted | Pages read | Seconds |", "|---|---|---|---|---|"]
    for path in sorted(run.glob("*.json")):
        res = json.loads(path.read_text(encoding="utf-8"))
        kind = res.get("kind") or next(iter(PARTS[part]))
        want = SL.needs(res.get("flags", []), res["values"]) if "values" in res and kind in PARTS[part] else {}
        if not any(want.values()):
            (out / path.name).write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
            continue
        asked = copy.deepcopy(want)
        print(f"{res['doc_id']}: second look for {asked}")
        images = [img for f in res.get("files", []) for img in page_images(Path(f), res.get("page_numbers"))]
        accepted, pages, answers, start = {}, [], [], time.perf_counter()
        for n, image in enumerate(images[:MAX_PAGES], 1):
            answer, seconds, _, _ = read_page(image, SL.SecondLook, SL.PROMPT, res.get("model") or DEFAULT_MODEL)
            print(f"   page {n}: {seconds:.0f} s")
            if answer is None:
                continue
            answers.append({"page": n, **answer.model_dump()})
            got = SL.decide(answer, want, SL.apply(res["values"], {"values": accepted}))
            if got:
                pages.append(n)
                SL.merge(accepted, got)
                want = SL.remaining(want, accepted)
            if not any(want.values()):
                break
        res["second_look"] = {"asked": {k: sorted(v) if isinstance(v, set) else v for k, v in asked.items()},
                              "values": accepted, "answers": answers,
                              "source": f"second look, page {', '.join(map(str, pages))}" if pages else None,
                              "seconds": round(time.perf_counter() - start)}
        cfg = PARTS[part][kind]
        res["values"] = SL.apply(res["values"], res["second_look"])
        conflicts = [f for f in res.get("flags", []) if "pages disagree" in f or "across the pages" in f]
        res["flags"] = conflicts + cfg["checks"](res["values"]) + SL.unresolved(asked, accepted)
        (out / path.name).write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
        shown = json.dumps(accepted, ensure_ascii=False) if accepted else "nothing"
        log.append(f"| {res['doc_id']} | {res['second_look']['asked']} | {shown} | {len(answers)} | {res['second_look']['seconds']} |")
        print(f"   accepted: {shown}")
    (out / "second_look.md").write_text("\n".join(log) + "\n", encoding="utf-8")
    print("\n".join(log))
    print(f"\nWritten to {out}. Score it with: python score.py {out}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python second_look.py results/<run folder>")
    main(Path(sys.argv[1]))
