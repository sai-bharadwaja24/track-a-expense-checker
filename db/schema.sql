-- Track A: Expense Claim Checker — Core PostgreSQL Schema
-- Lean relational schema with strict keys, CHECK constraints, and duplicate-bill protection.

CREATE TABLE IF NOT EXISTS policy_rules (
    rule_number VARCHAR(16) PRIMARY KEY,
    title TEXT NOT NULL,
    category VARCHAR(32) NOT NULL CHECK (category IN ('meal', 'cab', 'hotel', 'train', 'general', 'duplicate')),
    rule_text TEXT NOT NULL,
    max_amount NUMERIC(10, 2) CHECK (max_amount IS NULL OR max_amount >= 0),
    requires_prior_approval BOOLEAN NOT NULL DEFAULT FALSE,
    effective_from DATE NOT NULL DEFAULT CURRENT_DATE
);

CREATE TABLE IF NOT EXISTS claims (
    claim_id VARCHAR(64) PRIMARY KEY,
    employee_id VARCHAR(32) NOT NULL,
    employee_grade VARCHAR(16) NOT NULL CHECK (employee_grade IN ('L1', 'L2', 'L3', 'L4', 'M1', 'M2')),
    trip_purpose TEXT NOT NULL,
    travel_start DATE NOT NULL,
    travel_end DATE NOT NULL,
    prior_approval BOOLEAN NOT NULL DEFAULT FALSE,
    manager_note TEXT,
    submitted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_travel_dates CHECK (travel_end >= travel_start)
);

CREATE TABLE IF NOT EXISTS bills (
    bill_id VARCHAR(64) PRIMARY KEY,
    claim_id VARCHAR(64) NOT NULL REFERENCES claims(claim_id) ON DELETE CASCADE,
    vendor VARCHAR(160) NOT NULL,
    vendor_norm VARCHAR(160) NOT NULL,
    bill_number VARCHAR(64) NOT NULL,
    bill_date DATE NOT NULL,
    amount NUMERIC(10, 2) NOT NULL CHECK (amount >= 0),
    category VARCHAR(32) NOT NULL CHECK (category IN ('meal', 'cab', 'hotel', 'train', 'other')),
    gst_number VARCHAR(20),
    claim_status VARCHAR(24) NOT NULL DEFAULT 'approve' CHECK (claim_status IN ('approve', 'reject', 'needs_more_info')),
    raw_extracted JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Core requirement: prevent duplicate finalized bills at the database layer,
-- while allowing corrections of needs_more_info submissions.
CREATE UNIQUE INDEX IF NOT EXISTS uq_bills_duplicate
    ON bills (vendor_norm, bill_number, bill_date, amount)
    WHERE claim_status != 'needs_more_info';

CREATE TABLE IF NOT EXISTS decisions (
    decision_id SERIAL PRIMARY KEY,
    claim_id VARCHAR(64) NOT NULL UNIQUE REFERENCES claims(claim_id) ON DELETE CASCADE,
    decision VARCHAR(24) NOT NULL CHECK (decision IN ('approve', 'reject', 'needs_more_info')),
    rule_number VARCHAR(16) NOT NULL,
    reason TEXT NOT NULL CHECK (length(trim(reason)) > 0),
    model_version VARCHAR(64) NOT NULL,
    decided_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS audit_log (
    audit_id SERIAL PRIMARY KEY,
    claim_id VARCHAR(64) NOT NULL,
    action VARCHAR(48) NOT NULL,
    rule_number VARCHAR(16),
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 50,000+ synthetic historical claims for indexing, cross-claim lookups, and query-plan tuning
CREATE TABLE IF NOT EXISTS claims_history (
    history_id BIGSERIAL PRIMARY KEY,
    employee_id VARCHAR(32) NOT NULL,
    claim_date DATE NOT NULL,
    vendor VARCHAR(160) NOT NULL,
    vendor_norm VARCHAR(160) NOT NULL,
    bill_number VARCHAR(64) NOT NULL,
    amount NUMERIC(10, 2) NOT NULL CHECK (amount >= 0),
    category VARCHAR(32) NOT NULL CHECK (category IN ('meal', 'cab', 'hotel', 'train', 'other'))
);
