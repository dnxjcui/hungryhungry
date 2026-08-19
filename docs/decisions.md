# Decisions Log

A running record of judgment calls made during implementation, and the
`AskUserQuestion` answers that resolved them. Newest at the bottom.

## 2026-08-18 — Initial design decisions

Resolved via `AskUserQuestion` during planning (see the plan file at
`C:\Users\dnxjc\.claude\plans\here-are-some-notes-joyful-panda.md` for full
context on each):

- Receipt upload: HFS (third-party, user-run) + a `watchdog`-based Python
  service that watches the HFS folder and registers new receipts, rather than
  building a custom upload server.
- OCR: `pytesseract`, dual-pass (two preprocessing pipelines) with per-item
  price discrepancy detection. Discrepant items are excluded from totals until
  manually reviewed.
- Plaid: Development environment, read-only products only, multiple
  institutions (BofA, Chase, Fidelity).
- LLM backend: Ollama, not LM Studio — headless service with native
  `keep_alive:0` unload support, no GUI dependency. Default model
  `qwen2.5:3b` for dev speed, `qwen2.5:7b` available via config for
  production-quality categorization.
- Receipt↔transaction FK direction: stored only as `transactions.matched_receipt_id`
  (one direction), to avoid a dual-write FK pair drifting out of sync. Reverse
  lookups go through `matching.py`.
- Sleep/wake model: normal idle sleep during the day (HFS/uploads work
  whenever awake); Task Scheduler wakes the laptop nightly (default 3am,
  configurable via `WAKE_TIME`) to run sync + LLM batch, then forces sleep
  again via a `finally`-blocked `SetSuspendState` call.
- Dependency management: conda (`environment.yml`), not plain venv/pip.
- HEIC photos: `pillow-heif` dependency added, rather than requiring an
  iPhone camera setting change.
- Dashboard launch: manual, via a desktop shortcut — not auto-launch at logon.

## 2026-08-18 — Plaid Link: iframe embedding doesn't work for OAuth banks

Found while testing the real Link flow against Chase: Link got stuck on a
loading spinner after picking a bank. Root cause: OAuth institutions (most
large US banks) redirect the whole browser tab to their own login page and
back, and that top-level redirect is silently blocked when Link is embedded
in Streamlit's `components.html` sandboxed iframe.

