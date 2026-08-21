-- HungryHungry database schema.
-- Amount sign convention (Plaid's): positive amount = money out (debit/expense),
-- negative = money in (credit/refund/deposit).

CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER NOT NULL
);

-- The full category tree: built-in seed categories (categories.py) plus
-- anything the user or the LLM's suggestions added, all in one table so
-- hierarchy (parent_id) works uniformly for both. parent_id NULL = a
-- top-level category (e.g. "Food"); non-NULL = a child of that category
-- (e.g. "Groceries" under "Food"). A transaction's llm_category can be
-- either a parent or a child name - the LLM is asked to prefer the most
-- specific node it's confident about (see process_llm.py's prompt).
-- Deleting a row here only removes it from future pick-lists; transactions
-- already carrying that category string keep it (llm_category is free
-- text, not a foreign key), consistent with never deleting historical data.
-- is_active: a deactivated category is hidden from every pick-list (LLM
-- prompts, dropdowns, suggestion nesting) but never deleted - historical
-- transactions/receipt_items already carrying its name keep it (free text,
-- not a foreign key). Deactivating reassigns *current* usages to the
-- category's immediate parent (or "Other" if it has none) - see
-- category_deactivations below for how that's tracked so reactivating can
-- undo exactly those reassignments and nothing else.
CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    parent_id INTEGER REFERENCES categories(id),
    is_active BOOLEAN NOT NULL DEFAULT 1,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- One row per deactivation event (categories.set_category_active). Snapshots
-- the category's name and where its usages were reassigned to, so a later
-- reactivation can revert exactly what this specific event changed - even
-- across repeated deactivate/reactivate cycles, since each cycle gets its
-- own row and reactivation only ever reverts the latest un-reverted one.
-- caused_by_deactivation_id: set when this deactivation happened as a
-- CASCADE from a parent being deactivated (not a direct user action on this
-- category itself) - NULL for a direct/manual deactivation. Lets
-- reactivating the parent find and reactivate exactly the children it
-- cascaded to, without resurrecting a child that was already independently
-- inactive beforehand for its own unrelated reason.
CREATE TABLE IF NOT EXISTS category_deactivations (
    id INTEGER PRIMARY KEY,
    category_id INTEGER NOT NULL REFERENCES categories(id),
    category_name TEXT NOT NULL,
    reassigned_to TEXT NOT NULL,
    caused_by_deactivation_id INTEGER REFERENCES category_deactivations(id),
    deactivated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    reverted_at TIMESTAMP
);

