# Overview Tab

## What it shows

The landing page of the dashboard. At a glance: current financial position,
account balances, sync status, and batch processing controls.

### Metrics cards (top row)

| Card | Source | Notes |
|------|--------|-------|
| Net Worth | `analytics.get_net_worth()` | Sum of all active accounts; credit/loan balances are sign-flipped (negative contribution) |
| Month-to-Date Spend | `analytics.get_mtd_spend()` | Excludes internal transfers, CC payments, and inactive accounts |
| Accounts | Count of active accounts | |

### Accounts table

Lists every active account with current balance, available balance, mask, type,
and institution name. Sorted by institution. Balances come from Plaid's most
recent snapshot (updated on each sync).

### Last Synced

Shows per-institution sync timestamps with an "EST" suffix. Updated after each
successful `POST /api/sync/run` call.

### Sync Now button

Triggers `sync_plaid.run_sync()` — pulls latest transactions and balances from
Plaid for all active linked institutions. Uses a file lock
(`locking.job_lock`) to prevent collision with the nightly scheduled batch.

### Categorize Now button

Starts `process_llm.run_batch()` on a background thread. Progress is streamed
via SSE (`GET /api/batch/stream`). The batch:

1. Categorizes uncategorized transactions (LLM + merchant rules + web search)
2. OCRs unprocessed receipts (dual-pass pytesseract)
3. Parses receipt items via LLM (categories, prices, discrepancy detection)
4. Resolves receipt merchants against the merchant DB
5. Matches receipts to transactions
6. Unloads the LLM model from memory

The progress bar shows "Loading model into memory..." before the first item
completes, then switches to a percentage.

## API endpoints

| Method | Path | Handler |
|--------|------|---------|
| GET | `/api/analytics/net-worth` | `analytics.get_net_worth()` |
| GET | `/api/analytics/mtd-spend` | `analytics.get_mtd_spend()` |
| GET | `/api/accounts` | Inline SQL in `analytics_router.py` |
| GET | `/api/accounts/last-sync` | Inline SQL |
| POST | `/api/sync/run` | `sync_plaid.run_sync()` |
| POST | `/api/batch/run` | Starts background thread |
| GET | `/api/batch/status` | `batch_status.get_snapshot()` |
| GET | `/api/batch/stream` | SSE, polls snapshot every 1s |
| POST | `/api/batch/clear` | Clears finished batch result |

## Frontend components

- `OverviewPage.tsx` — main page layout, metrics cards, sync/batch buttons
- `AccountsTable.tsx` — rendered accounts table
- `BatchProgress.tsx` — SSE-connected progress bar with model-loading detection
