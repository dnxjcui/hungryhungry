"""Nightly LLM batch orchestration.

Steps, in order: categorize transactions -> OCR un-OCR'd receipts -> parse
OCR'd-but-unparsed receipts into items (with discrepancy detection) -> match
receipts to transactions (matching.py) -> unload the model.
`llm_client.unload_model()` is deliberately called only once, at the very
end of everything that uses the model, per the "never stay loaded" design
goal - so new steps must be inserted before that final call, not after.

Also callable on demand (not just from the nightly wake window) via the
"Categorize Now" button on the Overview page - run_batch() is the same
function either way.
"""

from __future__ import annotations

import datetime as dt
import difflib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from hungryhungry import categories, config, llm_client, matching, merchant_resolution, ocr, receipt_watcher, web_search
from hungryhungry.db import db_setup
from hungryhungry.llm_client import LLMJSONError
from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)

BATCH_SIZE = 20


def _coerce_float(value) -> float | None:
    """Every prompt asks the LLM for numeric JSON values (price, total, tax),
    but a small model sometimes emits a numeric-looking STRING instead (e.g.
    "12.99" or "$12.99") - confirmed by a real crash where a receipt's total
    got stored as text (SQLite's REAL column affinity only converts a
    TEXT value if it's an unambiguous number - "$12.99" isn't) and a later
    float comparison blew up with 'unsupported operand type(s) for -: float
    and str'. Used everywhere an LLM-reported number gets stored or compared
    against, so a stray string degrades into a clean float (stripping
    currency symbols/commas) or None, never corrupts the database or crashes
    downstream arithmetic."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        cleaned = re.sub(r"[^0-9.\-]", "", value)
        try:
            return float(cleaned) if cleaned else None
        except ValueError:
            return None
    return None


_ROOT_CATEGORY_NAME = "All Spending (Other By Default)"
_ROOT_NAMES = {_ROOT_CATEGORY_NAME, "All Income"}


def _register_merchant(conn, raw_name: str, normalized: str) -> None:
    existing = conn.execute(
        "SELECT id FROM merchant_raw_names WHERE raw_name = ?", (raw_name,)
    ).fetchone()
    if existing:
        return
    merchant = conn.execute(
        "SELECT id FROM merchants WHERE normalized_name = ?", (normalized,)
    ).fetchone()
    if merchant:
        merchant_id = merchant["id"]
    else:
        conn.execute(
            "INSERT INTO merchants (normalized_name) VALUES (?)", (normalized,)
        )
        merchant_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.execute(
        "INSERT OR IGNORE INTO merchant_raw_names (raw_name, merchant_id) VALUES (?, ?)",
        (raw_name, merchant_id),
    )


def _render_category_tree_for_prompt() -> str:
    """Recursive rendering of the category tree for LLM prompts. Uses
    indentation to show nesting at any depth. Skips the structural root
    node and renders its children as the top level."""
    tree = categories.get_category_tree(include_inactive=True)
    lines: list[str] = []

    def _render(nodes: list[dict], depth: int = 0) -> None:
        indent = "  " * depth
        for node in nodes:
            active_children = [c for c in node.get("children", []) if c["is_active"]]
            if not node["is_active"]:
                _render(active_children, depth)
                continue
            if node["name"] in _ROOT_NAMES:
                _render(active_children, depth)
                continue
            if active_children:
                child_names = ", ".join(f'"{c["name"]}"' for c in active_children)
                lines.append(f'{indent}- "{node["name"]}" - or more specifically: {child_names}')
                _render(active_children, depth + 1)
            else:
                lines.append(f'{indent}- "{node["name"]}"')

    _render(tree)
    return "\n".join(lines)


def _get_category_examples(conn, max_per_cat: int = 5) -> str:
    rows = conn.execute(
        "SELECT llm_category, llm_normalized_merchant FROM active_transactions "
        "WHERE llm_category IS NOT NULL AND llm_normalized_merchant IS NOT NULL "
        "ORDER BY llm_category"
    ).fetchall()

    examples: dict[str, list[str]] = {}
    for row in rows:
        cat = row["llm_category"]
        merchant = row["llm_normalized_merchant"]
        if cat not in examples:
            examples[cat] = []
        if merchant not in examples[cat] and len(examples[cat]) < max_per_cat:
            examples[cat].append(merchant)

    if not examples:
        return ""

    lines = ["\nExamples of how transactions have been categorized so far:"]
    for cat in sorted(examples):
        merchants = ", ".join(examples[cat])
        lines.append(f'  "{cat}": {merchants}')
    return "\n".join(lines)


def _build_categorization_prompt(conn, web_context: dict[str, str] | None = None) -> str:
    """Rebuilt on every call (not a module-level constant) so a category the
    user just added via the Categorization page is immediately available on
    the next categorization run, no restart."""
    examples = _get_category_examples(conn)

    web_section = ""
    if web_context:
        lines = ["\nFor context about some merchants (from web search):"]
        for name, ctx in web_context.items():
            lines.append(f'  "{name}": {ctx[:200]}')
        web_section = "\n".join(lines)

    return f"""You are a personal finance transaction categorizer.
You will be given a JSON array of bank transactions, each with an id, a raw
merchant name, an amount, and a date.

IMPORTANT - amount sign convention: a POSITIVE amount is money leaving the
account (an expense/purchase) - it is NEVER "Income", regardless of what the
merchant name sounds like (e.g. a tuition "ePay" or a bill payment is an
expense, not income, even though "pay" appears in the name). A NEGATIVE
amount is money coming into the account (a deposit, refund, or paycheck) -
use "Income" only for these.

The category list is a tree - some categories have more specific children
listed after "or more specifically". Prefer the most specific child you're
confident about; use the parent name only when you can't tell which child
applies (e.g. "Amazon" alone, with no further detail, could be almost
anything - use the general parent, not a guessed child).

CRITICAL: you MUST use ONLY the exact category names listed below. NEVER
invent or create a new category name. If nothing fits well, use the
closest parent category from the list.

Available categories:
{_render_category_tree_for_prompt()}
{examples}
{web_section}
For each transaction, determine:
- category: an EXACT name from the list above (parent OR child) — never invent a new one
- normalized_merchant: a clean, human-readable merchant name (e.g.
  "SQ *TRADER JOES #123" -> "Trader Joe's")

