"""Analytics and accounts API endpoints — all read-only."""

from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Query

from hungryhungry import analytics
from hungryhungry.db import db_setup

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/net-worth")
def net_worth() -> dict:
    return {"net_worth": analytics.get_net_worth()}


@router.get("/mtd-spend")
def mtd_spend() -> dict:
    return {"mtd_spend": analytics.get_mtd_spend()}


@router.get("/daily-spend")
def daily_spend(
    start: str = Query(..., description="ISO date YYYY-MM-DD"),
    end: str = Query(..., description="ISO date YYYY-MM-DD"),
) -> list[dict]:
    df = analytics.get_daily_spend(dt.date.fromisoformat(start), dt.date.fromisoformat(end))
    df["date"] = df["date"].astype(str)
    return df.to_dict(orient="records")


@router.get("/category-breakdown")
def category_breakdown(
    start: str = Query(..., description="ISO date YYYY-MM-DD"),
    end: str = Query(..., description="ISO date YYYY-MM-DD"),
) -> list[dict]:
    df = analytics.get_category_breakdown(dt.date.fromisoformat(start), dt.date.fromisoformat(end))
    return df.to_dict(orient="records")


@router.get("/balance-history")
def balance_history(days: int = Query(90, ge=1, le=365)) -> list[dict]:
    df = analytics.get_balance_history(days=days)
    df["date"] = df["date"].astype(str)
    return df.to_dict(orient="records")


@router.get("/projection")
def projection(days_ahead: int = Query(30, ge=7, le=90)) -> list[dict]:
    df = analytics.get_projection(days_ahead=days_ahead)
    df["date"] = df["date"].astype(str)
    return df.to_dict(orient="records")


accounts_router = APIRouter(prefix="/accounts", tags=["accounts"])


@accounts_router.get("")
def list_accounts() -> list[dict]:
    with db_setup.get_connection() as conn:
        rows = conn.execute(
            "SELECT a.name, a.type, a.subtype, a.current_balance, a.available_balance, "
            "a.mask, p.institution_name "
            "FROM accounts a JOIN plaid_items p ON a.plaid_item_id = p.id "
            "WHERE a.is_active = 1 ORDER BY p.institution_name, a.name"
        ).fetchall()
    return [dict(r) for r in rows]


@accounts_router.get("/last-sync")
def last_sync() -> dict | None:
    with db_setup.get_connection() as conn:
        row = conn.execute(
            "SELECT institution_name, last_synced_at FROM plaid_items "
            "WHERE last_synced_at IS NOT NULL ORDER BY last_synced_at DESC LIMIT 1"
        ).fetchone()
    return dict(row) if row else None
