# Known Limitations

1. **Scanned Image PDFs (No OCR):** `extract_text_from_pdf` uses PyMuPDF text extraction, which handles digital PDFs accurately but yields empty text on image-only scans unless an OCR step (e.g., Tesseract or Gemini Vision) is added.
2. **Unlabeled Free-Form Receipts:** While regex normalization covers common `Vendor:`, `Bill No:`, `Date:`, and `Total Amount:` variations, completely unstructured prose receipts rely on `GEMINI_API_KEY` being configured for LLM fallback.
3. **Currency Assumptions:** All policy thresholds (`INR 800/day` meals, `INR 4000/night` hotels, `INR 500` GST threshold) assume INR amounts; foreign-currency receipts require FX conversion before evaluation.
4. **Synthetic Data Distribution:** Dev/test claims and 50,000 history rows are generated from controlled templates; real-world finance OCR noise and vendor name typos (`Spice Garden` vs `Spice Grdn Pvt Ltd`) may require fuzzy/trigram matching beyond exact `vendor_norm` equality.
5. **Local SQLite Benchmark Note:** Query plans recorded on a machine without Docker reflect SQLite's `EXPLAIN QUERY PLAN`; running `db/queries.sql` against Dockerized PostgreSQL produces full `EXPLAIN ANALYZE` buffer/cost output.
