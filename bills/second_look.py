"""Second look: when the checks say the totals or the consumption are wrong or missing, the model reads the
page again with a narrow question, and the rules decide whether to accept the new answer.

Why: a small model mixes up "total including VAT" with "amount to pay" after advance payments or instalments,
and misses the consumption when the bill prints many lines. Asked only for these few fields, it does better.
The agent proposes, the rules accept: new totals replace the old ones only if net + VAT = gross,
and a consumption is used only if its unit converts to kWh. Everything accepted is marked as a second look.
"""

from typing import List, Optional

from pydantic import Field

from bills.energy import TO_KWH, UNIT_NAMES
from common.reading import Clean, parse_amount, readings

TOLERANCE = 0.02  # same as the net + VAT = gross check


class SecondLook(Clean):
    total_before_vat: Optional[str] = Field(description="Total of the whole bill EXCLUDING VAT (net, taxable amount, imponibile, Nettobetrag, netto) exactly as printed")
    vat: Optional[str] = Field(description="VAT amount (IVA, MwSt, moms, TVA, BTW) exactly as printed")
    total_including_vat: Optional[str] = Field(description="Total of the whole bill INCLUDING VAT, BEFORE advance payments or instalments are deducted, exactly as printed")
    advance_payments: Optional[str] = Field(description="Advance payments or instalments already paid and deducted, if printed")
    amount_to_pay: Optional[str] = Field(description="Amount to pay now or balance after advance payments, if printed")
    total_consumption: Optional[str] = Field(description="Total energy consumed in the billing period, exactly as printed. Not a meter reading, not a price")
    consumption_unit: Optional[str] = Field(description="Unit of the total consumption as printed, e.g. kWh, MWh, GJ")


PROMPT = (
    "This is a page of an energy bill. Fill in only these fields, copying every number exactly as printed. "
    "If a field is not on this page, use null. Do not guess and do not calculate. "
    "Keep them apart: the total before VAT, the VAT, the total including VAT, the advance payments or instalments "
    "already paid, and the amount to pay now. The amount to pay is often smaller than the total because advance "
    "payments were deducted. The total consumption is the energy used in the billing period, not a meter reading."
)

TOTALS = ("total_net", "vat_amount", "total_gross")


def needs(flags: List[str], values: dict) -> dict:
    """Which second look the flags call for."""
    totals = any(values.get(f) is None for f in TOTALS) or any(f.startswith("net ") and "+ VAT" in f for f in flags)
    kwh = any(f.startswith("no consumption in kWh") for f in flags) and values.get("kwh_total") is None
    return {"totals": totals, "kwh": kwh}


# Price per kWh that makes sense for a bill (all charges included), per currency group.
PLAUSIBLE_PRICE = {"SEK": (0.1, 30.0), "DKK": (0.1, 30.0), "NOK": (0.1, 30.0)}
DEFAULT_PRICE = (0.01, 3.0)  # EUR, GBP, CHF, USD


def to_kwh(quantity: Optional[str], unit: Optional[str], gross: Optional[float] = None,
           currency: Optional[str] = None) -> Optional[float]:
    u = (unit or "").lower().replace(" ", "").rstrip(":.")
    u = UNIT_NAMES.get(u, u)
    if u not in TO_KWH:
        return None
    options = [round(q * TO_KWH[u], 3) for q in readings(quantity) if q > 0]
    if len(options) == 1:
        return options[0]
    if not options or not gross:
        return None  # ambiguous and nothing to decide with: a person reads it
    low, high = PLAUSIBLE_PRICE.get(currency or "", DEFAULT_PRICE)
    fits = [k for k in options if low <= abs(gross) / k <= high]
    return fits[0] if len(fits) == 1 else None


def decide(answer: SecondLook, want: dict, values: Optional[dict] = None) -> dict:
    """The rules: what of this page's answer is accepted."""
    values = values or {}
    out = {}
    if want["totals"]:
        net, vat, gross = (parse_amount(answer.total_before_vat), parse_amount(answer.vat),
                           parse_amount(answer.total_including_vat))
        if None not in (net, vat, gross) and abs(net + vat - gross) <= TOLERANCE:
            out.update(total_net=net, vat_amount=vat, total_gross=gross)
    if want["kwh"]:
        gross = out.get("total_gross") or values.get("total_gross")
        kwh = to_kwh(answer.total_consumption, answer.consumption_unit, gross, values.get("currency"))
        if kwh is not None:
            out["kwh_total"] = kwh
    return out


def apply(values: dict, accepted: dict) -> dict:
    """Put accepted second-look values into a document's values (also used by recheck.py)."""
    v = dict(values)
    for k, x in (accepted.get("values") or {}).items():
        v[k] = x
    if accepted.get("values"):
        v["second_look"] = accepted.get("source")
    return v


def merge(accepted: dict, got: dict) -> dict:
    accepted.update(got)
    return accepted


def remaining(want: dict, accepted: dict) -> dict:
    return {"totals": want["totals"] and "total_net" not in accepted,
            "kwh": want["kwh"] and "kwh_total" not in accepted}


def unresolved(asked: dict, accepted: dict) -> List[str]:
    left = remaining(asked, accepted)
    return [f"second look: no {k} that pass the checks, a person reads them" for k, w in left.items() if w]
