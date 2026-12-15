"""Seeded synthetic generator for development claims (text + PDFs) and 50k history rows."""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from datetime import date, timedelta
from pathlib import Path

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.core.db import normalize_vendor
from src.core.extractor import compute_gstin_check_digit

SEED = 42
DATA_DIR = PROJECT_ROOT / "data" / "generated"
PDF_DIR = DATA_DIR / "pdfs"

VENDORS = {
    "meal": ["Spice Garden", "Dakshin Bistro", "Cafe Aroma", "Tandoor Express", "Urban Thali"],
    "cab": ["QuickRide Cabs", "MetroCab India", "CityLink Taxi", "FastTrack Rides"],
    "hotel": ["Grand Residency", "Comfort Inn Suites", "TechPark Hotel", "Harbor View Inn"],
    "train": ["IRCTC RailConnect", "Indian Railways E-Ticket"],
}
GRADES = ["L1", "L2", "L3", "L4", "M1", "M2"]
GSTS = [
    p + compute_gstin_check_digit(p)
    for p in ("29ABCDE1234F1Z", "33FGHIJ5678K1Z", "27LMNOP9012Q1Z", "07QRSTU3456V1Z")
]
WEEKDAYS_2026 = [
    date(2026, 4, 6) + timedelta(days=i)
    for i in range(60)
    if (date(2026, 4, 6) + timedelta(days=i)).weekday() < 5
]
WEEKENDS_2026 = [
    date(2026, 4, 6) + timedelta(days=i)
    for i in range(60)
    if (date(2026, 4, 6) + timedelta(days=i)).weekday() >= 5
]


def _write_pdf_bill(pdf_path: Path, lines: list[str]) -> None:
    """Render a clean synthetic PDF receipt for PyMuPDF extraction testing."""
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(pdf_path), pagesize=letter)
    y = 740
    c.setFont("Helvetica", 11)
    for line in lines:
        c.drawString(54, y, line)
        y -= 18
    c.save()


def generate_history_csv(output_csv: Path, num_rows: int = 50000, seed: int = SEED) -> list[dict[str, str]]:
    """Generate 50,000 synthetic historical claims and return sample rows for duplicate testing."""
    rng = random.Random(seed)
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    base_date = date(2026, 1, 1)
    categories = ["meal", "cab", "hotel", "train"]
    sample_records: list[dict[str, str]] = []

    with output_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["employee_id", "claim_date", "vendor", "vendor_norm", "bill_number", "amount", "category"])
        for idx in range(num_rows):
            emp_id = f"EMP-{rng.randint(1, 500):04d}"
            c_date = (base_date + timedelta(days=rng.randint(0, 120))).isoformat()
            cat = rng.choice(categories)
            vendor = rng.choice(VENDORS[cat])
            bill_no = f"HIST-{100000 + idx}"
            if cat == "meal":
                amt = round(rng.uniform(180, 750), 2)
            elif cat == "cab":
                amt = round(rng.uniform(220, 1200), 2)
            elif cat == "hotel":
                amt = round(rng.uniform(2200, 5500), 2)
            else:
                amt = round(rng.uniform(450, 2800), 2)

            row = [emp_id, c_date, vendor, normalize_vendor(vendor), bill_no, f"{amt:.2f}", cat]
            writer.writerow(row)
            if idx < 15:
                sample_records.append(
                    {
                        "employee_id": emp_id,
                        "claim_date": c_date,
                        "vendor": vendor,
                        "bill_number": bill_no,
                        "amount": f"{amt:.2f}",
                        "category": cat,
                    }
                )
    return sample_records


def _build_bill_text(
    vendor: str | None,
    bill_no: str | None,
    bill_date: str | None,
    amount_str: str | None,
    category: str,
    gst: str | None = None,
    extra_lines: list[str] | None = None,
) -> str:
    """Format a synthetic bill document with optional messy/missing fields."""
    lines = []
    if vendor:
        lines.append(f"Vendor: {vendor}")
    if bill_no:
        lines.append(f"Bill No: {bill_no}")
    if bill_date:
        lines.append(f"Date: {bill_date}")
    lines.append(f"Category: {category}")
    if gst:
        lines.append(f"GSTIN: {gst}")
    if extra_lines:
        lines.extend(extra_lines)
    if amount_str is not None:
        lines.append(f"Total Amount: {amount_str}")
    return "\n".join(lines)


