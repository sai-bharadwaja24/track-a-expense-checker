"""Unit tests for Level 1 bill text and PDF extraction."""

from __future__ import annotations

from pathlib import Path

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from src.core.extractor import extract_bill_fields


def test_extract_clean_meal_bill() -> None:
    """Extract vendor, bill number, ISO date, amount, category, and GSTIN."""
    bill = (
        "Vendor: Spice Garden\n"
        "Bill No: INV-88412\n"
        "Date: 14/04/2026\n"
        "Category: meal\n"
        "GSTIN: 29ABCDE1234F1ZW\n"
        "Total Amount: INR 620.50\n"
    )
    parsed = extract_bill_fields(bill_text=bill)
    assert parsed["vendor"] == "Spice Garden"
    assert parsed["bill_number"] == "INV-88412"
    assert parsed["bill_date"] == "2026-04-14"
    assert parsed["amount"] == 620.50
    assert parsed["category"] == "meal"
    assert parsed["gst_number"] == "29ABCDE1234F1ZW"
    assert parsed["gst_valid"] is True
    assert parsed["missing_fields"] == []
    assert parsed["has_unclear_total"] is False


def test_extract_unclear_total_and_missing_bill_no() -> None:
    """Flag smudged/unclear totals and missing bill numbers safely."""
    bill = (
        "Vendor: Cafe Aroma\n"
        "Date: 2026-04-15\n"
        "Category: meal\n"
        "Total Amount: ???\n"
    )
    parsed = extract_bill_fields(bill_text=bill)
    assert parsed["has_unclear_total"] is True
    assert "bill_number" in parsed["missing_fields"]
    assert "amount" in parsed["missing_fields"]


def test_extract_pdf_bill(tmp_path: Path) -> None:
    """Parse structured fields directly from a generated PDF receipt."""
    pdf_file = tmp_path / "sample_bill.pdf"
    c = canvas.Canvas(str(pdf_file), pagesize=letter)
    c.drawString(54, 720, "Vendor: QuickRide Cabs")
    c.drawString(54, 700, "Bill No: CAB-7721")
    c.drawString(54, 680, "Date: 2026-04-16")
    c.drawString(54, 660, "Category: cab")
    c.drawString(54, 640, "Route: Office to Airport Terminal 1")
    c.drawString(54, 620, "Total Amount: INR 480.00")
    c.save()

    parsed = extract_bill_fields(pdf_path=pdf_file)
    assert parsed["vendor"] == "QuickRide Cabs"
    assert parsed["bill_number"] == "CAB-7721"
    assert parsed["category"] == "cab"
    assert parsed["is_airport_trip"] is True
    assert parsed["amount"] == 480.0


def test_subtotal_not_confused_with_total_amount() -> None:
    """Subtotal above Total Amount must parse the final total, not the subtotal."""
    bill = (
        "Vendor: Spice Garden\n"
        "Bill No: 42\n"
        "Date: 2026-04-15\n"
        "Category: meal\n"
        "GSTIN: 29ABCDE1234F1ZW\n"
        "Subtotal: 700.00\n"
        "CGST: 122.50\n"
        "SGST: 122.50\n"
        "Total Amount: 945.00\n"
    )
    parsed = extract_bill_fields(bill_text=bill)
    assert parsed["bill_number"] == "42"
    assert parsed["amount"] == 945.0
    assert parsed["gst_valid"] is True
    assert parsed["missing_fields"] == []


def test_chocolate_room_not_classified_as_cab() -> None:
    """Word-boundary matching prevents 'Chocolate Room' from matching 'ola' as a cab."""
    bill = (
        "Chocolate Room\n"
        "Bill No: 9\n"
        "Date: 2026-04-15\n"
        "Total Amount: INR 320.00\n"
    )
    parsed = extract_bill_fields(bill_text=bill)
    assert parsed["bill_number"] == "9"
    assert parsed["category"] != "cab"
    assert "category" in parsed["missing_fields"]


