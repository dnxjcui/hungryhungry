from unittest.mock import patch

import pytest

from hungryhungry import config, institutions
from hungryhungry.db import db_setup
from hungryhungry.db.db_setup import force_init_db


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    env_path = tmp_path / ".env"
    env_path.write_text("")
    monkeypatch.setattr(config, "ENV_PATH", env_path)
    monkeypatch.setenv("PLAID_ACCESS_TOKEN_CHASE", "fake-token")
    force_init_db(config.DB_PATH)

    with db_setup.get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO plaid_items (item_id, institution_name, access_token_env_var) "
            "VALUES (?, ?, ?)",
            ("item-1", "Chase", "PLAID_ACCESS_TOKEN_CHASE"),
        )
        item_id = cur.lastrowid
        conn.execute(
            "INSERT INTO accounts (plaid_account_id, plaid_item_id, name, type, current_balance) "
            "VALUES (?, ?, ?, ?, ?)",
            ("acct-1", item_id, "Checking", "checking", 100.0),
        )
        conn.commit()

    return item_id


def test_list_linked_institutions_includes_account_count(isolated_env):
    result = institutions.list_linked_institutions()

    assert len(result) == 1
    assert result[0]["institution_name"] == "Chase"
    assert result[0]["account_count"] == 1


def test_unlink_institution_deactivates_accounts_not_delete(isolated_env):
    with patch("hungryhungry.institutions.plaid_client") as mock_client_module:
        mock_client_module.get_client.return_value = object()
        result = institutions.unlink_institution(isolated_env)

    assert result.institution_name == "Chase"
    assert result.revoked_via_plaid is True
    mock_client_module.remove_item.assert_called_once()

    with db_setup.get_connection() as conn:
        account = conn.execute("SELECT * FROM accounts").fetchone()
        item = conn.execute("SELECT * FROM plaid_items").fetchone()

    assert account is not None  # kept, not deleted
    assert account["is_active"] == 0
    assert item is not None  # kept (FK from accounts), not deleted
    assert item["is_active"] == 0
    assert institutions.list_linked_institutions() == []  # but no longer "linked"


def test_unlink_institution_clears_env_var(isolated_env):
    import os

    with patch("hungryhungry.institutions.plaid_client") as mock_client_module:
        mock_client_module.get_client.return_value = object()
        institutions.unlink_institution(isolated_env)

    assert os.environ.get("PLAID_ACCESS_TOKEN_CHASE") in (None, "")
    assert 'PLAID_ACCESS_TOKEN_CHASE=""' in config.ENV_PATH.read_text() or \
        "PLAID_ACCESS_TOKEN_CHASE=" in config.ENV_PATH.read_text()


def test_unlink_institution_survives_plaid_revoke_failure(isolated_env):
    with patch("hungryhungry.institutions.plaid_client") as mock_client_module:
        mock_client_module.get_client.return_value = object()
        mock_client_module.remove_item.side_effect = Exception("Plaid API down")
        result = institutions.unlink_institution(isolated_env)  # must not raise

    assert result.institution_name == "Chase"
    assert result.revoked_via_plaid is False  # caller must be told this, not just "removed"
    assert "Plaid API down" in result.reason_not_revoked
    assert institutions.list_linked_institutions() == []


def test_unlink_institution_with_dead_token_reports_not_revoked(isolated_env, monkeypatch):
    """Exact real scenario that caused confusion: the env var already holds
    an empty string (a previously-lost token), revoke defaults to True, and
    Plaid must never be called with an empty/falsy token - the caller needs
    to be told this explicitly rather than seeing a bare success."""
    monkeypatch.setenv("PLAID_ACCESS_TOKEN_CHASE", "")

    with patch("hungryhungry.institutions.plaid_client") as mock_client_module:
        result = institutions.unlink_institution(isolated_env)

    assert result.revoked_via_plaid is False
    assert result.reason_not_revoked is not None
    mock_client_module.get_client.assert_not_called()
    mock_client_module.remove_item.assert_not_called()


def test_unlink_institution_raises_for_unknown_id(isolated_env):
    with pytest.raises(ValueError):
        institutions.unlink_institution(99999)


def test_unlink_institution_does_not_clear_env_var_still_used_by_another_active_row(
    isolated_env, tmp_path
):
    """Critical: two active rows sharing one env var (the exact duplicate-
    link bug this module cleans up after) - unlinking one must NOT clear
    the token the other still needs to keep syncing."""
    with db_setup.get_connection() as conn:
        conn.execute(
            "INSERT INTO plaid_items (item_id, institution_name, access_token_env_var) "
            "VALUES (?, ?, ?)",
            ("item-2", "Chase", "PLAID_ACCESS_TOKEN_CHASE"),
        )
        conn.commit()

    with patch("hungryhungry.institutions.plaid_client") as mock_client_module:
        mock_client_module.get_client.return_value = object()
        institutions.unlink_institution(isolated_env, revoke=False)

    import os

    assert os.environ.get("PLAID_ACCESS_TOKEN_CHASE") == "fake-token"  # untouched
    assert "PLAID_ACCESS_TOKEN_CHASE" not in config.ENV_PATH.read_text()  # never written empty
    remaining = institutions.list_linked_institutions()
    assert len(remaining) == 1
    assert remaining[0]["institution_name"] == "Chase"  # the other row survives


def test_unlink_institution_revoke_false_never_calls_plaid(isolated_env):
    """Critical safety case: cleaning up a stale duplicate row whose env var
    now points at a DIFFERENT (still-active) item's token must never call
    Plaid at all, or it would revoke the wrong, still-wanted connection."""
    with patch("hungryhungry.institutions.plaid_client") as mock_client_module:
        result = institutions.unlink_institution(isolated_env, revoke=False)

    assert result.institution_name == "Chase"
    assert result.revoked_via_plaid is False
    mock_client_module.get_client.assert_not_called()
    mock_client_module.remove_item.assert_not_called()
    assert institutions.list_linked_institutions() == []
