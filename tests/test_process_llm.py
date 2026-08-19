from unittest.mock import patch

import pytest

from hungryhungry import config, process_llm
from hungryhungry.db import db_setup
from hungryhungry.llm_client import LLMJSONError


@pytest.fixture
def db_with_uncategorized_transactions(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    db_setup.init_db(config.DB_PATH)

    with db_setup.get_connection() as conn:
        conn.execute(
            "INSERT INTO accounts (name, type) VALUES (?, ?)", ("Checking", "checking")
        )
        account_id = conn.execute("SELECT id FROM accounts").fetchone()["id"]
        for i in range(3):
            conn.execute(
                "INSERT INTO transactions (account_id, date, raw_name, amount) "
                "VALUES (?, ?, ?, ?)",
                (account_id, "2026-08-15", f"Merchant {i}", 10.0 + i),
            )
        conn.commit()

    return tmp_path


def test_categorize_transactions_updates_all_rows(db_with_uncategorized_transactions):
    fake_response = {
        "results": [
            {"id": 1, "category": "Groceries", "normalized_merchant": "Merchant 0"},
            {"id": 2, "category": "Dining", "normalized_merchant": "Merchant 1"},
            {"id": 3, "category": "Other", "normalized_merchant": "Merchant 2"},
        ]
    }
    with patch("hungryhungry.process_llm.llm_client.chat_json", return_value=fake_response):
        with db_setup.get_connection() as conn:
            updated, errors = process_llm.categorize_transactions(conn)

    assert updated == 3
    assert errors == []

    with db_setup.get_connection() as conn:
        rows = conn.execute("SELECT llm_category FROM transactions ORDER BY id").fetchall()

    assert [r["llm_category"] for r in rows] == ["Groceries", "Dining", "Other"]


def test_categorize_transactions_records_missing_results(db_with_uncategorized_transactions):
    fake_response = {
        "results": [
            {"id": 1, "category": "Groceries", "normalized_merchant": "Merchant 0"},
        ]
    }
    with patch("hungryhungry.process_llm.llm_client.chat_json", return_value=fake_response):
        with db_setup.get_connection() as conn:
            updated, errors = process_llm.categorize_transactions(conn)

    assert updated == 1
    assert len(errors) == 2  # ids 2 and 3 had no result


def test_categorize_transactions_stops_cleanly_on_llm_json_error(db_with_uncategorized_transactions):
    with patch(
        "hungryhungry.process_llm.llm_client.chat_json",
        side_effect=LLMJSONError("model returned garbage"),
    ):
        with db_setup.get_connection() as conn:
            updated, errors = process_llm.categorize_transactions(conn)

    assert updated == 0
    assert len(errors) == 1


def test_run_batch_calls_unload_model_even_after_categorization_error(
    db_with_uncategorized_transactions,
):
    with patch(
        "hungryhungry.process_llm.llm_client.chat_json",
        side_effect=LLMJSONError("boom"),
    ), patch("hungryhungry.process_llm.llm_client.unload_model") as mock_unload:
        process_llm.run_batch()

    mock_unload.assert_called_once()
