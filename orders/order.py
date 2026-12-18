"""Orders: supplier order confirmations checked against our purchase orders.

The model reads the confirmation (copied as printed). Code finds the purchase order by its number
in data/orders/purchase_orders.csv (our stand-in for the ERP) and compares line by line:
part (or the part it replaces), unit, quantity, price, every delivery date, delivery terms and the
country of origin. Every difference is a flag for the buyer; lines on urgent orders are marked URGENT.
"""

import csv
from datetime import date
from difflib import get_close_matches
from pathlib import Path
from typing import Dict, List, Optional

from pydantic import Field

from common.reading import Clean, normalise_currency, parse_amount, parse_date_us, readings, _parse_date

PO_FILE = Path(__file__).resolve().parents[1] / "data" / "orders" / "purchase_orders.csv"
PRICE_TOLERANCE = 0.01   # 1 %
LATE_TOLERANCE_DAYS = 0  # any day later than requested is flagged

# Units written in many ways mean the same thing. A different unit (SET vs PC) is never compared as a quantity.
UNITS = {"PC": ["pc", "pcs", "pz", "pezzi", "st", "stk", "stück", "stuck", "ea", "each", "nr", "no", "piece", "pieces", "kpl"],
         "M": ["m", "mtr", "metre", "meter", "metres", "meters"],
         "SET": ["set", "sets", "kit", "kits", "satz"],
         "BOX": ["box", "bx", "ctn", "carton", "karton"],
         "KG": ["kg", "kgs"], "L": ["l", "lt", "litre", "liter"], "PR": ["pr", "pair", "pairs", "paar"]}
UNIT_OF = {alias: code for code, aliases in UNITS.items() for alias in aliases}

INCOTERMS = {"EXW", "FCA", "FAS", "FOB", "CFR", "CIF", "CPT", "CIP", "DAP", "DPU", "DDP"}

# Country of origin as printed -> ISO code. Purchase orders require the supplier to confirm that goods are
# not of Russian origin, so that origin stops the line before receipt.
COUNTRIES = {"italy": "IT", "italia": "IT", "germany": "DE", "deutschland": "DE", "finland": "FI", "suomi": "FI",
             "sweden": "SE", "sverige": "SE", "united kingdom": "GB", "uk": "GB", "great britain": "GB",
             "china": "CN", "pr china": "CN", "india": "IN", "japan": "JP", "south korea": "KR", "korea": "KR",
             "turkey": "TR", "türkiye": "TR", "poland": "PL", "netherlands": "NL", "the netherlands": "NL",
             "united states": "US", "usa": "US", "russia": "RU", "russian federation": "RU", "rf": "RU"}
BLOCKED_ORIGINS = {"RU": "goods of Russian origin are not accepted"}


class Delivery(Clean):
    date: Optional[str] = Field(description="Delivery / ship date of this part delivery exactly as printed")
    quantity: Optional[str] = Field(description="Quantity in this part delivery exactly as printed")


class ConfirmedLine(Clean):
    line_number: Optional[str] = Field(description="Line / item number as printed")
    part_number: Optional[str] = Field(description="Part / material / article number as printed (ours or the supplier's)")
    replaces_part_number: Optional[str] = Field(description="If the line says it replaces or supersedes another part number (replaces, ersetzt, sostituisce, ersätter, korvaa), that old part number; else null")
    description: Optional[str] = Field(description="Description as printed")
    quantity: Optional[str] = Field(description="Confirmed quantity exactly as printed")
    unit: Optional[str] = Field(description="Unit of measure as printed, e.g. EA, PC, SET, m")
    unit_price: Optional[str] = Field(description="Price per unit exactly as printed")
    line_total: Optional[str] = Field(description="Line total exactly as printed")
    delivery_date: Optional[str] = Field(description="Confirmed delivery / ship date for this line exactly as printed (the first one if there are several)")
    schedule: List[Delivery] = Field(default_factory=list, max_length=4, description="Only if this line is delivered in several parts: one entry per part delivery (date and quantity). Otherwise empty")
    country_of_origin: Optional[str] = Field(description="Country of origin of this item as printed, if printed")


