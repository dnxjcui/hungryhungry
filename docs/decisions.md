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

## 2026-08-19 — Category deactivation, suggestion nesting, tax handling, upload dedup, background batch

All resolved via `AskUserQuestion` before implementing, across several
rounds - screenshots of the existing Manage Categories / Suggested
Categories UI prompted the first round.

- **Categories deactivate instead of delete**, toggled individually (parent
  and child both toggle independently - a parent's state doesn't affect its
  children). User's stated reasoning: "I don't want to fully remove
  categories, that's unproductive." Deactivating reassigns every *current*
  row carrying that category name to its immediate parent (or "Other" if
  none) - a deliberate, narrow exception to "historical data is never
  touched," scoped to only the one category being deactivated. Chose
  **"auto-revert on reactivation"** over a simpler "leave reassigned rows as
  they are" default - this needed real tracking machinery
  (`category_deactivations` / `category_deactivation_rows`, one row per
  event and one per row it touched) so reactivating can undo precisely what
  that deactivation changed, without clobbering a *later* manual
  recategorization made in the meantime (checked by comparing the row's
  current value against what the deactivation set it to before reverting).
  See `docs/categorization.md`.
- **LLM category suggestions now prefer nesting under an existing top-level
  category** rather than always proposing a new one - triggered by the LLM
  suggesting a redundant "Healthcare" top-level right next to an existing
  "Health" one. The suggestion prompt now lists existing top-level names and
  asks the LLM to nest when it fits; the UI distinguishes "new top-level"
  from "nested under existing X" suggestions rather than rendering both as
  the same kind of button.
