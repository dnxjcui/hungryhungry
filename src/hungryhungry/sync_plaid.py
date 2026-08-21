"""Plaid sync — the single implementation shared by the nightly CLI and the
Streamlit "Sync Now" button. Do not duplicate this logic elsewhere; import
run_sync() directly (see CLAUDE.md: shared logic, not duplicated)."""

from __future__ import annotations

import datetime as dt
import json
import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

from hungryhungry import config, plaid_client
from hungryhungry.db import db_setup
from hungryhungry.locking import job_lock
from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)


@dataclass
class SyncSummary:
    items_synced: int = 0
    accounts_upserted: int = 0
    transactions_added: int = 0
    transactions_modified: int = 0
    transactions_removed: int = 0
    errors: list[str] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(self.__dict__)


def _upsert_account(conn, account: dict, plaid_item_id: int) -> int:
    balances = account.get("balances") or {}
    row = conn.execute(
        "SELECT id FROM accounts WHERE plaid_account_id = ?",
        (account["account_id"],),
    ).fetchone()

    values = (
        account["account_id"],
        plaid_item_id,
        account.get("name"),
        account.get("official_name"),
        _map_account_type(account.get("type"), account.get("subtype")),
        account.get("subtype"),
        balances.get("current"),
        balances.get("available"),
        balances.get("iso_currency_code") or "USD",
        account.get("mask"),
    )

    if row is None:
        conn.execute(
            "INSERT INTO accounts (plaid_account_id, plaid_item_id, name, "
            "official_name, type, subtype, current_balance, available_balance, "
            "currency, mask) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            values,
        )
        account_id = conn.execute(
            "SELECT id FROM accounts WHERE plaid_account_id = ?",
            (account["account_id"],),
        ).fetchone()["id"]
    else:
        account_id = row["id"]
        conn.execute(
            "UPDATE accounts SET name=?, official_name=?, type=?, subtype=?, "
            "current_balance=?, available_balance=?, currency=?, mask=?, "
            "updated_at=CURRENT_TIMESTAMP WHERE id=?",
            values[2:] + (account_id,),
        )

    today = dt.date.today().isoformat()
    if balances.get("current") is not None:
        conn.execute(
            "INSERT OR REPLACE INTO balance_history (account_id, date, balance) "
            "VALUES (?, ?, ?)",
            (account_id, today, balances["current"]),
        )

    return account_id


def _map_account_type(plaid_type: str | None, plaid_subtype: str | None = None) -> str:
    """Confirmed via a real sync: Plaid's "depository" type covers both
    checking AND savings accounts - the subtype ("checking", "savings", ...)
    is what actually distinguishes them, not the type alone."""
    if plaid_type == "depository":
        return "savings" if plaid_subtype == "savings" else "checking"
    mapping = {
        "credit": "credit",
        "investment": "investment",
        "loan": "loan",
    }
    return mapping.get(plaid_type or "", "other")


def _upsert_transactions(conn, transactions: list[dict], account_id_by_plaid_id: dict) -> int:
    count = 0
    for txn in transactions:
        account_id = account_id_by_plaid_id.get(txn["account_id"])
        if account_id is None:
            continue  # account not in this item's account list (shouldn't happen)
        pfc = txn.get("personal_finance_category") or {}
        primary_cat = pfc.get("primary")
        detailed_cat = pfc.get("detailed")
        raw_name = txn.get("name") or txn.get("merchant_name") or "Unknown"
        is_transfer = int(
            primary_cat in ("TRANSFER_IN", "TRANSFER_OUT")
            or detailed_cat == "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT"
            or (primary_cat is None and bool(db_setup._TRANSFER_PATTERNS.search(raw_name)))
        )
        conn.execute(
            "INSERT INTO transactions (plaid_transaction_id, account_id, date, "
            "authorized_date, raw_name, amount, currency, plaid_category, "
            "plaid_category_detailed, pending, is_internal_transfer) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(plaid_transaction_id) DO UPDATE SET "
            "date=excluded.date, authorized_date=excluded.authorized_date, "
            "raw_name=excluded.raw_name, amount=excluded.amount, "
            "plaid_category=excluded.plaid_category, "
            "plaid_category_detailed=excluded.plaid_category_detailed, "
            "pending=excluded.pending, "
            "is_internal_transfer=excluded.is_internal_transfer, "
            "updated_at=CURRENT_TIMESTAMP",
            (
                txn["transaction_id"],
                account_id,
                txn["date"],
                txn.get("authorized_date"),
                raw_name,
                txn["amount"],
                txn.get("iso_currency_code") or "USD",
                primary_cat,
                detailed_cat,
                bool(txn.get("pending")),
                is_transfer,
            ),
        )
        count += 1
    return count