Respond with ONLY a JSON object of this exact shape, no markdown, no
explanation:
{{"results": [{{"id": <int>, "category": "<string>", "normalized_merchant": "<string>"}}, ...]}}
"""


SUGGEST_CATEGORIES_SYSTEM_PROMPT_TEMPLATE = """You will be given a JSON array
of real bank transaction merchants and their current categories, from a
personal finance app. The EXISTING category tree is:
{category_tree}

The EXISTING top-level categories are: {top_level_names}

Suggest up to 5 new categories that would meaningfully improve organization
for THIS person's actual spending patterns, based on merchants that seem
miscategorized or awkwardly grouped under the current tree. For each
suggestion, decide whether it's:

1. A new CHILD of one of the EXISTING top-level categories listed above -
   prefer this whenever the suggestion is really a more specific breakdown
   of something that already exists (e.g. suggesting "Flights" when "Travel"
   already exists should nest "Flights" under "Travel", not invent a
   sibling top-level category). Set "parent" to that EXISTING top-level
   category's exact name, and leave "children" empty (this tree is only two
   levels deep - a nested suggestion can't have its own children).
2. A genuinely NEW top-level category with no reasonable existing home. Set
   "parent" to null. Optionally suggest 2-4 children under it if a natural
   breakdown exists (like "Food" having "Groceries" and "Dining") - leave
   children empty if it doesn't obviously split further.

Do not suggest anything that duplicates or is a synonym of an existing
category (parent or child) in the tree above.

Respond with ONLY a JSON object of this exact shape, no markdown, no
explanation:
{{"suggestions": [{{"name": "<string>", "parent": "<existing top-level name or null>", "children": ["<string>", ...]}}, ...]}}
"""


EXTRACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "merchant_name": {"type": "string"},
        "purchase_date": {"type": ["string", "null"]},
        "total": {"type": "number"},
        "subtotal": {"type": ["number", "null"]},
        "tax": {"type": ["number", "null"]},
        "items_pass1": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "price": {"type": "number"},
                    "quantity": {"type": "integer"},
                },
                "required": ["name", "price", "quantity"],
            },
        },
        "items_pass2": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "price": {"type": "number"},
                    "quantity": {"type": "integer"},
                },
                "required": ["name", "price", "quantity"],
            },
        },
    },
    "required": ["merchant_name", "purchase_date", "total", "subtotal", "tax",
                  "items_pass1", "items_pass2"],
}

CATEGORIZATION_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "category": {"type": "string"},
                    "suggested_category": {"type": ["string", "null"]},
                },
                "required": ["name", "category"],
            },
        },
    },
    "required": ["items"],
}


def _build_extraction_prompt(*, emphasize_completeness: bool = False) -> str:
    completeness_warning = ""
    if emphasize_completeness:
        completeness_warning = """
A PREVIOUS ATTEMPT AT THIS EXACT RECEIPT MISSED ITEMS - the items it
extracted didn't add up to the receipt's own subtotal. Re-read the ENTIRE
text from top to bottom. Do not stop after the first few items.
"""
    return f"""You will be given two independent OCR text extractions (pass 1
and pass 2) of the same physical paper receipt. Parse EACH pass
independently into its own list of line items.

Extract EVERY purchased item. Only include ACTUAL PURCHASED PRODUCTS - not
shipping addresses, order numbers, subtotal/total/tax lines, or metadata.

Item prices must be PRE-TAX (the sticker/menu price). Report tax separately.
{completeness_warning}
"purchase_date": the actual purchase date in YYYY-MM-DD, or null. If two
dates appear, prefer the earlier one. "total": final amount paid (tax
included). "subtotal": pre-tax sum as printed, or null. "tax": tax amount
as printed, or null. Empty list for an unreadable pass.

Example input:
{{"pass1_text": "TRADER JOE'S #123\\n08/15/2026\\nBANANAS  $1.99\\nALMOND MILK  $3.49\\nSubtotal  $5.48\\nTax  $0.46\\nTotal  $5.94", "pass2_text": "TRADER JOE'S #123\\n08/15/2026\\nBANANAS  $1.99\\nALMOND MILK  $3.49\\nSubtotal  $5.48\\nTax  $0.46\\nTotal  $5.94"}}

Example output:
{{"merchant_name": "Trader Joe's", "purchase_date": "2026-08-15", "total": 5.94, "subtotal": 5.48, "tax": 0.46, "items_pass1": [{{"name": "Bananas", "price": 1.99, "quantity": 1}}, {{"name": "Almond Milk", "price": 3.49, "quantity": 1}}], "items_pass2": [{{"name": "Bananas", "price": 1.99, "quantity": 1}}, {{"name": "Almond Milk", "price": 3.49, "quantity": 1}}]}}"""


def _build_categorization_prompt_receipt(category_examples: str = "") -> str:
    return f"""You will be given a list of purchased item names from a receipt.
Assign each item a "category" from the tree below. Use EXACT category names
only. If nothing fits, use the closest parent. Optionally add a
"suggested_category" for a more specific name the user might want to add.

