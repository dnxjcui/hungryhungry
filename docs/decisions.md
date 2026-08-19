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
