"""Nightly LLM batch orchestration.

Phase 3 status: only transaction categorization is wired up (against a real
local Ollama). Receipt OCR/parsing (Phase 4) and receipt<->transaction
matching (Phase 5) will be added as additional steps in run_batch() -
`llm_client.unload_model()` is deliberately called only once, at the very
end of everything that uses the model, per the "never stay loaded" design
goal - so new steps must be inserted before that final call, not after.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field

from hungryhungry import llm_client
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


@dataclass
class LLMBatchSummary:
    transactions_categorized: int = 0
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


def run_batch() -> LLMBatchSummary:
    summary = LLMBatchSummary()
    started_at = dt.datetime.now().isoformat()

    with db_setup.get_connection() as conn:
        try:
            updated, errors = categorize_transactions(conn)
            summary.transactions_categorized = updated
            summary.errors.extend(errors)
        except Exception as exc:  # noqa: BLE001 - log and still unload the model below
            logger.exception("Unexpected error during categorization")
            summary.errors.append(str(exc))

        # TODO (Phase 4): OCR + parse receipts here, before unload_model().
        # TODO (Phase 5): run matching.py here, before unload_model().

        llm_client.unload_model()

        conn.execute(
            "INSERT INTO batch_runs (run_type, started_at, finished_at, status, summary) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                "llm_batch",
                started_at,
                dt.datetime.now().isoformat(),
                "failure" if summary.errors and summary.transactions_categorized == 0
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
    if result.errors and result.transactions_categorized == 0:
        raise SystemExit(1)