def generate_claims(
    history_samples: list[dict[str, str]],
    total_claims: int = 110,
    seed: int = SEED,
    id_prefix: str = "CLM",
    pdf_dir: Path | None = None,
) -> list[dict]:
    """Generate realistic messy synthetic claims spanning all policy rules R1-R10."""
    rng = random.Random(seed + 1)
    claims: list[dict] = []
    target_pdf_dir = pdf_dir or PDF_DIR
    target_pdf_dir.mkdir(parents=True, exist_ok=True)

    scenarios = (
        ["approve_meal"] * 14
        + ["approve_cab_night"] * 9
        + ["approve_cab_airport"] * 7
        + ["approve_hotel"] * 7
        + ["approve_train"] * 9
        + ["reject_meal_single"] * 7
        + ["reject_meal_cross_claim"] * 7
        + ["reject_cab_daytime"] * 7
        + ["reject_hotel_no_approval"] * 7
        + ["reject_train_grade"] * 6
        + ["reject_duplicate_history"] * 6
        + ["reject_out_of_window"] * 5
        + ["needs_info_missing_field"] * 4
        + ["needs_info_unclear_total"] * 4
        + ["needs_info_missing_gst"] * 4
        + ["needs_info_invalid_gst"] * 3
        + ["needs_info_missing_train_class"] * 3
        + ["needs_info_weekend_no_note"] * 4
    )
    rng.shuffle(scenarios)
    scenarios = scenarios[:total_claims]

    cross_claim_counter = 0

    for i, scenario in enumerate(scenarios, start=1):
        claim_id = f"{id_prefix}-{i:04d}"
        emp_id = f"EMP-{id_prefix}-{i:04d}"
        grade = rng.choice(GRADES)
        trip_day = rng.choice(WEEKDAYS_2026)
        travel_start = (trip_day - timedelta(days=1)).isoformat()
        travel_end = (trip_day + timedelta(days=1)).isoformat()
        bill_date = trip_day.isoformat()
        prior_approval = False
        manager_note = None
        gst: str | None = rng.choice(GSTS)
        bill_no: str | None = f"INV-{id_prefix}-{20000 + i}"
        extra: list[str] = []

        if scenario == "approve_meal":
            cat = "meal"
            vendor = rng.choice(VENDORS["meal"])
            amt: float | None = round(rng.uniform(220, 480), 2)
            expected = ("approve", "R10")
        elif scenario == "approve_cab_night":
            cat = "cab"
            vendor = rng.choice(VENDORS["cab"])
            amt = round(rng.uniform(260, 490), 2)
            extra = [f"Pickup Time: {rng.choice(['21:30', '22:45', '23:15', '01:10'])}"]
            expected = ("approve", "R10")
        elif scenario == "approve_cab_airport":
            cat = "cab"
            vendor = rng.choice(VENDORS["cab"])
            amt = round(rng.uniform(550, 950), 2)
            extra = ["Route: Office to Airport Terminal 2", "Pickup Time: 14:20"]
            expected = ("approve", "R10")
        elif scenario == "approve_hotel":
            cat = "hotel"
            vendor = rng.choice(VENDORS["hotel"])
            nights = rng.choice([1, 2])
            amt = round(nights * rng.uniform(2600, 3800), 2)
            extra = [f"Stay: {nights} nights"]
            expected = ("approve", "R10")
        elif scenario == "approve_train":
            cat = "train"
            vendor = rng.choice(VENDORS["train"])
            t_class = "3AC" if grade in ("L1", "L2") else ("2AC" if grade in ("L3", "L4") else "1AC")
            amt = round(rng.uniform(650, 2200), 2)
            extra = [f"Class: {t_class}"]
            gst = None
            expected = ("approve", "R10")
        elif scenario == "reject_meal_single":
            cat = "meal"
            vendor = rng.choice(VENDORS["meal"])
            amt = round(rng.uniform(860, 1450), 2)
            expected = ("reject", "R1")
        elif scenario == "reject_meal_cross_claim":
            cross_claim_counter += 1
            cat = "meal"
            vendor = rng.choice(VENDORS["meal"])
            emp_id = f"EMP-CROSS-{cross_claim_counter:02d}"
            fixed_day = WEEKDAYS_2026[cross_claim_counter % len(WEEKDAYS_2026)]
            travel_start = (fixed_day - timedelta(days=1)).isoformat()
            travel_end = (fixed_day + timedelta(days=1)).isoformat()
            bill_date = fixed_day.isoformat()
            amt = 460.00
            extra = ["Meal Type: Dinner"]
            expected = ("reject", "R1")
        elif scenario == "reject_cab_daytime":
            cat = "cab"
            vendor = rng.choice(VENDORS["cab"])
            amt = round(rng.uniform(240, 480), 2)
            extra = [f"Pickup Time: {rng.choice(['10:15', '13:40', '16:05'])}", "Route: Hotel to Client Office"]
            expected = ("reject", "R2")
        elif scenario == "reject_hotel_no_approval":
            cat = "hotel"
            vendor = rng.choice(VENDORS["hotel"])
            amt = round(rng.uniform(4600, 7200), 2)
            extra = ["Stay: 1 night"]
            prior_approval = False
            expected = ("reject", "R3")
        elif scenario == "reject_train_grade":
            cat = "train"
            vendor = rng.choice(VENDORS["train"])
            grade = "L1"
            amt = 2400.00
            extra = ["Class: 1AC"]
            gst = None
            expected = ("reject", "R4")
        elif scenario == "reject_duplicate_history":
            sample = history_samples[i % len(history_samples)]
            cat = sample["category"]
            vendor = sample["vendor"]
            bill_no = sample["bill_number"]
            bill_date = sample["claim_date"]
            dt = date.fromisoformat(bill_date)
            travel_start = (dt - timedelta(days=1)).isoformat()
            travel_end = (dt + timedelta(days=1)).isoformat()
            amt = float(sample["amount"])
            emp_id = sample["employee_id"]
            expected = ("reject", "R7")
        elif scenario == "reject_out_of_window":
            cat = "meal"
            vendor = rng.choice(VENDORS["meal"])
            amt = 420.00
            bill_date = (trip_day + timedelta(days=5)).isoformat()
            expected = ("reject", "R8")
        elif scenario == "needs_info_missing_field":
            cat = "meal"
            vendor = rng.choice(VENDORS["meal"])
            bill_no = None
            amt = 390.00
            expected = ("needs_more_info", "R5")
        elif scenario == "needs_info_unclear_total":
            cat = "meal"
            vendor = rng.choice(VENDORS["meal"])
            amt = None
            expected = ("needs_more_info", "R5")
        elif scenario == "needs_info_missing_gst":
            cat = "meal"
            vendor = rng.choice(VENDORS["meal"])
            amt = 650.00
            gst = None
            expected = ("needs_more_info", "R6")
        elif scenario == "needs_info_invalid_gst":
            cat = "meal"
            vendor = rng.choice(VENDORS["meal"])
            amt = 640.00
            gst = "29ABCDE1234F1Z0"  # Deliberately invalid check digit
            expected = ("needs_more_info", "R6")
        elif scenario == "needs_info_missing_train_class":
            cat = "train"
            vendor = rng.choice(VENDORS["train"])
            amt = 1150.00
            gst = None
            expected = ("needs_more_info", "R4")
        elif scenario == "needs_info_weekend_no_note":
            cat = "meal"
            vendor = rng.choice(VENDORS["meal"])
            wk_day = rng.choice(WEEKENDS_2026)
            travel_start = (wk_day - timedelta(days=1)).isoformat()
            travel_end = (wk_day + timedelta(days=1)).isoformat()
            bill_date = wk_day.isoformat()
            amt = 450.00
            manager_note = None
            expected = ("needs_more_info", "R9")
        else:
            raise ValueError(f"Unknown scenario: {scenario}")

        amount_str = "???" if amt is None else f"INR {amt:.2f}"
        bill_text = _build_bill_text(vendor, bill_no, bill_date, amount_str, cat, gst, extra)

        pdf_rel = None
        if i % 5 == 0:
            pdf_file = target_pdf_dir / f"{claim_id}.pdf"
            _write_pdf_bill(pdf_file, bill_text.splitlines())
            try:
                pdf_rel = pdf_file.relative_to(PROJECT_ROOT).as_posix()
            except ValueError:
                pdf_rel = pdf_file.as_posix()

        claims.append(
            {
                "claim_id": claim_id,
                "employee_id": emp_id,
                "employee_grade": grade,
                "trip_purpose": "Client delivery & technical review",
                "travel_start": travel_start,
                "travel_end": travel_end,
                "prior_approval": prior_approval,
                "manager_note": manager_note,
                "bill_text": "" if pdf_rel else bill_text,
                "pdf_path": pdf_rel,
                "scenario": scenario,
                "expected_decision": expected[0],
                "expected_rule": expected[1],
            }
        )
    return claims


