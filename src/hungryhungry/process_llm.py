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
from dataclasses import dataclass, field
from pathlib import Path

from hungryhungry import config, llm_client, matching, ocr
from hungryhungry.db import db_setup
from hungryhungry.llm_client import LLMJSONError
from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)

BATCH_SIZE = 20

CATEGORIZATION_SYSTEM_PROMPT = """You are a personal finance transaction categorizer.
You will be given a JSON array of bank transactions, each with an id, a raw
merchant name, an amount, and a date. For each transaction, determine:
- category: one of "Groceries", "Dining", "Transportation", "Utilities",
  "Entertainment", "Shopping", "Health", "Housing", "Income", "Subscriptions",
  "Other"
- normalized_merchant: a clean, human-readable merchant name (e.g.
  "SQ *TRADER JOES #123" -> "Trader Joe's")

Respond with ONLY a JSON object of this exact shape, no markdown, no
explanation:
{"results": [{"id": <int>, "category": "<string>", "normalized_merchant": "<string>"}, ...]}
"""

RECEIPT_PARSE_SYSTEM_PROMPT = """You will be given two independent OCR text
extractions (pass 1 and pass 2) of the same physical paper receipt. They may
disagree in places due to OCR errors - do not try to reconcile them, parse
EACH pass independently into its own list of line items.

Respond with ONLY a JSON object of this exact shape, no markdown, no
explanation:
{
  "merchant_name": "<string>",
  "total": <number>,
  "items_pass1": [{"name": "<string>", "price": <number>, "quantity": <integer>}, ...],
  "items_pass2": [{"name": "<string>", "price": <number>, "quantity": <integer>}, ...]
}
Only include actually purchased line items - exclude subtotal/tax/total lines.
If a pass's text is empty or unreadable, return an empty list for that pass.
"""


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
        "SELECT id, raw_name, amount, date FROM transactions "
        "WHERE llm_category IS NULL AND is_removed = 0 LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(row) for row in rows]


def categorize_transactions(conn) -> tuple[int, list[str]]:
    updated = 0
    errors: list[str] = []

    while True:
        batch = _fetch_uncategorized_batch(conn, BATCH_SIZE)
        if not batch:
            break

        user_prompt = json.dumps(batch)
        try:
            response = llm_client.chat_json(CATEGORIZATION_SYSTEM_PROMPT, user_prompt)
        except LLMJSONError as exc:
            msg = f"Categorization batch failed, stopping: {exc}"
            logger.error(msg)
            errors.append(msg)
            break

        results = response.get("results", [])
        results_by_id = {r["id"]: r for r in results if "id" in r}

        for txn in batch:
            result = results_by_id.get(txn["id"])
            if result is None:
                errors.append(f"No result returned for transaction id={txn['id']}")
                continue
            conn.execute(
                "UPDATE transactions SET llm_category=?, llm_normalized_merchant=?, "
                "llm_processed_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP "
                "WHERE id=?",
                (result.get("category", "Other"), result.get("normalized_merchant"), txn["id"]),
            )
            updated += 1
        conn.commit()

        if len(batch) < BATCH_SIZE:
            break  # last page

    return updated, errors


def ocr_receipts(conn) -> tuple[int, list[str]]:
    processed = 0
    errors: list[str] = []

    rows = conn.execute(
        "SELECT id, image_path FROM receipts WHERE ocr_completed_at IS NULL"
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


def _resolve_item(item1: dict | None, item2: dict | None) -> dict:
    """Applies the discrepancy rule: agreement (within tolerance) on both
    price AND presence in both passes auto-verifies and counts toward
    totals; anything else is held for manual review, per the explicit
    'flag and hold from totals' design decision (docs/decisions.md)."""
    name = (item1 or item2 or {}).get("name", "Unknown item")
    price1 = (item1 or {}).get("price")
    price2 = (item2 or {}).get("price")
    quantity = (item1 or item2 or {}).get("quantity", 1)

    agrees = (
        price1 is not None
        and price2 is not None
        and abs(price1 - price2) <= config.ITEM_PRICE_DISCREPANCY_TOLERANCE
    )

    if agrees:
        return {
            "item_name": name,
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


def parse_receipts(conn) -> tuple[int, list[str]]:
    processed = 0
    errors: list[str] = []

    rows = conn.execute(
        "SELECT id, ocr_text_pass1, ocr_text_pass2 FROM receipts "
        "WHERE ocr_completed_at IS NOT NULL AND llm_processed = 0"
    ).fetchall()

    for row in rows:
        user_prompt = json.dumps(
            {"pass1_text": row["ocr_text_pass1"] or "", "pass2_text": row["ocr_text_pass2"] or ""}
        )
        try:
            response = llm_client.chat_json(RECEIPT_PARSE_SYSTEM_PROMPT, user_prompt)
        except LLMJSONError as exc:
            msg = f"Receipt parse failed for receipt id={row['id']}: {exc}"
            logger.error(msg)
            errors.append(msg)
            continue

        aligned = _align_items(response.get("items_pass1", []), response.get("items_pass2", []))
        has_discrepancy = False

        for sort_order, (item1, item2) in enumerate(aligned):
            resolved = _resolve_item(item1, item2)
            has_discrepancy = has_discrepancy or resolved["has_discrepancy"]
            conn.execute(
                "INSERT INTO receipt_items (receipt_id, item_name, price_pass1, price_pass2, "
                "price_final, quantity, has_discrepancy, discrepancy_details, "
                "verification_status, verified_at, verified_by, include_in_totals, sort_order) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row["id"],
                    resolved["item_name"],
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

        conn.execute(
            "UPDATE receipts SET llm_processed=1, llm_processed_at=CURRENT_TIMESTAMP, "
            "llm_merchant_name=?, llm_receipt_total=?, llm_raw_response=?, has_discrepancy=?, "
            "needs_review=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (
                response.get("merchant_name"),
                response.get("total"),
                json.dumps(response),
                has_discrepancy,
                has_discrepancy,
                row["id"],
            ),
        )
        conn.commit()
        processed += 1

    return processed, errors


def run_batch() -> LLMBatchSummary:
    summary = LLMBatchSummary()
    started_at = dt.datetime.now().isoformat()

    with db_setup.get_connection() as conn:
        try:
            updated, errors = categorize_transactions(conn)
            summary.transactions_categorized = updated
            summary.errors.extend(errors)
        except Exception as exc:  # noqa: BLE001 - log and still run remaining steps + unload
            logger.exception("Unexpected error during categorization")
            summary.errors.append(str(exc))

        try:
            ocrd, errors = ocr_receipts(conn)
            summary.receipts_ocrd = ocrd
            summary.errors.extend(errors)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Unexpected error during receipt OCR")
            summary.errors.append(str(exc))

        try:
            parsed, errors = parse_receipts(conn)
            summary.receipts_parsed = parsed
            summary.errors.extend(errors)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Unexpected error during receipt parsing")
            summary.errors.append(str(exc))

        try:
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
