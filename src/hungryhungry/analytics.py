"""Single source of truth for dashboard spend/balance aggregation.

Every chart-facing query lives here so the "don't double-count a matched
receipt's spend" rule (see matching.py, docs/architecture.md) is implemented
exactly once. The rule in practice:

- A transaction's own `amount` is always the source of truth for its dollar
  value, matched to a receipt or not.
- A receipt matched to a transaction contributes only a CATEGORY BREAKDOWN
  of that transaction's existing dollar amount (via its verified items) -
  never an additional dollar amount of its own.
- A receipt NOT matched to any transaction (e.g. a cash purchase) is the
  only case where a receipt's own items add NEW spend.

All transaction queries read through the `active_transactions` view
(schema.sql), never the raw `transactions` table - confirmed the hard way:
querying the raw table let three duplicate copies of the same real account
(left over from an earlier institution-relinking bug, only ever
soft-deactivated at the account level) each contribute their own copy of
every transaction, tripling every spend total (see docs/decisions.md).

Also excludes transfers between the user's own accounts and credit card
payments from spend - both move money without representing new spend, and a
credit card payment specifically double-counts money already counted as
spend on the card itself when the original purchase happened.
"""

from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression

from hungryhungry import config
from hungryhungry.db import db_setup

UNCATEGORIZED = "Uncategorized"

# Plaid's personal_finance_category taxonomy. TRANSFER_IN/OUT = moving money
# between the user's own accounts, not spend. The credit-card-payment
# *detailed* subtype of LOAN_PAYMENTS is excluded for the same reason (the
# underlying purchases are already counted, on the card, when they
# happened) - other LOAN_PAYMENTS subtypes (mortgage, car, student loan) are
# real recurring expenses and stay counted.
_NON_SPEND_PRIMARY_CATEGORIES = ("TRANSFER_IN", "TRANSFER_OUT")
_NON_SPEND_DETAILED_CATEGORIES = ("LOAN_PAYMENTS_CREDIT_CARD_PAYMENT",)
_SPEND_FILTER_SQL = (
    "(plaid_category IS NULL OR plaid_category NOT IN ({primary})) "
    "AND (plaid_category_detailed IS NULL OR plaid_category_detailed NOT IN ({detailed})) "
    "AND is_internal_transfer = 0"
).format(
    primary=",".join(f"'{c}'" for c in _NON_SPEND_PRIMARY_CATEGORIES),
    detailed=",".join(f"'{c}'" for c in _NON_SPEND_DETAILED_CATEGORIES),
)


def get_net_worth() -> float:
    with db_setup.get_connection() as conn:
        rows = conn.execute(
            "SELECT current_balance, type FROM accounts WHERE is_active = 1"
        ).fetchall()
    return sum(
        (row["current_balance"] or 0) * (-1 if row["type"] in ("credit", "loan") else 1)
        for row in rows
    )


def get_mtd_spend() -> float:
    today = dt.date.today()
    start = today.replace(day=1)
    df = get_daily_spend(start, today)
    return float(df["amount"].sum()) if not df.empty else 0.0


def get_daily_spend(start: dt.date, end: dt.date) -> pd.DataFrame:
    """Returns a DataFrame with columns [date, amount] - one row per day
    with any spend in range. See module docstring for the double-counting
    rule this implements."""
    with db_setup.get_connection() as conn:
        txn_rows = conn.execute(
            f"SELECT date, SUM(amount) AS amount FROM active_transactions "
            f"WHERE amount > 0 AND {_SPEND_FILTER_SQL} AND date BETWEEN ? AND ? "
            f"GROUP BY date",
            (start.isoformat(), end.isoformat()),
        ).fetchall()

        unmatched_receipt_rows = conn.execute(
            "SELECT r.date AS date, SUM(ri.price_final) AS amount "
            "FROM receipts r JOIN receipt_items ri ON ri.receipt_id = r.id "
            "WHERE r.match_status = 'unmatched' AND r.llm_processed = 1 AND r.is_removed = 0 "
            "AND ri.include_in_totals = 1 AND r.date BETWEEN ? AND ? "
            "GROUP BY r.date",
            (start.isoformat(), end.isoformat()),
        ).fetchall()

    combined: dict[str, float] = {}
    for row in txn_rows:
        combined[row["date"]] = combined.get(row["date"], 0.0) + (row["amount"] or 0.0)
    for row in unmatched_receipt_rows:
        combined[row["date"]] = combined.get(row["date"], 0.0) + (row["amount"] or 0.0)

    if not combined:
        return pd.DataFrame(columns=["date", "amount"])

    df = pd.DataFrame(sorted(combined.items()), columns=["date", "amount"])
    df["date"] = pd.to_datetime(df["date"])
    return df


