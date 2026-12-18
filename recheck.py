"""
Re-run the rules on saved results, without calling the model.

    python recheck.py results/bills_qwen3-vl-8b-instruct_20261213_1454

When a rule or a record (suppliers, purchase orders, travel policy) changes, the model's reading is still
valid: only normalise and checks run again. Takes seconds instead of an hour on CPU.
Each JSON keeps the model's reading ("read") and gets new "values" and "flags".
"""

import json
import sys
from datetime import datetime
from pathlib import Path

from run import PARTS


def recheck(path: Path) -> None:
    res = json.loads(path.read_text(encoding="utf-8"))
    part = path.parent.name.split("_")[0]
    kind = res.get("kind") or next(iter(PARTS[part]))
    if "read" not in res or kind not in PARTS[part]:
        return  # nothing was read (error or not supported): nothing to re-check
    cfg = PARTS[part][kind]
    row = cfg["normalise"](cfg["schema"].model_validate(res["read"]))
    if res.get("second_look"):  # values accepted by a second look stay (the model is not called again)
        from bills import second_look as bills_look
        from orders import second_look as orders_look
        row = (orders_look if part == "orders" else bills_look).apply(row, res["second_look"])
    conflicts = [f for f in res.get("flags", []) if "pages disagree" in f or "across the pages" in f]  # need the pages: kept
    before = len(res.get("flags", []))
    res["values"], res["flags"] = row, conflicts + cfg["checks"](row)
    res["rechecked"] = datetime.now().isoformat(timespec="seconds")
    path.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"{res['doc_id']}: {before} -> {len(res['flags'])} flags")
    for f in res["flags"]:
        print("   FLAG:", f)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python recheck.py results/<folder>")
    for p in sorted(Path(sys.argv[1]).glob("*.json")):
        recheck(p)
