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
  categorized merchants and proposes up to 5 new top-level categories, each
  optionally with 2-4 children, shown as buttons (parent name, children as
  small text underneath) that add the whole group in one click
  (`categories.add_category_with_children`).

Removing a category (`categories.remove_category`) only takes it out of
future pick-lists - transactions that already carry that category string
keep it, since `llm_category` is free text, not a foreign key.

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
