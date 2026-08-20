"""Institutions management endpoints — list linked institutions and unlink."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from hungryhungry import institutions
from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/institutions", tags=["institutions"])


@router.get("")
def list_institutions() -> list[dict]:
    return institutions.list_linked_institutions()


@router.post("/{plaid_item_id}/unlink")
def unlink(plaid_item_id: int) -> dict:
    try:
        result = institutions.unlink_institution(plaid_item_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {
        "institution_name": result.institution_name,
        "revoked_via_plaid": result.revoked_via_plaid,
        "reason_not_revoked": result.reason_not_revoked,
    }
