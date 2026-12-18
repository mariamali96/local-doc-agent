"""Bills, kind 1: energy bills, read by a local open model.

What the model reads (copied as printed) and what code does with it:
- numbers and dates -> converted by code
- supplier -> checked against supplier master data (data/bills/suppliers.csv), never the payment bank
- checks -> net + VAT = gross, lines add up to net, consumption in kWh found, period end after start
"""

import csv
from pathlib import Path
from typing import List, Optional

from pydantic import Field

from common.reading import Clean, normalise_currency, parse_amount, parse_date

SUPPLIERS_FILE = Path(__file__).resolve().parents[1] / "data" / "bills" / "suppliers.csv"


class LineItem(Clean):
    description: Optional[str] = Field(description="Charge description as printed")
    quantity: Optional[str] = Field(description="Quantity exactly as printed, e.g. '309,00'")
    unit: Optional[str] = Field(description="Unit of the quantity as printed, e.g. kWh, m3, Smc")
    amount: Optional[str] = Field(description="Line amount exactly as printed, e.g. '47,43'")


class EnergyBill(Clean):
    supplier_name: Optional[str] = Field(description="Company that issued the bill and sells the energy. Not the bank, not the customer")
    supplier_evidence: Optional[str] = Field(max_length=120, description="Exact short quote (a few words) from the document that names the supplier")
    supplier_website: Optional[str] = Field(description="Supplier's website as printed, e.g. www.example.com")
    payment_bank: Optional[str] = Field(description="Bank named in the payment details, if any")
    invoice_number: Optional[str]
    invoice_date: Optional[str] = Field(description="Invoice date exactly as printed")
    period_start: Optional[str] = Field(description="Billing period start exactly as printed, only if printed")
    period_end: Optional[str] = Field(description="Billing period end exactly as printed, only if printed")
    supply_address: Optional[str] = Field(description="Address where the energy is supplied, only if printed")
    currency: Optional[str] = Field(description="Currency as printed, e.g. Euro, EUR, SEK, kr")
    total_net: Optional[str] = Field(description="Total of the WHOLE bill excluding VAT, exactly as printed. Not a subtotal of one service")
    vat_amount: Optional[str] = Field(description="VAT amount exactly as printed")
    total_gross: Optional[str] = Field(description="Total to pay for the WHOLE bill including VAT, exactly as printed. Not a subtotal of one service")
    # A cap on list length stops the model from repeating lines forever
    line_items: List[LineItem] = Field(
        max_length=15,
        description="Charge lines only, at most 15. Not subtotals, not VAT lines, not the total",
    )


# Same prompt that worked in quick_test.py, worded for energy bills
PROMPT = (
    "Read this energy bill and fill in the fields. "
    "Copy every number and date exactly as printed, including its decimal comma or point. "
    "If a field is not printed, use null. Do not guess. "
    "Line items are the charges only: leave out subtotals, taxable base, VAT lines and the total. "
    "The supplier is the company that sends the bill. Look for it in the letterhead or logo, "
    "the legal footer (company name with S.p.A., GmbH, AB, Ltd, VAT number), the customer-service section "
    "and the website. The bank in the payment details is never the supplier."
)

TO_KWH = {"kwh": 1.0, "mwh": 1000.0, "gj": 277.778, "mj": 0.277778}
# units written out in full on some bills
UNIT_NAMES = {"kilowattstunden": "kwh", "kilowattstunde": "kwh", "kilowattora": "kwh", "kilowattore": "kwh",
              "megawattstunden": "mwh", "megawattstunde": "mwh", "megawattora": "mwh", "megawattore": "mwh",
              "gigajoule": "gj", "megajoule": "mj"}
BANK_WORDS = ("bank", "banco", "banca", "banque", "sparkasse", "unicredit", "intesa", "bnp")


