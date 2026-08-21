"""Receipt merchant resolution harness.

After a receipt is parsed (LLM extracts merchant name from OCR), this module
resolves it to a known bank merchant by:
1. Fuzzy-matching the LLM-extracted name against the merchants table → top 3
2. For each candidate, pulling a stored receipt example (full OCR text)
3. A second LLM call comparing the receipt's OCR text against example receipts
4. Storing the resolved merchant on the receipt as bank_merchant_id

This makes receipt→transaction matching deterministic: both sides share an
exact merchant_id, so matching only needs amount + date, no fuzzy name scoring.
"""

from __future__ import annotations

import difflib
import json

from hungryhungry import llm_client
from hungryhungry.llm_client import LLMJSONError
from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)

_RESOLVE_SYSTEM_PROMPT = (
    "You are a receipt-merchant matching assistant. You will be given:\n"
    "1. The OCR text from a receipt that needs to be identified\n"
    "2. Up to 3 candidate merchants, each with an example receipt OCR text\n\n"
    "Your job: determine which candidate merchant this receipt belongs to, or "
    "if none match, say so.\n\n"
    "Compare receipt structure, formatting, merchant names/logos mentioned in "
    "the text, address, phone numbers, and product types - not just the header.\n\n"
    'Respond with ONLY a JSON object like this:\n'
    '{"merchant_index": 0, "confidence": 0.9}\n\n'
    "merchant_index is the 0-based index of the best match, or -1 if none match. "
    "confidence is a number from 0.0 to 1.0."
)


def _top_candidates(conn, llm_merchant_name: str, limit: int = 3) -> list[dict]:
    merchants = conn.execute(
        "SELECT id, normalized_name FROM merchants"
    ).fetchall()
    if not merchants:
        return []

    scored = []
    target = llm_merchant_name.lower()
    for m in merchants:
        name = m["normalized_name"].lower()
        ratio = difflib.SequenceMatcher(None, target, name).ratio()
        if target in name or name in target:
            ratio = max(ratio, 0.8)
        scored.append((ratio, dict(m)))

    scored.sort(key=lambda x: -x[0])
    return [m for _, m in scored[:limit] if _ > 0.2]


def _get_example_receipt(conn, merchant_id: int) -> str | None:
    row = conn.execute(
        "SELECT ocr_text FROM merchant_receipt_examples "
        "WHERE merchant_id = ? LIMIT 1",
        (merchant_id,),
    ).fetchone()
    return row["ocr_text"] if row else None


def resolve_receipt_merchant(conn, receipt_id: int) -> int | None:
    """Resolves a parsed receipt's merchant to a known bank merchant.
    Returns the merchant_id if resolved, None otherwise."""
    receipt = conn.execute(
        "SELECT id, llm_merchant_name, ocr_text_pass1, ocr_text_pass2 "
        "FROM receipts WHERE id = ?",
        (receipt_id,),
    ).fetchone()
    if not receipt or not receipt["llm_merchant_name"]:
        return None

    candidates = _top_candidates(conn, receipt["llm_merchant_name"])
    if not candidates:
        return None

    if len(candidates) == 1 and candidates[0]["normalized_name"].lower() == receipt["llm_merchant_name"].lower():
        merchant_id = candidates[0]["id"]
        conn.execute(
            "UPDATE receipts SET bank_merchant_id = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (merchant_id, receipt_id),
        )
        return merchant_id

    candidate_data = []
    for c in candidates:
        example = _get_example_receipt(conn, c["id"])
        candidate_data.append({
            "merchant_name": c["normalized_name"],
            "example_receipt_ocr": (example[:1500] if example else "(no example receipt available)"),
        })

    ocr_text = (receipt["ocr_text_pass1"] or receipt["ocr_text_pass2"] or "")[:2000]
    user_prompt = json.dumps({
        "receipt_ocr": ocr_text,
        "candidates": candidate_data,
    })

    try:
        response = llm_client.chat_json(_RESOLVE_SYSTEM_PROMPT, user_prompt)
    except LLMJSONError:
        logger.warning(f"Merchant resolution LLM call failed for receipt {receipt_id}")
        return None

    idx = response.get("merchant_index", -1)
    confidence = response.get("confidence", 0)

    if idx >= 0 and idx < len(candidates) and confidence >= 0.5:
        merchant_id = candidates[idx]["id"]
        conn.execute(
            "UPDATE receipts SET bank_merchant_id = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (merchant_id, receipt_id),
        )
        return merchant_id

    return None


def resolve_all_pending(conn) -> dict[str, int]:
    """Resolves merchant for all parsed receipts that don't have one yet."""
    rows = conn.execute(
        "SELECT id FROM receipts WHERE llm_processed = 1 AND bank_merchant_id IS NULL "
        "AND is_removed = 0 AND duplicate_of_receipt_id IS NULL"
    ).fetchall()
    counts = {"resolved": 0, "unresolved": 0}
    for row in rows:
        result = resolve_receipt_merchant(conn, row["id"])
        if result:
            counts["resolved"] += 1
        else:
            counts["unresolved"] += 1
    if counts["resolved"]:
        conn.commit()
    return counts


def save_receipt_example(conn, merchant_id: int, receipt_id: int) -> None:
    """Saves a receipt as an example for a merchant (user verification)."""
    receipt = conn.execute(
        "SELECT ocr_text_pass1, ocr_text_pass2 FROM receipts WHERE id = ?",
        (receipt_id,),
    ).fetchone()
    if not receipt:
        return
    ocr_text = receipt["ocr_text_pass1"] or receipt["ocr_text_pass2"] or ""
    conn.execute(
        "INSERT OR REPLACE INTO merchant_receipt_examples (merchant_id, receipt_id, ocr_text) "
        "VALUES (?, ?, ?)",
        (merchant_id, receipt_id, ocr_text),
    )
    conn.commit()
