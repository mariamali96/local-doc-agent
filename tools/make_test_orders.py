"""
Make synthetic order confirmations for testing the orders part. All companies are fictional.

    python tools/make_test_orders.py

Writes data/orders/synthetic/OC*.pdf (one has a scanned look) and the answer key:
data/orders/expected.csv (one row per document) and data/orders/expected_lines.csv (one row per confirmed line).
Each document has known problems planted against the purchase orders in data/orders/purchase_orders.csv,
and `must_flag` lists the words a flag must contain for the planted problem to count as caught.
OC7-OC10 are spare-parts cases: an urgent (vessel down) order, a superseded part number with changed
delivery terms, a unit change with a split delivery, and a country of origin the company does not accept.
"""

import csv
import io
import random
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from orders.order import date_reader, normalise_origin, normalise_unit  # noqa: E402  (answer key in the checks' own form)

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "orders" / "synthetic"
BUYER = ["Nordport Marine Services S.r.l.", "Purchasing department", "Via del Porto 12", "34100 Trieste TS, Italy"]

# Each document: what is printed (as text) and what a person would expect to be read (for scoring).
DOCS = [
    dict(id="OC1", style="band", lang="it", supplier="Adriafilt S.r.l.", addr=["Via dell'Industria 8", "33100 Udine, Italia"],
         title="CONFERMA D'ORDINE", conf="CO-2026-0141", po="4500210001", date="05/01/2026", currency="EUR",
         labels=dict(conf="N. conferma", po="Vs. ordine n.", date="Data", line="Pos.", part="Codice", desc="Descrizione",
                     qty="Q.tà", unit="U.M.", price="Prezzo unit.", total="Importo", deliv="Consegna", sum="Totale imponibile"),
         lines=[("10", "AF-1020", "Oil filter element", "40", "pz", "18,50", "12/01/2026"),
                ("20", "AF-1044", "Fuel filter cartridge", "25", "pz", "22,90", "12/01/2026"),
                ("30", "AF-2210", "Air filter panel", "10", "pz", "64,00", "19/01/2026")],
         planted="none: everything as ordered (should go straight through)", must_flag=""),
    dict(id="OC2", style="letter", lang="de", supplier="Nordlager GmbH", addr=["Hafenstraße 41", "28197 Bremen, Deutschland"],
         title="Auftragsbestätigung", conf="AB 7731045", po="4500210002", date="06.01.2026", currency="EUR",
         labels=dict(conf="Auftragsnummer", po="Ihre Bestellung", date="Datum", line="Pos.", part="Artikel-Nr.",
                     desc="Bezeichnung", qty="Menge", unit="ME", price="Einzelpreis", total="Gesamt", deliv="Liefertermin",
                     sum="Nettobetrag"),
         lines=[("1", "NL-6316-2Z", "Rillenkugellager 6316-2Z", "8", "ST", "96,40", "08.01.2026"),
                ("2", "NL-NU2224", "Zylinderrollenlager NU 2224", "2", "ST", "1.312,00", "05.02.2026"),
                ("3", "NL-SR-35", "Wellendichtring 35 mm", "30", "ST", "7,80", "08.01.2026")],
         planted="line 1 partial quantity (8 of 12); line 2 price +5.8% and 14 days late",
         must_flag="quantity 8 confirmed;price 1312;NL-NU2224: delivery 2026-02-05"),
    dict(id="OC3", style="grid", lang="en", supplier="Baltic Seal Oy", addr=["Satamakatu 3", "20100 Turku, Finland"],
         title="ORDER ACKNOWLEDGEMENT", conf="OA-55120", po="4500210003", date="7 Jan 2026", currency="EUR",
         labels=dict(conf="Acknowledgement no.", po="Customer PO", date="Date", line="Item", part="Part no.",
                     desc="Description", qty="Qty", unit="UoM", price="Unit price", total="Amount", deliv="Ship date",
                     sum="Total net"),
         lines=[("1", "BS-OR-4918", "O-ring kit, cylinder head", "25", "PC", "31.60", "12 Jan 2026"),
                ("2", "BS-GK-221", "Gasket, exhaust manifold (replaces BS-GK-220)", "40", "PC", "13.10", "12 Jan 2026")],
         planted="superseded part: BS-GK-221 confirmed as replacement for ordered BS-GK-220, at +2.7%",
         must_flag="replacement for ordered BS-GK-220;price 13.1"),
    dict(id="OC4", style="band", lang="it", supplier="Valvotec S.p.A.", addr=["Strada Statale 14, km 3", "30175 Venezia, Italia"],
         title="CONFERMA D'ORDINE", conf="OV/26/0088", po="4500210040", date="08/01/2026", currency="EUR",
         labels=dict(conf="Ns. rif.", po="Vs. ordine n.", date="Data", line="Riga", part="Articolo", desc="Descrizione",
                     qty="Quantità", unit="U.M.", price="Prezzo", total="Totale riga", deliv="Data consegna",
                     sum="Totale"),
         lines=[("1", "VT-PRV-25", "Valvola di sicurezza DN25", "6", "pz", "412,00", "15/01/2026"),
                ("2", "VT-DV-10", "Valvola direzionale", "4", "pz", "688,50", "15/01/2026")],
         scanned=True,
         planted="PO number printed as 4500210040 (our PO is 4500210004): must not be matched to a wrong PO; scanned look",
         must_flag="4500210040 not found"),
    dict(id="OC5", style="grid", lang="en", supplier="Ferrum Fasteners Ltd", addr=["Unit 7, Riverside Park", "Sheffield S9 2RX, UK"],
         title="ORDER CONFIRMATION", conf="SO-204417", po="4500210005", date="08/01/2026", currency="GBP",
         labels=dict(conf="Our order no.", po="Your order no.", date="Date", line="Line", part="Product code",
                     desc="Description", qty="Qty", unit="Unit", price="Price each", total="Line total",
                     deliv="Despatch date", sum="Goods total"),
         lines=[("1", "FF-M16-80", "Hex bolt M16 x 80, 8.8, zinc", "500", "EA", "0.42", "20/01/2026"),
                ("2", "FF-N16", "Hex nut M16, 8, zinc", "500", "EA", "0.11", "20/01/2026"),
                ("3", "FF-W16", "Flat washer M16", "1,000", "EA", "0.04", "03/02/2026")],
         planted="line 3 14 days late; UK dates (day first); thousands separator in a quantity",
         must_flag="FF-W16: delivery 2026-02-03"),
    dict(id="OC6", style="letter", lang="en", supplier="Hydrolux AB", addr=["Industrivägen 22", "721 34 Västerås, Sweden"],
         title="Order confirmation", conf="HX-90311", po="4500210006", date="2026-01-09", currency="EUR",
         labels=dict(conf="Confirmation", po="Your PO", date="Date", line="Pos", part="Article", desc="Description",
                     qty="Qty", unit="Unit", price="Price", total="Amount", deliv="Delivery", sum="Order value"),
         lines=[("1", "HX-HOSE-12", "Hydraulic hose 1/2\", per metre", "100", "m", "9.40", "2026-01-26 (60 m)\n2026-02-09 (40 m)"),
                ("2", "HX-FIT-12", "Hose fitting 1/2\"", "60", "PC", "3.85", "2026-01-26")],
         planted="split delivery: line 1 in two parts, the second (40 m) 14 days late; the schedule must not become extra lines",
         must_flag="40 on 2026-02-09"),
    dict(id="OC7", style="grid", lang="it", supplier="Turbotecnica Adriatica S.r.l.", addr=["Via Flavia 120", "34147 Trieste, Italia"],
         title="CONFERMA D'ORDINE", conf="TA/2026/0057", po="4500210007", date="09/01/2026", currency="EUR",
         terms="FCA Trieste",
         labels=dict(conf="N. conferma", po="Vs. ordine n.", date="Data", terms="Resa", line="Pos.", part="Codice",
                     desc="Descrizione", qty="Q.tà", unit="U.M.", price="Prezzo unit.", total="Importo",
                     deliv="Consegna", sum="Totale imponibile"),
         lines=[("1", "TA-NR-0412", "Anello ugelli turbocompressore", "1", "pz", "2.980,00", "16/01/2026"),
                ("2", "TA-BB-088", "Set bronzine turbocompressore", "2", "pz", "415,00", "16/01/2026")],
         planted="both lines 2 days late; line 1 is for a vessel that is down (urgent), line 2 is stock",
         must_flag="URGENT (vessel down): part TA-NR-0412;part TA-BB-088: delivery 2026-01-16"),
    dict(id="OC8", style="letter", lang="de", supplier="Injecta Systems GmbH", addr=["Lechstraße 17", "86153 Augsburg, Deutschland"],
         title="Auftragsbestätigung", conf="AB 2026-0318", po="4500210008", date="09.01.2026", currency="EUR",
         terms="EXW Augsburg",
         labels=dict(conf="Auftragsnummer", po="Ihre Bestellung", date="Datum", terms="Lieferbedingung", line="Pos.",
                     part="Artikel-Nr.", desc="Bezeichnung", qty="Menge", unit="ME", price="Einzelpreis", total="Gesamt",
                     deliv="Liefertermin", sum="Nettobetrag"),
         lines=[("1", "IJ-4471A", "Einspritzdüse (ersetzt IJ-4471)", "12", "ST", "151,00", "21.01.2026"),
                ("2", "IJ-2290", "Pumpenelement Kraftstoffpumpe", "4", "ST", "512,00", "21.01.2026")],
         planted="ordered IJ-4471 superseded by IJ-4471A at +2.0%; delivery terms EXW instead of FCA",
         must_flag="replacement for ordered IJ-4471;price 151;incoterms EXW"),
    dict(id="OC9", style="grid", lang="en", supplier="Kolvring Marine AB", addr=["Hamngatan 9", "411 06 Göteborg, Sweden"],
         title="ORDER CONFIRMATION", conf="KM-26-0077", po="4500210009", date="10/01/2026", currency="EUR",
         terms="FCA Göteborg",
         labels=dict(conf="Our order no.", po="Your order no.", date="Date", terms="Delivery terms", line="Line",
                     part="Part no.", desc="Description", qty="Qty", unit="Unit", price="Unit price", total="Amount",
                     deliv="Delivery", sum="Total net"),
         lines=[("1", "KR-PR-460", "Piston ring set, compression (8 rings per set)", "3", "SET", "308.00", "20/01/2026"),
                ("2", "KR-CL-460", "Cylinder liner", "2", "PC", "3,150.00", "20/01/2026 (1 PC)\n17/02/2026 (1 PC)")],
         planted="line 1 confirmed in sets (3 SET) where 24 single rings were ordered; line 2 split, second liner 28 days late",
         must_flag="unit SET confirmed;1 on 2026-02-17"),
    dict(id="OC10", style="band", lang="en", supplier="Meridian Marine Trading FZE", addr=["Jebel Ali Free Zone, LOB 14", "Dubai, United Arab Emirates"],
         title="SALES ORDER ACKNOWLEDGEMENT", conf="MMT-SO-11842", po="4500210010", date="12 Jan 2026", currency="USD",
         terms="FCA Jebel Ali",
         labels=dict(conf="Sales order", po="Customer PO", date="Date", terms="Incoterms", line="Item", part="Part no.",
                     desc="Description", qty="Qty", unit="UoM", price="Unit price", total="Amount", deliv="Ready date",
                     sum="Total"),
         lines=[("1", "MM-IV-32", "Inlet valve", "16", "PCS", "186.00", "23 Jan 2026", "Country of origin: Italy"),
                ("2", "MM-XV-32", "Exhaust valve", "16", "PCS", "214.00", "23 Jan 2026", "Country of origin: Russian Federation"),
                ("3", "MM-VS-32", "Valve spring", "32", "PCS", "12.40", "23 Jan 2026", "Country of origin: China")],
         planted="line 2 exhaust valves of Russian origin: not accepted, stop before receipt; everything else as ordered",
         must_flag="country of origin RU"),
]


