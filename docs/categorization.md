# Categorization System

How spending gets categorized, how that stays consistent over time, and how
double-counting is prevented when both a bank transaction and a receipt
exist for the same purchase.

## Category tree

Categories live in the `categories` table (`categories.py`), not a hardcoded
Python list - a two-level tree: `parent_id IS NULL` = top-level (e.g.
"Food"), `parent_id` set = a child of that category (e.g. "Groceries" under
"Food"). Seeded once via `schema.sql` (idempotent `INSERT OR IGNORE`):

```
Food        -> Groceries, Dining
Transportation
Utilities
Entertainment
Shopping
Health
Housing
Income
Subscriptions
Other
```

Both the transaction-categorization prompt and the receipt-item-parsing
prompt (`process_llm.py`, `_render_category_tree_for_prompt()`) are given
this full tree and asked to prefer the most specific child they're
confident about, falling back to the parent when they can't tell (e.g. a
bare "Amazon" charge with no other detail should land on a general
category, not a guessed-at child).

### Adding categories

- **Manually**, on the Categorization page: a name plus an optional parent.
- **LLM-suggested**: `process_llm.suggest_categories()` samples recent
  categorized merchants and proposes up to 5 new categories. For each, the
  LLM is shown the existing top-level names and asked to prefer nesting the
  suggestion under one of them (e.g. "Flights" under an existing "Travel")
  rather than always inventing a new top-level sibling - it only proposes a
  genuinely new top-level (optionally with its own 2-4 children) when
  nothing existing fits. The Categorization page shows nested suggestions
  with a caption naming the existing parent, and new-top-level suggestions
  with their children as small text underneath, so the two cases read
  differently rather than looking like the same kind of button. A `parent`
  the LLM names that isn't actually an existing top-level (hallucinated,
  misspelled, or a child name) falls back to treating the suggestion as a
  new top-level rather than silently dropping it or nesting it under the
  wrong thing.

### Deactivating categories (not deleting)

There's no hard delete - only `categories.deactivate_category()` /
`reactivate_category()`, toggled per-category from the Categorization page's
Manage Categories chip tree - each top-level category's chip sits above its
children's chips, indented and pointing back to it with a tree connector
(├─/└─).

**Deactivating a parent cascades to all of its active children** (per
explicit request - a parent's chip taking down its children rather than
leaving them independently on). Deactivating a category (parent or child):

1. Hides it from every pick-list going forward - the categorization prompt,
   the receipt-parse prompt, the suggestion prompt's "existing top-level
   names", and the Browse & Edit dropdown (`get_category_tree()` /
   `get_all_category_names()` both default to active-only;
   `include_inactive=True` is used only by the management UI itself, so it
   can still show and reactivate what's hidden).
2. Reassigns every **current** row carrying that exact category name -
   across `transactions.llm_category`, `receipt_items.category`, and
   `merchant_category_rules.category` - to its immediate parent, or to
   "Other" if it has none (a top-level category, a category that's already
   lost its parent, **or a category whose parent is being deactivated in
   this same cascade** - reassigning a child's usages into a parent that's
   about to be hidden too would defeat the point, so that case also falls
   through straight to "Other"). This is a deliberate, explicit exception to
   "historical data is never touched by a category change" - the user asked
   for exactly this behavior, so it only applies to the category(ies) being
   deactivated, not as a side effect of any other action.
