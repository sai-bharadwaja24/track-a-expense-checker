"""Seeded synthetic generator for ~110 expense claims (text + PDFs) and 50,000 history rows."""

from __future__ import annotations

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
    "29ABCDE1234F1Z5",
    "33FGHIJ5678K1Z2",
    "27LMNOP9012Q1Z8",
    "07QRSTU3456V1Z1",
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
            if idx < 12:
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


def generate_claims(history_samples: list[dict[str, str]], total_claims: int = 110, seed: int = SEED) -> list[dict]:
    """Generate realistic messy synthetic claims spanning all policy rules R1-R10."""
    rng = random.Random(seed + 1)
    claims: list[dict] = []
    PDF_DIR.mkdir(parents=True, exist_ok=True)

    # Scenario blueprint proportions (ensures balanced coverage across all rules)
    scenarios = (
        ["approve_meal"] * 15
        + ["approve_cab_night"] * 10
        + ["approve_cab_airport"] * 8
        + ["approve_hotel"] * 8
        + ["approve_train"] * 10
        + ["reject_meal_single"] * 8
        + ["reject_meal_cross_claim"] * 8
        + ["reject_cab_daytime"] * 8
        + ["reject_hotel_no_approval"] * 8
        + ["reject_train_grade"] * 7
        + ["reject_duplicate_history"] * 6
        + ["reject_out_of_window"] * 5
        + ["needs_info_missing_field"] * 5
        + ["needs_info_unclear_total"] * 5
        + ["needs_info_missing_gst"] * 5
        + ["needs_info_weekend_no_note"] * 5
    )
    rng.shuffle(scenarios)
    scenarios = scenarios[:total_claims]

    # Track paired daily meal claims so cross-claim SQL tests trigger predictably
    cross_claim_counter = 0

    for i, scenario in enumerate(scenarios, start=1):
        claim_id = f"CLM-{i:04d}"
        emp_id = f"EMP-{rng.randint(601, 799):04d}"
        grade = rng.choice(GRADES)
        trip_day = rng.choice(WEEKDAYS_2026)
        travel_start = (trip_day - timedelta(days=1)).isoformat()
        travel_end = (trip_day + timedelta(days=1)).isoformat()
        bill_date = trip_day.isoformat()
        prior_approval = False
        manager_note = None
        gst = rng.choice(GSTS)
        bill_no = f"INV-{20000 + i}"
        extra: list[str] = []

        if scenario == "approve_meal":
            cat = "meal"
            vendor = rng.choice(VENDORS["meal"])
            amt = round(rng.uniform(220, 480), 2)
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
            # Two meals for the SAME employee & date; together they cross 800, though second alone <= 800
            cross_claim_counter += 1
            cat = "meal"
            vendor = rng.choice(VENDORS["meal"])
            emp_id = f"EMP-CROSS-{cross_claim_counter:02d}"
            fixed_day = WEEKDAYS_2026[cross_claim_counter % len(WEEKDAYS_2026)]
            travel_start = (fixed_day - timedelta(days=1)).isoformat()
            travel_end = (fixed_day + timedelta(days=1)).isoformat()
            bill_date = fixed_day.isoformat()
            # Pre-seed an earlier compliant INR 450 meal into claims_history or pair via sequential evaluation
            amt = 460.00
            # Note: we create a prior paired claim right before or append into history; let's attach helper flag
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

        # Render ~20% of claims as PDFs to validate PDF extraction end-to-end
        pdf_rel = None
        if i % 5 == 0:
            pdf_file = PDF_DIR / f"{claim_id}.pdf"
            _write_pdf_bill(pdf_file, bill_text.splitlines())
            pdf_rel = pdf_file.relative_to(PROJECT_ROOT).as_posix()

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


def main() -> None:
    """Generate 50,000 history rows and synthetic claims into data/generated/."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    history_csv = DATA_DIR / "claims_history_50k.csv"
    samples = generate_history_csv(history_csv, num_rows=50000, seed=SEED)

    # Inject deterministic baseline meal rows for EMP-CROSS-xx so cross-claim cap triggers reliably
    with history_csv.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        for idx in range(1, 20):
            emp_id = f"EMP-CROSS-{idx:02d}"
            c_date = WEEKDAYS_2026[idx % len(WEEKDAYS_2026)].isoformat()
            writer.writerow([emp_id, c_date, "Cafe Aroma", "cafe aroma", f"PREMEAL-{idx:03d}", "450.00", "meal"])

    claims = generate_claims(samples, total_claims=110, seed=SEED)
    all_claims_path = DATA_DIR / "all_claims.jsonl"
    with all_claims_path.open("w", encoding="utf-8") as fh:
        for row in claims:
            fh.write(json.dumps(row) + "\n")

    print(f"Generated {len(claims)} claims -> {all_claims_path}")
    print(f"Generated 50k+ history rows -> {history_csv}")


if __name__ == "__main__":
    main()
