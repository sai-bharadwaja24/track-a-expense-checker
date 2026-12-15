"""Level 1 Extractor: parse raw bill text or PDFs into structured claim JSON."""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import pymupdf
import requests

logger = logging.getLogger(__name__)

GST_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
VALID_GST_STATE_CODES = {f"{i:02d}" for i in range(1, 39)} | {"97", "99"}
GST_STRUCTURE_REGEX = re.compile(r"^(\d{2})([A-Z]{5}\d{4}[A-Z])([1-9A-Z])Z([0-9A-Z])$")
GST_LINE_REGEX = re.compile(
    r"(?:\bgstin\b|\bgst[ \t]*(?:no|number|#)\b)[ \t]*[:#-]?[ \t]*([A-Z0-9-]{3,25})",
    re.IGNORECASE,
)
GST_INLINE_REGEX = re.compile(r"\b(\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z])\b", re.IGNORECASE)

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
VENDOR_REGEX = re.compile(
    r"(?:vendor|merchant|restaurant|hotel|operator|provider)[ \t]*[:\-][ \t]*(.+)",
    re.IGNORECASE,
)

SUBTOTAL_OR_TAX_REGEX = re.compile(
    r"\b(?:sub[\s-]?total|cgst|sgst|igst|gst\s*@|tax|discount|tip)\b",
    re.IGNORECASE,
)
FINAL_TOTAL_LINE_REGEX = re.compile(
    r"\b(?:grand\s+total|net\s+payable|total\s+payable|total\s+amount|net\s+amount|amount\s+payable|total\s+fare|total\s+bill|total)\b"
    r"[ \t]*[:\-]?[ \t]*(?:rs\.?|inr|₹)?[ \t]*(-?[\d,]+(?:\.\d{1,2})?|\?{2,}|n/?a|unclear)",
    re.IGNORECASE,
)
AMOUNT_FALLBACK_LINE_REGEX = re.compile(
    r"\b(?:bill\s+amount|amount)\b"
    r"[ \t]*[:\-]?[ \t]*(?:rs\.?|inr|₹)?[ \t]*(-?[\d,]+(?:\.\d{1,2})?|\?{2,}|n/?a|unclear)",
    re.IGNORECASE,
)
CURRENCY_FALLBACK_REGEX = re.compile(r"(?:rs\.?|inr|₹)\s*(-?[\d,]+(?:\.\d{1,2})?)", re.IGNORECASE)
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


def compute_gstin_check_digit(prefix14: str) -> str:
    """Compute the official mod-36 GSTIN check character for a 14-character prefix."""
    upper = prefix14.strip().upper()
    if len(upper) != 14 or any(ch not in GST_ALPHABET for ch in upper):
        raise ValueError(f"Invalid 14-character GSTIN prefix: {prefix14!r}")
    total = 0
    for idx, ch in enumerate(upper):
        factor = 1 if idx % 2 == 0 else 2
        quotient, remainder = divmod(GST_ALPHABET.index(ch) * factor, 36)
        total += quotient + remainder
    check_code = (36 - (total % 36)) % 36
    return GST_ALPHABET[check_code]


def validate_gstin(gstin: str | None) -> tuple[bool, str | None]:
    """Validate Indian GSTIN 15-char structure, state code, and mod-36 checksum."""
    if not gstin:
        return False, "missing GSTIN"
    candidate = gstin.strip().upper()
    match = GST_STRUCTURE_REGEX.match(candidate)
    if not match:
        return False, f"invalid GSTIN structure ({candidate})"
    state_code = match.group(1)
    if state_code not in VALID_GST_STATE_CODES:
        return False, f"invalid GSTIN state code ({state_code})"
    expected_check = compute_gstin_check_digit(candidate[:14])
    if candidate[14] != expected_check:
        return False, f"invalid GSTIN checksum (expected {expected_check}, got {candidate[14]})"
    return True, None


def _run_tesseract_on_png(png_bytes: bytes) -> str:
    """Run local tesseract binary on PNG bytes via stdin/stdout."""
    proc = subprocess.run(
        ["tesseract", "stdin", "stdout", "--psm", "6"],
        input=png_bytes,
        capture_output=True,
        timeout=15,
        check=True,
    )
    return proc.stdout.decode("utf-8", errors="replace").strip()


