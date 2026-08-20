"""Transaction browsing and bulk category update endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Query
from pydantic import BaseModel

from hungryhungry import categories
from hungryhungry.db import db_setup

router = APIRouter(prefix="/transactions", tags=["transactions"])


@router.get("")
def list_transactions(
    category: str | None = Query(None),
    limit: int = Query(200, ge=1, le=1000),
) -> list[dict]:
    with db_setup.get_connection() as conn:
        if category is None:
            rows = conn.execute(
                "SELECT id, date, raw_name, llm_normalized_merchant, amount, llm_category "
                "FROM active_transactions WHERE amount > 0 ORDER BY date DESC LIMIT ?",
                (limit,),
            ).fetchall()
        elif category == "Uncategorized":
            rows = conn.execute(
                "SELECT id, date, raw_name, llm_normalized_merchant, amount, llm_category "
                "FROM active_transactions WHERE amount > 0 AND llm_category IS NULL "
                "ORDER BY date DESC LIMIT ?",
                (limit,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, date, raw_name, llm_normalized_merchant, amount, llm_category "
                "FROM active_transactions WHERE amount > 0 AND llm_category = ? "
                "ORDER BY date DESC LIMIT ?",
                (category, limit),
            ).fetchall()
    return [dict(r) for r in rows]


class BatchUpdateBody(BaseModel):
    updates: list[dict]


@router.post("/batch-update-category")
def batch_update_category(body: BatchUpdateBody) -> dict:
    total_updated = 0
    for update in body.updates:
        merchant = update.get("merchant_name", "")
        cat = update.get("category", "")
        if merchant and cat:
            total_updated += categories.set_merchant_category(merchant, cat)
    return {"updated": total_updated}