def load_suppliers() -> List[dict]:
    if not SUPPLIERS_FILE.exists():
        return []
    with open(SUPPLIERS_FILE, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def resolve_supplier(bill: EnergyBill) -> dict:
    """Master data first (website match), then the name as read. The payment bank is never the supplier."""
    site = (bill.supplier_website or "").lower()
    for s in load_suppliers():
        if s.get("domain") and s["domain"].lower() in site:
            return {"name": s["name"], "source": "master data (website)"}
    name = bill.supplier_name
    is_bank = name and (any(w in name.lower() for w in BANK_WORDS)
                        or (bill.payment_bank and name.strip().lower() == bill.payment_bank.strip().lower()))
    if name and not is_bank:
        return {"name": name, "source": "read by model, not in master data"}
    return {"name": None, "source": "not found"}


def normalise(bill: EnergyBill) -> dict:
    sup = resolve_supplier(bill)
    lines = []
    # rule: VAT and taxable-base lines are not charges, even if the model lists them
    tax_words = ("iva", "i.v.a", "vat", "imponibile", "moms", "mwst", "tva")
    for item in bill.line_items:
        if any(w in (item.description or "").lower() for w in tax_words):
            continue
        qty, unit = parse_amount(item.quantity), (item.unit or "").lower().replace(" ", "").replace("³", "3")
        if "/" in unit:  # rule: "EUR/kWh" is the price unit, so the quantity is in kWh
            unit = unit.split("/")[-1]
        unit = UNIT_NAMES.get(unit.rstrip(":."), unit.rstrip(":."))
        lines.append({"description": item.description, "quantity": qty, "unit": item.unit,
                      "kwh": round(qty * TO_KWH[unit], 3) if qty is not None and unit in TO_KWH else None,
                      "amount": parse_amount(item.amount)})
    return {
        "supplier_name": sup["name"], "supplier_source": sup["source"], "supplier_evidence": bill.supplier_evidence,
        "invoice_number": bill.invoice_number, "invoice_date": parse_date(bill.invoice_date),
        "period_start": parse_date(bill.period_start), "period_end": parse_date(bill.period_end),
        "supply_address": bill.supply_address, "currency": normalise_currency(bill.currency),
        "total_net": parse_amount(bill.total_net), "vat_amount": parse_amount(bill.vat_amount),
        "total_gross": parse_amount(bill.total_gross), "line_items": lines,
    }


def checks(row: dict) -> List[str]:
    """Rules in code. Anything returned here goes to a person."""
    p = []
    for field in ("supplier_name", "invoice_number", "total_net", "vat_amount", "total_gross", "currency"):
        if row[field] is None:
            p.append(f"{field} missing")
    net, vat, gross = row["total_net"], row["vat_amount"], row["total_gross"]
    if None not in (net, vat, gross) and abs(net + vat - gross) > 0.02:
        p.append(f"net {net} + VAT {vat} = {net + vat:.2f}, but gross is {gross}")
    if row["period_start"] and row["period_end"] and row["period_end"] < row["period_start"]:
        p.append(f"period ends ({row['period_end']}) before it starts ({row['period_start']})")
    if row["invoice_date"] and row["period_end"] and row["invoice_date"] < row["period_end"]:
        p.append(f"invoice date {row['invoice_date']} is before the period ends ({row['period_end']}): date misread?")
    lines = row["line_items"]
    no_amount = [l["description"] for l in lines if l["amount"] is None]
    if no_amount:
        p.append(f"{len(no_amount)} charge line(s) without an amount {no_amount}: totals may cover only part of the bill")
    amounts = [l["amount"] for l in lines if l["amount"] is not None]
    if amounts and net is not None and abs(round(sum(amounts), 2) - net) > 0.02:
        p.append(f"line amounts add up to {sum(amounts):.2f}, but net is {net}")
    if not any(l["kwh"] is not None for l in lines) and row.get("kwh_total") is None:
        p.append("no consumption in kWh found (spend-based only, or a unit that needs a conversion factor)")
    if row["supplier_source"].startswith("read by model"):
        p.append(f"master data: supplier '{row['supplier_name']}' not found, a person confirms it")
    return p
