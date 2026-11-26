# local-doc-agent (work in progress)

Reading business documents with a **local, open vision model** (Qwen3-VL via Ollama, Apache 2.0), on a laptop CPU, with no data leaving the machine.

The design is the same in both parts. The model only **copies** what is printed, field by field, through a JSON schema. **Code** converts numbers and dates, applies the business rules and checks the result. Anything uncertain is **flagged for a person**.

- **Part 1, energy bills** (`part1_bills/`): supplier, period, supply address, totals, charge lines and consumption in kWh. Checks: net + VAT = gross, lines add up to net, period order, invoice date after the period, supplier resolved through master data (the payment bank is never the supplier).
- **Part 2, supplier order confirmations** (`part2_orders/`): the confirmation is read and compared line by line with our purchase order (`data/orders/purchase_orders.csv`, a stand-in for the ERP). Flags: unknown PO, part not on the PO, partial or extra quantity, price outside tolerance, late delivery, ordered but not confirmed.

## Run
    python -m venv .venv && source .venv/bin/activate
    pip install ollama pydantic pymupdf pillow
    ollama pull qwen3-vl:4b-instruct        # or qwen3-vl:8b-instruct
    python run.py bills  <pages of one bill...>
    python run.py orders <confirmation.pdf> [--model qwen3-vl:8b-instruct]

Results go to `results/<part>_<model>_<time>/`: one JSON per document plus `summary.md`.
Documents are public samples and are not committed; `purchase_orders.csv` is a hand-made test fixture with deliberately planted differences.

## Review screen
    pip install streamlit
    streamlit run app.py

One screen per document: the original pages, the steps the pipeline went through (model read, values parsed in code,
checks on the document, match against master data or the purchase order), the extracted values, and the person's
decision (approve, approve with corrections, reject). Decisions are logged to `results/decisions.csv`; the Metrics tab
computes straight-through rate, override rate, review time and the fields people correct most. The screen never calls
the model: it reads the results written by `run.py`, so it is instant even though the model takes minutes per page on CPU.

## Results so far (laptop CPU, no GPU)

**Part 1: a 3-page Italian district-heating bill**

| | qwen3-vl:4b-instruct | qwen3-vl:8b-instruct |
|---|---|---|
| Supplier, period, supply address | correct | correct |
| Totals (net / VAT / gross) | section subtotal taken (wrong), but net + VAT = gross still held | correct |
| Consumption 309 kWh | correct (after a unit rule) | missed |
| Time per new page | ~5 min | ~7.5 min |

**Part 2: a public 3M order confirmation (1 dense page)**
- 4b: supplier, order date, number of lines and the first delivery date correct; PO number misread (digits dropped) and a placeholder part number invented. The PO lookup failed, so the case stopped for a person: nothing was wrongly matched.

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
- A labelled set of documents with field-level scoring.
