"""Receipt <-> bank transaction matching.

Links a processed receipt to the bank transaction it corresponds to, so the
receipt's itemized breakdown can be used for sub-categorization without
double-counting the spend - the linked transaction's amount stays the source
of truth for the dollar total (see analytics.py).

Only auto-links on a clear, unambiguous match (amount within tolerance, date
within a window, optional merchant-name similarity as a tiebreaker) - an
ambiguous case is left unmatched with needs_review=1 rather than guessed at,
since a wrong auto-link would silently hide real spend from - or double-count
it into - the totals.
"""

from __future__ import annotations

import difflib

from hungryhungry import config
from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)

MIXED_CATEGORY = "Mixed Category"

# A candidate must beat the runner-up by at least this much (on a 0-1 score)
# to auto-link; otherwise it's ambiguous and left for manual review.
_AMBIGUITY_MARGIN = 0.15


def receipt_category_label(conn, receipt_id: int) -> str | None:
    """Determines the category label for a transaction matched to a receipt.
    Returns the single category if all items share one, 'Mixed Category' if
    items span multiple categories, or None if no verified items exist yet."""
    rows = conn.execute(
        "SELECT DISTINCT category FROM receipt_items "
        "WHERE receipt_id = ? AND include_in_totals = 1 AND category IS NOT NULL",
        (receipt_id,),
    ).fetchall()
    if not rows:
        return None
    cats = {r["category"] for r in rows}
    return cats.pop() if len(cats) == 1 else MIXED_CATEGORY


def _score_candidate(receipt_total: float, receipt_merchant: str | None, txn: dict) -> float:
    amount_diff = abs(receipt_total - abs(txn["amount"]))
    if amount_diff > config.RECEIPT_MATCH_AMOUNT_TOLERANCE:
        return 0.0
    amount_score = 1.0 - (amount_diff / max(config.RECEIPT_MATCH_AMOUNT_TOLERANCE, 0.01))

    merchant_score = 0.0
    if receipt_merchant:
        name = txn.get("llm_normalized_merchant") or txn.get("raw_name") or ""
        merchant_score = difflib.SequenceMatcher(
            None, receipt_merchant.lower(), name.lower()
        ).ratio()

    return 0.7 * amount_score + 0.3 * merchant_score


def _scored_candidates(conn, receipt: dict) -> list[tuple[float, dict]]:
    """Unmatched transactions within the date window and amount tolerance of
    the receipt's total, scored and sorted best-first."""
    if receipt["llm_receipt_total"] is None:
        return []

    rows = conn.execute(
        "SELECT * FROM active_transactions WHERE matched_receipt_id IS NULL "
        "AND date BETWEEN date(?, ?) AND date(?, ?)",
        (
            receipt["date"],
            f"-{config.RECEIPT_MATCH_DATE_WINDOW_DAYS} days",
            receipt["date"],
            f"+{config.RECEIPT_MATCH_DATE_WINDOW_DAYS} days",
        ),
    ).fetchall()

    scored = []
    for row in rows:
        txn = dict(row)
        score = _score_candidate(receipt["llm_receipt_total"], receipt["llm_merchant_name"], txn)
        if score > 0:
            scored.append((score, txn))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return scored


def find_candidate_transactions(conn, receipt: dict) -> list[dict]:
    """Public helper for the UI (suggested-match review) - just the
    transactions, best-first, without exposing raw scores."""
    return [txn for _score, txn in _scored_candidates(conn, receipt)]


def match_receipt(conn, receipt_id: int) -> str:
    """Attempts to match one receipt to a transaction. Returns 'matched',
    'ambiguous', or 'no_candidates'. Only ever called on receipts with
    match_status='unmatched' - a 'manually_unmatched' receipt (the user
    explicitly rejected a suggestion) is never reconsidered automatically."""
    receipt = dict(
        conn.execute("SELECT * FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
    )
    scored = _scored_candidates(conn, receipt)

    if not scored:
        conn.execute(
            "UPDATE receipts SET match_status='unmatched', match_confidence=NULL, "
            "updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (receipt_id,),
        )
        return "no_candidates"

    best_score, best_txn = scored[0]
    runner_up_score = scored[1][0] if len(scored) > 1 else 0.0
    is_clear_winner = (best_score - runner_up_score) >= _AMBIGUITY_MARGIN

    if is_clear_winner and best_score >= 0.5:
        cat_label = receipt_category_label(conn, receipt_id)
        update_sql = "UPDATE transactions SET matched_receipt_id=?"
        update_params: list = [receipt_id]
        if cat_label:
            update_sql += ", llm_category=?"
            update_params.append(cat_label)
        update_sql += ", updated_at=CURRENT_TIMESTAMP WHERE id=?"
        update_params.append(best_txn["id"])
        conn.execute(update_sql, update_params)
        conn.execute(
            "UPDATE receipts SET match_status='matched', match_confidence=?, "
            "needs_review=0, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (best_score, receipt_id),
        )
        logger.info(f"Matched receipt {receipt_id} to transaction {best_txn['id']} (score={best_score:.2f})")
        return "matched"

    conn.execute(
        "UPDATE receipts SET match_status='unmatched', match_confidence=?, "
        "needs_review=1, updated_at=CURRENT_TIMESTAMP WHERE id=?",
        (best_score, receipt_id),
    )
    return "ambiguous"


def match_all_pending(conn) -> dict[str, int]:
    """Runs match_receipt() for every processed, unmatched receipt. Called
    from process_llm.run_batch() after receipt parsing, before the model
    unloads."""
    counts = {"matched": 0, "ambiguous": 0, "no_candidates": 0}
    receipt_ids = [
        row["id"]
        for row in conn.execute(
            "SELECT id FROM receipts WHERE llm_processed = 1 AND match_status = 'unmatched' "
            "AND is_removed = 0"
        ).fetchall()
    ]
    for receipt_id in receipt_ids:
        result = match_receipt(conn, receipt_id)
        counts[result] += 1
    conn.commit()
    return counts