def extract_text_from_pdf_with_meta(
    pdf_path: str | Path,
    ocr_callable: Callable[[bytes], str] | None = None,
) -> dict[str, Any]:
    """Inspect each PDF page individually: extract digital text or run OCR on image-only pages."""
    path = Path(pdf_path)
    if not path.exists():
        raise FileNotFoundError(f"Bill PDF not found: {path}")

    page_texts: list[str] = []
    digital_pages = 0
    ocr_pages_attempted = 0
    ocr_pages_succeeded = 0
    ocr_errors: list[str] = []

    with pymupdf.open(path) as doc:
        for page_idx, page in enumerate(doc, start=1):
            page_digital = page.get_text("text").strip()
            if len(page_digital) >= 10:
                digital_pages += 1
                page_texts.append(page_digital)
                continue

            ocr_pages_attempted += 1
            if ocr_callable is None and shutil.which("tesseract") is None:
                msg = f"Page {page_idx}: scanned PDF page detected, but tesseract OCR binary is unavailable."
                logger.warning(msg)
                ocr_errors.append(msg)
                continue

            ocr_fn = ocr_callable or _run_tesseract_on_png
            try:
                pix = page.get_pixmap(dpi=200)
                ocr_chunk = (ocr_fn(pix.tobytes("png")) or "").strip()
                if ocr_chunk:
                    ocr_pages_succeeded += 1
                    page_texts.append(ocr_chunk)
                else:
                    ocr_errors.append(f"Page {page_idx}: OCR produced empty text.")
            except Exception as exc:
                msg = f"Page {page_idx}: PDF OCR fallback failed ({exc})"
                logger.warning(msg)
                ocr_errors.append(msg)

    combined = "\n".join(page_texts).strip()
    return {
        "text": combined,
        "digital_pages": digital_pages,
        "ocr_attempted": ocr_pages_attempted > 0,
        "ocr_succeeded": ocr_pages_succeeded > 0,
        "ocr_pages_attempted": ocr_pages_attempted,
        "ocr_pages_succeeded": ocr_pages_succeeded,
        "ocr_error": "; ".join(ocr_errors) if ocr_errors else None,
    }


def extract_text_from_pdf(
    pdf_path: str | Path,
    ocr_callable: Callable[[bytes], str] | None = None,
) -> str:
    """Extract plain text from a PDF expense bill using PyMuPDF with OCR fallback."""
    return extract_text_from_pdf_with_meta(pdf_path, ocr_callable=ocr_callable)["text"]


def _parse_date(text: str) -> tuple[str | None, bool]:
    """Extract ISO YYYY-MM-DD date and detect malformed calendar dates."""
    saw_candidate = False
    for pattern, fmt in DATE_PATTERNS:
        for match in pattern.finditer(text):
            saw_candidate = True
            raw = match.group(1).strip()
            try:
                return datetime.strptime(raw, fmt).strftime("%Y-%m-%d"), False
            except ValueError:
                continue
    return None, saw_candidate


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


def _token_to_amount(token: str) -> tuple[float | None, bool, bool]:
    """Convert extracted token to (amount, has_unclear_total, has_invalid_amount)."""
    cleaned = token.strip().lower()
    if "?" in cleaned or cleaned in ("na", "n/a", "unclear"):
        return None, True, False
    try:
        val = float(cleaned.replace(",", ""))
    except ValueError:
        return None, True, False
    if val < 0:
        return None, False, True
    return val, False, False


