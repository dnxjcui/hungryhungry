"""Transaction browsing and bulk category update endpoints."""

from __future__ import annotations

import json
import queue
import threading

from fastapi import APIRouter, Query
from pydantic import BaseModel
from starlette.responses import StreamingResponse

from hungryhungry import categories, process_llm
from hungryhungry.db import db_setup

router = APIRouter(prefix="/transactions", tags=["transactions"])


@router.get("")
def list_transactions(
    category: str | None = Query(None),
    limit: int = Query(200, ge=1, le=1000),
) -> list[dict]:
    with db_setup.get_connection() as conn:
        cols = ("id, date, raw_name, llm_normalized_merchant, amount, "
                "llm_category, matched_receipt_id")
        if category is None:
            rows = conn.execute(
                f"SELECT {cols} "
                "FROM active_transactions WHERE amount > 0 ORDER BY date DESC LIMIT ?",
                (limit,),
            ).fetchall()
        elif category == "Uncategorized":
            rows = conn.execute(
                f"SELECT {cols} "
                "FROM active_transactions WHERE amount > 0 AND llm_category IS NULL "
                "ORDER BY date DESC LIMIT ?",
                (limit,),
            ).fetchall()
        else:
            rows = conn.execute(
                f"SELECT {cols} "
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


@router.post("/renormalize-merchants")
def renormalize_merchants():
    q: queue.Queue = queue.Queue()

    def on_progress(raw, normalized, done, total):
        q.put({"raw": raw, "normalized": normalized, "done": done, "total": total})

    def run():
        try:
            result = process_llm.renormalize_merchants(progress_callback=on_progress)
            q.put({"finished": True, **result})
        except Exception as exc:
            q.put({"finished": True, "error": str(exc), "updated": 0, "candidates": 0})

    threading.Thread(target=run, daemon=True).start()

    def event_generator():
        while True:
            item = q.get()
            yield f"data: {json.dumps(item)}\n\n"
            if item.get("finished"):
                break

    return StreamingResponse(event_generator(), media_type="text/event-stream")
