"""Part 2: supplier order confirmations checked against our purchase orders (a WGLS-style process).

The model reads the confirmation (copied as printed). Code finds the purchase order by its number
in data/orders/purchase_orders.csv (our stand-in for the ERP) and compares line by line:
part, quantity, price, delivery date. Every difference is a flag for the buyer.
"""

import csv
from pathlib import Path
from typing import Dict, List, Optional

from pydantic import Field

from common.reading import Clean, normalise_currency, parse_amount, parse_date_us

PO_FILE = Path(__file__).resolve().parents[1] / "data" / "orders" / "purchase_orders.csv"
PRICE_TOLERANCE = 0.01   # 1 %
LATE_TOLERANCE_DAYS = 0  # any day later than requested is flagged


class ConfirmedLine(Clean):
    line_number: Optional[str] = Field(description="Line / item number as printed")
    part_number: Optional[str] = Field(description="Part / material / article number as printed (ours or the supplier's)")
    description: Optional[str] = Field(description="Description as printed")
    quantity: Optional[str] = Field(description="Confirmed quantity exactly as printed")
    unit: Optional[str] = Field(description="Unit of measure as printed, e.g. EA, PC, KG")
    unit_price: Optional[str] = Field(description="Price per unit exactly as printed")
    line_total: Optional[str] = Field(description="Line total exactly as printed")
    delivery_date: Optional[str] = Field(description="Confirmed delivery / ship date for this line exactly as printed")


class OrderConfirmation(Clean):
    supplier_name: Optional[str] = Field(description="Company that sends the confirmation (the seller)")
    confirmation_number: Optional[str] = Field(description="Supplier's order / confirmation number as printed")
    customer_po_number: Optional[str] = Field(description="Buyer's purchase order number (Customer PO, Your order no.) as printed")
    order_date: Optional[str] = Field(description="Order date exactly as printed")
    delivery_date: Optional[str] = Field(description="Confirmed delivery or ship date for the whole order, if printed once")
    currency: Optional[str] = Field(description="Currency as printed")
    total: Optional[str] = Field(description="Order total exactly as printed")
    lines: List[ConfirmedLine] = Field(max_length=10, description="One entry per ordered item (customer line), at most 10. A delivery schedule with several dates belongs to its item: use the first delivery date. Not totals, taxes or freight")


PROMPT = (
    "This is a page of a supplier order confirmation. Fill in the fields. "
    "Copy every number and date exactly as printed. If a field is not on this page, use null. Do not guess. "
    "The customer PO number is the buyer's own order number, not the supplier's order number. "
    "Lines are the ordered items only: one entry per customer line, even when it has a delivery schedule. "
    "For part_number use the customer's part number (Cust. Part Nbr) if printed."
)


def load_pos() -> Dict[str, List[dict]]:
    """purchase_orders.csv columns: po_number,line,part_number,description,quantity,unit_price,currency,requested_date"""
    pos: Dict[str, List[dict]] = {}
    if PO_FILE.exists():
        with open(PO_FILE, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                pos.setdefault(r["po_number"].strip(), []).append(r)
    return pos


def _key(text: Optional[str]) -> str:
    return "".join(ch for ch in (text or "").upper() if ch.isalnum())


def normalise(oc: OrderConfirmation) -> dict:
    header_date = parse_date_us(oc.delivery_date)
    return {
        "supplier_name": oc.supplier_name, "confirmation_number": oc.confirmation_number,
        "customer_po_number": oc.customer_po_number, "order_date": parse_date_us(oc.order_date),
        "currency": normalise_currency(oc.currency), "total": parse_amount(oc.total),
        "lines": [{"line_number": l.line_number, "part_number": l.part_number, "description": l.description,
                   "quantity": parse_amount(l.quantity), "unit": l.unit, "unit_price": parse_amount(l.unit_price),
                   "line_total": parse_amount(l.line_total),
                   "delivery_date": parse_date_us(l.delivery_date) or header_date}
                  for l in oc.lines],
    }


def checks(row: dict) -> List[str]:
    """Compare the confirmation with our purchase order. Anything returned goes to the buyer."""
    p = []
    po_no = (row["customer_po_number"] or "").strip()
    po = load_pos().get(po_no)
    if not po_no:
        return ["no customer PO number on the confirmation: a buyer must match it by hand"]
    if po is None:
        return [f"PO {po_no} not found in our purchase orders"]

    po_by_part = {_key(l["part_number"]): l for l in po}
    seen = set()
    for n, line in enumerate(row["lines"], 1):
        key = _key(line["part_number"])
        ordered = po_by_part.get(key)
        if ordered is None:
            p.append(f"line {n}: part '{line['part_number']}' is not on PO {po_no}")
            continue
        seen.add(key)
        qty, price = parse_amount(ordered["quantity"]), parse_amount(ordered["unit_price"])
        if line["quantity"] is not None and qty is not None and abs(line["quantity"] - qty) > 1e-9:
            kind = "partial" if line["quantity"] < qty else "more than ordered"
            p.append(f"part {ordered['part_number']}: quantity {line['quantity']:g} confirmed, {qty:g} ordered ({kind})")
        if line["unit_price"] is not None and price and abs(line["unit_price"] - price) / price > PRICE_TOLERANCE:
            p.append(f"part {ordered['part_number']}: price {line['unit_price']:g} confirmed, {price:g} on the PO")
        wanted = ordered.get("requested_date")
        if line["delivery_date"] and wanted and line["delivery_date"] > wanted:
            p.append(f"part {ordered['part_number']}: delivery {line['delivery_date']}, requested {wanted} (late)")
        if line["delivery_date"] is None:
            p.append(f"part {ordered['part_number']}: no delivery date confirmed")
    for key, ordered in po_by_part.items():
        if key not in seen:
            p.append(f"part {ordered['part_number']} is on PO {po_no} but not confirmed")
    return p