def test_gstin_checksum_and_negative_amount_and_invalid_date() -> None:
    """Validate GSTIN checksum, negative amounts, and malformed calendar dates."""
    from src.core.extractor import validate_gstin

    assert validate_gstin("29ABCDE1234F1ZW") == (True, None)
    assert validate_gstin("29ABCDE1234F1Z0")[0] is False
    assert validate_gstin("98ABCDE1234F1Z5")[0] is False
    assert validate_gstin("BADGST")[0] is False

    bad_bill = (
        "Vendor: Cafe Aroma\n"
        "Bill No: NEG-1\n"
        "Date: 2026-02-30\n"
        "Category: meal\n"
        "GSTIN: 29ABCDE1234F1Z0\n"
        "Total Amount: -450.00\n"
    )
    parsed = extract_bill_fields(bill_text=bad_bill)
    assert parsed["has_invalid_amount"] is True
    assert parsed["amount"] is None
    assert parsed["has_invalid_date"] is True
    assert parsed["bill_date"] is None
    assert parsed["gst_valid"] is False
    assert parsed["gst_error"] is not None


def _create_image_only_pdf(pdf_path: Path) -> None:
    """Create a real image-only PDF with zero digital text layer."""
    import io
    import pymupdf
    from PIL import Image

    img = Image.new("RGB", (400, 200), color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=200)
    page.insert_image(page.rect, stream=buf.getvalue())
    doc.save(str(pdf_path))
    doc.close()


def test_scanned_pdf_graceful_fallback_without_tesseract(tmp_path: Path, monkeypatch) -> None:
    """Image-only PDF degrades gracefully to needs_more_info when tesseract is absent."""
    from src.core.config import load_settings
    from src.core.db import build_engine, init_schema, upsert_policy_rules
    from src.core.decision_engine import evaluate_claim
    from src.core.policy_rag import PolicyRetriever, load_policy_rules

    pdf_file = tmp_path / "scanned_no_ocr.pdf"
    _create_image_only_pdf(pdf_file)
    monkeypatch.setattr("src.core.extractor.shutil.which", lambda _: None)

    parsed = extract_bill_fields(pdf_path=pdf_file)
    assert parsed["ocr_attempted"] is True
    assert parsed["ocr_succeeded"] is False
    assert parsed["ocr_error"] is not None
    assert "vendor" in parsed["missing_fields"]

    db_url = f"sqlite:///{(tmp_path / 'ocr_fallback.db').as_posix()}"
    settings = load_settings(database_url_override=db_url)
    engine = build_engine(settings.database_url)
    init_schema(engine)
    rules = load_policy_rules()
    upsert_policy_rules(engine, rules)

    res = evaluate_claim(
        claim={
            "claim_id": "CLM-SCAN-FAIL",
            "employee_id": "EMP-SCAN",
            "employee_grade": "L2",
            "trip_purpose": "Meal",
            "travel_start": "2026-04-15",
            "travel_end": "2026-04-15",
            "prior_approval": False,
            "manager_note": None,
            "bill_text": "",
            "pdf_path": str(pdf_file),
        },
        engine=engine,
        settings=settings,
        retriever=PolicyRetriever(rules),
    )
    assert res["decision"] == "needs_more_info"
    assert res["rule_number"] == "R5"


def test_scanned_pdf_ocr_callable_extracts_and_approves(tmp_path: Path) -> None:
    """Image-only PDF parsed via OCR callback extracts bill fields and approves cleanly."""
    from src.core.config import load_settings
    from src.core.db import build_engine, init_schema, upsert_policy_rules
    from src.core.decision_engine import evaluate_claim
    from src.core.policy_rag import PolicyRetriever, load_policy_rules

    pdf_file = tmp_path / "scanned_ok.pdf"
    _create_image_only_pdf(pdf_file)

    def _fake_ocr(png_bytes: bytes) -> str:
        assert png_bytes.startswith(b"\x89PNG")
        return (
            "Vendor: Spice Garden\n"
            "Bill No: OCR-101\n"
            "Date: 2026-04-15\n"
            "Category: meal\n"
            "GSTIN: 29ABCDE1234F1ZW\n"
            "Total Amount: INR 540.00\n"
        )

    parsed = extract_bill_fields(pdf_path=pdf_file, ocr_callable=_fake_ocr)
    assert parsed["ocr_attempted"] is True
    assert parsed["ocr_succeeded"] is True
    assert parsed["extraction_source"] == "ocr+regex"
    assert parsed["amount"] == 540.0

    db_url = f"sqlite:///{(tmp_path / 'ocr_ok.db').as_posix()}"
    settings = load_settings(database_url_override=db_url)
    engine = build_engine(settings.database_url)
    init_schema(engine)
    rules = load_policy_rules()
    upsert_policy_rules(engine, rules)

    res = evaluate_claim(
        claim={
            "claim_id": "CLM-SCAN-OK",
            "employee_id": "EMP-SCAN-2",
            "employee_grade": "L2",
            "trip_purpose": "Meal",
            "travel_start": "2026-04-15",
            "travel_end": "2026-04-15",
            "prior_approval": False,
            "manager_note": None,
            "bill_text": "",
            "pdf_path": str(pdf_file),
        },
        engine=engine,
        settings=settings,
        retriever=PolicyRetriever(rules),
        ocr_callable=_fake_ocr,
    )
    assert res["decision"] == "approve"
    assert res["rule_number"] == "R10"


