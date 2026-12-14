-- Track A: Justified Indexes (every index corresponds to an active query in db/queries.sql)

-- 1. Employee + date range lookup & daily meal aggregation on 50k history table
CREATE INDEX IF NOT EXISTS idx_history_emp_date
    ON claims_history (employee_id, claim_date DESC);

-- 2. Duplicate bill verification against 50k historical claims
CREATE INDEX IF NOT EXISTS idx_history_dup_lookup
    ON claims_history (vendor_norm, bill_number, claim_date, amount);

-- 3. Active claim bills lookup by claim + category + date (cross-claim meal cap)
CREATE INDEX IF NOT EXISTS idx_bills_claim_cat_date
    ON bills (claim_id, category, bill_date);

-- 4. Policy rule lookup by category
CREATE INDEX IF NOT EXISTS idx_policy_rules_category
    ON policy_rules (category);

-- 5. Stretch: GIN index on JSONB extracted bill metadata for flexible schema-evolution queries
CREATE INDEX IF NOT EXISTS idx_bills_raw_extracted_gin
    ON bills USING GIN (raw_extracted);