def generate_handwritten_messy_bills() -> list[dict]:
    """Create 10 hand-written messy bills (including unstructured prose) for honest stress-testing."""
    return [
        {
            "claim_id": "HW-001",
            "employee_id": "EMP-HW-01",
            "employee_grade": "L2",
            "trip_purpose": "Client dinner",
            "travel_start": "2026-04-14",
            "travel_end": "2026-04-16",
            "prior_approval": False,
            "manager_note": None,
            "bill_text": (
                f"Spice Garden\nBill No: 42\nDate: 15/04/2026\n"
                f"Category: meal\nGSTIN: {GSTS[0]}\n"
                "Subtotal: 700.00\nCGST: 122.50\nSGST: 122.50\nTotal Amount: 945.00"
            ),
            "pdf_path": None,
            "scenario": "hw_subtotal_vs_total_meal_cap",
            "expected_decision": "reject",
            "expected_rule": "R1",
        },
        {
            "claim_id": "HW-002",
            "employee_id": "EMP-HW-02",
            "employee_grade": "L2",
            "trip_purpose": "Snack meeting",
            "travel_start": "2026-04-14",
            "travel_end": "2026-04-16",
            "prior_approval": False,
            "manager_note": None,
            "bill_text": (
                "Chocolate Room Cafe\nReceipt #: 7\nDate: 2026-04-15\n"
                "Total Amount: INR 360.00"
            ),
            "pdf_path": None,
            "scenario": "hw_chocolate_room_short_bill_no",
            "expected_decision": "approve",
            "expected_rule": "R10",
        },
        {
            "claim_id": "HW-003",
            "employee_id": "EMP-HW-03",
            "employee_grade": "L3",
            "trip_purpose": "Airport transfer",
            "travel_start": "2026-04-14",
            "travel_end": "2026-04-16",
            "prior_approval": False,
            "manager_note": None,
            "bill_text": (
                f"Uber India\nInvoice # UBR-99\n15 Apr 2026\n"
                f"Airport Drop T2\nGSTIN: {GSTS[2]}\nTotal Fare: Rs. 680.00"
            ),
            "pdf_path": None,
            "scenario": "hw_airport_cab_prose_date",
            "expected_decision": "approve",
            "expected_rule": "R10",
        },
        {
            "claim_id": "HW-004",
            "employee_id": "EMP-HW-04",
            "employee_grade": "L2",
            "trip_purpose": "Site visit",
            "travel_start": "2026-04-14",
            "travel_end": "2026-04-16",
            "prior_approval": False,
            "manager_note": None,
            "bill_text": (
                f"Hotel Grand Residency\nBill No: GR-12\nDate: 2026-04-15\n"
                f"Stay: 2 nights\nGSTIN: {GSTS[0]}\n"
                "Room Subtotal: 6200\nGrand Total: INR 7000.00"
            ),
            "pdf_path": None,
            "scenario": "hw_two_night_hotel_within_cap",
            "expected_decision": "approve",
            "expected_rule": "R10",
        },
        {
            "claim_id": "HW-005",
            "employee_id": "EMP-HW-05",
            "employee_grade": "L1",
            "trip_purpose": "Outstation travel",
            "travel_start": "2026-04-14",
            "travel_end": "2026-04-16",
            "prior_approval": False,
            "manager_note": None,
            "bill_text": (
                "IRCTC E-Ticket\nPNR: 45129876\nDate: 2026-04-15\n"
                "Class: 2AC\nTotal Fare: INR 1450.00"
            ),
            "pdf_path": None,
            "scenario": "hw_l1_train_grade_violation",
            "expected_decision": "reject",
            "expected_rule": "R4",
        },
        {
            "claim_id": "HW-006",
            "employee_id": "EMP-HW-06",
            "employee_grade": "L2",
            "trip_purpose": "Team lunch",
            "travel_start": "2026-04-14",
            "travel_end": "2026-04-16",
            "prior_approval": False,
            "manager_note": None,
            "bill_text": (
                "Dakshin Bistro\nBill No: DB-77\nDate: 2026-04-15\n"
                "Category: meal\nTotal Amount: INR 620.00"
            ),
            "pdf_path": None,
            "scenario": "hw_missing_gst_above_500",
            "expected_decision": "needs_more_info",
            "expected_rule": "R6",
        },
        {
            "claim_id": "HW-007",
            "employee_id": "EMP-HW-07",
            "employee_grade": "L2",
            "trip_purpose": "Weekend deploy",
            "travel_start": "2026-04-18",
            "travel_end": "2026-04-19",
            "prior_approval": False,
            "manager_note": "Approved weekend production cutover",
            "bill_text": (
                "Cafe Aroma\nBill No: CA-88\nDate: 2026-04-18\n"
                "Category: meal\nTotal Amount: INR 390.00"
            ),
            "pdf_path": None,
            "scenario": "hw_weekend_with_manager_note",
            "expected_decision": "approve",
            "expected_rule": "R10",
        },
        {
            "claim_id": "HW-008",
            "employee_id": "EMP-HW-08",
            "employee_grade": "L2",
            "trip_purpose": "Evening commute",
            "travel_start": "2026-04-14",
            "travel_end": "2026-04-16",
            "prior_approval": False,
            "manager_note": None,
            "bill_text": (
                "CityLink Taxi\nReceipt # CL-19\nDate: 2026-04-15\n"
                "Pickup Time: 11:30 AM\nTotal Amount: INR 280.00"
            ),
            "pdf_path": None,
            "scenario": "hw_daytime_cab_1130am",
            "expected_decision": "reject",
            "expected_rule": "R2",
        },
        {
            "claim_id": "HW-009",
            "employee_id": "EMP-HW-09",
            "employee_grade": "L3",
            "trip_purpose": "Client lunch",
            "travel_start": "2026-04-14",
            "travel_end": "2026-04-16",
            "prior_approval": False,
            "manager_note": None,
            "bill_text": (
                "Paid Rs 410 in cash to Sharma Dhaba on 2026-04-15 for lunch with client, "
                "receipt slip 18A enclosed."
            ),
            "pdf_path": None,
            "scenario": "hw_unstructured_prose_missing_label",
            "expected_decision": "approve",
            "expected_rule": "R10",
        },
        {
            "claim_id": "HW-010",
            "employee_id": "EMP-HW-10",
            "employee_grade": "L3",
            "trip_purpose": "Late cab",
            "travel_start": "2026-04-14",
            "travel_end": "2026-04-16",
            "prior_approval": False,
            "manager_note": None,
            "bill_text": (
                "Booked QuickRide cab at 10:15 PM on 2026-04-15 from office to home, "
                "driver charged 340 rupees on trip 902."
            ),
            "pdf_path": None,
            "scenario": "hw_unstructured_cab_prose",
            "expected_decision": "approve",
            "expected_rule": "R10",
        },
    ]