Available categories:
{_render_category_tree_for_prompt()}
{category_examples}"""


@dataclass
class LLMBatchSummary:
    transactions_categorized: int = 0
    receipts_ocrd: int = 0
    receipts_parsed: int = 0
    receipts_matched: int = 0
    receipts_ambiguous: int = 0
    errors: list[str] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(self.__dict__)


def _fetch_uncategorized_batch(conn, limit: int) -> list[dict]:
    rows = conn.execute(
        "SELECT id, raw_name, amount, date FROM active_transactions "
        "WHERE llm_category IS NULL LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(row) for row in rows]


def _apply_merchant_rules(conn) -> int:
    """Applies every stored merchant_category_rules row to any currently
    uncategorized transaction matching it, BEFORE the LLM ever runs - the
    "skip the LLM's guess for known merchants" half of the persistent
    merchant rule (the other half, retroactively fixing already-categorized
    transactions, happens immediately when the rule is created - see
    categories.set_merchant_category). Uses the same normalized matching as
    that function so a merchant rule behaves identically whether applied
    retroactively or automatically."""
    rules = conn.execute(
        "SELECT merchant_name, category FROM merchant_category_rules"
    ).fetchall()
    updated = 0
    for rule in rules:
        ids = categories.find_matching_transaction_ids(
            conn, rule["merchant_name"], only_uncategorized=True
        )
        for txn_id in ids:
            conn.execute(
                "UPDATE transactions SET llm_category=?, llm_processed_at=CURRENT_TIMESTAMP, "
                "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (rule["category"], txn_id),
            )
        updated += len(ids)
    if updated:
        conn.commit()
    return updated


def categorize_transactions(conn, progress_callback=None) -> tuple[int, list[str]]:
    """progress_callback(processed: int, total: int, batch_results: list[dict]),
    called after each batch commits - batch_results is
    [{"raw_name": ..., "category": ..., "normalized_merchant": ...}, ...]
    for just that batch, so the UI can show a live feed of what was just
    categorized, not just a bare percentage (see app.py's Categorize Now
    button)."""
    errors: list[str] = []
    valid_cats = set(categories.get_all_category_names())
    # Computed BEFORE the merchant-rule pass, not after - otherwise `total`
    # would only reflect what's left for the LLM while `updated` keeps
    # accumulating against the ORIGINAL pending count, letting
    # done > total in the progress callback.
    total = conn.execute(
        "SELECT COUNT(*) AS c FROM active_transactions WHERE llm_category IS NULL"
    ).fetchone()["c"]

    updated = _apply_merchant_rules(conn)
    if updated and progress_callback is not None:
        progress_callback(updated, total, [])  # resolved via rules, not a fresh LLM batch

    while True:
        batch = _fetch_uncategorized_batch(conn, BATCH_SIZE)
        if not batch:
            break

        raw_names = list({txn["raw_name"] for txn in batch})
        web_context = web_search.search_merchants_batch(conn, raw_names)
        system_prompt = _build_categorization_prompt(conn, web_context)

        user_prompt = json.dumps(batch)
        try:
            response = llm_client.chat_json(system_prompt, user_prompt)
        except LLMJSONError as exc:
            msg = f"Categorization batch failed, stopping: {exc}"
            logger.error(msg)
            errors.append(msg)
            break

        results = response.get("results", [])
        results_by_id = {r["id"]: r for r in results if "id" in r}

        batch_results = []
        for txn in batch:
            result = results_by_id.get(txn["id"])
            if result is None:
                errors.append(f"No result returned for transaction id={txn['id']}")
                continue
            category = result.get("category", categories.FALLBACK_CATEGORY)
            if category not in valid_cats:
                logger.warning("LLM invented category %r for txn %d, falling back", category, txn["id"])
                category = categories.FALLBACK_CATEGORY
            normalized = result.get("normalized_merchant")
            conn.execute(
                "UPDATE transactions SET llm_category=?, llm_normalized_merchant=?, "
                "llm_processed_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP "
                "WHERE id=?",
                (category, normalized, txn["id"]),
            )
            updated += 1
            batch_results.append(
                {"raw_name": txn["raw_name"], "category": category, "normalized_merchant": normalized}
            )
            if normalized:
                _register_merchant(conn, txn["raw_name"], normalized)
        conn.commit()

        if progress_callback is not None:
            progress_callback(updated, total, batch_results)

        if len(batch) < BATCH_SIZE:
            break  # last page

    return updated, errors


_RAW_MERCHANT_PATTERN = re.compile(
    r"[*#]|\d{5,}|^(TST|SQ|SQU|PAYPAL|PP)\s*[*]",
    re.IGNORECASE,
)


def _looks_raw(name: str) -> bool:
    """True if a merchant name looks like an un-normalized Plaid raw name."""
    return bool(_RAW_MERCHANT_PATTERN.search(name))


_NORMALIZE_PROMPT = """You will be given a JSON array of raw bank transaction
merchant names. For each one, return a clean, human-readable merchant name.

Rules:
- Strip codes, IDs, asterisks, location suffixes (e.g. "SQ *TRADER JOES #123"
  → "Trader Joe's", "AMAZON MKTPL*5A80890W2" → "Amazon")
- Use proper capitalization and the merchant's real name
- If you can't determine the real name, clean up what's there as best you can

{web_section}

