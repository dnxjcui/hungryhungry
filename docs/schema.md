# Database Schema

_Status: placeholder — full DDL reference to be written alongside `schema.sql`
in Phase 1 (Data layer). Table shapes below reflect the approved design; treat
`schema.sql` as authoritative once it exists._

## Conventions

- SQLite, WAL journal mode, foreign keys ON, `busy_timeout=5000`.
- All access goes through `db_setup.get_connection()` — never a raw
  `sqlite3.connect()` elsewhere.
- **Amount sign convention** follows Plaid: positive `amount` = money out
  (debit/expense), negative = money in (credit/refund/deposit).
- Dates are stored as ISO `DATE` strings, local time (no timezone conversion
  applied — Plaid dates are already institution-local).

## Tables

- `plaid_items` — one row per linked institution; holds the `/transactions/sync`
  cursor and a pointer to which `.env` var holds that institution's access token.
- `accounts` — one row per Plaid account (checking/savings/credit/investment).
- `balance_history` — daily balance snapshots per account, feeds the
  Projections regression. `UNIQUE(account_id, date)`.
- `transactions` — synced Plaid transactions, plus `llm_category`,
  `llm_normalized_merchant`, and `matched_receipt_id` (nullable FK to `receipts`).
- `receipts` — one row per uploaded receipt image, plus both OCR passes' raw
  text, LLM-parsed merchant/total, and discrepancy/match status flags.
- `receipt_items` — parsed line items per receipt, with per-pass prices,
  discrepancy details, verification status, and `include_in_totals`.
- `batch_runs` — one row per nightly/on-demand sync or LLM batch run, for
  dashboard status display and debugging.

**Design decision:** the receipt↔transaction link lives only on
`transactions.matched_receipt_id` (not duplicated on `receipts`) — see
[decisions.md](decisions.md).

Full column-level DDL will be added here once `schema.sql` is written (Phase 1).
