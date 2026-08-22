import os
from unittest.mock import patch

import pytest

from hungryhungry import config, sync_plaid
from hungryhungry.db import db_setup
from hungryhungry.db.db_setup import force_init_db
from hungryhungry.sync_plaid import _map_account_type

FAKE_ACCOUNT = {
    "account_id": "plaid-acct-1",
    "name": "Checking",
    "official_name": "Chase Total Checking",
    "type": "depository",
    "subtype": "checking",
    "mask": "1234",
    "balances": {"current": 1000.0, "available": 950.0, "iso_currency_code": "USD"},
}

FAKE_TXN = {
    "transaction_id": "plaid-txn-1",
    "account_id": "plaid-acct-1",
    "date": "2026-08-15",
    "authorized_date": "2026-08-14",
    "name": "Trader Joe's",
    "amount": 42.0,
    "iso_currency_code": "USD",
    "pending": False,
    "personal_finance_category": {"primary": "GROCERIES"},
}


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "LOCKS_DIR", tmp_path / "locks")
    # run_sync() reloads .env fresh (override=True) on every call - point it
    # at an empty file so that reload has nothing to clobber the env vars
    # set below with (the real project .env has blank placeholder lines for
    # unlinked institutions, which would otherwise override these to "").
    empty_env_path = tmp_path / ".env"
    empty_env_path.write_text("")
    monkeypatch.setattr(config, "ENV_PATH", empty_env_path)
    monkeypatch.setenv("PLAID_ACCESS_TOKEN_CHASE", "fake-access-token")
    force_init_db(config.DB_PATH)
    with db_setup.get_connection() as conn:
        conn.execute(
            "INSERT INTO plaid_items (item_id, institution_name, access_token_env_var) "
            "VALUES (?, ?, ?)",
            ("item-1", "Chase", "PLAID_ACCESS_TOKEN_CHASE"),
        )
        conn.commit()
    return tmp_path


def test_run_sync_upserts_accounts_and_transactions(isolated_env):
    with patch("hungryhungry.sync_plaid.plaid_client") as mock_client_module:
        mock_client_module.get_client.return_value = object()
        mock_client_module.get_accounts.return_value = [FAKE_ACCOUNT]
        mock_client_module.sync_transactions.return_value = {
            "added": [FAKE_TXN],
            "modified": [],
            "removed": [],
            "next_cursor": "cursor-1",
            "has_more": False,
        }

        summary = sync_plaid.run_sync()

    assert summary.items_synced == 1
    assert summary.accounts_upserted == 1
    assert summary.transactions_added == 1
    assert summary.errors == []

    with db_setup.get_connection() as conn:
        account = conn.execute("SELECT * FROM accounts").fetchone()
        txn = conn.execute("SELECT * FROM transactions").fetchone()
        item = conn.execute("SELECT * FROM plaid_items").fetchone()

    assert account["type"] == "checking"
    assert account["current_balance"] == 1000.0
    assert txn["amount"] == 42.0
    assert txn["raw_name"] == "Trader Joe's"
    assert item["cursor"] == "cursor-1"


def test_run_sync_is_idempotent_on_transactions(isolated_env):
    with patch("hungryhungry.sync_plaid.plaid_client") as mock_client_module:
        mock_client_module.get_client.return_value = object()
        mock_client_module.get_accounts.return_value = [FAKE_ACCOUNT]
        mock_client_module.sync_transactions.return_value = {
            "added": [FAKE_TXN],
            "modified": [],
            "removed": [],
            "next_cursor": "cursor-1",
            "has_more": False,
        }
        sync_plaid.run_sync()
        sync_plaid.run_sync()  # re-run with the same "added" transaction

    with db_setup.get_connection() as conn:
        count = conn.execute("SELECT COUNT(*) AS c FROM transactions").fetchone()["c"]

    assert count == 1  # upsert on plaid_transaction_id, not a duplicate insert


