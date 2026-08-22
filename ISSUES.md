# Open Issues

Compiled from user feedback in a live testing session, after building and
shipping the features described below. **Nothing in this file has been
fixed yet** - this is a handoff document (the user intends to work these
with a different LLM/session), not a plan this session executed against.
Each issue below includes the user's own words, clarifying Q&A that
resolved ambiguity, and relevant file/context pointers - but no prescribed
implementation. Do not assume any interpretation beyond what's written
here; where something is still genuinely unresolved, it's marked as such
rather than guessed at.

---

## 1. Fidelity sync shows a raw, unhelpful error message

**User's words:** "I'm still getting this error (SS'd), which I said to
ignore. Can you make a if statement to where if it's thrown by fidelity we
don't throw an error message? This message is of no use to the user."

The error (from a screenshot, shown via `st.warning(...)` on the Overview
page after clicking Sync Now):

```
Synced with 1 issue(s): Sync failed for Fidelity: Status Code: 400 Reason:
Bad Request ... "error_code": "ADDITIONAL_CONSENT_REQUIRED", "error_message":
"client does not have user consent to access the PRODUCT_TRANSACTIONS
product" ...
```

**Context worth knowing:** `plaid_items` has a `kind` column
(`'bank'` vs `'brokerage'`), added specifically because Fidelity-type
brokerage-only Items never get transactions consent and calling
`/transactions/sync` on them always fails this way (see
`docs/decisions.md`, the "kind" column notes in
`src/hungryhungry/db/db_setup.py`, and `_backfill_brokerage_kind()` in the
same file). `sync_plaid.py` is presumably supposed to skip the
`/transactions/sync` call entirely for `kind='brokerage'` items. This error
still surfacing means that skip either isn't happening for this specific
Item, or isn't implemented as expected - **not independently
re-investigated in this session, per explicit instruction.**

**Resolved via Q&A:** User does NOT want investigation into why the skip
isn't preventing the call - just suppress the user-facing message for this
error specifically. Exact words: *"Just put this in the ISSUES.md. Add your
context but don't attempt to fix or investigate anything else."*

**What's wanted:** An if-statement (likely in `sync_plaid.py` and/or
`app.py`'s Sync Now handler) that recognizes this specific
`ADDITIONAL_CONSENT_REQUIRED` error - presumably scoped to Fidelity/
brokerage-kind items specifically, not all sync errors generally - and
does not surface it to the user as a warning. Whether it should still be
logged server-side (for debugging) vs. fully silent wasn't specified.

---

## 2. "Last synced" timestamp has no timezone label

**User's words:** "The 'Last synced' seems to be of a different time zone.
Make sure it's EST, or at least it states what timezone it is."

Displayed on `app.py`'s Overview page: `st.caption(f"Last synced:
{last_sync['last_synced_at']} ...")`, sourced from
`plaid_items.last_synced_at`, which is written via naive
`datetime.now().isoformat()` (no timezone info recorded) in `sync_plaid.py`.

**Resolved via Q&A:** User chose the lighter option -
*"Quick label only (Recommended if already correct)"* - i.e. assume the
underlying local-machine timestamp is already correct Eastern time, and
just add a timezone label to what's displayed, rather than a full
timezone-aware storage/conversion rework. Scope was framed around "Last
synced" specifically; whether other timestamps shown elsewhere in the app
need the same label wasn't asked or answered - worth confirming before
generalizing this beyond the one display the user pointed at.

---

## 3. Category tree - wrong shape, collapses on click, and must not be an interactive canvas

This went through several rounds of clarification; the user was explicit
that earlier attempts (both this session's chip-grid version and its
streamlit-flow-component/React-Flow version) missed the mark. Read all of
this section before attempting a rebuild.

**User's words (verbatim, first pass):**

> It's not a horizontal tree like I asked for, with a top-level
> (unclickable node) that says "Misc" with a child node being each
> category. For some reason each category has its own child, which is not
> what I asked for. Also, I click on a category and everything collapses
> into the same space, so clear issue there.
>
> Also, I specifically asked for no interactive environment. I want this
> layout to be baked into the GUI. It should dynamically resize depending
> on how many nodes are in there, etc. but all of this functionality
> should be pretty easily programmeable considering it's basically a
> leetcode medium. I DO NOT WANT a separate environment that I can click
> and drag around in. This overcomplicated things and makes it ugly.
>
> Lastly, since it collapses, I have no way of verifying if clicking on a
> parent node also blots out the children node.
>
> And to clarify, if I deactivate a child node, all the items under the
> child node should immediately populate into the parent node above it.
> This way, if I grey everything out, then everything becomes misc, if I
> grey out dining, those dining items just become "Food", etc. etc.

### 3a. Tree shape

**Resolved:** The tree has ONE root, and the root is the user's real
**"Other"** category (not a cosmetic/virtual node - "Misc" in the user's
first message and "Other" are the same thing; the user assumed the
existing category was labeled "Misc" and clarified they mean the real
`categories` row named "Other"). The root is not independently clickable
(you cannot deactivate "Other" - this already matches
`categories.FALLBACK_CATEGORY` / `deactivate_category()`'s existing guard
against deactivating "Other").

Depth is explicitly **not capped at any fixed number of levels**:

> It's not three levels. It's however many levels we add. But the levels
> keep stacking, they're not limited to three, even if it's three right
> now.

This is an important dependency to flag: the current data model
(`categories` table, `parent_id`) and all of `categories.py`
(`get_category_tree()`, `deactivate_category()`/`reactivate_category()`'s
cascade logic, `_render_category_tree_for_prompt()` in `process_llm.py`,
etc.) are written and documented throughout as a **strictly two-level
tree** (top-level + one level of children, enforced nowhere by the schema
but assumed everywhere in code/comments/docs). Building a tree
*visualization* that supports arbitrary depth is one thing; actually
supporting arbitrary-depth categories (adding a category under a category
under a category) would require auditing and likely rewriting a
meaningfully larger surface area than just the Categorization page. It's
unclear from the conversation whether the user wants the *visualization*
to simply be written generically/recursively (so it doesn't hard-code "two
levels" even though today's data only ever has two), or whether they
actually want the underlying category system to support real arbitrary
nesting going forward. **This distinction was not explicitly asked and
should be confirmed before starting**, since the two scopes are very
different sizes of work.

### 3b. The "collapses into the same space" bug

Real, reported bug in this session's now-superseded implementation
(`streamlit-flow-component`): clicking a node to toggle it caused the
entire diagram to visually collapse, with nodes overlapping. Suspected
(not confirmed) root cause: the click handler rebuilt a brand new
`StreamlitFlowState` with every node's `pos` reset to `(0, 0)` after a
toggle, and the layout engine may not have been correctly re-triggered to
recompute positions on that rebuilt state. This bug is moot if
streamlit-flow-component is abandoned (see 3c), but is documented here in
case any part of that approach or its lessons carries forward.

Because of this bug, the user was never able to visually confirm whether
clicking a parent node correctly shows its children turning inactive too
(the cascade-deactivate behavior - see 3d) - this still needs visual
verification once the tree renders correctly.

### 3c. Must not be a separate interactive canvas

**User's words:** "I specifically asked for no interactive environment...
I DO NOT WANT a separate environment that I can click and drag around in.
This overcomplicated things and makes it ugly." And on whether to keep
iterating on streamlit-flow-component vs. try something else: *"Don't
suggest anything on next approach. My only suggestion is maybe streamlit
isn't the way to go. I don't mind having to redesign the entire GUI around
this, because this currently sucks ass."*

This is a significant, explicitly-stated option on the table: **the user
is open to moving off Streamlit entirely** if that's what it takes to get
a UI that doesn't feel like disconnected, sandboxed widgets. That's a much
bigger decision than this one tree feature and should probably be
surfaced as its own explicit question/conversation before committing to
it, rather than inferred as a mandate from this one comment - but it's the
user's own stated position and shouldn't be silently ignored either.

**Resolved via more targeted Q&A (assuming Streamlit is kept for now):**
Clicking a node should still directly toggle it (deactivate/reactivate) -
just with all canvas chrome removed (no drag, no pan, no zoom, no
iframe-sandboxed component). Build approach: the same pattern established
for the Receipts page rework in this session - static HTML/CSS rendered
via `st.markdown(unsafe_allow_html=True)`, matching the app's dark theme
exactly (see `src/hungryhungry/pages/4_Receipts.py`'s "All Receipts"
section for the established visual language: CSS custom properties/colors
`#0e1117` background, `#262730`/`#363945` borders, `#9098a8` muted text),
with real Streamlit buttons layered in only for the actual click actions
(same reasoning as Remove/Reprocess/Restore on the Receipts page - raw
HTML via `unsafe_allow_html` can't contain live Streamlit widgets, so
anything that needs a Python-side effect has to be a real button
positioned in the normal page flow, not embedded inside the HTML string).

Node positions: computed by a simple custom layout algorithm (subtree-
width-based - the user's own framing: "pretty easily programmeable
considering it's basically a leetcode medium," i.e. a classic tree-layout
problem, not something to reach for a graphing library over). Connecting
lines between nodes were not re-discussed in this final round - worth
confirming whether the user still wants literal drawn lines (harder to do
robustly with static HTML/CSS at arbitrary tree depth - was flagged
earlier in this session as the one part that's NOT easily achievable with
plain positioned HTML, see `docs/decisions.md`'s 2026-08-19 entries) or
whether pure spacing/indentation (no drawn lines) is now acceptable given
the "baked into the GUI" constraint.

### 3d. Confirmed (not new) behavior: cascade reassignment

**User's words:** "if I deactivate a child node, all the items under the
child node should immediately populate into the parent node above it. This
way, if I grey everything out, then everything becomes misc, if I grey out
dining, those dining items just become 'Food', etc. etc."

This matches the already-implemented behavior in
`categories.deactivate_category()` (reassign to immediate parent, or
"Other" for a top-level category) and its cascade-to-children logic added
earlier in this session (`caused_by_deactivation_id` tracking, see
`docs/categorization.md`). This is *not* a new feature request - it's the
user re-confirming expected behavior because the visual bug (3b) made it
impossible to verify. Once the tree renders correctly, this should already
work; verify rather than reimplement.

---

## 4. Possible Duplicates section needs prices AND a swipe-style compare UI

**User's words:** "I asked earlier to make the 'Possible Duplicates'
section also include price of the receipt. I'm reconsidering now, not
ONLY DO I WANT YOU TO INCLUDE THE PRICE of both receipts, I want it to be a
slide-carousel (sort of Tinder-esque swipe style) with side-by-sides
showing pictures of each receipt."

Current implementation: `src/hungryhungry/pages/4_Receipts.py`'s
"Possible Duplicates" section shows merchant/date/total as plain text with
Confirm/Not-a-duplicate buttons (`process_llm._check_duplicate_receipt`
does the actual matching in `process_llm.py`).

**What's wanted (new, not yet scoped in detail):**
- Both the flagged receipt's and the original receipt's **prices** shown
  side by side (currently only the flagged one's total is shown, plus a
  reference to the original's id/date, not its total).
- A **swipe-carousel UI** (explicitly compared to Tinder) showing the
  actual receipt **images** (or PDF pages) of both receipts side by side
  for visual comparison, not just text fields.

This is a substantial UI addition with real open questions not yet asked:
what swipe gesture/library to use (Streamlit has no native swipe-carousel
primitive - this likely needs either a custom component or a creative
static-HTML/CSS approach, similar tension to the tree/table discussions
above), what "swipe" should DO (confirm vs. reject the duplicate?
navigate between multiple pending duplicate pairs?), and how to render a
PDF receipt's image inline (existing PDF receipts are stored as `.pdf`
files - `ocr.py` rasterizes them via PyMuPDF for OCR, but nothing currently
extracts a displayable image from a PDF for the UI).

---

## 5. Categorize Now progress bar doesn't show model-loading time

**User's words:** "Bar shows up but does not show the model loading. As
soon as the model loads everything processes really quickly, but from a
user end it hangs for like 10 seconds then finishes instantly. If we can't
get a progress bar for the model loading that's fine, but I still want to
see a message saying something like 'model loading into memory'."

Confirms the batch progress bar itself (added this session -
`src/hungryhungry/batch_status.py`, wired into `app.py`) is visible and
working. The gap: there's a real, user-visible dead period before the
first progress update arrives, corresponding to Ollama loading the model
into memory/VRAM before the first LLM call returns. `llm_client.py`
doesn't currently distinguish "waiting on model load" from "waiting on the
first inference call" - both look identical from the caller's side (a
blocking HTTP call to Ollama's chat endpoint). A real numeric
percentage for model-load progress isn't achievable (Ollama's API doesn't
expose it) - user has explicitly accepted this and only wants a static
status message change during that phase (e.g. "Loading model into
memory..." shown in place of / before the batch percentage), not a fake
progress bar.

---

## 6. Receipts table: icon buttons, chevron position, date+time

**User's words (with screenshot):** "the table layout is still weird, I'd
prefer the remove/reprocess to just be an X symbol and a circle arrow
(refresh-esque) symbol on the right side of each receipt row. Upon
hovering on these buttons, they should say 'remove receipt' or 'reprocess
receipt'. The chevron should go on the left side and be the first thing on
the left side, left of the date. The date should also include time."

Current layout (`src/hungryhungry/pages/4_Receipts.py`, "All Receipts"
section, the static-HTML `<details>`/`<summary>` table built earlier this
session): columns left-to-right are Date, Merchant, Total, Processed,
Discrepancy, Match status, then the expand chevron (▶) on the far right;
Remove/Reprocess render as full-width-label Streamlit buttons in a row
below the expanded detail panel, not inline in the row itself.

**Resolved via Q&A:**
- Icons: plain Unicode/text symbols (✕ for remove, ↻ for reprocess), not
  inline SVG - "matches today," lower effort, no new dependency either
  way but this was the explicit preference.
- Hover: native browser tooltips (an HTML `title` attribute) showing
  "remove receipt" / "reprocess receipt" - implied by the request, not
  explicitly asked as a separate question, so confirm the mechanism if it
  matters (vs. a custom-styled tooltip).
- Remove stays a single click, no added confirmation step - "matches
  today."
- Chevron moves to the **first position on the left**, before the date
  column (currently it's the last column on the right).
- Icon buttons (X and refresh) move to the **right side** of each row.
- Date column should show **date AND time**, not just date. Which
  timestamp field to surface wasn't specified - `receipts.date` is
  currently a `DATE`-only column (the receipt's inferred purchase date,
  via `date_source`: `file_mtime`/`ocr`/`user`), separate from
  `receipts.uploaded_at`/`created_at` (real datetimes, when the row was
  inserted). Worth clarifying which timestamp the user actually means
  before implementing - purchase date+time (which `ocr`/`user`-sourced
  dates may not even have a time component to show) vs. upload time.

Since the icon buttons need to trigger real Python actions (Remove/
Reprocess write to the database) the same static-HTML-plus-real-button
constraint from the tree discussion (3c) applies here too - the icons
likely need to be real small Streamlit buttons (just styled to look like
inline icons via CSS) rather than raw HTML, unless a way is found to route
raw-HTML-embedded clicks back to Python (query params, a custom
component, etc. - not attempted this session).

---

## 7. Reprocess appears to make receipt data vanish

**User's words:** "upon hitting reprocess on one of the receipts, now it's
just gone." Follow-up, once asked whether the row truly vanished or just
looked odd: *"Can't refresh/reload without restarting the app, so not
going to even test that. I'm saying the data disappears, and it just says
'Not processed yet'. I believe the image of the receipt is still there,
the data we got from it is gone though. It doesn't truly reprocess the
receipt, it just unloads it so when I go back to the app overview and hit
'Categorize now' it gets processed then."**

Once described precisely, **this matches `reprocess_receipt()`'s actual,
intended behavior** (`src/hungryhungry/receipt_watcher.py`): it resets the
receipt to an unprocessed state (clears OCR text, LLM merchant/total,
deletes its `receipt_items` rows, clears any transaction match) and moves
the file back to `data/receipts/pending/`, specifically so the *next*
Categorize Now run redoes OCR+parsing for that one receipt - it is not
meant to reprocess synchronously in place. The docstring and
`docs/categorization.md` describe this as intentional.

**This is most likely a UX/communication gap, not a data-loss bug** - the
user's own account confirms the file is still there and the row correctly
shows "(not processed yet)," which is the designed post-reprocess state.
Nothing here suggests actual data loss. That said, this wasn't
independently re-verified against the real database in this session (per
the "do not work on/investigate this" instruction), and the user was
notably not able to test whether the row is genuinely stable across a
reload (couldn't refresh without restarting the whole native app). Two
real open questions:
- Should the UI communicate this more clearly (e.g. a message on click:
  "Reset - click Categorize Now on Overview to reprocess" - note this
  message text already exists as the `receipt_action_result` toast, so the
  user may not have seen/registered it) rather than the row just silently
  changing?
- Does the user actually want Reprocess to behave differently - e.g.
  synchronously reprocess that one receipt immediately, inline, rather
  than requeuing it for the next full batch run? This wasn't asked
  directly and is worth confirming, since it would be a real behavior
  change, not just messaging.

### Related, smaller bug: chevron rotation origin

**User's words:** "The chevron also flips up, doesn't seem to rotate about
its center of mass but instead a different point of origin."

The expand arrow's CSS (`.hh-arrow` / `details.hh-receipt[open] .hh-arrow`
in `src/hungryhungry/pages/4_Receipts.py`) rotates via `transform: rotate(90deg)`
with no explicit `transform-origin` set, so it rotates around its default
origin (top-left of the element's box, not its visual center) - a real,
straightforward CSS bug, not investigated/fixed here per instruction. Not
asked how disruptive this looks in practice (purely cosmetic vs. visibly
overlapping other content) - worth a quick look before fixing, though the
likely fix (`transform-origin: center`) is low-risk either way.
