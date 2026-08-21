"""Batch categorization API — run, status, SSE stream, clear."""

from __future__ import annotations

import asyncio
import json
import threading

from fastapi import APIRouter
from starlette.responses import StreamingResponse

from hungryhungry import batch_status
from hungryhungry.logging_setup import get_logger
from hungryhungry.process_llm import has_pending_work, run_batch

logger = get_logger(__name__)

router = APIRouter(prefix="/batch", tags=["batch"])


def _run_categorize_in_background() -> None:
    try:
        summary = run_batch(
            progress_callback=batch_status.update_progress,
            step_callback=batch_status.set_step,
        )
        batch_status.finish(summary)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Background LLM batch failed")
        batch_status.fail(str(exc))


@router.post("/run")
def start_batch() -> dict:
    if batch_status.is_running():
        return {"started": False, "reason": "already_running"}
    if not has_pending_work():
        return {"started": False, "reason": "nothing_to_process"}
    if not batch_status.start():
        return {"started": False, "reason": "already_running"}
    threading.Thread(target=_run_categorize_in_background, daemon=True).start()
    return {"started": True}


@router.get("/status")
def get_status() -> dict:
    snap = batch_status.get_snapshot()
    summary = snap.get("summary")
    return {
        "running": snap["running"],
        "done": snap["done"],
        "total": snap["total"],
        "step": snap.get("step", ""),
        "feed": snap["feed"],
        "summary": summary.__dict__ if summary and hasattr(summary, "__dict__") else summary,
        "error": snap["error"],
    }


@router.get("/stream")
async def stream_status():
    async def event_generator():
        while True:
            snap = batch_status.get_snapshot()
            summary = snap.get("summary")
            payload = {
                "running": snap["running"],
                "done": snap["done"],
                "total": snap["total"],
                "step": snap.get("step", ""),
                "feed": snap["feed"],
                "summary": summary.__dict__ if summary and hasattr(summary, "__dict__") else summary,
                "error": snap["error"],
            }
            yield f"data: {json.dumps(payload)}\n\n"
            if not snap["running"] and (summary is not None or snap["error"] is not None):
                break
            await asyncio.sleep(1)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.post("/clear")
def clear_result() -> dict:
    batch_status.clear_result()
    return {"cleared": True}