def _parse_amount(text: str) -> tuple[float | None, bool, bool]:
    """Parse final bill total, ignoring subtotals/taxes, and flag unclear or negative amounts."""
    low = text.lower()
    if any(marker in low for marker in ("total unclear", "illegible", "smudged", "amount: ???", "total: ???", "approx")):
        return None, True, False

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

    amounts: list[float] = []
    for m in CURRENCY_FALLBACK_REGEX.finditer(text):
        try:
            val = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        if val < 0:
            return None, False, True
        amounts.append(val)
    if len(amounts) == 1:
        return amounts[0], False, False
    if len(amounts) > 1:
        return None, True, False
    return None, False, False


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
    ocr_callable: Callable[[bytes], str] | None = None,
) -> dict[str, Any]:
    """Extract normalized claim bill fields from text or PDF with strict validation tracking."""
    text_content = (bill_text or "").strip()
    ocr_meta = {
        "digital_pages": 0,
        "ocr_attempted": False,
        "ocr_succeeded": False,
        "ocr_pages_attempted": 0,
        "ocr_pages_succeeded": 0,
        "ocr_error": None,
    }
    if not text_content and pdf_path:
        pdf_res = extract_text_from_pdf_with_meta(pdf_path, ocr_callable=ocr_callable)
        text_content = pdf_res["text"]
        ocr_meta = {
            "digital_pages": pdf_res["digital_pages"],
            "ocr_attempted": pdf_res["ocr_attempted"],
            "ocr_succeeded": pdf_res["ocr_succeeded"],
            "ocr_pages_attempted": pdf_res["ocr_pages_attempted"],
            "ocr_pages_succeeded": pdf_res["ocr_pages_succeeded"],
            "ocr_error": pdf_res["ocr_error"],
        }

    vendor_match = VENDOR_REGEX.search(text_content)
    vendor = vendor_match.group(1).strip() if vendor_match else None
    if not vendor and text_content:
        first_line = text_content.splitlines()[0].strip()
        if first_line and not first_line.lower().startswith(("bill", "invoice", "date", "amount", "subtotal")):
            vendor = first_line[:120]

    bill_no_match = BILL_NO_REGEX.search(text_content)
    bill_number = bill_no_match.group(1).strip().upper() if bill_no_match else None

    bill_date, has_invalid_date = _parse_date(text_content)
    amount, has_unclear_total, has_invalid_amount = _parse_amount(text_content)
    category = _parse_category(text_content)

    # Extract explicit GSTIN line or inline GSTIN candidate and validate checksum
    gst_raw: str | None = None
    gst_line_match = GST_LINE_REGEX.search(text_content)
    if gst_line_match:
        gst_raw = gst_line_match.group(1).strip().upper()
    else:
        gst_inline_match = GST_INLINE_REGEX.search(text_content)
        if gst_inline_match:
            gst_raw = gst_inline_match.group(1).strip().upper()

    gst_valid = False
    gst_error: str | None = None
    gst_number: str | None = None
    if gst_raw:
        gst_valid, gst_error = validate_gstin(gst_raw)
        if gst_valid:
            gst_number = gst_raw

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
        if bill_date is None and not has_invalid_date and llm_data.get("bill_date"):
            try:
                bill_date = datetime.strptime(str(llm_data["bill_date"]), "%Y-%m-%d").strftime("%Y-%m-%d")
            except ValueError:
                has_invalid_date = True
        if amount is None and not has_unclear_total and not has_invalid_amount and llm_data.get("amount") is not None:
            cand_amt = float(llm_data["amount"])
            if cand_amt < 0:
                has_invalid_amount = True
            else:
                amount = cand_amt
        if not gst_raw and llm_data.get("gst_number"):
            gst_raw = str(llm_data["gst_number"]).strip().upper()
            gst_valid, gst_error = validate_gstin(gst_raw)
            if gst_valid:
                gst_number = gst_raw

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
    if category == "other":
        missing_fields.append("category")

    if ocr_meta["ocr_succeeded"]:
        src_label = "ocr+llm+regex" if llm_data else "ocr+regex"
    else:
        src_label = "llm+regex" if llm_data else "regex"

    return {
        "vendor": vendor,
        "bill_number": bill_number,
        "bill_date": bill_date,
        "amount": amount,
        "category": category,
        "gst_number": gst_number,
        "gst_raw": gst_raw,
        "gst_valid": gst_valid,
        "gst_error": gst_error,
        "cab_hour": cab_hour,
        "is_airport_trip": is_airport_trip,
        "hotel_nights": hotel_nights,
        "train_class": train_class,
        "has_unclear_total": has_unclear_total,
        "has_invalid_amount": has_invalid_amount,
        "has_invalid_date": has_invalid_date,
        "missing_fields": missing_fields,
        "digital_pages": ocr_meta["digital_pages"],
        "ocr_attempted": ocr_meta["ocr_attempted"],
        "ocr_succeeded": ocr_meta["ocr_succeeded"],
        "ocr_pages_attempted": ocr_meta["ocr_pages_attempted"],
        "ocr_pages_succeeded": ocr_meta["ocr_pages_succeeded"],
        "ocr_error": ocr_meta["ocr_error"],
        "extraction_source": src_label,
    }