def num(text: str) -> float:
    t = text.replace(" ", "")
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif "," in t:
        t = t.replace(",", "") if len(t.split(",")[-1]) == 3 else t.replace(",", ".")
    return float(t)


def money(value: float, lang: str) -> str:
    s = f"{value:,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".") if lang in ("it", "de") else s


def draw(doc: dict, c: canvas.Canvas) -> None:
    w, h = A4
    L = doc["labels"]
    dark = colors.HexColor({"band": "#1F3B5C", "letter": "#333333", "grid": "#5A2D2D"}[doc["style"]])
    # header
    if doc["style"] == "band":
        c.setFillColor(dark); c.rect(0, h - 32 * mm, w, 32 * mm, fill=1, stroke=0)
        c.setFillColor(colors.white); c.setFont("Helvetica-Bold", 18); c.drawString(18 * mm, h - 16 * mm, doc["supplier"])
        c.setFont("Helvetica", 9); c.drawString(18 * mm, h - 23 * mm, " · ".join(doc["addr"]))
        c.setFillColor(colors.black)
    else:
        c.setFont("Helvetica-Bold", 16); c.drawString(18 * mm, h - 20 * mm, doc["supplier"])
        c.setFont("Helvetica", 9)
        for i, a in enumerate(doc["addr"]):
            c.drawString(18 * mm, h - 26 * mm - i * 4.2 * mm, a)
    c.setFont("Helvetica-Bold", 15); c.drawString(18 * mm, h - 50 * mm, doc["title"])
    # buyer block (right) and reference block (left)
    c.setFont("Helvetica", 9)
    for i, a in enumerate(BUYER):
        c.drawString(120 * mm, h - 42 * mm - i * 4.2 * mm, a)
    refs = [(L["conf"], doc["conf"]), (L["po"], doc["po"]), (L["date"], doc["date"]), ("Currency" if doc["lang"] == "en" else "Valuta" if doc["lang"] == "it" else "Währung", doc["currency"])]
    if doc.get("terms"):
        refs.append((L["terms"], doc["terms"]))
    for i, (k, v) in enumerate(refs):
        c.setFont("Helvetica", 9); c.drawString(18 * mm, h - 60 * mm - i * 5 * mm, f"{k}:")
        c.setFont("Helvetica-Bold", 9); c.drawString(55 * mm, h - 60 * mm - i * 5 * mm, v)
    # table
    cols = [18, 30, 58, 108, 120, 132, 151, 170]  # x in mm: line, part, desc, qty, unit, price, total, delivery
    heads = [L["line"], L["part"], L["desc"], L["qty"], L["unit"], L["price"], L["total"], L["deliv"]]
    y = h - 90 * mm
    if doc["style"] == "grid":
        c.setStrokeColor(colors.grey); c.rect(16 * mm, y - 2 * mm, 182 * mm, 7 * mm, stroke=1, fill=0)
    else:
        c.setFillColor(colors.HexColor("#E8E8E8")); c.rect(16 * mm, y - 2 * mm, 182 * mm, 7 * mm, fill=1, stroke=0)
        c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 8)
    for x, t in zip(cols, heads):
        c.drawString(x * mm, y, t)
    total = 0.0
    y -= 9 * mm
    c.setFont("Helvetica", 8)
    for ln, part, desc, qty, unit, price, deliv, *extra in doc["lines"]:
        amount = num(qty) * num(price)
        total += amount
        cut = desc.rfind(" ", 0, 31) if len(desc) > 30 else len(desc)
        first, rest = desc[:cut], desc[cut:].strip()
        cells = [ln, part, first, qty, unit, price, money(amount, doc["lang"])]
        for x, t in zip(cols, cells):
            c.drawString(x * mm, y, t)
        for j, d in enumerate(deliv.split("\n")):
            c.drawString(cols[7] * mm, y - j * 4 * mm, d)
        below = ([rest] if rest else []) + list(extra)
        for j, t in enumerate(below, 1):
            c.setFont("Helvetica-Oblique" if t in extra else "Helvetica", 7.5 if t in extra else 8)
            c.drawString(cols[2] * mm, y - j * 4 * mm, t)
        c.setFont("Helvetica", 8)
        y -= (6 + 4 * max(deliv.count("\n"), len(below))) * mm
        if doc["style"] == "grid":
            c.setStrokeColor(colors.lightgrey); c.line(16 * mm, y + 3 * mm, 194 * mm, y + 3 * mm)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(120 * mm, y - 6 * mm, f"{L['sum']}:")
    c.drawRightString(194 * mm, y - 6 * mm, f"{money(total, doc['lang'])} {doc['currency']}")
    c.setFont("Helvetica", 7.5)
    note = {"it": "Prezzi IVA esclusa. Consegna franco nostro magazzino. Pagamento 60 gg d.f.f.m.",
            "de": "Alle Preise netto zzgl. MwSt. Lieferung ab Werk. Zahlung 30 Tage netto.",
            "en": "Prices exclude VAT. Delivery EXW. Payment 30 days net."}[doc["lang"]]
    if doc.get("terms"):
        note = {"it": "Prezzi IVA esclusa. Pagamento 60 gg d.f.f.m.", "de": "Alle Preise netto zzgl. MwSt. Zahlung 30 Tage netto.",
                "en": "Prices exclude VAT. Payment 30 days net."}[doc["lang"]]
    c.drawString(18 * mm, y - 18 * mm, note)
    c.setFillColor(colors.grey); c.setFont("Helvetica", 6.5)
    c.drawString(18 * mm, 10 * mm, "SYNTHETIC TEST DOCUMENT - all companies, numbers and people are fictional.")
    doc["printed_total"] = round(total, 2)


