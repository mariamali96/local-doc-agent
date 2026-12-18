"""Bills, kind 2: business travel receipts (train, flight, hotel, taxi, car rental).

The model reads the receipt (copied as printed). Code turns the kind of receipt into a travel mode,
converts dates and amounts, and checks the receipt itself (dates in order, nights match the stay,
totals add up). Then it checks the trip against our travel policy in data/bills/travel_policy.csv.
No traveller name is read: the trip is what we need, not the person.
"""

import csv
from datetime import date
from pathlib import Path
from typing import List, Optional

from pydantic import Field

from common.reading import Clean, normalise_currency, parse_amount, parse_date

POLICY_FILE = Path(__file__).resolve().parents[1] / "data" / "bills" / "travel_policy.csv"

# words printed on receipts -> one travel mode (rules in code, not in the model)
MODES = {
    "rail": ("train", "rail", "treno", "trenitalia", "italo", "bahn", "sncf", "öbb", "obb", "sbb"),
    "air": ("flight", "air", "volo", "boarding", "airline", "ryanair", "easyjet", "lufthansa", "ita airways"),
    "hotel": ("hotel", "albergo", "accommodation", "room", "camera", "b&b", "booking.com"),
    "taxi": ("taxi", "uber", "cab", "ncc"),
    "car": ("car rental", "rental car", "noleggio", "hertz", "avis", "europcar", "sixt"),
}


class Segment(Clean):
    origin: Optional[str] = Field(description="Departure city or station / airport as printed")
    destination: Optional[str] = Field(description="Arrival city or station / airport as printed")
    date: Optional[str] = Field(description="Travel date of this leg exactly as printed")
    carrier: Optional[str] = Field(description="Train / flight number or carrier as printed")
    travel_class: Optional[str] = Field(description="Class or fare as printed, e.g. 2nd class, Economy, Business")


class TravelReceipt(Clean):
    receipt_kind: Optional[str] = Field(description="What the receipt is for, in a few words: train ticket, flight, hotel, taxi, car rental")
    provider_name: Optional[str] = Field(description="Company that issued the receipt (rail company, airline, hotel, taxi company)")
    document_number: Optional[str] = Field(description="Ticket, booking, PNR or invoice number as printed")
    issue_date: Optional[str] = Field(description="Date the receipt or invoice was issued, exactly as printed")
    start_date: Optional[str] = Field(description="Hotel check-in or rental pick-up date exactly as printed; null for tickets")
    end_date: Optional[str] = Field(description="Hotel check-out or rental return date exactly as printed; null for tickets")
    nights: Optional[str] = Field(description="Number of nights as printed (hotels only)")
    city: Optional[str] = Field(description="City of the hotel or rental as printed")
    currency: Optional[str] = Field(description="Currency as printed")
    total_amount: Optional[str] = Field(description="Total paid for the WHOLE receipt exactly as printed")
    vat_amount: Optional[str] = Field(description="VAT / IVA amount exactly as printed")
    segments: List[Segment] = Field(max_length=6, description="One entry per journey leg (train or flight), at most 6. Empty for hotels and taxis")


PROMPT = (
    "This is a page of a business travel receipt: a train or flight ticket, a hotel invoice, a taxi or car rental receipt. "
    "Fill in the fields. Copy every number and date exactly as printed. If a field is not on this page, use null. Do not guess. "
    "Do not copy the traveller's name. A return trip has two legs: one entry each. "
    "total_amount is the amount paid for the whole receipt, not a single line."
)


def travel_mode(receipt: TravelReceipt) -> Optional[str]:
    text = " ".join(filter(None, [receipt.receipt_kind, receipt.provider_name] +
                                 [s.carrier for s in receipt.segments])).lower()
    for mode, words in MODES.items():
        if any(w in text for w in words):
            return mode
    return None


def normalise(r: TravelReceipt) -> dict:
    return {
        "mode": travel_mode(r), "receipt_kind": r.receipt_kind, "provider_name": r.provider_name,
        "document_number": r.document_number, "issue_date": parse_date(r.issue_date),
        "start_date": parse_date(r.start_date), "end_date": parse_date(r.end_date),
        "nights": parse_amount(r.nights), "city": r.city,
        "currency": normalise_currency(r.currency), "total_amount": parse_amount(r.total_amount),
        "vat_amount": parse_amount(r.vat_amount),
        "segments": [{"origin": s.origin, "destination": s.destination, "date": parse_date(s.date),
                      "carrier": s.carrier, "travel_class": s.travel_class} for s in r.segments
                     if s.origin or s.destination or s.date],
    }