Respond with ONLY a JSON object:
{{"results": [{{"raw_name": "<original>", "normalized": "<clean name>"}}, ...]}}
"""


def renormalize_merchants(progress_callback=None):
    """Re-normalizes merchant names that look like raw Plaid strings.
    progress_callback(raw, normalized, done, total) is called per merchant."""
    with db_setup.get_connection() as conn:
        rows = conn.execute(
            "SELECT DISTINCT raw_name, llm_normalized_merchant "
            "FROM active_transactions "
            "WHERE llm_category IS NOT NULL"
        ).fetchall()

    candidates = []
    for r in rows:
        raw = r["raw_name"]
        normalized = r["llm_normalized_merchant"]
        if not normalized or _looks_raw(normalized) or normalized == raw:
            candidates.append(raw)

    if not candidates:
        return {"updated": 0, "candidates": 0}

    with db_setup.get_connection() as conn:
        web_context = web_search.search_merchants_batch(conn, candidates)
        web_section = ""
        if web_context:
            lines = ["For context about some merchants (from web search):"]
            for name, ctx in web_context.items():
                lines.append(f'  "{name}": {ctx[:200]}')
            web_section = "\n".join(lines)

        updated = 0
        done = 0
        total = len(candidates)
        for i in range(0, total, BATCH_SIZE):
            batch = candidates[i : i + BATCH_SIZE]
            prompt = _NORMALIZE_PROMPT.format(web_section=web_section)
            user_prompt = json.dumps(batch)
            try:
                response = llm_client.chat_json(prompt, user_prompt)
            except LLMJSONError:
                done += len(batch)
                continue

            for result in response.get("results", []):
                raw = result.get("raw_name", "")
                normalized = result.get("normalized", "")
                done += 1
                if not raw or not normalized or _looks_raw(normalized):
                    if progress_callback:
                        progress_callback(raw, None, done, total)
                    continue
                conn.execute(
                    "UPDATE transactions SET llm_normalized_merchant=?, "
                    "updated_at=CURRENT_TIMESTAMP "
                    "WHERE raw_name=?",
                    (normalized, raw),
                )
                _register_merchant(conn, raw, normalized)
                updated += 1
                if progress_callback:
                    progress_callback(raw, normalized, done, total)
            conn.commit()

    return {"updated": updated, "candidates": total}


def suggest_categories(sample_size: int = 60) -> list[dict]:
    """Samples recent categorized merchants and asks the LLM to propose new
    categories beyond the current tree - purely advisory, returns
    [{"name": "Flights", "parent": "Travel", "children": []}, ...] (parent is
    None for a suggested new top-level category) for the Categorization
    page to show as "add?" buttons. The LLM is shown the existing top-level
    names and asked to prefer nesting a suggestion under one of them when it
    fits, rather than always inventing a new top-level sibling. Doesn't
    touch the model's keep_alive lifecycle itself since it's meant to be
    called standalone (e.g. from a UI button), not as part of the nightly
    batch - callers should treat this like any other on-demand LLM call and
    expect a brief model load."""
    with db_setup.get_connection() as conn:
        rows = conn.execute(
            "SELECT DISTINCT llm_normalized_merchant AS merchant, llm_category AS category "
            "FROM active_transactions WHERE llm_normalized_merchant IS NOT NULL "
            "ORDER BY updated_at DESC LIMIT ?",
            (sample_size,),
        ).fetchall()

    if not rows:
        return []

    sample = [dict(r) for r in rows]
    existing_names = set(categories.get_all_category_names())
    tree = categories.get_category_tree()
    top_level_names = []
    for node in tree:
        if node["name"] in _ROOT_NAMES:
            top_level_names.extend(c["name"] for c in node.get("children", []))
    if not top_level_names:
        top_level_names = [n["name"] for n in tree if n["name"] not in _ROOT_NAMES]
    system_prompt = SUGGEST_CATEGORIES_SYSTEM_PROMPT_TEMPLATE.format(
        category_tree=_render_category_tree_for_prompt(),
        top_level_names=", ".join(f'"{n}"' for n in top_level_names),
    )
    user_prompt = json.dumps({"transactions": sample})

    try:
        response = llm_client.chat_json(system_prompt, user_prompt)
    except LLMJSONError:
        logger.exception("Category suggestion failed")
        return []

    suggestions = []
    for s in response.get("suggestions", []):
        name = s.get("name") if isinstance(s, dict) else None
        if not name or name in existing_names:
            continue
        # A nested suggestion's "parent" must be a real existing top-level
        # name - anything else (hallucinated, misspelled, or a child name)
        # falls back to treating it as a new top-level suggestion instead of
        # silently dropping it or nesting it somewhere wrong.
        parent = s.get("parent")
        if parent not in top_level_names:
            parent = None
        children = [] if parent else [c for c in s.get("children", []) if c and c not in existing_names]
        suggestions.append({"name": name, "parent": parent, "children": children})

    with db_setup.get_connection() as conn:
        suggested_rows = conn.execute(
            "SELECT suggested_category, COUNT(*) as cnt "
            "FROM receipt_items WHERE suggested_category IS NOT NULL "
            "GROUP BY suggested_category ORDER BY cnt DESC LIMIT 10"
        ).fetchall()
    for row in suggested_rows:
        name = row["suggested_category"]
        if name in existing_names or any(s["name"] == name for s in suggestions):
            continue
        best_parent = None
        for tl in top_level_names:
            if tl.lower() in name.lower() or name.lower() in tl.lower():
                best_parent = tl
                break
        suggestions.append({
            "name": name,
            "parent": best_parent,
            "children": [],
            "item_count": row["cnt"],
        })

    suggestions.sort(key=lambda s: s.get("item_count", 0), reverse=True)
    return suggestions[:5]


def ocr_receipts(conn) -> tuple[int, list[str]]:
    processed = 0
    errors: list[str] = []

    rows = conn.execute(
        "SELECT id, image_path FROM receipts WHERE ocr_completed_at IS NULL AND is_removed = 0"
    ).fetchall()

    for row in rows:
        try:
            result = ocr.run_ocr(Path(row["image_path"]))
            conn.execute(
                "UPDATE receipts SET ocr_text_pass1=?, ocr_text_pass2=?, ocr_pass1_method=?, "
                "ocr_pass2_method=?, ocr_completed_at=CURRENT_TIMESTAMP, "
                "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (
                    result["ocr_text_pass1"],
                    result["ocr_text_pass2"],
                    result["ocr_pass1_method"],
                    result["ocr_pass2_method"],
                    row["id"],
                ),
            )
            conn.commit()
            processed += 1
        except Exception as exc:  # noqa: BLE001 - one bad image shouldn't stop the batch
            msg = f"OCR failed for receipt id={row['id']}: {exc}"
            logger.exception(msg)
            errors.append(msg)

    return processed, errors


def _align_items(
    items_pass1: list[dict], items_pass2: list[dict]
) -> list[tuple[dict | None, dict | None]]:
    """Aligns items across the two OCR passes, primarily by list order (the
    common case when both passes read the same number of lines), falling
    back to fuzzy name matching when the counts differ."""
    if len(items_pass1) == len(items_pass2):
        return list(zip(items_pass1, items_pass2))

    pairs: list[tuple[dict | None, dict | None]] = []
    remaining_pass2 = list(items_pass2)
    for item1 in items_pass1:
        best_match, best_ratio = None, 0.0
        for item2 in remaining_pass2:
            ratio = difflib.SequenceMatcher(
                None, item1.get("name", ""), item2.get("name", "")
            ).ratio()
            if ratio > best_ratio:
                best_match, best_ratio = item2, ratio
        if best_match is not None and best_ratio >= 0.5:
            pairs.append((item1, best_match))
            remaining_pass2.remove(best_match)
        else:
            pairs.append((item1, None))
    pairs.extend((None, leftover) for leftover in remaining_pass2)
    return pairs


def _resolve_item(item1: dict | None, item2: dict | None, valid_categories: set[str] | None = None) -> dict:
    """Applies the discrepancy rule: agreement (within tolerance) on both
    price AND presence in both passes auto-verifies and counts toward
    totals; anything else is held for manual review, per the explicit
    'flag and hold from totals' design decision (docs/decisions.md)."""
    name = (item1 or item2 or {}).get("name", "Unknown item")
    price1 = _coerce_float((item1 or {}).get("price"))
    price2 = _coerce_float((item2 or {}).get("price"))
    quantity = (item1 or item2 or {}).get("quantity", 1)
    category = (item1 or {}).get("category") or (item2 or {}).get("category") or "Other"
    suggested_category = (item1 or {}).get("suggested_category") or (item2 or {}).get("suggested_category")

    if valid_categories and category not in valid_categories:
        if not suggested_category:
            suggested_category = category
        category = categories.FALLBACK_CATEGORY

    agrees = (
        price1 is not None
        and price2 is not None
        and abs(price1 - price2) <= config.ITEM_PRICE_DISCREPANCY_TOLERANCE
    )

    if agrees:
        return {
            "item_name": name,
            "category": category,
            "suggested_category": suggested_category,
            "price_pass1": price1,
            "price_pass2": price2,
            "price_final": price1,
            "quantity": quantity,
            "has_discrepancy": False,
            "discrepancy_details": None,
            "verification_status": "auto_verified",
            "include_in_totals": True,
        }

    return {
        "item_name": name,
        "category": category,
        "suggested_category": suggested_category,
        "price_pass1": price1,
        "price_pass2": price2,
        "price_final": None,
        "quantity": quantity,
        "has_discrepancy": True,
        "discrepancy_details": json.dumps(
            {
                "pass1_name": (item1 or {}).get("name"),
                "pass2_name": (item2 or {}).get("name"),
                "pass1_price": price1,
                "pass2_price": price2,
            }
        ),
        "verification_status": "needs_review",
        "include_in_totals": False,
    }


def _check_duplicate_receipt(conn, receipt_id: int, merchant_name: str | None, date: str | None, total: float | None) -> int | None:
    """Looks for an existing, already-processed, non-duplicate receipt with
    the same merchant + date + total - the "date, merchant, item, and price
    is all logged" signal explicitly requested for catching a re-uploaded
    receipt. Returns that receipt's id if found, else None. Deliberately
    strict (exact date, near-exact total) since this decides whether real
    spend gets silently excluded - a loose match risks hiding a genuinely
    separate purchase that happens to be similar."""
    total = _coerce_float(total)
    if not merchant_name or not date or total is None:
        return None

    normalized_target = categories.normalize_for_matching(merchant_name)
    if not normalized_target:
        return None

    candidates = conn.execute(
        "SELECT id, llm_merchant_name, llm_receipt_total FROM receipts "
        "WHERE id != ? AND llm_processed = 1 AND duplicate_of_receipt_id IS NULL "
        "AND is_removed = 0 AND date = ?",
        (receipt_id, date),
    ).fetchall()

    for candidate in candidates:
        normalized_candidate = categories.normalize_for_matching(candidate["llm_merchant_name"])
        # Substring, not exact equality - "Amazon" vs "Amazon.com" is the
        # same merchant read slightly differently between two parses
        # (confirmed by a real test case); date+total already being exact
        # matches keeps this safe from false positives on genuinely
        # different merchants.
        if not normalized_candidate or (
            normalized_target not in normalized_candidate
            and normalized_candidate not in normalized_target
        ):
            continue
        # Coerced defensively, not just at write time - a row inserted
        # before this fix existed could still hold a stray numeric-looking
        # string in the database, and this must never crash the whole
        # batch over one old bad value.
        candidate_total = _coerce_float(candidate["llm_receipt_total"])
        if candidate_total is None:
            continue
        if abs(candidate_total - total) <= 0.01:
            return candidate["id"]
    return None


def _items_sum(items: list[dict]) -> float:
    total = 0.0
    for item in items:
        price = _coerce_float(item.get("price")) if isinstance(item, dict) else None
        if price is None:
            continue
        quantity = (item.get("quantity") or 1) if isinstance(item, dict) else 1
        total += price * quantity
    return total


def _items_match_total(response: dict) -> tuple[bool, str]:
    """Checks whether extracted items sum to the receipt's total (minus tax)
    or subtotal. Returns (matches, detail_message)."""
    receipt_total = _coerce_float(response.get("total"))
    subtotal = _coerce_float(response.get("subtotal"))
    tax = _coerce_float(response.get("tax")) or 0.0

    target = subtotal if subtotal and subtotal > 0 else (
        (receipt_total - tax) if receipt_total and receipt_total > 0 else None
    )
    if target is None:
        return True, "no total to verify against"

    items_sum = max(
        _items_sum(response.get("items_pass1", [])),
        _items_sum(response.get("items_pass2", [])),
    )
    tolerance = max(1.0, target * 0.05)
    diff = abs(items_sum - target)
    if diff <= tolerance:
        return True, f"items={items_sum:.2f} target={target:.2f} diff={diff:.2f}"
    return False, (
        f"items={items_sum:.2f} target={target:.2f} diff={diff:.2f} "
        f"(tolerance={tolerance:.2f})"
    )


def _categorize_extracted_items(
    response: dict, cat_examples: str,
) -> dict:
    """Call 2: categorize the extracted items using the category tree."""
    items_pass1 = response.get("items_pass1", [])
    items_pass2 = response.get("items_pass2", [])
    all_names = list({
        (item.get("name", "") if isinstance(item, dict) else str(item))
        for item in items_pass1 + items_pass2
        if (item.get("name") if isinstance(item, dict) else item)
    })
    if not all_names:
        return response

    cat_prompt = _build_categorization_prompt_receipt(category_examples=cat_examples)
    user_prompt = json.dumps({"items": all_names})
    try:
        cat_response = llm_client.chat_json(
            cat_prompt, user_prompt, json_schema=CATEGORIZATION_SCHEMA,
        )
    except LLMJSONError:
        return response

    cat_map: dict[str, dict] = {}
    for entry in cat_response.get("items", []):
        if isinstance(entry, str):
            continue
        name = entry.get("name", "")
        if name:
            cat_map[name.lower()] = entry

    for items_list in (items_pass1, items_pass2):
        for item in items_list:
            if not isinstance(item, dict):
                continue
            lookup = cat_map.get(item.get("name", "").lower(), {})
            item["category"] = lookup.get("category", categories.FALLBACK_CATEGORY)
            item["suggested_category"] = lookup.get("suggested_category")

    return response


def _parse_receipt_response(
    user_prompt: str, receipt_id: int, cat_examples: str,
) -> tuple[dict, list[str]]:
    """Two-call receipt parsing: extraction then categorization.
    Returns (response, warnings)."""
    warnings: list[str] = []

    extraction_prompt = _build_extraction_prompt()
    response = llm_client.chat_json(
        extraction_prompt, user_prompt, json_schema=EXTRACTION_SCHEMA,
    )

    if _extraction_looks_incomplete(response):
        retry_prompt = _build_extraction_prompt(emphasize_completeness=True)
        try:
            retry_response = llm_client.chat_json(
                retry_prompt, user_prompt, json_schema=EXTRACTION_SCHEMA,
            )
        except LLMJSONError:
            retry_response = None
        if retry_response is not None:
            original_covered = max(
                _items_sum(response.get("items_pass1", [])),
                _items_sum(response.get("items_pass2", [])),
            )
            retry_covered = max(
                _items_sum(retry_response.get("items_pass1", [])),
                _items_sum(retry_response.get("items_pass2", [])),
            )
            if retry_covered > original_covered:
                response = retry_response

    matches, detail = _items_match_total(response)
    if not matches:
        logger.warning(f"Receipt {receipt_id}: item sum mismatch ({detail}), retrying with hint")
        items_sum_val = max(
            _items_sum(response.get("items_pass1", [])),
            _items_sum(response.get("items_pass2", [])),
        )
        receipt_total = _coerce_float(response.get("total")) or 0
        tax = _coerce_float(response.get("tax")) or 0
        expected = receipt_total - tax
        hint_user = json.dumps({
            "pass1_text": json.loads(user_prompt)["pass1_text"],
            "pass2_text": json.loads(user_prompt)["pass2_text"],
            "correction_hint": (
                f"The receipt total is ${receipt_total:.2f} and tax is ${tax:.2f}, "
                f"so items should sum to approximately ${expected:.2f}. "
                f"You extracted items summing to ${items_sum_val:.2f}. "
                f"Please re-read the OCR text carefully."
            ),
        })
        try:
            retry2 = llm_client.chat_json(
                extraction_prompt, hint_user, json_schema=EXTRACTION_SCHEMA,
            )
        except LLMJSONError:
            retry2 = None
        if retry2 is not None:
            matches2, detail2 = _items_match_total(retry2)
            if matches2:
                response = retry2
                logger.info(f"Receipt {receipt_id}: retry fixed the mismatch ({detail2})")
            else:
                target = (
                    _coerce_float(response.get("subtotal"))
                    or (_coerce_float(response.get("total")) or 0) - (_coerce_float(response.get("tax")) or 0)
                )
                orig_diff = abs(
                    max(_items_sum(response.get("items_pass1", [])),
                        _items_sum(response.get("items_pass2", [])))
                    - target
                )
                retry_target = (
                    _coerce_float(retry2.get("subtotal"))
                    or (_coerce_float(retry2.get("total")) or 0) - (_coerce_float(retry2.get("tax")) or 0)
                )
                retry_diff = abs(
                    max(_items_sum(retry2.get("items_pass1", [])),
                        _items_sum(retry2.get("items_pass2", [])))
                    - retry_target
                )
                if retry_diff < orig_diff:
                    response = retry2
                warnings.append(
                    f"Receipt {receipt_id}: item sum still doesn't match total after retry "
                    f"({detail2}) — flagged for manual review"
                )

    response = _categorize_extracted_items(response, cat_examples)

    return response, warnings


def _extraction_looks_incomplete(response: dict) -> bool:
    """True if the response's own reported subtotal isn't covered by the
    items it actually extracted - a strong signal the model stopped early
    rather than a real, small rounding difference. Confirmed by a real
    case: a 3-item Amazon receipt where only 1 item was extracted, missing
    ~$36 of a ~$56 subtotal, despite the OCR text clearly containing all
    three."""
    subtotal = _coerce_float(response.get("subtotal"))
    if subtotal is None or subtotal <= 0:
        return False  # nothing printed to validate against

    covered = max(
        _items_sum(response.get("items_pass1", [])), _items_sum(response.get("items_pass2", []))
    )
    # Generous tolerance (10% or $2, whichever is larger) - this is an
    # "did we obviously miss something" check, not a precise
    # reconciliation; rounding/quantity-formatting shouldn't trigger a
    # retry over a genuine, small OCR discrepancy.
    tolerance = max(2.0, subtotal * 0.1)
    return covered < subtotal - tolerance


def parse_receipts(conn, step_callback=None) -> tuple[int, list[str]]:
    processed = 0
    errors: list[str] = []
    valid_cats = set(categories.get_all_category_names())

    rows = conn.execute(
        "SELECT id, date, image_path, ocr_text_pass1, ocr_text_pass2 FROM receipts "
        "WHERE ocr_completed_at IS NOT NULL AND llm_processed = 0 AND is_removed = 0"
    ).fetchall()

    cat_examples = _get_category_examples(conn)
    total_receipts = len(rows)
    for idx, row in enumerate(rows, 1):
        still_pending = conn.execute(
            "SELECT llm_processed FROM receipts WHERE id = ?", (row["id"],)
        ).fetchone()
        if still_pending is None or still_pending["llm_processed"]:
            continue

        logger.info("Parsing receipt %d/%d (id=%d, date=%s)", idx, total_receipts, row["id"], row["date"])
        if step_callback:
            step_callback(f"Parsing receipt {idx}/{total_receipts}", idx, total_receipts)
        user_prompt = json.dumps(
            {"pass1_text": row["ocr_text_pass1"] or "", "pass2_text": row["ocr_text_pass2"] or ""}
        )
        try:
            response, parse_warnings = _parse_receipt_response(
                user_prompt, row["id"], cat_examples,
            )
        except LLMJSONError as exc:
            msg = str(exc)
            logger.error(msg)
            errors.append(msg)
            continue
        errors.extend(parse_warnings)
        sum_mismatch = bool(parse_warnings)

        aligned = _align_items(response.get("items_pass1", []), response.get("items_pass2", []))
        has_discrepancy = False

        for sort_order, (item1, item2) in enumerate(aligned):
            resolved = _resolve_item(item1, item2, valid_categories=valid_cats)
            has_discrepancy = has_discrepancy or resolved["has_discrepancy"]
            conn.execute(
                "INSERT INTO receipt_items (receipt_id, item_name, category, suggested_category, price_pass1, "
                "price_pass2, price_final, quantity, has_discrepancy, discrepancy_details, "
                "verification_status, verified_at, verified_by, include_in_totals, sort_order) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row["id"],
                    resolved["item_name"],
                    resolved["category"],
                    resolved["suggested_category"],
                    resolved["price_pass1"],
                    resolved["price_pass2"],
                    resolved["price_final"],
                    resolved["quantity"],
                    resolved["has_discrepancy"],
                    resolved["discrepancy_details"],
                    resolved["verification_status"],
                    None if resolved["has_discrepancy"] else dt.datetime.now().isoformat(),
                    None if resolved["has_discrepancy"] else "auto",
                    resolved["include_in_totals"],
                    sort_order,
                ),
            )

        # Reported separately from item prices by the parse prompt (which is
        # explicitly told to keep item prices pre-tax) rather than derived by
        # subtracting items from the total - using the receipt's own printed
        # tax line is more robust than an arithmetic difference that would
        # also absorb any other parsing error. Included in totals directly
        # (it's real spend, no OCR-pass discrepancy applies to a single
        # printed number) - categorized under "Other" since tax isn't
        # attributable to any one item's category.
        tax = _coerce_float(response.get("tax"))
        if tax is not None and tax > 0:
            conn.execute(
                "INSERT INTO receipt_items (receipt_id, item_name, category, price_pass1, "
                "price_pass2, price_final, quantity, has_discrepancy, verification_status, "
                "verified_at, verified_by, include_in_totals, sort_order) "
                "VALUES (?, 'Tax', 'Tax', ?, ?, ?, 1, 0, 'auto_verified', ?, 'auto', 1, ?)",
                (
                    row["id"],
                    tax,
                    tax,
                    tax,
                    dt.datetime.now().isoformat(),
                    len(aligned),
                ),
            )

        receipt_total = _coerce_float(response.get("total"))
        purchase_date = response.get("purchase_date")

        update_fields = (
            "UPDATE receipts SET llm_processed=1, llm_processed_at=CURRENT_TIMESTAMP, "
            "llm_merchant_name=?, llm_receipt_total=?, llm_raw_response=?, has_discrepancy=?, "
            "needs_review=?"
        )
        needs_review = has_discrepancy or sum_mismatch
        update_params: list = [
            response.get("merchant_name"),
            receipt_total,
            json.dumps(response),
            has_discrepancy,
            needs_review,
        ]
        if purchase_date:
            update_fields += ", date=?, date_source='ocr'"
            update_params.append(purchase_date)
        update_fields += ", updated_at=CURRENT_TIMESTAMP WHERE id=?"
        update_params.append(row["id"])
        conn.execute(update_fields, update_params)

        effective_date = purchase_date or row["date"]

        receipt_watcher.move_to_processed(conn, row["id"], row["image_path"])

        duplicate_of = _check_duplicate_receipt(
            conn, row["id"], response.get("merchant_name"), effective_date, receipt_total
        )
        if duplicate_of is not None:
            # match_status='manually_unmatched' (not 'unmatched') is what
            # actually keeps this out of spend - analytics.py's "unmatched
            # receipt items add new spend" queries only look at
            # match_status='unmatched', and match_all_pending() only
            # considers 'unmatched' receipts to auto-link, so this one
            # extra state reuse gets both "never counted" and "never
            # auto-matched" for free. duplicate_of_receipt_id remains the
            # authoritative "why" for the Receipts page's review section.
            conn.execute(
                "UPDATE receipts SET duplicate_of_receipt_id=?, needs_review=1, "
                "match_status='manually_unmatched', updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (duplicate_of, row["id"]),
            )
            logger.info(f"Receipt {row['id']} flagged as a duplicate of receipt {duplicate_of}")

        conn.commit()
        processed += 1
        logger.info(
            "Receipt %d done: merchant=%s, items=%d",
            row["id"], response.get("merchant_name"), len(aligned),
        )

    return processed, errors


def parse_single_receipt(conn, receipt_id: int, keep_alive: str | None = None) -> None:
    """Synchronously parse a single receipt — used by the reprocess endpoint.
    If keep_alive is set (e.g. "1m"), tells Ollama to keep the model loaded."""
    row = conn.execute(
        "SELECT id, date, image_path, ocr_text_pass1, ocr_text_pass2 FROM receipts WHERE id = ?",
        (receipt_id,),
    ).fetchone()
    if row is None:
        return

    cat_examples = _get_category_examples(conn)
    user_prompt = json.dumps(
        {"pass1_text": row["ocr_text_pass1"] or "", "pass2_text": row["ocr_text_pass2"] or ""}
    )

    try:
        response, parse_warnings = _parse_receipt_response(
            user_prompt, receipt_id, cat_examples,
        )
    except LLMJSONError as exc:
        logger.error(str(exc))
        return
    sum_mismatch = bool(parse_warnings)
    for w in parse_warnings:
        logger.warning(w)

    valid_cats = set(categories.get_all_category_names())

    conn.execute(
        "DELETE FROM receipt_items WHERE receipt_id = ? AND verification_status != 'user_corrected'",
        (receipt_id,),
    )

    aligned = _align_items(response.get("items_pass1", []), response.get("items_pass2", []))
    has_discrepancy = False

    for sort_order, (item1, item2) in enumerate(aligned):
        resolved = _resolve_item(item1, item2, valid_categories=valid_cats)
        has_discrepancy = has_discrepancy or resolved["has_discrepancy"]
        conn.execute(
            "INSERT INTO receipt_items (receipt_id, item_name, category, suggested_category, price_pass1, "
            "price_pass2, price_final, quantity, has_discrepancy, discrepancy_details, "
            "verification_status, verified_at, verified_by, include_in_totals, sort_order) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                receipt_id,
                resolved["item_name"],
                resolved["category"],
                resolved["suggested_category"],
                resolved["price_pass1"],
                resolved["price_pass2"],
                resolved["price_final"],
                resolved["quantity"],
                resolved["has_discrepancy"],
                resolved["discrepancy_details"],
                resolved["verification_status"],
                None if resolved["has_discrepancy"] else dt.datetime.now().isoformat(),
                None if resolved["has_discrepancy"] else "auto",
                resolved["include_in_totals"],
                sort_order,
            ),
        )

    tax = _coerce_float(response.get("tax"))
    if tax is not None and tax > 0:
        conn.execute(
            "INSERT INTO receipt_items (receipt_id, item_name, category, price_pass1, "
            "price_pass2, price_final, quantity, has_discrepancy, verification_status, "
            "verified_at, verified_by, include_in_totals, sort_order) "
            "VALUES (?, 'Tax', 'Tax', ?, ?, ?, 1, 0, 'auto_verified', ?, 'auto', 1, ?)",
            (receipt_id, tax, tax, tax, dt.datetime.now().isoformat(), len(aligned)),
        )

    receipt_total = _coerce_float(response.get("total"))
    purchase_date = response.get("purchase_date")

    update_fields = (
        "UPDATE receipts SET llm_processed=1, llm_processed_at=CURRENT_TIMESTAMP, "
        "llm_merchant_name=?, llm_receipt_total=?, llm_raw_response=?, has_discrepancy=?, "
        "needs_review=?"
    )
    needs_review = has_discrepancy or sum_mismatch
    params: list = [
        response.get("merchant_name"),
        receipt_total,
        json.dumps(response),
        has_discrepancy,
        needs_review,
    ]
    if purchase_date:
        update_fields += ", date=?, date_source='ocr'"
        params.append(purchase_date)
    update_fields += ", updated_at=CURRENT_TIMESTAMP WHERE id=?"
    params.append(receipt_id)
    conn.execute(update_fields, params)

    effective_date = purchase_date or row["date"]

    receipt_watcher.move_to_processed(conn, receipt_id, row["image_path"])

    duplicate_of = _check_duplicate_receipt(
        conn, receipt_id, response.get("merchant_name"), effective_date, receipt_total
    )
    if duplicate_of is not None:
        conn.execute(
            "UPDATE receipts SET duplicate_of_receipt_id=?, needs_review=1, "
            "match_status='manually_unmatched', updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (duplicate_of, receipt_id),
        )

    if keep_alive:
        llm_client.set_keep_alive(keep_alive)


def has_pending_work() -> bool:
    """Quick check: are there uncategorized transactions or unprocessed receipts?"""
    with db_setup.get_connection() as conn:
        uncategorized = conn.execute(
            "SELECT 1 FROM active_transactions WHERE llm_category IS NULL LIMIT 1"
        ).fetchone()
        if uncategorized:
            return True
        unprocessed = conn.execute(
            "SELECT 1 FROM receipts WHERE is_removed = 0 AND ("
            "  (ocr_completed_at IS NULL AND image_path IS NOT NULL) OR "
            "  (ocr_completed_at IS NOT NULL AND llm_processed = 0) OR "
            "  (llm_processed = 1 AND match_status = 'unmatched' AND needs_review = 0)"
            ") LIMIT 1"
        ).fetchone()
        return unprocessed is not None


def run_batch(progress_callback=None, step_callback=None) -> LLMBatchSummary:
    """progress_callback(processed: int, total: int) - forwarded to
    categorize_transactions(); see app.py's Categorize Now button.
    step_callback(step: str, done: int, total: int) - called at the start
    of each major phase so the UI can show which step is running."""
    summary = LLMBatchSummary()
    started_at = dt.datetime.now().isoformat()

    with db_setup.get_connection() as conn:
        try:
            if step_callback:
                step_callback("Categorizing transactions", 0, 0)
            updated, errors = categorize_transactions(conn, progress_callback=progress_callback)
            summary.transactions_categorized = updated
            summary.errors.extend(errors)
        except Exception as exc:  # noqa: BLE001 - log and still run remaining steps + unload
            logger.exception("Unexpected error during categorization")
            summary.errors.append(str(exc))

        try:
            if step_callback:
                step_callback("Running OCR on receipts", 0, 0)
            ocrd, errors = ocr_receipts(conn)
            summary.receipts_ocrd = ocrd
            summary.errors.extend(errors)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Unexpected error during receipt OCR")
            summary.errors.append(str(exc))

        try:
            if step_callback:
                step_callback("Parsing receipts", 0, 0)
            parsed, errors = parse_receipts(conn, step_callback=step_callback)
            summary.receipts_parsed = parsed
            summary.errors.extend(errors)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Unexpected error during receipt parsing")
            summary.errors.append(str(exc))

        try:
            if step_callback:
                step_callback("Resolving merchants", 0, 0)
            resolve_counts = merchant_resolution.resolve_all_pending(conn)
            logger.info(f"Merchant resolution: {resolve_counts}")
        except Exception as exc:  # noqa: BLE001
            logger.exception("Unexpected error during merchant resolution")
            summary.errors.append(str(exc))

        try:
            if step_callback:
                step_callback("Matching receipts", 0, 0)
            match_counts = matching.match_all_pending(conn)
            summary.receipts_matched = match_counts["matched"]
            summary.receipts_ambiguous = match_counts["ambiguous"]
        except Exception as exc:  # noqa: BLE001
            logger.exception("Unexpected error during receipt matching")
            summary.errors.append(str(exc))

        llm_client.unload_model()

        any_progress = (
            summary.transactions_categorized or summary.receipts_ocrd or summary.receipts_parsed
        )
        conn.execute(
            "INSERT INTO batch_runs (run_type, started_at, finished_at, status, summary) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                "llm_batch",
                started_at,
                dt.datetime.now().isoformat(),
                "failure" if summary.errors and not any_progress
                else "partial_failure" if summary.errors
                else "success",
                summary.to_json(),
            ),
        )
        conn.commit()

    return summary


if __name__ == "__main__":
    result = run_batch()
    logger.info(f"LLM batch summary: {result}")
    if result.errors and not (
        result.transactions_categorized or result.receipts_ocrd or result.receipts_parsed
    ):
        raise SystemExit(1)
