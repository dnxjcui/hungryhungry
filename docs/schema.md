# Database Schema

`schema.sql` (`src/hungryhungry/db/schema.sql`) is authoritative for exact
column definitions - this is a navigational summary, not a copy to keep in
sync by hand. Schema changes after a table's initial `CREATE TABLE IF NOT
EXISTS` (which is a no-op against an already-existing table) are applied via
`db_setup._apply_added_columns` / small one-off migration functions, run on
every `init_db()` call - never a manual migration step. See
`db_setup.CURRENT_SCHEMA_VERSION` for the running count.

## Conventions

- SQLite, WAL journal mode, foreign keys ON, `busy_timeout=5000`.
- All access goes through `db_setup.get_connection()` — never a raw
  `sqlite3.connect()` elsewhere. It also guarantees the schema exists and
  is current (calls `init_db()` first), so nothing can hit "no such table"
  or "no such column" regardless of which entry point runs first.
- **Amount sign convention** follows Plaid: positive `amount` = money out
  (debit/expense), negative = money in (credit/refund/deposit).
- Dates are stored as ISO `DATE` strings, local time (no timezone conversion
  applied — Plaid dates are already institution-local).
- Soft-delete throughout, never hard-delete real data: `accounts.is_active`,
  `plaid_items.is_active`, `categories.is_active`, `receipts.is_removed`,
  `receipts.duplicate_of_receipt_id` all exclude a row from active use
  without removing it.

## Tables

- `plaid_items` — one row per linked institution; holds the
  `/transactions/sync` cursor, a pointer to which `.env` var holds that
  institution's access token, `kind` (`bank` vs. `brokerage` - determines
  whether transactions sync is even attempted, see `docs/decisions.md`),
  and `is_active`.
- `accounts` — one row per Plaid account (checking/savings/credit/
  investment), `is_active` for soft-delete.
- `balance_history` — daily balance snapshots per account, feeds the
  Projections regression. `UNIQUE(account_id, date)`.
- `transactions` — synced Plaid transactions, plus `llm_category`,
  `llm_normalized_merchant`, `plaid_category`/`plaid_category_detailed`
  (Plaid's own primary/detailed category - used to exclude transfers and
  credit card payments from spend), and `matched_receipt_id` (nullable FK
  to `receipts`).
- **`active_transactions` (view, not a table)** — `transactions` JOINed to
  `accounts`, filtered to `accounts.is_active = 1 AND transactions.is_removed
  = 0`. Every SELECT-side consumer (`analytics.py`, `process_llm.py`,
  `matching.py`) reads through this, never the raw table - see
  `docs/decisions.md` for why this exists (a real triple-counting bug from
  querying the raw table directly). Dropped and recreated on every
  `init_db()` call rather than `CREATE VIEW IF NOT EXISTS`, so an edit to
  its definition always takes effect.
- `categories` — the category tree: `parent_id IS NULL` = top-level (e.g.
  "Food"), set = a child (e.g. "Groceries" under "Food"). Seeded once via
  idempotent `INSERT OR IGNORE`. `is_active` toggles a category in/out of
  every pick-list without deleting it - see `docs/categorization.md`.
- `category_deactivations` / `category_deactivation_rows` — one row per
  "deactivate this category" event, plus one row per transaction/
  receipt_item/merchant_category_rules row it reassigned - lets reactivating
  a category undo exactly what that specific deactivation changed, even
  across repeated deactivate/reactivate cycles.
  `category_deactivations.caused_by_deactivation_id` self-references another
  row in the same table when this deactivation happened as a cascade from a
  parent category being deactivated (NULL for a direct/manual one) - lets
  reactivating the parent bring back exactly the children it took down. See
  `docs/categorization.md`.
- `merchant_category_rules` — one row per merchant the user has explicitly
  assigned a category to; applied retroactively and automatically to future
  transactions. See `docs/categorization.md`.
- `receipts` — one row per uploaded receipt (image OR PDF - `image_path`
  keeps its name despite this to avoid a wider refactor), plus both OCR
  passes' raw text, LLM-parsed merchant/total, discrepancy/match status
  flags, `source_hash` (SHA-256, for content-based dedup independent of the
  anonymized filename), `duplicate_of_receipt_id` (set when this receipt
  appears to be a re-upload of an already-processed one), and `is_removed`
  (soft-delete via the Receipts page's Remove button). `image_path` points
  into `data/receipts/pending/` until processed, then `data/receipts/
  processed/` - see `docs/categorization.md`.
- `receipt_items` — parsed line items per receipt, each with its own
  `category`, per-pass prices, discrepancy details, verification status,
  and `include_in_totals`.
- `batch_runs` — one row per nightly/on-demand sync or LLM batch run, for
  dashboard status display and debugging.

## Design decisions worth knowing before changing these tables

- The receipt↔transaction link lives only on `transactions.matched_receipt_id`
  (not duplicated on `receipts`) — see `docs/decisions.md`.
- `receipts.duplicate_of_receipt_id` being set is not, by itself, what
  excludes a receipt from spend - `match_status='manually_unmatched'` is
  what `analytics.py` and `matching.match_all_pending()` actually check.
  The two are set together by `process_llm._check_duplicate_receipt`, but
  if you're adding a new query over receipts, filter on `match_status`,
  not the duplicate flag directly - see `docs/categorization.md`.
- `llm_category` (transactions) and `category` (receipt_items) are free
  text, not foreign keys into `categories`. There's no hard "removal" any
  more, only `categories.is_active` - deactivating a category DOES actively
  reassign every *current* row carrying its name (see
  `category_deactivations` above and `docs/categorization.md`), which is a
  deliberate exception to "historical rows are never touched" made because
  the user explicitly wants deactivation to behave that way, not an
  accidental one - a plain rename or a category the user never deactivates
  still leaves historical rows alone exactly as before.
- New receipt uploads always start in `data/receipts/pending/`; a receipt
  moves to `data/receipts/processed/` the moment `process_llm.parse_receipts()`
  finishes with it, and back to `pending/` if "Reprocess" resets it - always
  via `receipt_watcher.move_to_processed()`/`move_to_pending()`, which also
  update `image_path`, never a bare file move.