def run_sync() -> SyncSummary:
    # Re-read .env fresh on every call, overriding whatever this process
    # already had in os.environ. Without this, a long-running process
    # (e.g. Streamlit, or this same native app session) would never see an
    # access token for an institution linked after that process started -
    # institutions can be linked at any time via the Link windows, which
    # run in a *different* process (plaid_link_server.py) that writes to
    # .env but can't reach into this process's environment directly.
    load_dotenv(config.ENV_PATH, override=True)

    summary = SyncSummary()
    with job_lock("plaid_sync"):
        started_at = dt.datetime.now().isoformat()
        client = plaid_client.get_client()

        with db_setup.get_connection() as conn:
            items = conn.execute(
                "SELECT * FROM plaid_items WHERE is_active = 1"
            ).fetchall()

            for item in items:
                access_token = os.environ.get(item["access_token_env_var"])
                if not access_token:
                    msg = f"{item['access_token_env_var']} not set in .env; skipping {item['institution_name']}"
                    logger.warning(msg)
                    summary.errors.append(msg)
                    continue

                try:
                    accounts = plaid_client.get_accounts(client, access_token)
                    account_id_by_plaid_id = {}
                    for account in accounts:
                        account_id = _upsert_account(conn, account, item["id"])
                        account_id_by_plaid_id[account["account_id"]] = account_id
                        summary.accounts_upserted += 1

                    # Brokerage items were only ever granted the investments
                    # product (see plaid_link_server.py) - calling
                    # /transactions/sync for one fails with
                    # ADDITIONAL_CONSENT_REQUIRED, confirmed against the real
                    # API. Balance-only tracking for investments is the
                    # intended scope (docs/architecture.md), so skip this
                    # entirely for them rather than erroring every sync.
                    cursor = item["cursor"]
                    if item["kind"] == "bank":
                        has_more = True
                        while has_more:
                            page = plaid_client.sync_transactions(client, access_token, cursor)
                            summary.transactions_added += _upsert_transactions(
                                conn, page["added"], account_id_by_plaid_id
                            )
                            summary.transactions_modified += _upsert_transactions(
                                conn, page["modified"], account_id_by_plaid_id
                            )
                            for removed in page["removed"]:
                                conn.execute(
                                    "UPDATE transactions SET is_removed=1, "
                                    "updated_at=CURRENT_TIMESTAMP WHERE plaid_transaction_id=?",
                                    (removed["transaction_id"],),
                                )
                                summary.transactions_removed += 1
                            cursor = page["next_cursor"]
                            has_more = page["has_more"]

                    conn.execute(
                        "UPDATE plaid_items SET cursor=?, last_synced_at=CURRENT_TIMESTAMP "
                        "WHERE id=?",
                        (cursor, item["id"]),
                    )
                    conn.commit()
                    summary.items_synced += 1
                    logger.info(f"Synced {item['institution_name']}")

                except Exception as exc:  # noqa: BLE001 - log and continue with other institutions
                    conn.rollback()
                    msg = f"Sync failed for {item['institution_name']}: {exc}"
                    logger.exception(msg)
                    summary.errors.append(msg)

            conn.execute(
                "INSERT INTO batch_runs (run_type, started_at, finished_at, status, summary) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    "plaid_sync",
                    started_at,
                    dt.datetime.now().isoformat(),
                    "failure" if summary.errors and summary.items_synced == 0
                    else "partial_failure" if summary.errors
                    else "success",
                    summary.to_json(),
                ),
            )
            conn.commit()

    return summary


if __name__ == "__main__":
    result = run_sync()
    logger.info(f"Sync summary: {result}")
    if result.errors and result.items_synced == 0:
        raise SystemExit(1)
