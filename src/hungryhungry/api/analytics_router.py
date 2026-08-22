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


@router.get("/category-flow")
def category_flow(
    start: str = Query(..., description="ISO date YYYY-MM-DD"),
    end: str = Query(..., description="ISO date YYYY-MM-DD"),
) -> dict:
    """Sankey data: nodes and links for category hierarchy spending flow."""
    from hungryhungry import categories as cat_mod

    with db_setup.get_connection() as conn:
        rows = conn.execute(
            "SELECT llm_category, SUM(amount) AS total FROM active_transactions "
            "WHERE date BETWEEN ? AND ? AND amount > 0 AND llm_category IS NOT NULL "
            "GROUP BY llm_category",
            (start, end),
        ).fetchall()

        cats = conn.execute(
            "SELECT c.name, p.name AS parent_name FROM categories c "
            "LEFT JOIN categories p ON c.parent_id = p.id "
            "WHERE c.is_active = 1"
        ).fetchall()

    spend = {r["llm_category"]: r["total"] for r in rows}
    parent_of = {c["name"]: c["parent_name"] for c in cats}
    root = "All Spending (Other By Default)"
    top_levels = {c["name"] for c in cats if c["parent_name"] == root}

    def top_ancestor(name: str) -> str | None:
        cur = name
        while cur and parent_of.get(cur) and parent_of[cur] != root:
            cur = parent_of[cur]
        return cur if cur in top_levels else None

    nodes: list[dict] = [{"name": "Total Spending"}]
    idx: dict[str, int] = {"Total Spending": 0}
    links: list[dict] = []

    top_totals: dict[str, float] = {}
    child_totals: dict[tuple[str, str], float] = {}

    for cat, amt in spend.items():
        top = top_ancestor(cat)
        if top is None:
            if cat == root:
                continue
            top = cat
        top_totals[top] = top_totals.get(top, 0) + amt
        if cat != top:
            cur = cat
            while parent_of.get(cur) and parent_of[cur] != top:
                cur = parent_of[cur]
            child_totals[(top, cur)] = child_totals.get((top, cur), 0) + amt

    for top, total in sorted(top_totals.items(), key=lambda x: -x[1]):
        if total < 0.01:
            continue
        if top not in idx:
            idx[top] = len(nodes)
            nodes.append({"name": top})
        links.append({"source": 0, "target": idx[top], "value": round(total, 2)})

    for (top, child), amt in sorted(child_totals.items(), key=lambda x: -x[1]):
        if amt < 0.01:
            continue
        if child not in idx:
            idx[child] = len(nodes)
            nodes.append({"name": child})
        if top not in idx:
            idx[top] = len(nodes)
            nodes.append({"name": top})
        links.append({"source": idx[top], "target": idx[child], "value": round(amt, 2)})

    return {"nodes": nodes, "links": links}


@router.get("/income-schedule")
def income_schedule() -> list[dict]:
    df = analytics.get_income_schedule()
    if df.empty:
        return []
    df["date"] = df["date"].astype(str)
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