3. Records the event and every row it touched in `category_deactivations` /
   `category_deactivation_rows`, so reactivating can undo precisely this -
   including which children got taken down as part of THIS deactivation
   specifically, via `category_deactivations.caused_by_deactivation_id`
   (self-referencing: a cascaded child's own deactivation event points back
   at the parent's).
4. Recurses into every still-active child (`deactivate_category` calls
   itself per child, each getting its own deactivation event with
   `caused_by_deactivation_id` set to the parent's). A child that's already
   independently inactive when the parent deactivates is left alone - no
   new event is created for it, so it's never attributed to the parent.

Reactivating a category finds its most recent un-reverted deactivation and,
for each row it reassigned, reverts it back to the category's name - **but
only if that row's category still equals what the deactivation set it to**.
If the user manually recategorized that row again in the meantime (moved it
somewhere else entirely), reactivation leaves it alone rather than
clobbering a later, more specific choice. It then recurses into every child
whose deactivation was *caused by* this one (via
`caused_by_deactivation_id`) and reactivates those too - a child that was
already independently inactive before the parent's deactivation (unrelated
to it) is never resurrected, since no event ties it back to the parent's.
Deactivate/reactivate cycles stack correctly at every level - each
deactivation gets its own event row, and reactivation only ever reverts the
latest un-reverted one for that specific category, so toggling on and off
repeatedly can't cross-contaminate what it reverts.

Because deactivating a parent normally cascades to its children, an active
child under an inactive parent is rare but still possible (e.g. the child
was reactivated on its own afterward, independent of the parent). When it
happens, that child has no usable group label to render under in the
categorization/receipt-parse prompts -
`process_llm._render_category_tree_for_prompt()` lists it as a standalone
entry in that case, rather than dropping it or nesting it under a parent
name that's no longer a valid pick-list target.

Implementation note: each recursive call opens and commits its own database
connection before recursing further, rather than nesting writes inside one
open transaction - SQLite only allows one writer at a time, so recursing
while the outer connection's transaction is still open would deadlock
against the child's own commit.

The fallback category itself ("Other") can't be deactivated -
`deactivate_category` raises rather than leaving the whole reassignment
chain with nowhere to land.

## Merchant rules: "every transaction from this merchant, forever"

Editing a transaction's category on the Categorization page's browse/edit
table doesn't just fix that one row - it calls
`categories.set_merchant_category(merchant_name, category)`, which:

1. Upserts a row in `merchant_category_rules` (one row per merchant name).
2. Immediately bulk-updates every existing transaction from that merchant.
3. Is checked automatically on every future categorization run
   (`process_llm._apply_merchant_rules`, called before the LLM even runs) -
   a known merchant's transactions get the rule's category directly,
   skipping the LLM call entirely.

Matching is normalized (`categories.normalize_for_matching`): case, spacing,
and punctuation are stripped before comparing, so "Trader Joe's" matches the
raw bank string `SQ *TRADER JOES #123` despite the apostrophe. Matches by
exact normalized `llm_normalized_merchant` first, falling back to a
substring match against `raw_name` for transactions that haven't been
normalized by the LLM yet.

## Receipt items get their own categories too

Each parsed receipt item (`receipt_items.category`) is categorized by the
same LLM call that extracts it (`process_llm._build_receipt_parse_prompt`),
using the same category tree. This is what makes the Amazon example work:
an order containing both laundry detergent and ramen gets split into two
line items with two different categories, not left as one lump under
whatever category the bank transaction itself carries.

## Double-counting prevention

Implemented once, in `analytics.py`, never duplicated per-chart:

- **A transaction's own `amount` is always the source of truth for its
  dollar value.** Receipts never add a dollar amount on top of a matched
  transaction - only a category breakdown of it.
- **Matched to a receipt with verified items**: the transaction's single
  category is replaced by that receipt's per-item breakdown (Tide under one
  category, ramen under another) - same total dollar amount, split
  differently.
- **Matched to a receipt with no verified items yet** (e.g. still flagged
  for discrepancy review): falls back to the transaction's own category, so
  the spend doesn't just disappear from charts while awaiting review.
- **Not matched to any transaction** (e.g. a cash purchase, or an emailed
  invoice for a purchase that never hits a bank feed): the receipt's own
  items ARE new spend - this is the only case where a receipt adds a dollar
  amount rather than just re-categorizing one that already exists.
- **If you have no receipt at all**: the transaction just keeps whatever
  category you (or the LLM, or a merchant rule) assigned it. This is the
  "defaults to the label I assigned it earlier" case.

See `matching.py` for how a receipt gets linked to a transaction in the
first place (amount + date window + merchant-name similarity, auto-linking
only on a clear, unambiguous winner - an ambiguous case is left for manual
review on the Receipts page rather than guessed at).

## Tax is reported separately, never folded into item prices

Item prices (`receipt_items.price_final`) are always the pre-tax, sticker
price - the receipt-parse prompt explicitly instructs the LLM to report
pre-tax prices in BOTH OCR passes and never distribute tax into an item's
price. This was fixed after real receipts showed one OCR pass reading an
item's tax-inclusive price and the other reading its pre-tax price, which
looked exactly like a genuine per-item price disagreement and got
needs-review-flagged even though nothing was actually wrong with the OCR.

