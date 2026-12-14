-- Track A: Core SQL Queries & EXPLAIN ANALYZE Benchmarks

-- 1. Cross-claim daily meal cap using SQL window function (SUM OVER PARTITION BY)
-- Never loop in Python: compute daily meal total per employee directly in SQL.
WITH all_meals AS (
    SELECT c.employee_id, b.bill_date AS claim_date, b.amount, b.bill_id AS source_id
    FROM bills b
    JOIN claims c ON c.claim_id = b.claim_id
    JOIN decisions d ON d.claim_id = b.claim_id
    WHERE b.category = 'meal'
      AND d.decision = 'approve'
    UNION ALL
    SELECT h.employee_id, h.claim_date, h.amount, 'hist-' || h.history_id::text AS source_id
    FROM claims_history h
    WHERE h.category = 'meal'
),
windowed AS (
    SELECT
        employee_id,
        claim_date,
        source_id,
        amount,
        SUM(amount) OVER (PARTITION BY employee_id, claim_date) AS daily_meal_total
    FROM all_meals
)
SELECT employee_id, claim_date, daily_meal_total
FROM windowed
WHERE employee_id = :employee_id AND claim_date = :bill_date
LIMIT 1;

-- 2. Query Plan Benchmark 1: Claims by employee and date range on 50,000-row claims_history
EXPLAIN ANALYZE
SELECT history_id, employee_id, claim_date, vendor, amount, category
FROM claims_history
WHERE employee_id = 'EMP-0042'
  AND claim_date BETWEEN DATE '2026-01-01' AND DATE '2026-06-30'
ORDER BY claim_date DESC;

-- 3. Query Plan Benchmark 2: Duplicate bill check on 50,000-row claims_history
EXPLAIN ANALYZE
SELECT history_id, employee_id
FROM claims_history
WHERE vendor_norm = 'spice garden'
  AND bill_number = 'INV-90012'
  AND claim_date = DATE '2026-03-14'
  AND amount = 640.00;

-- 4. Query Plan Benchmark 3: Policy rule lookup by category
EXPLAIN ANALYZE
SELECT rule_number, title, max_amount
FROM policy_rules
WHERE category = 'meal';
