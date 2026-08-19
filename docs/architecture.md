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
| `analytics.py` | Single source of truth for all dashboard aggregation, matching-aware (no double-counting) |
| `receipt_watcher.py` | `watchdog` service watching the HFS folder, registers new receipts in the DB |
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

## Data flow: receipt double-counting prevention

A receipt's dollar amount should never be counted twice — once from the bank
transaction, once from the itemized receipt. `matching.py` links a receipt to a
transaction only on a clear, unambiguous amount+date(+merchant) match. Once
linked:

- The transaction's dollar amount remains the source of truth for spend totals.
- The receipt's itemized breakdown (once verified — see below) is used only to
  split that one transaction into per-item categories in the Categorization view.
- Unmatched, processed receipts contribute their own items as standalone spend.

`analytics.py` is the only place this rule is implemented — no chart re-derives
it independently.

## Data flow: dual-pass OCR discrepancy handling

Each receipt image is OCR'd twice with different preprocessing (raw grayscale vs.
denoised/adaptive-threshold). The LLM parses both raw texts into structured item
arrays; items are aligned across the two passes and their prices compared. Items
that agree (within `ITEM_PRICE_DISCREPANCY_TOLERANCE`) are auto-verified and
counted toward totals immediately. Items that disagree are flagged
(`has_discrepancy=1`, `include_in_totals=0`) and held out of all totals/charts
until manually reviewed and confirmed/corrected in the Receipts dashboard page.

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
