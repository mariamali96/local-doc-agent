# local-doc-agent (work in progress)

Reading business documents with a **local, open vision model** (Qwen3-VL via Ollama, Apache 2.0), on a laptop CPU, with no data leaving the machine.

The design is the same everywhere. The model only **copies** what is printed, field by field, through a JSON schema. **Code** converts numbers and dates, applies the business rules and checks the result. Anything uncertain is **flagged for a person**.

- **Bills** (`bills/`): two kinds of bill. The model first decides the kind from page 1 (`classify.py`: energy, travel or not supported, a fixed list), then the pages are read with that kind's schema.
  - **Energy** (`energy.py`): supplier, period, supply address, totals, charge lines and consumption in kWh. Checks: net + VAT = gross, lines add up to net, period order, invoice date after the period, supplier resolved through master data (the payment bank is never the supplier).
  - **Travel** (`travel.py`): train and flight tickets, hotel, taxi and car rental receipts. The travel mode (rail, air, hotel, taxi, car) is decided by code from what is printed, not by the model. The traveller's name is never read. Checks: journey legs complete, check-in before check-out, nights printed match the dates, then the travel policy (`data/bills/travel_policy.csv`: hotel price per night, flight class).
- **Orders** (`orders/`): supplier order confirmations, read and compared line by line with our purchase order (`data/orders/purchase_orders.csv`, a stand-in for the ERP). Flags: unknown PO (with open POs of the same supplier as a hint, never matched automatically), part not on the PO, a superseded part confirmed as replacement (a person approves it), unit changed (e.g. SET instead of PC: quantities are not compared), partial or extra quantity, price outside tolerance, every part delivery that is late, delivery terms changed, ordered but not confirmed. Lines on urgent orders (e.g. a vessel that is down) are marked URGENT and listed first. Policy: a country of origin the company does not accept stops the line. Test set: `python tools/make_test_orders.py` writes 10 synthetic confirmations (fictional companies) with planted problems, and `score.py` reports how many were caught.

```
run.py            runs bills or orders, saves one JSON per document
app.py            review screen (Streamlit)
common/reading.py page images, one model call per page, merging pages, parsing numbers and dates
bills/            classify.py, energy.py, travel.py
orders/           order.py
data/bills/       documents.csv, suppliers.csv, travel_policy.csv
data/orders/      documents.csv, purchase_orders.csv
```


**Second look** (`second_look.py`): after a bills run, only documents whose checks failed on the totals (missing, or net + VAT != gross) or found no kWh are read again, at most 3 pages, with a narrow question that keeps total, advance payments and amount to pay apart. The rules accept new totals only if net + VAT = gross, and a consumption only if its unit converts and, when a number like 4.308 is ambiguous, the price per kWh it implies is plausible. Writes a new results folder, so `score.py` can compare before and after.

For order confirmations, lines without quantity or price, or where quantity x price is not the line total, are read again; a line's values are accepted only if quantity x price = line total. Delivery dates are always asked again, because a split delivery looks complete when only its first date is read: a split is accepted only with at least two different dates whose quantities add up to the line's quantity, and every part delivery is then checked against the PO date.

## Run
    python -m venv .venv && source .venv/bin/activate
    pip install ollama pydantic pymupdf pillow
    ollama pull qwen3-vl:4b-instruct        # or qwen3-vl:8b-instruct
    python run.py bills  <pages of one bill...> [--pages 1,2] [--model qwen3-vl:8b-instruct]
    python run.py orders <confirmation.pdf>
    python run.py bills  --all              # every document in data/bills/documents.csv

`documents.csv` columns: `doc_id,files,pages,expected_kind` (files separated by `;`, paths relative to the data folder;
`expected_kind` is optional and, for bills, measures the kind decision: `summary.md` reports how many were right).

Results go to `results/<part>_<model>_<time>/`: one JSON per document plus `summary.md`.
Documents are public samples and are not committed; `purchase_orders.csv` is a hand-made test fixture with deliberately planted differences.

## Review screen
    pip install streamlit
    streamlit run app.py

One screen per document: the original pages, the steps the pipeline went through (for bills, the kind the model decided;
model read, values parsed in code, checks on the document, match against master data, the travel policy or the purchase order), the extracted values, and the person's
decision (approve, approve with corrections, reject). Decisions are logged to `results/decisions.csv`; the Metrics tab
computes straight-through rate, override rate, review time, the fields people correct most and, for bills, how often
the kind was right (the kind is an editable field: a person correcting it counts as a wrong decision). The screen never calls
the model: it reads the results written by `run.py`, so it is instant even though the model takes minutes per page on CPU.

## Results so far (laptop CPU, no GPU)

**Energy bill: a 3-page Italian district-heating bill**

| | qwen3-vl:4b-instruct | qwen3-vl:8b-instruct |
|---|---|---|
| Supplier, period, supply address | correct | correct |
| Totals (net / VAT / gross) | section subtotal taken (wrong), but net + VAT = gross still held | correct |
| Consumption 309 kWh | correct (after a unit rule) | missed |
| Time per new page | ~5 min | ~7.5 min |

**Order confirmations: synthetic test set, qwen3-vl:4b-instruct**

| | First read | With second read |
|---|---|---|
| Values read correctly | 92% | 98% |
| Planted problems caught | 12 of 16 | 16 of 16 |
| Time per document | ~3 min | ~4 min |

The second read asks the model again only about the lines a check flagged, and always about delivery dates. Rules decide what to accept: quantity times price must equal the line total, and split deliveries must add up to the ordered quantity.

The documents are synthetic and I planted the problems myself, so these numbers show that the approach works, not how it would do on real supplier documents.

**Order confirmation: a public 3M example (one dense, annotated page)**
- 4b: supplier, order date, number of lines and the first delivery date correct; PO number misread (digits dropped) and a placeholder part number invented. The PO lookup failed, so the case stopped for a person: nothing was wrongly matched.
- 8b (161 s): supplier and order date correct; PO number and each part number one digit off; quantities and prices not read. Again the PO lookup failed and the case went to a person.

**Travel bills:** first runs in progress.

## What I learned
- A consistent total is not a correct total: checks must look at the whole document.
- Small models do better with fewer fields; a wider schema lost all the numbers.
- The same model gives different answers between runs: measure more than once.
- Copy numbers as text and parse them in code (the model dropped decimal commas).
- Dense layouts need a bigger model or a higher image resolution.
- The match against the system of record (supplier master data, the PO) is what makes it safe, not the model's confidence.

## Next
- Higher image resolution for dense pages; compare 4b and 8b on more documents.
- A rule for duplicate or placeholder lines; supplier-to-customer part number mapping.
- Shipping documents: compare a commercial invoice with its packing list (two documents checked against each other, not against a record).
- Test whether showing the model the field descriptions (in the prompt, not only as the output format) improves the reads.
