# Architecture

## Goals

1. The LLM never sits loaded in memory — it's invoked in a scheduled nightly
   batch, not kept warm for live use. (Exception: single-receipt reprocess
   uses `keep_alive="1m"` to stay warm for quick follow-up reprocesses.)
2. The machine sleeps most of the time. It wakes itself nightly (headless, no
   display) to sync + categorize, then goes back to sleep — while still being
   reachable for receipt uploads from a phone (via Tailscale + HFS) whenever it
   happens to be awake during normal use.

## Components

```
                    ┌─────────────────────────────────────────────┐
                    │              Windows laptop                  │
                    │                                               │
  Phone (Tailscale) │   HFS (upload server) ──► receipts watch      │
  ────────────────► │        folder ──► receipt_watcher.py ──┐      │
                    │                                          │      │
                    │   Task Scheduler (nightly, wakes laptop) │      │
                    │        │                                 ▼      │
                    │        ▼                          ┌────────────┐│
                    │   run_nightly.ps1                  │            ││
                    │     ├─► sync_plaid.py ─────────────►  finance  ││
                    │     └─► process_llm.py ─────────────►   .db    ││
                    │            │  (OCR, Ollama, matching)│         ││
                    │            └───► forces sleep after  └────────┘│
                    │                                          ▲      │
                    │   pywebview (native window, 1280x860)    │      │
                    │     └► FastAPI (:8765, HTTPS/mkcert)     │      │
                    │          ├─ /api/* (JSON endpoints)  ────┘      │
                    │          ├─ /api/batch/stream (SSE progress)    │
                    │          ├─ /api/plaid/link (Link HTML page)    │
                    │          └─ /* (React SPA static build)        │
                    │                                                 │
                    └─────────────────────────────────────────────────┘
                              │                              │
                              ▼                              ▼
                        Plaid API (Development,        Ollama (localhost,
                        read-only products)             keep_alive:0 unload)
```

## Modules (`src/hungryhungry/`)

| Module | Responsibility |
|---|---|
| `config.py` | Loads `.env`, exposes typed constants (model name, tolerances, paths) |
| `db/db_setup.py` | Schema creation, `get_connection()` — the only place that opens a raw sqlite3 connection |
| `plaid_client.py` | Thin wrapper over read-only Plaid products (Transactions, Auth, Balance) |
| `sync_plaid.py` | `run_sync()` — shared by the nightly CLI and the dashboard's "Sync Now" endpoint |
| `ocr.py` | Dual-pass `pytesseract` OCR (two preprocessing pipelines) + HEIC conversion via `pillow-heif` |
| `llm_client.py` | Ollama OpenAI-compatible wrapper; forces `keep_alive:0` unload after each nightly batch. Also provides `set_keep_alive()` for single-receipt reprocessing (keeps model loaded 1 min via native Ollama `/api/chat` endpoint) |
| `process_llm.py` | Nightly batch orchestration: categorize → OCR → parse+discrepancy-check → match → unload. Also provides `parse_single_receipt()` for synchronous single-receipt reprocess |
| `matching.py` | Receipt↔transaction matching (amount/date/merchant), independently testable |
| `analytics.py` | Single source of truth for all dashboard aggregation, matching-aware (no double-counting). Excludes internal transfers/CC payments (via `is_internal_transfer` flag + Plaid category filter). Reads through the `active_transactions` view, never the raw `transactions` table (see below) |
| `categories.py` | The category tree (arbitrary-depth parent/child), merchant→category rules, normalized merchant-name matching, and re-scan triggers (clearing transactions/receipt items for re-categorization when a child category is added) - see `docs/categorization.md` |
| `receipt_watcher.py` | `watchdog` service watching the HFS folder, registers new receipts in the DB. Anonymizes filenames (date-prefixed random hash, never the original name), rejects an exact-duplicate upload before it touches disk (content hash), and owns the `pending/`/`processed/` file lifecycle (`move_to_processed`, `move_to_pending`, `remove_receipt`, `reprocess_receipt`) - see `docs/categorization.md` |
| `merchant_resolution.py` | Receipt merchant resolution harness: fuzzy-matches LLM-extracted merchant names against the bank merchant DB, then (if ambiguous) uses a second LLM call comparing OCR text against stored example receipts |
| `web_search.py` | DuckDuckGo web search for enriching merchant context during categorization (cached in `merchant_web_context` table) |
| `batch_status.py` | Thread-safe, process-global status for the on-demand LLM batch, so "Categorize Now"'s progress survives navigating to another page and back |
| `locking.py` | `filelock` helper preventing a "Sync Now" click from colliding with the nightly batch |
| `institutions.py` | Managing linked institutions: listing and unlinking (with Plaid revocation when possible) |
| `native_app.py` | Native app shell (pywebview) - the primary way to run the app. Starts the unified FastAPI server, opens the dashboard in one chromeless window, and exposes a JS API bridge for opening Plaid Link windows |

### API layer (`src/hungryhungry/api/`)