def scanned(pdf_bytes: bytes, path: Path) -> None:
    """Rasterise, tilt slightly, add grain: a photocopy look. Saved as a one-page PDF of the image."""
    import fitz
    from PIL import Image, ImageFilter
    page = fitz.open(stream=pdf_bytes, filetype="pdf")[0]
    pix = page.get_pixmap(dpi=150, colorspace=fitz.csGRAY)
    img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    img = img.rotate(1.3, expand=True, fillcolor=245).filter(ImageFilter.GaussianBlur(0.7))
    rnd = random.Random(4)
    px = img.load()
    for _ in range(img.width * img.height // 60):
        x, y = rnd.randrange(img.width), rnd.randrange(img.height)
        px[x, y] = max(0, px[x, y] - rnd.randrange(40, 120))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=70)
    out = fitz.open()
    p = out.new_page(width=page.rect.width, height=page.rect.height)
    p.insert_image(p.rect, stream=buf.getvalue())
    out.save(path)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    docs_rows, line_rows = [], []
    for doc in DOCS:
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=A4)
        draw(doc, c)
        c.save()
        path = OUT / f"{doc['id']}.pdf"
        if doc.get("scanned"):
            scanned(buf.getvalue(), path)
        else:
            path.write_bytes(buf.getvalue())
        docs_rows.append({"doc_id": doc["id"], "file": f"synthetic/{doc['id']}.pdf", "supplier_name": doc["supplier"],
                          "confirmation_number": doc["conf"], "customer_po_number": doc["po"],
                          "order_date": date_reader(doc["currency"])(doc["date"]), "currency": doc["currency"],
                          "total": f"{doc['printed_total']:.2f}", "incoterms": (doc.get("terms") or "").split(" ")[0],
                          "planted": doc["planted"], "must_flag": doc["must_flag"]})
        read = date_reader(doc["currency"])
        for ln, part, desc, qty, unit, price, deliv, *extra in doc["lines"]:
            parts = [d.split(" (") for d in deliv.split("\n")]
            schedule = ";".join(f"{read(d[0])}:{num(d[1].split()[0]):g}" for d in parts) if len(parts) > 1 else ""
            replaces = desc.split("ersetzt ")[1].rstrip(")") if "ersetzt " in desc else \
                desc.split("replaces ")[1].rstrip(")") if "replaces " in desc else ""
            line_rows.append({"doc_id": doc["id"], "part_number": part, "quantity": f"{num(qty):g}",
                              "unit": normalise_unit(unit), "unit_price": f"{num(price):.2f}",
                              "first_delivery": read(parts[0][0]), "schedule": schedule, "replaces_part_number": replaces,
                              "country_of_origin": normalise_origin(extra[0]) if extra else ""})
        print(f"{path.relative_to(ROOT)}  ({doc['planted']})")
    for name, rows in (("expected.csv", docs_rows), ("expected_lines.csv", line_rows)):
        with open(ROOT / "data" / "orders" / name, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    with open(ROOT / "data" / "orders" / "documents.csv", "w", newline="", encoding="utf-8") as f:
        f.write("doc_id,files,pages\n3M,3m_order_dating.pdf,\n")
        for d in DOCS:
            f.write(f"{d['id']},synthetic/{d['id']}.pdf,\n")


if __name__ == "__main__":
    main()
