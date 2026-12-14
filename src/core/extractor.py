"""Level 1 Extractor: parse raw bill text or PDFs into structured claim JSON."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pymupdf
import requests

GST_REGEX = re.compile(r"\b(\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z])\b", re.IGNORECASE)
DATE_PATTERNS = [
    (re.compile(r"\b(\d{4}-\d{2}-\d{2})\b"), "%Y-%m-%d"),
    (re.compile(r"\b(\d{2}/\d{2}/\d{4})\b"), "%d/%m/%Y"),
    (re.compile(r"\b(\d{2}-\d{2}-\d{4})\b"), "%d-%m-%Y"),
    (re.compile(r"\b(\d{1,2}\s+[A-Za-z]{3}\s+\d{4})\b"), "%d %b %Y"),
]
BILL_NO_REGEX = re.compile(
    r"(?:bill[ \t]*(?:no|number|#)|invoice[ \t]*(?:no|number|#)|receipt[ \t]*(?:no|#)|pnr)"
    r"[ \t]*[:#-]?[ \t]*([A-Z0-9][A-Z0-9/-]{0,31})",
    re.IGNORECASE,
)
VENDOR_REGEX = re.compile(r"(?:vendor|merchant|restaurant|hotel|operator|provider)[ \t]*[:\-][ \t]*(.+)", re.IGNORECASE)

SUBTOTAL_OR_TAX_REGEX = re.compile(
    r"\b(?:sub[\s-]?total|cgst|sgst|igst|gst\s*@|tax|discount|tip)\b",
    re.IGNORECASE,
)
FINAL_TOTAL_LINE_REGEX = re.compile(
    r"\b(?:grand\s+total|net\s+payable|total\s+payable|total\s+amount|net\s+amount|amount\s+payable|total\s+fare|total\s+bill|total)\b"
    r"[ \t]*[:\-]?[ \t]*(?:rs\.?|inr|₹)?[ \t]*([\d,]+(?:\.\d{1,2})?|\?{2,}|n/?a|unclear)",
    re.IGNORECASE,
)
AMOUNT_FALLBACK_LINE_REGEX = re.compile(
    r"\b(?:bill\s+amount|amount)\b"
    r"[ \t]*[:\-]?[ \t]*(?:rs\.?|inr|₹)?[ \t]*([\d,]+(?:\.\d{1,2})?|\?{2,}|n/?a|unclear)",
    re.IGNORECASE,
)
CURRENCY_FALLBACK_REGEX = re.compile(r"(?:rs\.?|inr|₹)\s*([\d,]+(?:\.\d{1,2})?)", re.IGNORECASE)
TIME_REGEX = re.compile(r"\b(?:pickup\s*time|time|ride\s*time)\s*[:\-]?\s*(\d{1,2}):(\d{2})\s*(am|pm)?\b", re.IGNORECASE)
NIGHTS_REGEX = re.compile(r"\b(\d+)\s*night(?:s)?\b", re.IGNORECASE)
TRAIN_CLASS_REGEX = re.compile(r"\b(1AC|2AC|3AC|CC|EC|SL|Sleeper|Executive)\b", re.IGNORECASE)

MEAL_KEYWORDS = re.compile(
    r"\b(?:restaurant|cafe|bistro|bakery|kitchen|meal|lunch|dinner|breakfast|thali|biryani|food|dining)\b",
    re.IGNORECASE,
)
CAB_KEYWORDS = re.compile(
    r"\b(?:uber|ola|rapido|cab|taxi|ride|pickup|airport\s+drop)\b",
    re.IGNORECASE,
)
HOTEL_KEYWORDS = re.compile(
    r"\b(?:hotel|residency|inn|suites|check-in|nights?|room\s+tariff)\b",
    re.IGNORECASE,
)
TRAIN_KEYWORDS = re.compile(
    r"\b(?:irctc|train|railway|pnr|1ac|2ac|3ac|sleeper)\b",
    re.IGNORECASE,
)


def extract_text_from_pdf(pdf_path: str | Path) -> str:
    """Extract plain text from a PDF expense bill using PyMuPDF."""
    path = Path(pdf_path)
    if not path.exists():
        raise FileNotFoundError(f"Bill PDF not found: {path}")
    with pymupdf.open(path) as doc:
        return "\n".join(page.get_text("text") for page in doc).strip()


def _parse_date(text: str) -> str | None:
    """Extract and normalize the first valid date in ISO YYYY-MM-DD format."""
    for pattern, fmt in DATE_PATTERNS:
        match = pattern.search(text)
        if match:
            raw = match.group(1).strip()
            try:
                return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
            except ValueError:
                continue
    return None


def _parse_category(text: str) -> str:
    """Infer expense category using word-boundary keywords."""
    explicit = re.search(r"\bcategory\s*[:\-]\s*(meal|cab|hotel|train|other)\b", text, re.IGNORECASE)
    if explicit:
        return explicit.group(1).lower()
    if MEAL_KEYWORDS.search(text):
        return "meal"
    if CAB_KEYWORDS.search(text):
        return "cab"
    if HOTEL_KEYWORDS.search(text):
        return "hotel"
    if TRAIN_KEYWORDS.search(text):
        return "train"
    return "other"


def _token_to_amount(token: str) -> tuple[float | None, bool]:
    """Convert an extracted numeric/unclear token into (amount, has_unclear_total)."""
    cleaned = token.strip().lower()
    if "?" in cleaned or cleaned in ("na", "n/a", "unclear"):
        return None, True
    try:
        return float(cleaned.replace(",", "")), False
    except ValueError:
        return None, True


def _parse_amount(text: str) -> tuple[float | None, bool]:
    """Parse final bill total, ignoring subtotals/taxes, and flag unclear totals."""
    low = text.lower()
    if any(marker in low for marker in ("total unclear", "illegible", "smudged", "amount: ???", "total: ???", "approx")):
        return None, True

    lines = text.splitlines()
    final_matches: list[str] = []
    fallback_matches: list[str] = []

    for line in lines:
        if SUBTOTAL_OR_TAX_REGEX.search(line) and not re.search(r"\bgrand\s+total\b|\btotal\s+payable\b", line, re.IGNORECASE):
            continue
        m_final = FINAL_TOTAL_LINE_REGEX.search(line)
        if m_final:
            final_matches.append(m_final.group(1))
            continue
        m_amt = AMOUNT_FALLBACK_LINE_REGEX.search(line)
        if m_amt:
            fallback_matches.append(m_amt.group(1))

    if final_matches:
        return _token_to_amount(final_matches[-1])
    if fallback_matches:
        return _token_to_amount(fallback_matches[-1])

    amounts = []
    for m in CURRENCY_FALLBACK_REGEX.finditer(text):
        try:
            amounts.append(float(m.group(1).replace(",", "")))
        except ValueError:
            continue
    if len(amounts) == 1:
        return amounts[0], False
    if len(amounts) > 1:
        return None, True
    return None, False


def _parse_cab_hour(text: str) -> int | None:
    """Extract 24-hour ride hour from cab bill text when present."""
    match = TIME_REGEX.search(text)
    if not match:
        return None
    hour = int(match.group(1))
    ampm = (match.group(3) or "").lower()
    if ampm == "pm" and hour < 12:
        hour += 12
    elif ampm == "am" and hour == 12:
        hour = 0
    return hour if 0 <= hour <= 23 else None


def _llm_extract_fields(bill_text: str, gemini_api_key: str, gemini_model: str) -> dict[str, Any] | None:
    """Optionally enrich extraction with Gemini structured JSON output."""
    if not gemini_api_key or gemini_api_key == "your_gemini_api_key_here":
        return None
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{gemini_model}:generateContent"
    prompt = (
        "Extract JSON with keys: vendor, bill_number, bill_date (YYYY-MM-DD or null), "
        "amount (number or null), category (meal|cab|hotel|train|other), gst_number (string or null), "
        "has_unclear_total (boolean). Return ONLY valid JSON.\n\nBill:\n" + bill_text
    )
    try:
        resp = requests.post(
            url,
            params={"key": gemini_api_key},
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.0},
            },
            timeout=10,
        )
        if resp.status_code != 200:
            return None
        candidate_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(candidate_text)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def extract_bill_fields(
    bill_text: str | None = None,
    pdf_path: str | Path | None = None,
    gemini_api_key: str = "",
    gemini_model: str = "gemini-2.5-flash",
) -> dict[str, Any]:
    """Extract normalized claim bill fields from text or PDF with missing-field tracking."""
    text_content = (bill_text or "").strip()
    if not text_content and pdf_path:
        text_content = extract_text_from_pdf(pdf_path)

    vendor_match = VENDOR_REGEX.search(text_content)
    vendor = vendor_match.group(1).strip() if vendor_match else None
    if not vendor and text_content:
        first_line = text_content.splitlines()[0].strip()
        if first_line and not first_line.lower().startswith(("bill", "invoice", "date", "amount", "subtotal")):
            vendor = first_line[:120]

    bill_no_match = BILL_NO_REGEX.search(text_content)
    bill_number = bill_no_match.group(1).strip().upper() if bill_no_match else None

    bill_date = _parse_date(text_content)
    amount, has_unclear_total = _parse_amount(text_content)
    category = _parse_category(text_content)

    gst_match = GST_REGEX.search(text_content)
    gst_number = gst_match.group(1).upper() if gst_match else None

    cab_hour = _parse_cab_hour(text_content)
    is_airport_trip = bool(re.search(r"\bairport\b", text_content, re.IGNORECASE))

    nights_match = NIGHTS_REGEX.search(text_content)
    hotel_nights = int(nights_match.group(1)) if nights_match else 1

    train_match = TRAIN_CLASS_REGEX.search(text_content)
    train_class = train_match.group(1).upper() if train_match else None

    llm_data = _llm_extract_fields(text_content, gemini_api_key, gemini_model)
    if llm_data:
        vendor = vendor or llm_data.get("vendor")
        bill_number = bill_number or llm_data.get("bill_number")
        bill_date = bill_date or llm_data.get("bill_date")
        if amount is None and not has_unclear_total and llm_data.get("amount") is not None:
            amount = float(llm_data["amount"])
        gst_number = gst_number or llm_data.get("gst_number")

    missing_fields = [
        name
        for name, val in (
            ("vendor", vendor),
            ("bill_number", bill_number),
            ("bill_date", bill_date),
            ("amount", amount),
        )
        if val is None
    ]

    return {
        "vendor": vendor,
        "bill_number": bill_number,
        "bill_date": bill_date,
        "amount": amount,
        "category": category,
        "gst_number": gst_number,
        "cab_hour": cab_hour,
        "is_airport_trip": is_airport_trip,
        "hotel_nights": hotel_nights,
        "train_class": train_class,
        "has_unclear_total": has_unclear_total,
        "missing_fields": missing_fields,
        "extraction_source": "llm+regex" if llm_data else "regex",
    }
