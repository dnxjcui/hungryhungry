"""Plaid sync API endpoint with Issue 1 fix (suppress Fidelity brokerage error)."""

from __future__ import annotations

from fastapi import APIRouter

from hungryhungry.logging_setup import get_logger
from hungryhungry.sync_plaid import run_sync

logger = get_logger(__name__)

router = APIRouter(prefix="/sync", tags=["sync"])


@router.post("/run")
def sync_now() -> dict:
    summary = run_sync()

    # Issue 1: suppress the ADDITIONAL_CONSENT_REQUIRED error from Fidelity
    # brokerage items — it's expected and useless to the user. Log it
    # server-side at info level instead.
    filtered_errors: list[str] = []
    for err in summary.errors:
        if "ADDITIONAL_CONSENT_REQUIRED" in err:
            logger.info("Suppressed expected brokerage sync error: %s", err)
        else:
            filtered_errors.append(err)

    return {
        "items_synced": summary.items_synced,
        "accounts_upserted": summary.accounts_upserted,
        "transactions_added": summary.transactions_added,
        "transactions_modified": summary.transactions_modified,
        "transactions_removed": summary.transactions_removed,
        "errors": filtered_errors,
    }