| Router | Endpoints |
|---|---|
| `app.py` | Main FastAPI app, static file serving, SPA fallback, CORS, health check |
| `analytics_router.py` | 6 read-only analytics endpoints + 2 accounts endpoints |
| `sync_router.py` | POST `/sync/run` — runs Plaid sync (filters ADDITIONAL_CONSENT_REQUIRED for brokerages) |
| `batch_router.py` | POST `/batch/run`, GET `/batch/status`, GET `/batch/stream` (SSE), POST `/batch/clear` |
| `categories_router.py` | ~10 endpoints for tree, names, add, deactivate/reactivate, suggest |
| `transactions_router.py` | GET `/transactions` (filterable), POST `/transactions/batch-update-category` |
| `receipts_router.py` | ~14 endpoints: upload, list, items, image serving (HEIC→PNG, PDF→PNG), remove/restore, synchronous reprocess, flagged items, corrections, ambiguous matches, link/unlink, duplicates |
| `institutions_router.py` | GET `/institutions`, POST `/institutions/{id}/unlink` |
| `plaid_link_router.py` | POST `/plaid/create-link-token`, POST `/plaid/exchange-public-token`, GET `/plaid/link` (serves Link HTML page, doubles as OAuth redirect target) |

### Frontend (`frontend/`)

React SPA built with Vite + TypeScript. Six pages:

| Page | Features |
|---|---|
| Overview | Metrics cards, accounts table, last sync (EST label), Sync Now + Categorize Now buttons, SSE batch progress with model-loading detection — see `docs/tab-overview.md` |
| Trends | Recharts AreaChart for daily spend + net worth, 30/60/90d period selector — see `docs/tab-trends.md` |
| Projections | Recharts ComposedChart with actual area + projected dashed line, "Today" reference line — see `docs/tab-projections.md` |
| Categorization | Pie chart (stable colors), Sankey flow diagram, custom SVG category tree (arbitrary-depth, centered layout, click-to-toggle), transaction browser, LLM-powered suggestions — see `docs/tab-categorization.md` |
| Receipts | Upload, price review table, ambiguous matches, duplicate comparison (hard delete on confirm), all-receipts table (chevron expand, editable item categories, synchronous reprocess) — see `docs/tab-receipts.md` |
| Link Bank | Add Bank/Investment buttons (via pywebview JS API bridge), linked institutions list with confirm-before-remove — see `docs/tab-link-bank.md` |

### Why a native app shell

Plaid Link redirects the whole top-level window to OAuth banks' (Chase,
BofA, etc.) own login pages and back. That redirect needs a real top-level
window, not a sandboxed iframe. `native_app.py` (via `pywebview`) hosts the
dashboard in one window and opens Link in a genuine second top-level window,
which redirects normally. See `docs/decisions.md` for the full history,
including the HTTPS/mkcert requirement this uncovered.

## Data flow: receipt double-counting prevention, categories, and duplicates

See **`docs/categorization.md`** for the full design: the category tree
(built-in seed set + user/LLM-added, arbitrary-depth parent/child), persistent
merchant→category rules, receipt items getting their own per-item
categories (not just the parent transaction's one category), the
matched/unmatched receipt double-counting rule, and duplicate-receipt
detection. `analytics.py` is the only place the double-counting rule is
implemented — no chart re-derives it independently.

### The `active_transactions` view

Every transaction-reading query (`analytics.py`, `process_llm.py`,
`matching.py`) reads through the `active_transactions` view
(`schema.sql`) - `SELECT t.* FROM transactions t JOIN accounts a ON
a.id = t.account_id WHERE a.is_active = 1 AND t.is_removed = 0`. Added
after a real incident (see `docs/decisions.md`): duplicate accounts left
over from an institution-relinking bug were soft-deactivated, but their
transactions weren't filtered anywhere, tripling every spend total. This
view is the single point that filter is applied - a new query against the
raw `transactions` table would silently reintroduce the bug.

## Categorize Now runs in the background, independent of page navigation

The Overview page's "Categorize Now" button starts `process_llm.run_batch()`
on a background `threading.Thread`, with progress written into
`batch_status.py` — a plain module-level object (guarded by a lock). The
FastAPI server is one long-lived Python process, so any endpoint can read the
same in-memory status without IPC. The frontend polls progress via SSE
(`GET /api/batch/stream`), which auto-pushes status updates every second.

## Data flow: dual-pass OCR discrepancy handling

Each receipt file (an image, or a PDF - rendered to page images via
PyMuPDF first) is OCR'd twice with different preprocessing (raw grayscale
vs. denoised/adaptive-threshold). The LLM parses both raw texts into
structured item arrays (each with a category - see
`docs/categorization.md`); items are aligned across the two passes and
their prices compared. Items that agree (within
`ITEM_PRICE_DISCREPANCY_TOLERANCE`) are auto-verified and counted toward
totals immediately. Items that disagree are flagged (`has_discrepancy=1`,
`include_in_totals=0`) and held out of all totals/charts until manually
reviewed and confirmed/corrected on the Receipts page.

## Phased build order

See the plan file for the full phase-by-phase breakdown
(`C:\Users\dnxjc\.claude\plans\here-are-some-notes-joyful-panda.md`):

0. Scaffolding
1. Data layer (schema, db_setup)
2. Plaid integration (multi-institution: BofA, Chase, Fidelity)
3. LLM integration (Ollama categorization)
4. OCR + receipt pipeline (dual-pass, discrepancy detection)
5. Matching + analytics
6. Dashboard (migrated from Streamlit to FastAPI + React + pywebview)
7. HFS + Tailscale (manual setup + receipt_watcher wiring)
8. Windows wake/sleep automation
9. Hardening