Tax itself is read directly off the receipt's own printed tax line via a
separate `"tax"` field in the parse response (not derived by subtracting
summed item prices from the total, which would also silently absorb any
other parsing error into the tax figure) and inserted as its own
`receipt_items` row - `item_name="Tax"`, `category="Other"` (tax isn't
attributable to any single item's category), `include_in_totals=1`,
auto-verified (a single printed number has no second OCR pass to disagree
with). The receipt's overall `total` still means "final amount actually
paid, tax included" - only the per-item breakdown keeps tax separate.

## Duplicate receipt detection

Uploading the same receipt twice (e.g. re-uploading an Amazon invoice PDF
you'd already processed) would otherwise silently double the "unmatched
receipt adds new spend" case above. `process_llm._check_duplicate_receipt`
runs right after parsing, comparing the newly parsed receipt's merchant
(normalized, substring match - "Amazon" vs "Amazon.com" counts as the same
merchant), date (exact), and total (within a cent) against every other
already-processed, non-duplicate receipt.

A match sets `receipts.duplicate_of_receipt_id` and
`match_status='manually_unmatched'` - the latter is what actually excludes
it from spend and from ever being auto-matched to a transaction (both
`analytics.py` and `matching.match_all_pending()` only consider
`match_status='unmatched'` receipts). Nothing is deleted - the duplicate
receipt and its parsed items stay in the database, just excluded from
totals, and it's surfaced on the Receipts page's **Possible Duplicates**
section for the user to confirm (leave excluded) or reject (a false
positive - clears the flag and lets it match normally).

## PDF receipts

Beyond photos, the Receipts page accepts PDF invoices (e.g. an Amazon order
export) - `ocr.py` renders each page to an image via PyMuPDF before running
the same dual-pass OCR used for photos; a multi-page PDF's pages are
concatenated per pass. Verified end-to-end against a real synthetic invoice
containing "Tide Laundry Detergent" and "Ramen Noodles" - both were
extracted, categorized, and correctly split when the receipt matched a
single Amazon bank transaction (see `docs/decisions.md`).

## Rejecting duplicate uploads before they touch disk

The duplicate-*receipt* detection above (merchant+date+total, after both
have been OCR'd and parsed) is a different problem from a duplicate
*upload* - re-selecting and re-saving the exact same file, which would
otherwise waste storage writing an identical copy that then has to be OCR'd
and parsed again just to be flagged as a content duplicate downstream. That
case is caught immediately, before the file is ever written:
`receipt_watcher.register_receipt_bytes()` / `register_receipt()` hash the
incoming bytes (SHA-256, the same `source_hash` already used for the HFS
reconciliation sweep) and check for an existing **active** (`is_removed =
0`) receipt with that exact hash first. A match is rejected outright
(`ValueError`, shown as a "Skipped" warning on the Receipts page's upload
button) rather than written to `pending/` at all. Checking only active
receipts is deliberate - a removed receipt's hash doesn't block a
re-upload, so "Remove" + re-upload the same file for a clean re-process
still works.

This only catches byte-for-byte identical files. Two different photos of
the same physical receipt (different bytes, same real-world purchase) are
NOT caught here - that's exactly what the merchant+date+total duplicate
detection above is for, running later, after both have been parsed into
comparable data.

## Receipt file storage: pending/ vs. processed/

`data/receipts/` splits into `pending/` (uploaded but not yet OCR'd/parsed)
and `processed/` (done) - `receipt_watcher.move_to_processed()` relocates a
file the moment `process_llm.parse_receipts()` finishes with it, updating
`receipts.image_path` to match. The split exists for two reasons, both
explicitly requested:

- **Two different photos of the same physical receipt** can both be
  uploaded and kept (each is a distinct file, so the upload-time hash check
  above doesn't reject the second one) without inflating spend - the
  merchant+date+total duplicate check still excludes the second one from
  totals once both are parsed, exactly as before this split existed. The
  split doesn't change *whether* something counts as a duplicate, only
  keeps the working folder (`pending/`) small regardless of how many
  receipts have ever been processed.
- **Reprocessing one receipt never touches any other file.** The Receipts
  page's per-receipt **Reprocess** button
  (`receipt_watcher.reprocess_receipt()`) deletes that receipt's parsed
  `receipt_items` (regenerable output, not source data), clears its
  OCR/LLM/match state and any transaction it was matched to, and moves its
  file back to `pending/` - the next Categorize Now run picks up only that
  one file, not a full re-scan of everything ever uploaded.

**Remove** (`receipt_watcher.remove_receipt()`) is a separate, softer
action - sets `receipts.is_removed = 1` and clears any transaction match,
but leaves the file and row exactly where they are (recoverable via
**Restore** on the Receipts page). Every OCR/parse/match/analytics query
over `receipts` filters `is_removed = 0`, so a removed receipt behaves as
if it were never uploaded without actually losing it - consistent with
never hard-deleting real data.