def test_mixed_digital_and_scanned_pdf(tmp_path: Path) -> None:
    """Mixed PDF: Page 1 digital text + Page 2 scanned image combined in exact order."""
    import io
    import pymupdf
    from PIL import Image
    from src.core.extractor import extract_text_from_pdf_with_meta

    pdf_file = tmp_path / "mixed_receipt.pdf"
    img = Image.new("RGB", (400, 200), color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")

    doc = pymupdf.open()
    p1 = doc.new_page(width=400, height=300)
    p1.insert_text((40, 60), "Vendor: Spice Garden\nBill No: MIX-42\nDate: 2026-04-15\nCategory: meal")
    p2 = doc.new_page(width=400, height=200)
    p2.insert_image(p2.rect, stream=buf.getvalue())
    doc.save(str(pdf_file))
    doc.close()

    ocr_calls = 0

    def _page2_ocr(_png: bytes) -> str:
        nonlocal ocr_calls
        ocr_calls += 1
        return "GSTIN: 29ABCDE1234F1ZW\nTotal Amount: INR 620.00"

    meta = extract_text_from_pdf_with_meta(pdf_file, ocr_callable=_page2_ocr)
    assert ocr_calls == 1
    assert meta["digital_pages"] == 1
    assert meta["ocr_pages_attempted"] == 1
    assert meta["ocr_pages_succeeded"] == 1
    assert meta["text"].index("Vendor: Spice Garden") < meta["text"].index("Total Amount: INR 620.00")

    parsed = extract_bill_fields(pdf_path=pdf_file, ocr_callable=_page2_ocr)
    assert parsed["vendor"] == "Spice Garden"
    assert parsed["bill_number"] == "MIX-42"
    assert parsed["amount"] == 620.0
    assert parsed["gst_valid"] is True
    assert parsed["digital_pages"] == 1
    assert parsed["ocr_pages_succeeded"] == 1


def test_real_tesseract_ocr_integration(tmp_path: Path) -> None:
    """Integration test running real Tesseract OCR on an image-only receipt PDF."""
    import io
    import shutil
    import pymupdf
    from PIL import Image, ImageDraw, ImageFont
    import pytest

    if shutil.which("tesseract") is None:
        pytest.skip("tesseract binary not installed on host")

    pdf_file = tmp_path / "real_tesseract_receipt.pdf"
    img = Image.new("RGB", (900, 420), color="white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=24)
    lines = [
        "Vendor: Spice Garden",
        "Bill No: TESS-77",
        "Date: 2026-04-15",
        "Category: meal",
        "Total Amount: INR 480.00",
    ]
    y = 30
    for line in lines:
        draw.text((30, y), line, fill="black", font=font)
        y += 60

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    doc = pymupdf.open()
    page = doc.new_page(width=900, height=420)
    page.insert_image(page.rect, stream=buf.getvalue())
    doc.save(str(pdf_file))
    doc.close()

    parsed = extract_bill_fields(pdf_path=pdf_file)
    assert parsed["ocr_attempted"] is True
    assert parsed["ocr_succeeded"] is True
    assert parsed["vendor"] == "Spice Garden"
    assert parsed["bill_number"] == "TESS-77"
    assert parsed["bill_date"] == "2026-04-15"
    assert parsed["amount"] == 480.0

