"""Shared building blocks for both parts: page images, the model call, and text-to-number rules.

The design rule everywhere: the model only COPIES what is printed; code converts, checks and decides.
"""

import re
import tempfile
import time
from pathlib import Path
from typing import List, Optional, Type

import ollama
from pydantic import BaseModel, model_validator

DEFAULT_MODEL = "qwen3-vl:4b-instruct"
MAX_SIDE_PX = 1280  # longest side of each page image; smaller = faster on CPU

# Qwen's recommended sampling for VL instruct models (temperature 0 made the model loop)
OPTIONS = {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "presence_penalty": 1.5,
           "num_ctx": 16384, "num_predict": 3000}

EMPTY_WORDS = {"", "null", "none", "n/a", "na", "-", "not printed", "not available"}


class Clean(BaseModel):
    """Small models sometimes write the WORD "null" instead of an empty value. Treat it as empty."""

    @model_validator(mode="before")
    @classmethod
    def _empty_words_to_none(cls, data):
        if isinstance(data, dict):
            return {k: (None if isinstance(v, str) and v.strip().lower() in EMPTY_WORDS else v)
                    for k, v in data.items()}
        return data


# ---------- input ----------

def page_images(path: Path, pages: Optional[List[int]] = None) -> List[str]:
    """PDF pages are rendered to PNG (default: all pages); image files are used as they are."""
    if path.suffix.lower() != ".pdf":
        return [str(path)]
    import fitz  # pymupdf

    doc = fitz.open(path)
    numbers = pages or list(range(1, len(doc) + 1))
    out = []
    for n in numbers:
        page = doc[n - 1]
        zoom = MAX_SIDE_PX / max(page.rect.width, page.rect.height)
        file = Path(tempfile.gettempdir()) / f"{path.stem}_p{n}.png"
        page.get_pixmap(matrix=fitz.Matrix(zoom, zoom)).save(file)
        out.append(str(file))
    return out


# ---------- model ----------

def read_page(image: str, schema: Type[BaseModel], prompt: str, model: str = DEFAULT_MODEL):
    """One page, one call. Returns (parsed schema or None, seconds, input tokens, output tokens)."""
    start = time.perf_counter()
    try:
        r = ollama.chat(model=model, messages=[{"role": "user", "content": prompt, "images": [image]}],
                        format=schema.model_json_schema(), options=OPTIONS)
    except ollama.ResponseError as e:
        print(f"   model error: {e.error}")
        return None, time.perf_counter() - start, 0, 0
    seconds = time.perf_counter() - start
    if not r.message.content:
        print(f"   empty answer (done_reason: {r.done_reason})")
        return None, seconds, r.prompt_eval_count or 0, r.eval_count or 0
    try:
        parsed = schema.model_validate_json(r.message.content)
    except ValueError as e:
        # e.g. the answer was cut off at the output limit: the page is reported as failed, not crashed
        print(f"   answer not valid JSON (done_reason: {r.done_reason}, output tokens: {r.eval_count}): {str(e)[:120]}")
        return None, seconds, r.prompt_eval_count or 0, r.eval_count or 0
    return parsed, seconds, r.prompt_eval_count or 0, r.eval_count or 0


def merge_pages(results: List[BaseModel], schema: Type[BaseModel], list_field: str,
                checked: tuple = ()) -> "tuple[BaseModel, List[str]]":
    """Each page is read on its own; code merges them. First non-empty value wins.
    Pages that disagree on a field listed in `checked` = a conflict for a person."""
    merged, conflicts = {}, []
    for field in schema.model_fields:
        if field == list_field:
            continue
        values = [getattr(r, field) for r in results if getattr(r, field) not in (None, "")]
        merged[field] = values[0] if values else None
        if field in checked and len(set(values)) > 1:
            conflicts.append(f"{field}: pages disagree {sorted(set(values))}")
    # list items: all pages' items, in page order
    merged[list_field] = [item for r in results for item in getattr(r, list_field)]
    return schema.model_validate(merged), conflicts


# ---------- text -> values (rules in code) ----------

def parse_amount(text: Optional[str]) -> Optional[float]:
    """'122,23' -> 122.23, '1.234,56' -> 1234.56, '1,234.56' -> 1234.56, '1 234,56' -> 1234.56."""
    if not text:
        return None
    t = "".join(ch for ch in text if ch.isdigit() or ch in ",.-")
    if not any(ch.isdigit() for ch in t):
        return None
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif "," in t:
        head, _, tail = t.rpartition(",")
        t = t.replace(",", "") if len(tail) == 3 and "," not in head else t.replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return None


CURRENCIES = {"eur": "EUR", "euro": "EUR", "€": "EUR", "sek": "SEK", "kr": "SEK", "gbp": "GBP",
              "£": "GBP", "usd": "USD", "$": "USD", "us$": "USD", "chf": "CHF"}


def normalise_currency(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    for word in re.split(r"[\s.,]+", text.lower()):
        if word in CURRENCIES:
            return CURRENCIES[word]
    for symbol in ("€", "$", "£"):
        if symbol in text:
            return CURRENCIES[symbol]
    return None


def parse_date(text: Optional[str]) -> Optional[str]:
    """Common printed formats -> YYYY-MM-DD. European order (day first) unless the year comes first.
    US-style documents (month first) are handled by passing month_first=True in the caller."""
    return _parse_date(text, month_first=False)


def parse_date_us(text: Optional[str]) -> Optional[str]:
    return _parse_date(text, month_first=True)


def _parse_date(text: Optional[str], month_first: bool) -> Optional[str]:
    if not text:
        return None
    m = re.search(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", text)
    if m:
        y, mo, d = m.groups()
    else:
        m = re.search(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})", text)
        if not m:
            return None
        a, b, y = m.groups()
        mo, d = (a, b) if month_first else (b, a)
        if len(y) == 2:
            y = "20" + y
    try:
        from datetime import date
        return date(int(y), int(mo), int(d)).isoformat()
    except ValueError:
        return None