def get_category_breakdown(start: dt.date, end: dt.date) -> pd.DataFrame:
    """Returns a DataFrame with columns [category, amount], one row per
    category. See module docstring for the double-counting rule."""
    totals: dict[str, float] = {}

    def add(category: str | None, amount: float | None) -> None:
        if not amount:
            return
        key = category or UNCATEGORIZED
        totals[key] = totals.get(key, 0.0) + amount

    with db_setup.get_connection() as conn:
        transactions = conn.execute(
            f"SELECT id, llm_category, amount, matched_receipt_id FROM active_transactions "
            f"WHERE amount > 0 AND {_SPEND_FILTER_SQL} AND date BETWEEN ? AND ?",
            (start.isoformat(), end.isoformat()),
        ).fetchall()

        for txn in transactions:
            if txn["matched_receipt_id"] is None:
                add(txn["llm_category"], txn["amount"])
                continue

            items = conn.execute(
                "SELECT category, price_final FROM receipt_items "
                "WHERE receipt_id = ? AND include_in_totals = 1",
                (txn["matched_receipt_id"],),
            ).fetchall()
            if items:
                for item in items:
                    add(item["category"], item["price_final"])
            else:
                # Matched but nothing verified yet (e.g. still needs_review) -
                # fall back to the transaction's own category so this spend
                # doesn't just vanish from the chart while awaiting review.
                add(txn["llm_category"], txn["amount"])

        unmatched_items = conn.execute(
            "SELECT ri.category, ri.price_final FROM receipts r "
            "JOIN receipt_items ri ON ri.receipt_id = r.id "
            "WHERE r.match_status = 'unmatched' AND r.llm_processed = 1 AND r.is_removed = 0 "
            "AND ri.include_in_totals = 1 AND r.date BETWEEN ? AND ?",
            (start.isoformat(), end.isoformat()),
        ).fetchall()
        for item in unmatched_items:
            add(item["category"], item["price_final"])

    if not totals:
        return pd.DataFrame(columns=["category", "amount"])
    return pd.DataFrame(sorted(totals.items(), key=lambda p: p[1], reverse=True), columns=["category", "amount"])


def get_balance_history(days: int = 90) -> pd.DataFrame:
    """Reconstructs daily net worth by walking backwards from current
    account balances through transaction history, filling in every day
    (not just days with transactions)."""
    today = dt.date.today()
    start = max(
        today - dt.timedelta(days=days),
        dt.date(today.year, 1, 1),
    )

    with db_setup.get_connection() as conn:
        accounts = conn.execute(
            "SELECT id, type, current_balance FROM accounts WHERE is_active = 1"
        ).fetchall()

        daily_sums = conn.execute(
            "SELECT date, SUM(amount) AS total FROM active_transactions "
            "WHERE date >= ? GROUP BY date ORDER BY date DESC",
            (start.isoformat(),),
        ).fetchall()

    current_nw = sum(
        (a["current_balance"] or 0) * (-1 if a["type"] in ("credit", "loan") else 1)
        for a in accounts
    )
    daily_amounts = {row["date"]: row["total"] for row in daily_sums}

    result: list[dict] = []
    nw = current_nw
    d = today
    while d >= start:
        result.append({"date": d.isoformat(), "balance": round(nw, 2)})
        nw += daily_amounts.get(d.isoformat(), 0.0)
        d -= dt.timedelta(days=1)

    result.reverse()

    if not result:
        return pd.DataFrame(columns=["date", "balance"])

    df = pd.DataFrame(result)
    df["date"] = pd.to_datetime(df["date"])
    return df


def get_income_schedule() -> pd.DataFrame:
    """Reads income schedule from data/income_schedule.csv."""
    csv_path = config.REPO_ROOT / "data" / "income_schedule.csv"
    if not csv_path.exists():
        return pd.DataFrame(columns=["date", "amount", "source", "notes"])
    df = pd.read_csv(csv_path)
    df["date"] = pd.to_datetime(df["date"])
    return df


def get_projection(days_ahead: int = 30) -> pd.DataFrame:
    """Linear regression on reconstructed net worth history, with future
    income from income_schedule.csv overlaid. Returns [date, balance,
    is_projected]."""
    history = get_balance_history(days=90)
    if len(history) < 7:
        return pd.DataFrame(columns=["date", "balance", "is_projected"])

    history = history.copy()
    history["is_projected"] = False

    x = (history["date"] - history["date"].min()).dt.days.to_numpy().reshape(-1, 1)
    y = history["balance"].to_numpy()
    model = LinearRegression().fit(x, y)

    last_date = history["date"].max()
    last_day_offset = int(x[-1, 0])
    future_offsets = np.arange(last_day_offset + 1, last_day_offset + days_ahead + 1)
    predicted = model.predict(future_offsets.reshape(-1, 1))

    future_dates = [last_date + dt.timedelta(days=int(d - last_day_offset)) for d in future_offsets]
    projected = pd.DataFrame({"date": future_dates, "balance": predicted, "is_projected": True})

    income = get_income_schedule()
    if not income.empty:
        income_by_date = {
            row["date"].strftime("%Y-%m-%d"): row["amount"]
            for _, row in income.iterrows()
        }
        cumulative = 0.0
        for i, row in projected.iterrows():
            date_str = row["date"].strftime("%Y-%m-%d")
            if date_str in income_by_date:
                cumulative += income_by_date[date_str]
            projected.at[i, "balance"] += cumulative

    return pd.concat([history, projected], ignore_index=True)
