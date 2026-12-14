-- Track A Stretch: Declarative Range Partitioning Design for 50 Million Rows
-- Partitioning by month on claim_date keeps active audit & daily-cap queries fast via partition pruning.
-- Trade-off:
--   Speeds up: monthly finance reports, recent-quarter employee audits, and archival (DROP TABLE old_partition).
--   Slows down: cross-month duplicate-bill checks without a bill_date filter (must scan all partitions).

CREATE TABLE IF NOT EXISTS claims_history_partitioned (
    history_id BIGINT GENERATED ALWAYS AS IDENTITY,
    employee_id VARCHAR(32) NOT NULL,
    claim_date DATE NOT NULL,
    vendor VARCHAR(160) NOT NULL,
    vendor_norm VARCHAR(160) NOT NULL,
    bill_number VARCHAR(64) NOT NULL,
    amount NUMERIC(10, 2) NOT NULL CHECK (amount >= 0),
    category VARCHAR(32) NOT NULL CHECK (category IN ('meal', 'cab', 'hotel', 'train', 'other')),
    PRIMARY KEY (history_id, claim_date)
) PARTITION BY RANGE (claim_date);

CREATE TABLE IF NOT EXISTS claims_history_2026_01
    PARTITION OF claims_history_partitioned
    FOR VALUES FROM ('2026-01-01') TO ('2026-02-01');

CREATE TABLE IF NOT EXISTS claims_history_2026_02
    PARTITION OF claims_history_partitioned
    FOR VALUES FROM ('2026-02-01') TO ('2026-03-01');

CREATE TABLE IF NOT EXISTS claims_history_2026_03
    PARTITION OF claims_history_partitioned
    FOR VALUES FROM ('2026-03-01') TO ('2026-04-01');

CREATE TABLE IF NOT EXISTS claims_history_default
    PARTITION OF claims_history_partitioned DEFAULT;

CREATE INDEX IF NOT EXISTS idx_hist_part_emp_date
    ON claims_history_partitioned (employee_id, claim_date DESC);

-- Visible partition pruning check:
-- EXPLAIN ANALYZE SELECT * FROM claims_history_partitioned
-- WHERE employee_id = 'EMP-0042' AND claim_date BETWEEN '2026-02-01' AND '2026-02-28';
