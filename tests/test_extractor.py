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

