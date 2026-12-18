"""Second look for order confirmations: when the checks say a line has no quantity or price, or quantity x price
is not the printed line total, the model reads the page again with a narrow question about the lines only.
Delivery dates are always asked again: a split delivery looks complete when only its first date is read, and
on-time delivery depends on every part.

The agent proposes, the rules accept: a line's quantity and price are taken only if quantity x price = its line
total; a delivery schedule only if its quantities add up to the line's quantity; the order total only if it is
the sum of the line totals. A split delivery is accepted only with at least two different dates whose quantities
add up to the line's quantity. Everything accepted is marked as a second look.
"""

from typing import Dict, List, Optional

from pydantic import Field

from common.reading import Clean, parse_amount
from orders.order import PRICE_TOLERANCE, Delivery, _key, date_reader, quantity_of
from difflib import get_close_matches


class LookLine(Clean):
    part_number: Optional[str] = Field(description="Part / article number as printed")
    quantity: Optional[str] = Field(description="Confirmed quantity exactly as printed")
    unit_price: Optional[str] = Field(description="Price per unit exactly as printed")
    line_total: Optional[str] = Field(description="Line total / amount exactly as printed")
    deliveries: List[Delivery] = Field(max_length=4, description="Every delivery date of this line with its quantity, as printed. One entry if it is delivered at once")


class SecondLook(Clean):
    order_total: Optional[str] = Field(description="Total of the order exactly as printed")
    lines: List[LookLine] = Field(max_length=10, description="One entry per ordered item")


PROMPT = (
    "This is a page of a supplier order confirmation. For each ordered item copy only: the part number, the "
    "quantity, the price per unit, the line total, and every delivery date with its quantity. Copy every number "
    "exactly as printed, with its decimal comma or point. Read the quantity from the quantity column (Qty, Menge, "
    "Q.tà, Quantità), not from the line number. If an item is delivered in several parts, list each part with its "
    "own date and quantity. If a value is not printed, use null. Do not guess or calculate."
)


def _ok(q, price, total) -> bool:
    return None not in (q, price, total) and abs(q * price - total) <= max(0.01, PRICE_TOLERANCE * abs(total))


def needs(flags: List[str], values: dict) -> dict:
    lines = {_key(l["part_number"]) for l in values.get("lines", [])
             if l.get("quantity") is None or l.get("unit_price") is None
             or (l.get("line_total") is not None and not _ok(l.get("quantity"), l.get("unit_price"), l["line_total"]))}
    lines.discard("")
    # always ask about delivery dates for lines read with a single date: a missed split looks complete
    schedule = {_key(l["part_number"]) for l in values.get("lines", []) if not l.get("schedule")}
    schedule.discard("")
    return {"lines": lines, "total": values.get("total") is None, "schedule": schedule}


def _split(hit: LookLine, quantity, read_date) -> Optional[list]:
    """A delivery schedule is accepted only with 2+ different dates whose quantities add up to the line quantity."""
    sched = [{"date": read_date(d.date), "quantity": parse_amount(d.quantity)} for d in hit.deliveries]
    if len(sched) < 2 or quantity is None or not all(d["date"] and d["quantity"] for d in sched):
        return None
    if len({d["date"] for d in sched}) < 2 or abs(sum(d["quantity"] for d in sched) - quantity) > 1e-9:
        return None
    return sched


def decide(answer: SecondLook, want: dict, values: dict) -> dict:
    """The rules: what of this page's answer is accepted. {"lines": {part key: fields}, "total": x}"""
    read_date = date_reader(values.get("currency"))
    by_key = {_key(a.part_number): a for a in answer.lines if a.part_number}
    current = {_key(l["part_number"]): l for l in values.get("lines", [])}
    out: Dict = {"lines": {}}
    for key in sorted(set(want["lines"]) | set(want.get("schedule", ()))):
        hit = by_key.get(key) or by_key.get(next(iter(get_close_matches(key, list(by_key), n=1, cutoff=0.85)), ""))
        if hit is None:
            continue
        fields = {}
        if key in want["lines"]:
            q, price, total = quantity_of(hit.quantity, hit.unit_price, hit.line_total), parse_amount(hit.unit_price), \
                parse_amount(hit.line_total)
            if _ok(q, price, total):
                fields = {"quantity": q, "unit_price": price, "line_total": total}
        quantity = fields.get("quantity", (current.get(key) or {}).get("quantity"))
        sched = _split(hit, quantity, read_date)
        if sched:
            fields["schedule"] = sched
        if fields:
            out["lines"][key] = fields
    if want["total"]:
        totals = [l.get("line_total") for l in values.get("lines", [])]
        totals = [out["lines"].get(_key(l["part_number"]), {}).get("line_total", t)
                  for l, t in zip(values.get("lines", []), totals)]
        order_total = parse_amount(answer.order_total)
        if order_total and None not in totals and abs(sum(totals) - order_total) <= max(0.01, PRICE_TOLERANCE * order_total):
            out["total"] = order_total
    return out if out["lines"] or "total" in out else {}


def merge(accepted: dict, got: dict) -> dict:
    for key, fields in got.get("lines", {}).items():
        accepted.setdefault("lines", {}).setdefault(key, {}).update(fields)
    if "total" in got:
        accepted["total"] = got["total"]
    return accepted


def remaining(want: dict, accepted: dict) -> dict:
    done = accepted.get("lines", {})
    return {"lines": {k for k in want["lines"] if "quantity" not in done.get(k, {})},
            "total": want["total"] and "total" not in accepted,
            "schedule": {k for k in want.get("schedule", ()) if "schedule" not in done.get(k, {})}}


def unresolved(asked: dict, accepted: dict) -> List[str]:
    left = remaining(asked, accepted)  # a line still read with one date is fine: most lines come at once
    out = [f"second look: line {k} still has no quantity and price that match its line total, a person reads it"
           for k in sorted(left["lines"])]
    if left["total"]:
        out.append("second look: no order total that matches the lines, a person reads it")
    return out


def apply(values: dict, accepted: dict) -> dict:
    """Put accepted second-look values into a document's values (also used by recheck.py)."""
    acc = accepted.get("values") or {}
    v = dict(values, lines=[dict(l) for l in values.get("lines", [])])
    for line in v["lines"]:
        fields = acc.get("lines", {}).get(_key(line["part_number"]))
        if fields:
            line.update(fields)
            if fields.get("schedule"):
                line["delivery_date"] = fields["schedule"][0]["date"]
    if "total" in acc:
        v["total"] = acc["total"]
    if acc:
        v["second_look"] = accepted.get("source")
    return v