def test_run_sync_continues_after_one_institution_fails(isolated_env):
    with db_setup.get_connection() as conn:
        conn.execute(
            "INSERT INTO plaid_items (item_id, institution_name, access_token_env_var) "
            "VALUES (?, ?, ?)",
            ("item-2", "BofA", "PLAID_ACCESS_TOKEN_BOFA"),  # env var deliberately not set
        )
        conn.commit()

    with patch("hungryhungry.sync_plaid.plaid_client") as mock_client_module:
        mock_client_module.get_client.return_value = object()
        mock_client_module.get_accounts.return_value = [FAKE_ACCOUNT]
        mock_client_module.sync_transactions.return_value = {
            "added": [],
            "modified": [],
            "removed": [],
            "next_cursor": "cursor-1",
            "has_more": False,
        }

        summary = sync_plaid.run_sync()

    assert summary.items_synced == 1  # Chase still succeeded
    assert len(summary.errors) == 1  # BofA's missing token was recorded, not raised


def test_run_sync_picks_up_a_token_written_to_env_file_after_process_start(tmp_path, monkeypatch):
    """Simulates linking a new institution via the Link window (a separate
    process that writes to .env) while this process is already running,
    without the token ever having been set via os.environ directly - only
    load_dotenv(override=True) inside run_sync() can make this pass."""
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "LOCKS_DIR", tmp_path / "locks")
    env_path = tmp_path / ".env"
    monkeypatch.setattr(config, "ENV_PATH", env_path)
    monkeypatch.delenv("PLAID_ACCESS_TOKEN_CHASE", raising=False)

    force_init_db(config.DB_PATH)
    with db_setup.get_connection() as conn:
        conn.execute(
            "INSERT INTO plaid_items (item_id, institution_name, access_token_env_var) "
            "VALUES (?, ?, ?)",
            ("item-1", "Chase", "PLAID_ACCESS_TOKEN_CHASE"),
        )
        conn.commit()

    # Written directly to the .env file, exactly as plaid_link_router.py's
    # set_key() call does - not via monkeypatch.setenv / os.environ.
    env_path.write_text('PLAID_ACCESS_TOKEN_CHASE="token-from-env-file"\n')

    with patch("hungryhungry.sync_plaid.plaid_client") as mock_client_module:
        mock_client_module.get_client.return_value = object()
        mock_client_module.get_accounts.return_value = []
        mock_client_module.sync_transactions.return_value = {
            "added": [], "modified": [], "removed": [],
            "next_cursor": "cursor-1", "has_more": False,
        }
        summary = sync_plaid.run_sync()

    assert summary.items_synced == 1
    assert summary.errors == []
    assert os.environ["PLAID_ACCESS_TOKEN_CHASE"] == "token-from-env-file"


def test_run_sync_skips_transactions_sync_for_brokerage_items(isolated_env):
    """Real bug: calling /transactions/sync for a brokerage-only item (only
    ever granted the investments product) fails with
    ADDITIONAL_CONSENT_REQUIRED - confirmed against the real API when
    syncing a real Fidelity connection. Brokerage items must only fetch
    accounts/balances, never call sync_transactions at all."""
    with db_setup.get_connection() as conn:
        conn.execute(
            "UPDATE plaid_items SET kind = 'brokerage' WHERE access_token_env_var = ?",
            ("PLAID_ACCESS_TOKEN_CHASE",),
        )
        conn.commit()

    with patch("hungryhungry.sync_plaid.plaid_client") as mock_client_module:
        mock_client_module.get_client.return_value = object()
        mock_client_module.get_accounts.return_value = [FAKE_ACCOUNT]

        summary = sync_plaid.run_sync()

    assert summary.items_synced == 1
    assert summary.accounts_upserted == 1
    mock_client_module.sync_transactions.assert_not_called()


def test_map_account_type_distinguishes_depository_subtypes():
    """Confirmed via a real sync: Plaid's "depository" type alone doesn't
    distinguish checking from savings - a real BofA savings account came
    back as type=depository, subtype=savings, and was wrongly stored as
    "checking" until this was fixed."""
    assert _map_account_type("depository", "checking") == "checking"
    assert _map_account_type("depository", "savings") == "savings"
    assert _map_account_type("depository", None) == "checking"  # unknown subtype default
    assert _map_account_type("credit", None) == "credit"
    assert _map_account_type("investment", None) == "investment"
    assert _map_account_type("loan", None) == "loan"
    assert _map_account_type("unknown_type", None) == "other"