class OrderConfirmation(Clean):
    supplier_name: Optional[str] = Field(description="Company that sends the confirmation (the seller)")
    confirmation_number: Optional[str] = Field(description="Supplier's order / confirmation number as printed")
    customer_po_number: Optional[str] = Field(description="Buyer's purchase order number (Customer PO, Your order no.) as printed")
    order_date: Optional[str] = Field(description="Order date exactly as printed")
    delivery_date: Optional[str] = Field(description="Confirmed delivery or ship date for the whole order, if printed once")
    incoterms: Optional[str] = Field(description="Delivery terms as printed, e.g. FCA Trieste, EXW, DAP")
    currency: Optional[str] = Field(description="Currency as printed")
    total: Optional[str] = Field(description="Order total exactly as printed")
    lines: List[ConfirmedLine] = Field(max_length=10, description="One entry per ordered item (customer line), at most 10. A delivery schedule belongs to its item. Not totals, taxes or freight")


PROMPT = (
    "This is a page of a supplier order confirmation. Fill in the fields. "
    "Copy every number and date exactly as printed. If a field is not on this page, use null. Do not guess. "
    "The customer PO number is the buyer's own order number, not the supplier's order number. "
    "Lines are the ordered items only: one entry per customer line. If a line is delivered in several parts "
    "(several dates with quantities), put them in that line's schedule, never as extra lines. "
    "If a line says it replaces another part number, put the old number in replaces_part_number. "
    "For part_number use the customer's part number (Cust. Part Nbr) if printed."
)