def load_policy() -> dict:
    """travel_policy.csv columns: rule,value   e.g. hotel_max_per_night,150"""
    if not POLICY_FILE.exists():
        return {}
    with open(POLICY_FILE, newline="", encoding="utf-8") as f:
        return {r["rule"].strip(): r["value"].strip() for r in csv.DictReader(f)}


def checks(row: dict) -> List[str]:
    p = []
    # 1. the receipt itself
    for field in ("provider_name", "document_number", "total_amount", "currency"):
        if row[field] is None:
            p.append(f"{field} missing")
    if row["mode"] is None:
        p.append(f"type of receipt not recognised ('{row['receipt_kind']}'): a person must classify it")
    if row["mode"] in ("rail", "air"):
        if not row["segments"]:
            p.append("ticket without any journey leg")
        for n, s in enumerate(row["segments"], 1):
            if not s["origin"] or not s["destination"]:
                p.append(f"leg {n}: origin or destination missing")
            if s["date"] is None:
                p.append(f"leg {n}: travel date missing")
    if row["start_date"] and row["end_date"]:
        days = (date.fromisoformat(row["end_date"]) - date.fromisoformat(row["start_date"])).days
        if days < 0:
            p.append(f"end date {row['end_date']} before start date {row['start_date']}")
        elif row["mode"] == "hotel" and row["nights"] is not None and abs(row["nights"] - days) > 1e-9:
            p.append(f"{row['nights']:g} nights printed, but the dates give {days}")
    if row["mode"] == "hotel" and not (row["start_date"] and row["end_date"]):
        p.append("hotel without check-in or check-out date")
    if row["vat_amount"] is not None and row["total_amount"] is not None and row["vat_amount"] >= row["total_amount"]:
        p.append(f"VAT {row['vat_amount']:g} is not smaller than the total {row['total_amount']:g}")

    # 2. our travel policy
    policy = load_policy()
    max_night = parse_amount(policy.get("hotel_max_per_night"))
    if row["mode"] == "hotel" and max_night and row["total_amount"] and row["nights"]:
        per_night = row["total_amount"] / row["nights"]
        if per_night > max_night:
            p.append(f"policy: hotel {per_night:.2f} per night, limit {max_night:g}")
    # classes are named in many ways (TURISTA, Q, LEISURE+...): flag only names that are clearly not allowed
    for mode, rule in (("air", "flight_classes_not_allowed"), ("rail", "rail_classes_not_allowed")):
        banned = [c.strip().lower() for c in policy.get(rule, "").split(";") if c.strip()]
        if row["mode"] == mode and banned:
            for n, s in enumerate(row["segments"], 1):
                cls = (s["travel_class"] or "").lower()
                hit = next((b for b in banned if b in cls), None)
                if hit:
                    p.append(f"policy: leg {n} in '{s['travel_class']}', not allowed ({hit})")
    taxi_max = parse_amount(policy.get("taxi_max"))
    if row["mode"] == "taxi" and taxi_max and row["total_amount"] and row["total_amount"] > taxi_max:
        p.append(f"policy: taxi {row['total_amount']:g}, limit {taxi_max:g}")
    car_max = parse_amount(policy.get("car_max_per_day"))
    if row["mode"] == "car" and car_max and row["total_amount"]:
        if not (row["start_date"] and row["end_date"]):
            p.append("policy: rental days unknown, the per-day limit could not be checked")
        else:
            days = max(1, (date.fromisoformat(row["end_date"]) - date.fromisoformat(row["start_date"])).days)
            if row["total_amount"] / days > car_max:
                p.append(f"policy: car rental {row['total_amount'] / days:.2f} per day, limit {car_max:g}")
    min_ahead = parse_amount(policy.get("flight_min_days_ahead"))
    first_leg = next((s["date"] for s in row["segments"] if s["date"]), None)
    if row["mode"] == "air" and min_ahead is not None and row["issue_date"] and first_leg:
        ahead = (date.fromisoformat(first_leg) - date.fromisoformat(row["issue_date"])).days
        if ahead < min_ahead:
            p.append(f"policy: flight booked {ahead} days before departure, minimum {min_ahead:g}")
    return p