Fix: `plaid_link_server.py` now serves the Link UI as a real standalone page
(`GET /link`), which the Streamlit page links to via `st.link_button` so it
opens in a genuine browser tab. The same `/link` URL doubles as the OAuth
redirect target (Plaid's documented pattern), using `sessionStorage` to
carry the `link_token` and institution name across the redirect round-trip.

Along the way, also discovered (real API errors, not assumptions): Plaid
rejects `redirect_uri` values that aren't HTTPS, even for `localhost`, and
separately requires the redirect URI to be pre-registered in the Plaid
Dashboard. Generated a self-signed cert for `https://localhost:8765` (see
`docs/setup_plaid.md`) and registering the redirect URI is now a documented
one-time manual step for the account owner.

## 2026-08-18 — Native app shell (pywebview) instead of browser tabs

User feedback after the fix above still worked, but poorly: a browser tab
switch to link a bank felt disjointed, the plain unstyled helper page looked
bad, and the self-signed cert's "Not secure" warning was visible and
alarming. User explicitly asked to weigh options via `AskUserQuestion`
rather than guess; chose "one native window for everything" over a
smaller Link-only fix or full .exe packaging (deferred).

Resulting design: `native_app.py` starts both backend servers as
subprocesses and hosts the dashboard in a single chromeless `pywebview`
window; "Add an Account" opens a second real native window rather than a
browser tab. Streamlit and `native_app.py` are separate OS processes, so a
button click can't call back into pywebview directly - rather than rely on
pywebview's JS bridge reaching into Streamlit's sandboxed component iframe
(unverified, awkward to test blind), used a simple file-based signal
(`ipc.py`): Streamlit writes a small request file, `native_app.py` polls
for it. Verified end-to-end on this machine: enumerated actual OS window
titles (`EnumWindows` via PowerShell, since screenshots of native windows
aren't available) and confirmed both "HungryHungry" and "Add Bank Account"
windows genuinely opened from a simulated click.

Also replaced the plain self-signed cert with one issued by a local
`mkcert` CA, to eliminate the "Not secure" warning entirely rather than
just documenting it as expected. Installing that CA into the OS trust store
(`mkcert -install`) requires an interactive confirmation dialog - a genuine
Windows security gate around trusting a new root CA that cannot be
scripted - so this remains a one-time manual step for the user, same as the
Plaid Dashboard redirect URI registration.

Institution name is also no longer typed by the user at all - it's read
back from Plaid Link's own `onSuccess` metadata after they pick a real
institution in Plaid's own search UI, removing a field that was pure
friction (Plaid already provides a better version of it).

## 2026-08-19 — Duplicate institution links, and a real incident

Retrying the Link flow after seeing the earlier 500 error (entirely
reasonable - the user had no way to know it had partially succeeded)
created a second Plaid Item for Bank of America sharing the same `.env`
var name as the first, doubling every synced balance and transaction.
Fixed by having `exchange_public_token` detect an existing active link for
the same institution and replace it via `institutions.unlink_institution()`
before inserting the new row.

**Incident while cleaning up the pre-existing duplicate**: asked for and
got confirmation to deactivate the stale row locally
(`unlink_institution(1, revoke=False)`), described in prose but not shown
as exact code. `unlink_institution()` at the time unconditionally cleared
the `.env` token for the row being unlinked - which broke the *other*,
still-active row, since both duplicate rows shared one env var name by
construction. The live Bank of America connection stopped working as a
result. The stale row's original access token had already been
irreversibly overwritten by the second link (before any of this session's
fixes existed), so it can no longer be revoked via Plaid's API at all -
`/item/remove` requires that specific Item's own token, and there is no
recovery path for a lost one. Per explicit user direction, no further
automated changes were made to the live token/database over this.

Fixes: `unlink_institution()` now only clears the `.env` token if no
*other* active `plaid_items` row still depends on it (tested explicitly -
see `tests/test_institutions.py`). Added a "Open Plaid Portal"
(https://my.plaid.com/, confirmed via web search to be Plaid's real
consumer portal) button so the user has a robust way to revoke any
connection directly through Plaid, independent of this app's local
correctness. **Process change, added to CLAUDE.md rule 2**: any script
touching real `.env`/database/Plaid-write state must show the exact
code and get confirmation on that specific action - describing intent and
getting a "yes" is not sufficient, since a bug in the described action can
still cause damage the user didn't approve.

## 2026-08-19 — Spend was inflated 3x+, plus hierarchical categories, PDF receipts, duplicate detection

Reported numbers were wildly wrong ($13,738/30 days vs. an expected
~$2,300-3,000). Two distinct real bugs, found by diagnosing the actual
database rather than guessing:

1. **Triple-counted spend.** Three duplicate copies of every Bank of
   America account existed (leftover from the earlier institution-relinking
   incident above) - only the *accounts* were ever soft-deactivated, never
   the *transactions* tied to them, and no query anywhere filtered
   transactions by their account's active status. Fixed with the
   `active_transactions` view (see `docs/architecture.md`) as the single
   point this filter is applied, rather than patching each query
   individually (which is exactly how this bug happened in the first
   place - `process_llm.py` and `matching.py` had the same gap, silently
   wasting LLM calls re-categorizing dead duplicate rows).
2. **Credit card payments counted as new spend.** Paying off a card from
   checking was counted as spend on top of the original purchases already
   counted on the card. Added `plaid_category_detailed` (Plaid's
   `personal_finance_category.detailed`, e.g.
   `LOAN_PAYMENTS_CREDIT_CARD_PAYMENT` vs. `LOAN_PAYMENTS_MORTGAGE_PAYMENT`
   - `.primary` alone can't tell them apart) and exclude transfers and
   credit-card payments from spend. The exact taxonomy value was confirmed
   against real Plaid data before shipping the filter, not guessed.
   Backfilling the new field onto already-synced transactions required
   resetting the stored Plaid sync cursor and re-pulling full history
   (`/transactions/sync` only sends deltas) - backed up the database first
   via the new `backup_db_file()` (same pattern as `backup_env_file()`).

Separately, testing the fix surfaced that **receipt line items never had a
category at all** - the parsing prompt asked for name/price/quantity but
never `category`, and the `receipt_items` INSERT didn't include it. Every
`analytics.py` test that exercised this had used hand-inserted category
values, so the gap went unnoticed. This is exactly the mechanism the user
asked about (an Amazon order with mixed items like laundry detergent and
ramen splitting into separate categories when matched to its bank
transaction) - fixed by extending the receipt-parsing prompt to request a
category per item from the same tree used for transactions, verified with a
real end-to-end run (real Ollama call, real PDF, real match) - see
`docs/categorization.md`.

Also shipped in this pass, all per explicit request:
- **Hierarchical categories** (parent/child, e.g. "Food" > "Groceries" /
  "Dining"), replacing the flat built-in list and the just-added
  `custom_categories` table (migrated into the new `categories` table
  rather than left behind, in case a category had already been added
  through it).
- **Persistent merchant rules**: editing a transaction's category from the
  Categorization page now fixes every past transaction from that merchant
  AND is remembered for every future one, skipping the LLM entirely for
  known merchants (`categories.set_merchant_category`,
  `process_llm._apply_merchant_rules`). Merchant matching is normalized
  (punctuation/case/spacing stripped) - a literal substring match on raw
  bank text missed "Trader Joe's" vs. `SQ *TRADER JOES #123`, confirmed by
  a real test failure before the fix.
- **PDF receipt support** (e.g. an Amazon invoice export) via PyMuPDF page
  rendering ahead of the existing dual-pass OCR. Along the way, found and
  fixed a real environment issue: `TESSDATA_PREFIX` isn't set when the
  conda env's Python is invoked directly by full path (every launcher in
  this project does this deliberately, to avoid `conda run`'s Windows
  temp-file race) - OCR failed with "Could not initialize tesseract" purely
  because of how the process was launched, not a code bug in the usual
  sense. Now set explicitly, derived from `TESSERACT_CMD_PATH` rather than
  hardcoded, so it holds regardless of launch method or machine.
- **Duplicate receipt detection**: re-uploading an already-processed
  receipt (same merchant/date/total, normalized) is flagged
  (`receipts.duplicate_of_receipt_id`) and excluded from spend and
  auto-matching, surfaced on the Receipts page to confirm or reject. Never
  deletes anything - the duplicate stays in the database, just excluded
  from totals unless the user says it isn't actually a duplicate.
- Receipt filenames are now anonymized (date-prefixed random hash, never
  the original upload name) per explicit request; the reconciliation
  sweep's "already registered" check was switched from filename matching
  (which this change broke) to a SHA-256 content hash, which is more
  correct anyway - two different filenames with identical bytes are
  genuinely the same file.