def load_pos() -> Dict[str, List[dict]]:
    """purchase_orders.csv columns: po_number,supplier,line,part_number,description,quantity,unit,unit_price,
    currency,requested_date,priority,incoterms"""
    pos: Dict[str, List[dict]] = {}
    if PO_FILE.exists():
        with open(PO_FILE, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                pos.setdefault(r["po_number"].strip(), []).append(r)
    return pos


def _key(text: Optional[str]) -> str:
    return "".join(ch for ch in (text or "").upper() if ch.isalnum())


def date_reader(currency):
    """US documents write month first (08/21/2017), European ones day first (21/08/2017, 21.08.2017).
    The currency decides; if the date is impossible that way (a month above 12), the other order is tried."""
    month_first = currency == "USD"
    return lambda text: _parse_date(text, month_first) or _parse_date(text, not month_first)


def normalise_unit(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    t = text.strip().lower().rstrip(".")
    return UNIT_OF.get(t, t.upper())


def normalise_incoterms(text: Optional[str]) -> Optional[str]:
    for word in (text or "").upper().replace(",", " ").split():
        if word in INCOTERMS:
            return word
    return None


def normalise_origin(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    t = text.strip().lower().rstrip(".")
    for prefix in ("country of origin:", "origin:", "made in", "origine:", "ursprungsland:"):
        if t.startswith(prefix):
            t = t[len(prefix):].strip()
    if t in COUNTRIES:
        return COUNTRIES[t]
    return t.upper() if len(t) == 2 and t.isalpha() else text.strip()


def quantity_of(quantity: Optional[str], unit_price: Optional[str], line_total: Optional[str]) -> Optional[float]:
    """'1,000' is 1000 in an English document and 1.0 in an Italian one. If the quantity can be read two ways,
    the line itself decides: the reading where quantity x price = the printed line total."""
    options = readings(quantity)
    price, total = parse_amount(unit_price), parse_amount(line_total)
    if len(options) > 1 and price and total:
        fits = [q for q in options if abs(q * price - total) <= max(0.01, PRICE_TOLERANCE * total)]
        if len(fits) == 1:
            return fits[0]
    return parse_amount(quantity)


def normalise(oc: OrderConfirmation) -> dict:
    currency = normalise_currency(oc.currency)
    read_date = date_reader(currency)
    header_date = read_date(oc.delivery_date)
    lines = []
    for l in oc.lines:
        schedule = [{"date": read_date(d.date), "quantity": parse_amount(d.quantity)} for d in l.schedule
                    if d.date or d.quantity]
        lines.append({"line_number": l.line_number, "part_number": l.part_number,
                      "replaces_part_number": l.replaces_part_number, "description": l.description,
                      "quantity": quantity_of(l.quantity, l.unit_price, l.line_total),
                      "unit": normalise_unit(l.unit), "unit_printed": l.unit,
                      "unit_price": parse_amount(l.unit_price), "line_total": parse_amount(l.line_total),
                      "delivery_date": read_date(l.delivery_date) or (schedule[0]["date"] if schedule else None) or header_date,
                      "schedule": schedule if len(schedule) > 1 else [],
                      "country_of_origin": normalise_origin(l.country_of_origin)})
    return {
        "supplier_name": oc.supplier_name, "confirmation_number": oc.confirmation_number,
        "customer_po_number": oc.customer_po_number, "order_date": read_date(oc.order_date),
        "incoterms": normalise_incoterms(oc.incoterms), "currency": currency, "total": parse_amount(oc.total),
        "lines": lines,
    }


def document_checks(row: dict) -> List[str]:
    """Checks on the confirmation itself, before we look at the purchase order."""
    p = []
    for field in ("supplier_name", "confirmation_number", "currency"):  # a missing PO number is flagged in po_checks
        if not row[field]:
            p.append(f"{field} missing")
    if not row["lines"]:
        p.append("no order lines read")
    line_sum = 0.0
    for n, line in enumerate(row["lines"], 1):
        for field in ("part_number", "quantity", "unit_price"):
            if line[field] is None:
                p.append(f"line {n}: {field} missing")
        if line["quantity"] is not None and line["unit_price"] is not None and line["line_total"] is not None:
            expected = line["quantity"] * line["unit_price"]
            if abs(expected - line["line_total"]) > max(0.01, PRICE_TOLERANCE * expected):
                p.append(f"line {n}: {line['quantity']:g} x {line['unit_price']:g} = {expected:.2f}, "
                         f"line total printed {line['line_total']:g}")
        if line["schedule"] and line["quantity"] is not None:
            planned = sum(d["quantity"] or 0 for d in line["schedule"])
            if abs(planned - line["quantity"]) > 1e-9:
                p.append(f"line {n}: part deliveries add up to {planned:g}, the line confirms {line['quantity']:g}")
        line_sum += line["line_total"] or 0
    if row["total"] is not None and line_sum and abs(line_sum - row["total"]) > max(0.01, PRICE_TOLERANCE * row["total"]):
        p.append(f"lines add up to {line_sum:.2f}, order total printed {row['total']:g}")
    return p


def checks(row: dict) -> List[str]:
    """First the confirmation itself, then the comparison with our purchase order, then company policy.
    Anything returned goes to the buyer; URGENT ones first."""
    flags = document_checks(row) + po_checks(row) + policy_checks(row)
    return sorted(flags, key=lambda f: "URGENT" not in f)


def policy_checks(row: dict) -> List[str]:
    p = []
    for line in row["lines"]:
        origin = line.get("country_of_origin")
        if origin in BLOCKED_ORIGINS:
            p.append(f"part {line['part_number']}: country of origin {origin}, {BLOCKED_ORIGINS[origin]}: "
                     f"stop this line before receipt")
    return [f"policy: {f}" for f in p]


def _days_late(confirmed: Optional[str], wanted: Optional[str]) -> int:
    try:
        return (date.fromisoformat(confirmed) - date.fromisoformat(wanted)).days
    except (TypeError, ValueError):
        return 0


def po_checks(row: dict) -> List[str]:
    p = []
    po_no = (row["customer_po_number"] or "").strip()
    if not po_no:
        return ["PO: no customer PO number on the confirmation, a buyer must match it by hand"]
    pos = load_pos()
    po = pos.get(po_no)
    if po is None:
        # never matched automatically: open POs of the same supplier, else close numbers, are only a hint for the buyer
        same_supplier = [n for n, ls in pos.items() if row["supplier_name"] and ls[0].get("supplier")
                         and _key(ls[0]["supplier"])[:5] in _key(row["supplier_name"])]
        close = sorted(same_supplier, key=lambda n: -sum(a == b for a, b in zip(n, po_no)))[:3] \
            or get_close_matches(po_no, list(pos), n=3, cutoff=0.8)
        hint = f" (close PO numbers to check: {', '.join(close)})" if close else ""
        return [f"PO: {po_no} not found in our purchase orders{hint}"]

    # a misread number can land on another real PO: the supplier and currency must agree too
    po_supplier = po[0].get("supplier") or ""
    if row["supplier_name"] and po_supplier and _key(po_supplier)[:5] not in _key(row["supplier_name"]) \
            and _key(row["supplier_name"])[:5] not in _key(po_supplier):
        p.append(f"supplier '{row['supplier_name']}' on the confirmation, '{po_supplier}' on PO {po_no}: wrong PO?")
    po_currency = normalise_currency(po[0].get("currency"))
    if row["currency"] and po_currency and row["currency"] != po_currency:
        p.append(f"currency {row['currency']} confirmed, {po_currency} on PO {po_no}")
    po_terms = normalise_incoterms(po[0].get("incoterms"))
    if row.get("incoterms") and po_terms and row["incoterms"] != po_terms:
        p.append(f"incoterms {row['incoterms']} confirmed, {po_terms} on PO {po_no}: who pays and arranges transport changes")

    po_by_part = {_key(l["part_number"]): l for l in po}
    exact = {_key(l["part_number"]) for l in row["lines"]} | {_key(l.get("replaces_part_number")) for l in row["lines"]}
    seen = set()
    for n, line in enumerate(row["lines"], 1):
        key = _key(line["part_number"])
        ordered = po_by_part.get(key)
        if ordered is None and _key(line.get("replaces_part_number")) in po_by_part:
            ordered = po_by_part[_key(line["replaces_part_number"])]
            key = _key(ordered["part_number"])
            p.append(f"part {line['part_number']} confirmed as a replacement for ordered {ordered['part_number']}: "
                     f"a person approves the substitute")
        if ordered is None:
            # one character off from an ordered part that is not confirmed otherwise: most likely a misreading.
            # Compared against that part, but never accepted silently.
            left = [k for k in po_by_part if k not in exact and k not in seen]
            close = get_close_matches(key, left, n=1, cutoff=0.85) if key else []
            if close:
                ordered = po_by_part[close[0]]
                key = close[0]
                p.append(f"line {n}: part '{line['part_number']}' read, probably ordered {ordered['part_number']} "
                         f"(misread?): a person checks")
        if ordered is None:
            p.append(f"line {n}: part '{line['part_number']}' is not on PO {po_no}")
            continue
        seen.add(key)
        part = ordered["part_number"]
        urgent = (ordered.get("priority") or "").strip()
        tag = f"URGENT ({urgent}): " if urgent else ""

        qty, price = parse_amount(ordered["quantity"]), parse_amount(ordered["unit_price"])
        po_unit = normalise_unit(ordered.get("unit"))
        if line["unit"] and po_unit and line["unit"] != po_unit:
            p.append(f"{tag}part {part}: unit {line['unit_printed']} confirmed, {po_unit} ordered "
                     f"({line['quantity']:g} {line['unit_printed']} vs {qty:g} {po_unit}): check the pack size before comparing quantities"
                     if line["quantity"] is not None and qty is not None else
                     f"{tag}part {part}: unit {line['unit_printed']} confirmed, {po_unit} ordered")
        elif line["quantity"] is not None and qty is not None and abs(line["quantity"] - qty) > 1e-9:
            kind = "partial" if line["quantity"] < qty else "more than ordered"
            p.append(f"{tag}part {part}: quantity {line['quantity']:g} confirmed, {qty:g} ordered ({kind})")
        if line["unit_price"] is not None and price and abs(line["unit_price"] - price) / price > PRICE_TOLERANCE \
                and not (line["unit"] and po_unit and line["unit"] != po_unit):
            change = (line["unit_price"] - price) / price
            p.append(f"part {part}: price {line['unit_price']:g} confirmed, {price:g} on the PO ({change:+.1%})")

        wanted = ordered.get("requested_date")
        deliveries = line["schedule"] or [{"date": line["delivery_date"], "quantity": None}]
        for d in deliveries:
            late = _days_late(d["date"], wanted) if d["date"] and wanted else 0
            if late > LATE_TOLERANCE_DAYS:
                what = f"{d['quantity']:g} on {d['date']}" if d["quantity"] is not None else f"delivery {d['date']}"
                p.append(f"{tag}part {part}: {what}, requested {wanted} ({late} days late)")
        if not any(d["date"] for d in deliveries):
            p.append(f"{tag}part {part}: no delivery date confirmed")
    for key, ordered in po_by_part.items():
        if key not in seen:
            p.append(f"part {ordered['part_number']} is on PO {po_no} but not confirmed")
    return [f"PO: {f}" for f in p]
