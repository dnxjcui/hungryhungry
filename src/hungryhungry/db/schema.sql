-- HungryHungry database schema.
-- Amount sign convention (Plaid's): positive amount = money out (debit/expense),
-- negative = money in (credit/refund/deposit).

CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER NOT NULL
);

-- User-added categories, on top of the built-in fixed list in process_llm.py
-- (BUILTIN_CATEGORIES) - both are offered to the LLM when categorizing.
-- Deleting a row here only removes it from future categorization choices;
-- transactions already carrying that category string keep it (llm_category
-- is a free-text column, not a foreign key), consistent with never deleting
-- historical data.
CREATE TABLE IF NOT EXISTS custom_categories (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS plaid_items (
    id INTEGER PRIMARY KEY,
    item_id TEXT NOT NULL UNIQUE,
    institution_name TEXT NOT NULL,
    access_token_env_var TEXT NOT NULL,
    cursor TEXT,
    is_active BOOLEAN NOT NULL DEFAULT 1,
    -- Which Plaid product this item was linked with - determines what sync
    -- can legally do for it. "bank" = transactions product (checking/
    -- savings/credit); "brokerage" = investments product only. Calling
    -- /transactions/sync for a brokerage-only item fails with
    -- ADDITIONAL_CONSENT_REQUIRED, confirmed against the real API.
    kind TEXT NOT NULL DEFAULT 'bank' CHECK (kind IN ('bank', 'brokerage')),
    last_synced_at TIMESTAMP,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY,
    plaid_account_id TEXT UNIQUE,
    plaid_item_id INTEGER REFERENCES plaid_items(id),
    name TEXT NOT NULL,
    official_name TEXT,
    type TEXT NOT NULL CHECK (type IN ('checking', 'savings', 'credit', 'investment', 'loan', 'other')),
    subtype TEXT,
    current_balance REAL,
    available_balance REAL,
    currency TEXT NOT NULL DEFAULT 'USD',
    mask TEXT,
    is_active BOOLEAN NOT NULL DEFAULT 1,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS balance_history (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    date DATE NOT NULL,
    balance REAL NOT NULL,
    UNIQUE (account_id, date)
);

CREATE TABLE IF NOT EXISTS receipts (
    id INTEGER PRIMARY KEY,
    image_path TEXT NOT NULL UNIQUE,
    date DATE,
    date_source TEXT CHECK (date_source IN ('file_mtime', 'ocr', 'user')) DEFAULT 'file_mtime',
    uploaded_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    ocr_text_pass1 TEXT,
    ocr_text_pass2 TEXT,
    ocr_pass1_method TEXT,
    ocr_pass2_method TEXT,
    ocr_completed_at TIMESTAMP,
    llm_processed BOOLEAN NOT NULL DEFAULT 0,
    llm_processed_at TIMESTAMP,
    llm_merchant_name TEXT,
    llm_receipt_total REAL,
    llm_raw_response TEXT,
    has_discrepancy BOOLEAN NOT NULL DEFAULT 0,
    needs_review BOOLEAN NOT NULL DEFAULT 0,
    match_status TEXT CHECK (match_status IN ('unmatched', 'matched', 'manually_unmatched')) DEFAULT 'unmatched',
    match_confidence REAL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY,
    plaid_transaction_id TEXT UNIQUE,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    date DATE NOT NULL,
    authorized_date DATE,
    raw_name TEXT NOT NULL,
    amount REAL NOT NULL,
    currency TEXT NOT NULL DEFAULT 'USD',
    plaid_category TEXT,
    -- Plaid's personal_finance_category.detailed (e.g.
    -- LOAN_PAYMENTS_CREDIT_CARD_PAYMENT vs LOAN_PAYMENTS_MORTGAGE_PAYMENT) -
    -- plaid_category alone (.primary) can't tell a credit card payment
    -- apart from a mortgage payment, and conflating them either hides real
    -- spend or double-counts money already counted on the card itself.
    plaid_category_detailed TEXT,
    llm_category TEXT,
    llm_normalized_merchant TEXT,
    llm_processed_at TIMESTAMP,
    pending BOOLEAN NOT NULL DEFAULT 0,
    matched_receipt_id INTEGER REFERENCES receipts(id),
    is_removed BOOLEAN NOT NULL DEFAULT 0,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP
);

-- The single source of truth for "transactions that should count" -
-- excludes rows tied to a deactivated (duplicate/unlinked) account, which
-- earlier code forgot to do consistently and double- or triple-counted
-- real spend as a result (see docs/decisions.md). Every SELECT-side
-- consumer should read through this view, not the raw table, so this
-- filter can never be silently skipped again; writes still target
-- `transactions` directly.
--
-- Dropped and recreated (not CREATE VIEW IF NOT EXISTS) so a future edit to
-- this definition always takes effect on the next init_db() call rather
-- than silently freezing at whatever was first created - cheap, and this
-- runs on every connection anyway (see db_setup.get_connection()).
DROP VIEW IF EXISTS active_transactions;
CREATE VIEW active_transactions AS
SELECT t.*
FROM transactions t
JOIN accounts a ON a.id = t.account_id
WHERE a.is_active = 1 AND t.is_removed = 0;

CREATE INDEX IF NOT EXISTS idx_transactions_date ON transactions(date);
CREATE INDEX IF NOT EXISTS idx_transactions_needs_categorization
    ON transactions(id) WHERE llm_category IS NULL;

CREATE TABLE IF NOT EXISTS receipt_items (
    id INTEGER PRIMARY KEY,
    receipt_id INTEGER NOT NULL REFERENCES receipts(id),
    item_name TEXT NOT NULL,
    category TEXT,
    price_pass1 REAL,
    price_pass2 REAL,
    price_final REAL,
    quantity INTEGER NOT NULL DEFAULT 1,
    has_discrepancy BOOLEAN NOT NULL DEFAULT 0,
    discrepancy_details TEXT,
    verification_status TEXT NOT NULL CHECK (
        verification_status IN ('auto_verified', 'needs_review', 'user_confirmed', 'user_corrected')
    ) DEFAULT 'needs_review',
    verified_at TIMESTAMP,
    verified_by TEXT CHECK (verified_by IN ('auto', 'user')),
    include_in_totals BOOLEAN NOT NULL DEFAULT 0,
    sort_order INTEGER,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_receipt_items_receipt_id ON receipt_items(receipt_id);

CREATE TABLE IF NOT EXISTS batch_runs (
    id INTEGER PRIMARY KEY,
    run_type TEXT NOT NULL CHECK (run_type IN ('plaid_sync', 'llm_batch', 'nightly_full')),
    started_at TIMESTAMP NOT NULL,
    finished_at TIMESTAMP,
    status TEXT CHECK (status IN ('success', 'partial_failure', 'failure')),
    summary TEXT
);

CREATE INDEX IF NOT EXISTS idx_batch_runs_started_at ON batch_runs(started_at);