def main() -> None:
    """Generate 50,000 history rows, dev claims, and handwritten messy slice into data/generated/."""
    parser = argparse.ArgumentParser(description="Generate Track A development data and 50k history.")
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--claims-count", type=int, default=110)
    args = parser.parse_args()

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    history_csv = DATA_DIR / "claims_history_50k.csv"
    samples = generate_history_csv(history_csv, num_rows=50000, seed=args.seed)

    with history_csv.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        for idx in range(1, 20):
            emp_id = f"EMP-CROSS-{idx:02d}"
            c_date = WEEKDAYS_2026[idx % len(WEEKDAYS_2026)].isoformat()
            writer.writerow([emp_id, c_date, "Cafe Aroma", "cafe aroma", f"PREMEAL-{idx:03d}", "450.00", "meal"])

    claims = generate_claims(samples, total_claims=args.claims_count, seed=args.seed)
    all_claims_path = DATA_DIR / "all_claims.jsonl"
    with all_claims_path.open("w", encoding="utf-8") as fh:
        for row in claims:
            fh.write(json.dumps(row) + "\n")

    handwritten = generate_handwritten_messy_bills()
    hw_path = DATA_DIR / "handwritten_messy.jsonl"
    with hw_path.open("w", encoding="utf-8") as fh:
        for row in handwritten:
            fh.write(json.dumps(row) + "\n")

    print(f"Generated {len(claims)} development claims -> {all_claims_path}")
    print(f"Generated {len(handwritten)} handwritten messy claims -> {hw_path}")
    print(f"Generated 50k+ history rows -> {history_csv}")


if __name__ == "__main__":
    main()
