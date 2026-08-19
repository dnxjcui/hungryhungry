# Architecture

## Goals

1. The LLM never sits loaded in memory — it's invoked in a scheduled nightly
   batch, not kept warm for live use.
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
                    │   Streamlit dashboard (manual launch) ───┘      │
                    │     - reads via analytics.py                   │
                    │     - "Sync Now" button (same run_sync())      │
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
| `sync_plaid.py` | `run_sync()` — shared by the nightly CLI and the dashboard's "Sync Now" button |
| `plaid_link_server.py` | Tiny FastAPI helper handling the Plaid Link OAuth handshake |
| `ocr.py` | Dual-pass `pytesseract` OCR (two preprocessing pipelines) + HEIC conversion via `pillow-heif` |
| `llm_client.py` | Ollama OpenAI-compatible wrapper; forces `keep_alive:0` unload after each nightly batch |
| `process_llm.py` | Nightly batch orchestration: categorize → OCR → parse+discrepancy-check → match → unload |
| `matching.py` | Receipt↔transaction matching (amount/date/merchant), independently testable |
| `analytics.py` | Single source of truth for all dashboard aggregation, matching-aware (no double-counting). Reads through the `active_transactions` view, never the raw `transactions` table (see below) |
| `categories.py` | The category tree (parent/child), merchant→category rules, and normalized merchant-name matching - see `docs/categorization.md` |
| `receipt_watcher.py` | `watchdog` service watching the HFS folder, registers new receipts in the DB. Anonymizes filenames (date-prefixed random hash, never the original name), rejects an exact-duplicate upload before it touches disk (content hash), and owns the `pending/`/`processed/` file lifecycle (`move_to_processed`, `move_to_pending`, `remove_receipt`, `reprocess_receipt`) - see `docs/categorization.md` |
| `batch_status.py` | Thread-safe, process-global status for the on-demand LLM batch, so "Categorize Now"'s progress survives navigating to another Streamlit page and back - see below |
| `locking.py` | `filelock` helper preventing a "Sync Now" click from colliding with the nightly batch |
| `app.py` + `pages/` | Streamlit dashboard |
| `native_app.py` | Native app shell (pywebview) - the primary way to run the app. Starts both backend servers, opens the dashboard in one chromeless window, and opens a second real native window per "Add an Account" click (see below) |
| `ipc.py` | File-based signaling from the Streamlit subprocess to `native_app.py`'s process - Streamlit can't call back into pywebview directly since it runs as a separate OS process |

### Why a native app shell, not just Streamlit-in-a-browser

Plaid Link redirects the whole top-level window to OAuth banks' (Chase,
BofA, etc.) own login pages and back. That redirect is silently blocked
inside Streamlit's sandboxed `components.html` iframe - the original cause
of Link getting stuck on a loading spinner. `native_app.py` (via
`pywebview`) hosts the dashboard in one window and opens Link in a genuine
second top-level window, which redirects normally. See `docs/decisions.md`
for the full history, including the HTTPS/mkcert requirement this uncovered.

## Data flow: receipt double-counting prevention, categories, and duplicates

See **`docs/categorization.md`** for the full design: the category tree
(built-in seed set + user/LLM-added, parent/child), persistent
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

Streamlit reruns a page's whole script on every interaction, and
`st.session_state` is scoped to a single page - neither survives clicking
from Overview to another page and back, which is exactly what "Categorize
Now"'s live progress needs to do. The Overview page's button starts
`process_llm.run_batch()` on a background `threading.Thread` instead of
calling it inline, with progress written into `batch_status.py` - a plain
module-level object (guarded by a lock) rather than session state, since
Streamlit's dashboard is one long-lived Python process serving every page:
any page's script, at any point, can read the same in-memory status without
needing IPC (there's no separate process to cross here, unlike
`native_app.py`/`ipc.py`). Starting the batch on a thread also means
clicking to another page no longer blocks on the batch finishing - the page
script that started it isn't what's running the batch. Overview renders the
live progress via `st.fragment(run_every=2)`, so it auto-refreshes on its
own while the user is sitting on that page, not just when they navigate
back to it.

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

0. Scaffolding — **this phase**
1. Data layer (schema, db_setup)
2. Plaid integration (multi-institution: BofA, Chase, Fidelity)
3. LLM integration (Ollama categorization)
4. OCR + receipt pipeline (dual-pass, discrepancy detection)
5. Matching + analytics
6. Streamlit dashboard
7. HFS + Tailscale (manual setup + receipt_watcher wiring)
8. Windows wake/sleep automation
9. Hardening