-- Every individual row a deactivation event reassigned, so reactivation can
-- revert exactly those rows - and only if the row's category still matches
-- what the deactivation set it to (if the user manually recategorized it
-- again in the meantime, reactivating must not clobber that later choice).
CREATE TABLE IF NOT EXISTS category_deactivation_rows (
    id INTEGER PRIMARY KEY,
    deactivation_id INTEGER NOT NULL REFERENCES category_deactivations(id),
    table_name TEXT NOT NULL CHECK (table_name IN ('transactions', 'receipt_items', 'merchant_category_rules')),
    row_id INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_category_deactivation_rows_deactivation_id
    ON category_deactivation_rows(deactivation_id);

-- Seed categories. Idempotent (INSERT OR IGNORE by the UNIQUE name), so this
-- can just run on every init_db() call - if the user has since renamed or
-- removed one of these via the UI, IGNORE means this never resurrects it.
-- "All Spending (Other By Default)" is the single root; every other category
-- is a child of it.
INSERT OR IGNORE INTO categories (name) VALUES
    ('All Spending (Other By Default)');
INSERT OR IGNORE INTO categories (name, parent_id)
    SELECT 'Food', id FROM categories WHERE name = 'All Spending (Other By Default)';
INSERT OR IGNORE INTO categories (name, parent_id)
    SELECT 'Transportation', id FROM categories WHERE name = 'All Spending (Other By Default)';
INSERT OR IGNORE INTO categories (name, parent_id)
    SELECT 'Utilities', id FROM categories WHERE name = 'All Spending (Other By Default)';
INSERT OR IGNORE INTO categories (name, parent_id)
    SELECT 'Entertainment', id FROM categories WHERE name = 'All Spending (Other By Default)';
INSERT OR IGNORE INTO categories (name, parent_id)
    SELECT 'Shopping', id FROM categories WHERE name = 'All Spending (Other By Default)';
INSERT OR IGNORE INTO categories (name, parent_id)
    SELECT 'Health', id FROM categories WHERE name = 'All Spending (Other By Default)';
INSERT OR IGNORE INTO categories (name, parent_id)
    SELECT 'Housing', id FROM categories WHERE name = 'All Spending (Other By Default)';
INSERT OR IGNORE INTO categories (name, parent_id)
    SELECT 'Income', id FROM categories WHERE name = 'All Spending (Other By Default)';
INSERT OR IGNORE INTO categories (name, parent_id)
    SELECT 'Subscriptions', id FROM categories WHERE name = 'All Spending (Other By Default)';
INSERT OR IGNORE INTO categories (name, parent_id)
    SELECT 'Groceries', id FROM categories WHERE name = 'Food';
INSERT OR IGNORE INTO categories (name, parent_id)
    SELECT 'Dining', id FROM categories WHERE name = 'Food';

-- A merchant -> category assignment the user has explicitly made (via the
-- Categorization page's edit table), which then applies to every past AND
-- future transaction from that merchant - future categorization checks
-- this table first and skips the LLM entirely for a known merchant.
CREATE TABLE IF NOT EXISTS merchant_category_rules (
    id INTEGER PRIMARY KEY,
    merchant_name TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP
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
    -- Despite the name, may point at a PDF as well as an image - kept as
    -- image_path rather than renamed to avoid a wider refactor. Always a
    -- date-prefixed random filename, never the original upload's name (see
    -- receipt_watcher._pick_dest_path).
    image_path TEXT NOT NULL UNIQUE,
    -- SHA-256 of the file's bytes at upload time - lets the HFS-folder
    -- reconciliation sweep detect "already registered" without relying on
    -- the (now-anonymized) filename.
    source_hash TEXT,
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
    -- Set when this receipt appears to be a re-upload of an existing,
    -- already-processed receipt (same merchant + date + total - detected
    -- right after parsing, see process_llm._check_duplicate_receipt).
    -- Excluded from spend entirely and never auto-matched to a
    -- transaction, so a duplicate upload can't add spend that was already
    -- counted from the original. Kept (not deleted) so the user can review
    -- and clear the flag on the Receipts page if it's a false positive.
    duplicate_of_receipt_id INTEGER REFERENCES receipts(id),
    -- Soft-delete, same convention as transactions.is_removed - the
    -- Receipts page's "Remove" button sets this rather than deleting the
    -- row, so the file and OCR/parse history stay recoverable. Also set
    -- (then cleared) by "Reprocess", which resets a receipt to unprocessed
    -- and moves its file back to data/receipts/pending/.
    is_removed BOOLEAN NOT NULL DEFAULT 0,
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

CREATE TABLE IF NOT EXISTS merchants (
    id INTEGER PRIMARY KEY,
    normalized_name TEXT NOT NULL UNIQUE,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS merchant_raw_names (
    id INTEGER PRIMARY KEY,
    raw_name TEXT NOT NULL UNIQUE,
    merchant_id INTEGER NOT NULL REFERENCES merchants(id),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS merchant_receipt_examples (
    id INTEGER PRIMARY KEY,
    merchant_id INTEGER NOT NULL REFERENCES merchants(id),
    receipt_id INTEGER NOT NULL REFERENCES receipts(id),
    ocr_text TEXT NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(merchant_id, receipt_id)
);

CREATE TABLE IF NOT EXISTS merchant_web_context (
    raw_name TEXT PRIMARY KEY,
    context TEXT,
    searched_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS batch_runs (
    id INTEGER PRIMARY KEY,
    run_type TEXT NOT NULL CHECK (run_type IN ('plaid_sync', 'llm_batch', 'nightly_full')),
    started_at TIMESTAMP NOT NULL,
    finished_at TIMESTAMP,
    status TEXT CHECK (status IN ('success', 'partial_failure', 'failure')),
    summary TEXT
);

CREATE INDEX IF NOT EXISTS idx_batch_runs_started_at ON batch_runs(started_at);