- **Tax is reported as its own receipt-item line, never folded into item
  prices** - traced to real receipts where one OCR pass read an item's
  pre-tax price and the other read a tax-inclusive price for the *same*
  item, which looked exactly like a genuine per-pass price disagreement and
  got wrongly flagged needs-review. Fixed at the root (the parse prompt now
  explicitly forbids tax-inclusive item prices in either pass and asks for
  a separate `tax` field read off the receipt's own tax line) rather than
  trying to detect and repair the symptom after the fact.
- **Duplicate uploads are rejected before they touch disk** (SHA-256 content
  hash against active receipts) - the actual fix for the storage-growth
  concern the user raised, since a byte-for-byte re-upload never gets
  written in the first place. This is a different mechanism from the
  existing merchant+date+total duplicate-*receipt* detection (which runs
  after parsing and catches two *different* photos of the same physical
  receipt) - both are needed, they catch different things.
- **`data/receipts/` split into `pending/` and `processed/`** - requested so
  (a) two different photos of the same receipt can coexist without the
  upload-time hash check rejecting the second one, since the merchant+date+
  total check downstream still prevents double-counting, and (b) a single
  receipt can be reprocessed (`receipt_watcher.reprocess_receipt()`,
  triggered by a new **Reprocess** button) without touching any other
  receipt's file. **Remove** is a separate, softer soft-delete
  (`is_removed`) - recoverable via a **Restore** button, never touches the
  file.
- **Receipts page gained a full itemized breakdown** - each receipt in the
  All Receipts list is now an expander showing every parsed line item,
  category, and price, with Remove/Reprocess/Restore actions inline.
- **Save-confirmation messages no longer flash and vanish** - `st.success()`
  called immediately before `st.rerun()` is unreliable in Streamlit (the
  rerun can cut it off before the frontend renders it). Fixed on the
  Categorization and Receipts pages using the same session-state-carried-
  message pattern already used by `pages/5_Link_Bank.py`'s unlink flow:
  store the result in `st.session_state`, render it at the top of the
  script on the next run.
- **"Categorize Now" runs on a background thread** so navigating to another
  page no longer blocks on it finishing, and its progress is still visible
  (live, via `st.fragment(run_every=2)`) when navigating back to Overview.
  New module `batch_status.py` holds this as plain lock-guarded module state
  rather than `st.session_state`, since Streamlit's dashboard is one
  long-lived process serving every page - no IPC needed, unlike
  `native_app.py`. See `docs/architecture.md`.

## 2026-08-19 — Real crashes from a small model's LLM output, then two UI reworks

The native app crashed twice during a real batch run processing 18 uploaded
receipts - genuine bugs, not hypothetical, found from the actual run log:

1. `response.get(...)` raised `AttributeError: 'list' object has no
   attribute 'get'` - `qwen2.5:3b` sometimes returns a syntactically valid
   JSON **array** instead of the object shape every prompt asks for (e.g.
   just the items list, forgetting the wrapper object). `json.loads()`
   happily parses that, so nothing caught it before a caller's `.get()`
   blew up. Fixed at the source: `llm_client.chat_json()` now validates the
   parsed JSON is a `dict` and retries (same path as malformed JSON) if not,
   so no caller can ever receive a shape it didn't ask for.
2. `abs(candidate["llm_receipt_total"] - total)` raised `TypeError:
   unsupported operand type(s) for -: 'float' and 'str'` - the model
   sometimes reports a number as a JSON string (e.g. `"$12.99"`), which
   SQLite's `REAL` column affinity only converts automatically if it's an
   unambiguous numeric literal; anything else is stored as TEXT verbatim.
   Fixed with a new `process_llm._coerce_float()` helper applied everywhere
   an LLM-reported number (item price, receipt total, tax) gets stored or
   compared, including defensively at the read site in
   `_check_duplicate_receipt` in case a row written before this fix still
   holds a bad value - a single old bad value must never crash the whole
   batch.

Separately, two UI pieces shipped in the previous pass didn't hold up under
real use, both reported with a screenshot:

- **Manage Categories's chip grid wasn't actually a tree** - chips wrapped
  through a flat 6-per-row grid, so a parent and its children could end up
  visually unrelated. Reworked into a real per-parent grouping: each
  top-level chip renders alone, its children's chips render indented
  immediately beneath it with a tree connector (├─/└─) pointing back to it.
  Along with this, **deactivating a parent now cascades to deactivate all
  of its active children** (previously each category toggled fully
  independently) - required extending the tracking mechanism with
  `category_deactivations.caused_by_deactivation_id` (self-referencing) so
  reactivating the parent brings back exactly the children it took down,
  never a child that was already independently inactive for its own
  unrelated reason. Each recursive deactivate/reactivate call commits and
  closes its own connection before recursing further - SQLite only allows
  one writer at a time, so nesting writes inside one open transaction while
  recursing would have deadlocked against the child's own commit.
- **All Receipts lost its real table alignment** - the prior expander-per-
  receipt design didn't keep columns aligned, and a follow-up attempt using
  `st.dataframe` row-selection to reveal a detail panel elsewhere on the
  page didn't read as an actual per-row expand control. `st.dataframe` is a
  fixed-height grid widget with no way to expand one row's height to show
  nested content, so the fix hand-rolls the table with `st.columns` - the
  same column-width ratios for the header and every row keep it genuinely
  aligned, with a real ▶/▼ button in the last column per row that expands
  the itemized breakdown (plus Remove/Reprocess/Restore) directly beneath
  that specific row, tracked in `st.session_state`.

## 2026-08-20 — Mixed Category system

When a receipt has items spanning multiple categories (e.g. buying a cooking
knife and a towel at IKEA), the matched transaction's `llm_category` is set
to "Mixed Category". The per-category spending breakdown uses the itemized
receipt data (per-item categories from `receipt_items`), not the transaction's
label — so the pie chart / category totals are accurate even though the
transaction itself shows "Mixed Category".

Merchant rules override everything for receipt-less transactions — if the user
sets IKEA → "Other", every IKEA transaction without a receipt is now "Other".
But receipt-matched transactions are skipped by `set_merchant_category()` since
their per-item categories are authoritative.

Receipt-matched transactions show a read-only category label in the transaction
browser (italic, no dropdown) since their categorization comes from the receipt
items, not the merchant rule.

## 2026-08-20 — Merchant DB + deterministic receipt matching (planned)

Current matching is 70% amount + 30% fuzzy merchant name, which produces
false matches (e.g. "Lan City Noodle Bar" matched to an Amazon receipt by
amount alone). Redesign:

**Three new tables:**
- `merchants` — one row per normalized merchant name (auto-populated from
  `llm_normalized_merchant`). Display/grouping key.
- `merchant_raw_names` — maps each raw bank name (e.g. "AMZN MKTP US*1A2B3C")
  to its normalized merchant. Source of truth from bank data.
- `merchant_receipt_examples` — full OCR text of user-verified receipts per
  merchant, used as few-shot examples for the LLM resolution harness.

**Receipt merchant resolution (the one fuzzy step):**
1. LLM extracts merchant from OCR text (existing).
2. Fuzzy-match against `merchants.normalized_name` → top 3 candidates.
3. For each candidate, pull up to 1 stored receipt example (full OCR).
4. Second LLM call: "Given this OCR text and these example receipts for
   [Amazon], [IKEA], [Target], which merchant is this receipt from?"
   Compares receipt structures, not just names.
5. Store resolved merchant on receipt as `bank_merchant`.
6. User can correct via UI → correction saved as new example.
7. Future: add web search tool so LLM can look up unknown merchants.

**Matching (after resolution):** `bank_merchant` exact match + amount
tolerance + date window. No fuzzy scoring.

**UI:** Merchant grouping table under categorization — click normalized name
to see/edit raw bank names. Show raw bank name in grey next to normalized
name in transaction rows.

## 2026-08-21 — Tool calling removed from receipt parsing; schema-constrained output instead

Ollama's tool-calling implementation for Qwen3 models is fundamentally
broken at the template layer — multiple confirmed GitHub issues:
- [#14601](https://github.com/ollama/ollama/issues/14601): Go template
  renders `.Function` as a Go struct string, not JSON; tool calls emitted
  inside unclosed `<think>` blocks
- [#11135](https://github.com/ollama/ollama/issues/11135): Qwen3-32b
  hallucinates wrong tools and missing arguments (even at 32B)
- [#11538](https://github.com/ollama/ollama/issues/11538): After a few
  turns, model emits tool calls as plaintext instead of `<tool_call>` format
- [#15891](https://github.com/ollama/ollama/issues/15891): Broad
  confirmation that tool calling is unreliable across Qwen models in Ollama

The `sum_numbers` tool (letting the LLM verify its own item-price arithmetic)
was theoretically sound but practically broken — the model was including
receipt totals and non-item numbers in sum_numbers calls, producing wrong
sums and infinite retry loops. Root cause was Ollama's template bugs, not
our prompting.

**Replacement**: schema-constrained JSON output via Ollama's native
`/api/chat` endpoint with the `format` parameter. This guarantees valid
JSON structure. Arithmetic verification (item prices vs receipt total) is
done in Python by `_items_match_total()`, which was already the authoritative
check. The `format` parameter does NOT work through Ollama's
OpenAI-compatible endpoint (`/v1/chat/completions`) — it silently ignores
`extra_body.format`. Native API is required.

Receipt parsing was also split into two focused calls (extraction then
categorization) to reduce the cognitive load on the small model.

## 2026-08-21 — Model upgrade: qwen2.5:3b → qwen3:4b

qwen3:4b matches qwen2.5:7b on general benchmarks (MMLU, MATH, coding)
while using nearly the same VRAM as qwen2.5:3b (~2.5GB). Direct upgrade
with no tradeoffs. Production model changed from qwen2.5:7b to qwen3:8b.

## 2026-08-20 — Category restructure

"Other" renamed to "All Spending (Other By Default)" and made the single
root node. All current top-level categories (Food, Entertainment, Health,
Housing, Income, etc.) become its children. This gives the tree a proper
single-root structure instead of N sibling roots.
