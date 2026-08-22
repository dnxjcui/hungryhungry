from unittest.mock import patch

import pytest

from hungryhungry import config, process_llm
from hungryhungry.db import db_setup
from hungryhungry.db.db_setup import force_init_db
from hungryhungry.llm_client import LLMJSONError


@pytest.fixture(autouse=True)
def _mock_external_services():
    with patch("hungryhungry.process_llm.web_search.search_merchants_batch", return_value={}), \
         patch("hungryhungry.process_llm.merchant_resolution.resolve_all_pending", return_value={"resolved": 0, "unresolved": 0}):
        yield


@pytest.fixture
def db_with_receipt(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    force_init_db(config.DB_PATH)

    with db_setup.get_connection() as conn:
        conn.execute(
            "INSERT INTO receipts (image_path, date) VALUES (?, ?)",
            (str(tmp_path / "receipt1.jpg"), "2026-08-15"),
        )
        conn.commit()

    return tmp_path


@pytest.fixture
def db_with_uncategorized_transactions(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    force_init_db(config.DB_PATH)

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
            {"id": 3, "category": "Health", "normalized_merchant": "Merchant 2"},
        ]
    }
    with patch("hungryhungry.process_llm.llm_client.chat_json", return_value=fake_response):
        with db_setup.get_connection() as conn:
            updated, errors = process_llm.categorize_transactions(conn)

    assert updated == 3
    assert errors == []

    with db_setup.get_connection() as conn:
        rows = conn.execute("SELECT llm_category FROM transactions ORDER BY id").fetchall()

    assert [r["llm_category"] for r in rows] == ["Groceries", "Dining", "Health"]


def test_categorize_transactions_rejects_invented_category(db_with_uncategorized_transactions):
    from hungryhungry import categories

    fake_response = {
        "results": [
            {"id": 1, "category": "Groceries", "normalized_merchant": "Merchant 0"},
            {"id": 2, "category": "Invented Category", "normalized_merchant": "Merchant 1"},
            {"id": 3, "category": "Health", "normalized_merchant": "Merchant 2"},
        ]
    }
    with patch("hungryhungry.process_llm.llm_client.chat_json", return_value=fake_response):
        with db_setup.get_connection() as conn:
            updated, errors = process_llm.categorize_transactions(conn)

    assert updated == 3
    assert errors == []

    with db_setup.get_connection() as conn:
        rows = conn.execute("SELECT llm_category FROM transactions ORDER BY id").fetchall()

    assert [r["llm_category"] for r in rows] == [
        "Groceries",
        categories.FALLBACK_CATEGORY,
        "Health",
    ]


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


def test_ocr_receipts_updates_ocr_fields(db_with_receipt, tmp_path):
    (tmp_path / "receipt1.jpg").write_bytes(b"fake")
    fake_ocr_result = {
        "ocr_text_pass1": "pass1 text",
        "ocr_text_pass2": "pass2 text",
        "ocr_pass1_method": "grayscale",
        "ocr_pass2_method": "denoised_adaptive_threshold",
    }
    with patch("hungryhungry.process_llm.ocr.run_ocr", return_value=fake_ocr_result):
        with db_setup.get_connection() as conn:
            processed, errors = process_llm.ocr_receipts(conn)

    assert processed == 1
    assert errors == []
    with db_setup.get_connection() as conn:
        row = conn.execute("SELECT * FROM receipts").fetchone()
    assert row["ocr_text_pass1"] == "pass1 text"
    assert row["ocr_completed_at"] is not None


def test_ocr_receipts_records_error_and_continues(db_with_receipt):
    with patch("hungryhungry.process_llm.ocr.run_ocr", side_effect=Exception("bad file")):
        with db_setup.get_connection() as conn:
            processed, errors = process_llm.ocr_receipts(conn)

    assert processed == 0
    assert len(errors) == 1


def test_align_items_by_order_when_counts_match():
    items1 = [{"name": "Milk", "price": 3.49}, {"name": "Bread", "price": 2.5}]
    items2 = [{"name": "Milk", "price": 3.49}, {"name": "Bread", "price": 2.5}]

    aligned = process_llm._align_items(items1, items2)

    assert aligned == [(items1[0], items2[0]), (items1[1], items2[1])]


def test_align_items_falls_back_to_fuzzy_match_on_count_mismatch():
    items1 = [{"name": "Bananas", "price": 1.99}]
    items2 = [{"name": "Bananaz", "price": 1.99}, {"name": "Milk", "price": 3.49}]

    aligned = process_llm._align_items(items1, items2)

    assert (items1[0], items2[0]) in aligned
    assert (None, items2[1]) in aligned


def test_resolve_item_agreeing_prices_auto_verifies():
    item1 = {"name": "Milk", "price": 3.49, "quantity": 1}
    item2 = {"name": "Milk", "price": 3.49, "quantity": 1}

    resolved = process_llm._resolve_item(item1, item2)

    assert resolved["has_discrepancy"] is False
    assert resolved["verification_status"] == "auto_verified"
    assert resolved["include_in_totals"] is True
    assert resolved["price_final"] == 3.49


def test_resolve_item_disagreeing_prices_needs_review_and_excluded():
    item1 = {"name": "Milk", "price": 3.49, "quantity": 1}
    item2 = {"name": "Milk", "price": 3.40, "quantity": 1}

    resolved = process_llm._resolve_item(item1, item2)

    assert resolved["has_discrepancy"] is True
    assert resolved["verification_status"] == "needs_review"
    assert resolved["include_in_totals"] is False
    assert resolved["price_final"] is None


def test_resolve_item_missing_from_one_pass_needs_review():
    item1 = {"name": "Milk", "price": 3.49, "quantity": 1}

    resolved = process_llm._resolve_item(item1, None)

    assert resolved["has_discrepancy"] is True
    assert resolved["include_in_totals"] is False


def _make_cat_response(names, category="Shopping"):
    """Helper: builds a categorization response for the two-call pattern."""
    return {"items": [{"name": n, "category": category, "suggested_category": None} for n in names]}


def test_parse_receipts_inserts_verified_and_flagged_items(db_with_receipt):
    extraction_response = {
        "merchant_name": "Trader Joe's",
        "total": 5.48,
        "subtotal": None,
        "tax": None,
        "purchase_date": None,
        "items_pass1": [
            {"name": "Bananas", "price": 1.99, "quantity": 1},
            {"name": "Milk", "price": 3.49, "quantity": 1},
        ],
        "items_pass2": [
            {"name": "Bananas", "price": 1.99, "quantity": 1},
            {"name": "Milk", "price": 3.40, "quantity": 1},
        ],
    }
    cat_response = _make_cat_response(["Bananas", "Milk"], "Groceries")

    with db_setup.get_connection() as conn:
        conn.execute(
            "UPDATE receipts SET ocr_text_pass1='x', ocr_text_pass2='y', "
            "ocr_completed_at=CURRENT_TIMESTAMP"
        )
        conn.commit()

    with patch(
        "hungryhungry.process_llm.llm_client.chat_json",
        side_effect=[extraction_response, cat_response],
    ):
        with db_setup.get_connection() as conn:
            processed, errors = process_llm.parse_receipts(conn)

    assert processed == 1
    assert errors == []

    with db_setup.get_connection() as conn:
        receipt = conn.execute("SELECT * FROM receipts").fetchone()
        items = conn.execute(
            "SELECT * FROM receipt_items ORDER BY sort_order"
        ).fetchall()

    assert receipt["llm_processed"] == 1
    assert receipt["has_discrepancy"] == 1
    assert receipt["needs_review"] == 1
    assert receipt["llm_merchant_name"] == "Trader Joe's"

    assert len(items) == 2
    assert items[0]["item_name"] == "Bananas"
    assert items[0]["include_in_totals"] == 1
    assert items[1]["item_name"] == "Milk"
    assert items[1]["include_in_totals"] == 0
    assert items[1]["has_discrepancy"] == 1


def test_parse_receipts_retries_when_items_dont_cover_the_subtotal(db_with_receipt):
    """Real bug: a 3-item Amazon receipt where the model's first attempt
    only extracted 1 item, missing ~$36 of a ~$56 subtotal despite the OCR
    text clearly containing all three."""
    incomplete_response = {
        "merchant_name": "Amazon.com",
        "total": 49.94,
        "subtotal": 49.94,
        "tax": None,
        "purchase_date": None,
        "items_pass1": [{"name": "Kasa Smart Plug", "price": 13.96, "quantity": 1}],
        "items_pass2": [{"name": "Kasa Smart Plug", "price": 13.96, "quantity": 1}],
    }
    complete_response = {
        "merchant_name": "Amazon.com",
        "total": 49.94,
        "subtotal": 49.94,
        "tax": None,
        "purchase_date": None,
        "items_pass1": [
            {"name": "Kitchen Tongs", "price": 5.99, "quantity": 1},
            {"name": "Vinyl Record Player", "price": 29.99, "quantity": 1},
            {"name": "Kasa Smart Plug", "price": 13.96, "quantity": 1},
        ],
        "items_pass2": [
            {"name": "Kitchen Tongs", "price": 5.99, "quantity": 1},
            {"name": "Vinyl Record Player", "price": 29.99, "quantity": 1},
            {"name": "Kasa Smart Plug", "price": 13.96, "quantity": 1},
        ],
    }
    cat_response = _make_cat_response(
        ["Kitchen Tongs", "Vinyl Record Player", "Kasa Smart Plug"], "Shopping"
    )
    with db_setup.get_connection() as conn:
        conn.execute(
            "UPDATE receipts SET ocr_text_pass1='x', ocr_text_pass2='y', "
            "ocr_completed_at=CURRENT_TIMESTAMP"
        )
        conn.commit()

    with patch(
        "hungryhungry.process_llm.llm_client.chat_json",
        side_effect=[incomplete_response, complete_response, cat_response],
    ) as mock_chat_json:
        with db_setup.get_connection() as conn:
            processed, errors = process_llm.parse_receipts(conn)

    assert mock_chat_json.call_count == 3  # extraction + retry + categorization
    assert processed == 1
    assert errors == []

    with db_setup.get_connection() as conn:
        items = conn.execute("SELECT item_name FROM receipt_items ORDER BY sort_order").fetchall()
    assert {i["item_name"] for i in items} == {"Kitchen Tongs", "Vinyl Record Player", "Kasa Smart Plug"}


def test_parse_receipts_flags_receipt_if_still_incomplete_after_retry(db_with_receipt):
    still_incomplete_response = {
        "merchant_name": "Amazon.com",
        "total": 59.29,
        "subtotal": 55.93,
        "tax": None,
        "purchase_date": None,
        "items_pass1": [{"name": "Kasa Smart Plug", "price": 13.96, "quantity": 1}],
        "items_pass2": [{"name": "Kasa Smart Plug", "price": 13.96, "quantity": 1}],
    }
    cat_response = _make_cat_response(["Kasa Smart Plug"], "Shopping")
    with db_setup.get_connection() as conn:
        conn.execute(
            "UPDATE receipts SET ocr_text_pass1='x', ocr_text_pass2='y', "
            "ocr_completed_at=CURRENT_TIMESTAMP"
        )
        conn.commit()

    with patch(
        "hungryhungry.process_llm.llm_client.chat_json",
        side_effect=[
            still_incomplete_response,  # extraction
            still_incomplete_response,  # completeness retry
            still_incomplete_response,  # sum-mismatch retry
            cat_response,              # categorization
        ],
    ):
        with db_setup.get_connection() as conn:
            processed, errors = process_llm.parse_receipts(conn)

    assert processed == 1
    assert len(errors) == 1
    assert "review" in errors[0]

    with db_setup.get_connection() as conn:
        items = conn.execute("SELECT item_name FROM receipt_items").fetchall()
    assert len(items) == 1


def test_extraction_looks_incomplete_ignores_receipts_without_a_reported_subtotal(db_with_receipt):
    # No "subtotal" key at all - nothing to validate against, must not
    # false-positive and trigger a pointless retry.
    assert process_llm._extraction_looks_incomplete({"items_pass1": [], "items_pass2": []}) is False


def test_parse_receipts_adds_a_separate_tax_line_item(db_with_receipt):
    extraction_response = {
        "merchant_name": "Trader Joe's",
        "total": 2.45,
        "subtotal": None,
        "tax": 0.46,
        "purchase_date": None,
        "items_pass1": [{"name": "Bananas", "price": 1.99, "quantity": 1}],
        "items_pass2": [{"name": "Bananas", "price": 1.99, "quantity": 1}],
    }
    cat_response = _make_cat_response(["Bananas"], "Groceries")
    with db_setup.get_connection() as conn:
        conn.execute(
            "UPDATE receipts SET ocr_text_pass1='x', ocr_text_pass2='y', "
            "ocr_completed_at=CURRENT_TIMESTAMP"
        )
        conn.commit()

    with patch(
        "hungryhungry.process_llm.llm_client.chat_json",
        side_effect=[extraction_response, cat_response],
    ):
        with db_setup.get_connection() as conn:
            process_llm.parse_receipts(conn)

    with db_setup.get_connection() as conn:
        items = conn.execute("SELECT * FROM receipt_items ORDER BY sort_order").fetchall()

    assert len(items) == 2
    assert items[0]["item_name"] == "Bananas"
    assert items[0]["price_final"] == 1.99
    assert items[1]["item_name"] == "Tax"
    assert items[1]["price_final"] == 0.46
    assert items[1]["include_in_totals"] == 1
    assert items[1]["category"] == "Tax"


def test_parse_receipts_skips_tax_line_when_no_tax_reported(db_with_receipt):
    extraction_response = {
        "merchant_name": "Trader Joe's",
        "total": 1.99,
        "subtotal": None,
        "tax": None,
        "purchase_date": None,
        "items_pass1": [{"name": "Bananas", "price": 1.99, "quantity": 1}],
        "items_pass2": [{"name": "Bananas", "price": 1.99, "quantity": 1}],
    }
    cat_response = _make_cat_response(["Bananas"], "Groceries")
    with db_setup.get_connection() as conn:
        conn.execute(
            "UPDATE receipts SET ocr_text_pass1='x', ocr_text_pass2='y', "
            "ocr_completed_at=CURRENT_TIMESTAMP"
        )
        conn.commit()

    with patch(
        "hungryhungry.process_llm.llm_client.chat_json",
        side_effect=[extraction_response, cat_response],
    ):
        with db_setup.get_connection() as conn:
            process_llm.parse_receipts(conn)

    with db_setup.get_connection() as conn:
        items = conn.execute("SELECT * FROM receipt_items").fetchall()
    assert len(items) == 1


def test_categorize_transactions_calls_progress_callback_with_total(
    db_with_uncategorized_transactions,
):
    fake_response = {
        "results": [
            {"id": 1, "category": "Groceries", "normalized_merchant": "Merchant 0"},
            {"id": 2, "category": "Dining", "normalized_merchant": "Merchant 1"},
            {"id": 3, "category": "Health", "normalized_merchant": "Merchant 2"},
        ]
    }
    calls = []
    with patch("hungryhungry.process_llm.llm_client.chat_json", return_value=fake_response):
        with db_setup.get_connection() as conn:
            process_llm.categorize_transactions(
                conn,
                progress_callback=lambda done, total, batch: calls.append((done, total, batch)),
            )

    assert len(calls) == 1  # one batch
    done, total, batch = calls[0]
    assert (done, total) == (3, 3)  # all 3 pending at start, all done
    assert {b["category"] for b in batch} == {"Groceries", "Dining", "Health"}


def test_categorize_transactions_uses_custom_categories_in_prompt(
    db_with_uncategorized_transactions,
):
    from hungryhungry import categories

    categories.add_category("Pets")  # genuinely new, not one of the seeded builtins
    fake_response = {"results": [{"id": i, "category": "Pets", "normalized_merchant": "x"} for i in (1, 2, 3)]}

    with patch(
        "hungryhungry.process_llm.llm_client.chat_json", return_value=fake_response
    ) as mock_chat_json:
        with db_setup.get_connection() as conn:
            process_llm.categorize_transactions(conn)

    system_prompt = mock_chat_json.call_args[0][0]
    assert '"Pets"' in system_prompt


def test_suggest_categories_returns_llm_suggestions_excluding_existing(db_with_uncategorized_transactions):
    with db_setup.get_connection() as conn:
        conn.execute(
            "UPDATE transactions SET llm_normalized_merchant = 'Merchant 0', llm_category = 'All Spending (Other By Default)'"
        )
        conn.commit()

    fake_response = {
        "suggestions": [
            {"name": "Pets", "children": ["Vet", "Food"]},  # "Food" is already a top-level category
            {"name": "Food", "children": []},  # duplicate of an existing top-level - excluded entirely
            {"name": "Travel", "children": []},
        ]
    }
    with patch("hungryhungry.process_llm.llm_client.chat_json", return_value=fake_response):
        suggestions = process_llm.suggest_categories()

    assert suggestions == [
        {"name": "Pets", "parent": None, "children": ["Vet"]},  # "Food" child dropped - already exists
        {"name": "Travel", "parent": None, "children": []},
    ]


def test_suggest_categories_nests_under_an_existing_top_level_category(db_with_uncategorized_transactions):
    with db_setup.get_connection() as conn:
        conn.execute(
            "UPDATE transactions SET llm_normalized_merchant = 'Merchant 0', llm_category = 'All Spending (Other By Default)'"
        )
        conn.commit()

    fake_response = {
        "suggestions": [
            {"name": "Flights", "parent": "Transportation", "children": []},
        ]
    }
    with patch("hungryhungry.process_llm.llm_client.chat_json", return_value=fake_response):
        suggestions = process_llm.suggest_categories()

    assert suggestions == [{"name": "Flights", "parent": "Transportation", "children": []}]


def test_suggest_categories_falls_back_to_top_level_for_bogus_parent(db_with_uncategorized_transactions):
    with db_setup.get_connection() as conn:
        conn.execute(
            "UPDATE transactions SET llm_normalized_merchant = 'Merchant 0', llm_category = 'All Spending (Other By Default)'"
        )
        conn.commit()

    fake_response = {
        "suggestions": [
            # "Groceries" is a CHILD, not an existing top-level - not a valid nesting target
            {"name": "Vegan", "parent": "Groceries", "children": ["Tofu Shops"]},
        ]
    }
    with patch("hungryhungry.process_llm.llm_client.chat_json", return_value=fake_response):
        suggestions = process_llm.suggest_categories()

    assert suggestions == [{"name": "Vegan", "parent": None, "children": ["Tofu Shops"]}]


def test_suggest_categories_returns_empty_with_no_categorized_transactions(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "empty.db")
    force_init_db(config.DB_PATH)

    assert process_llm.suggest_categories() == []


@pytest.fixture
def db_with_processed_receipt(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    force_init_db(config.DB_PATH)

    with db_setup.get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO receipts (image_path, date, llm_processed, llm_merchant_name, "
            "llm_receipt_total) VALUES (?, '2026-08-15', 1, 'Amazon', 21.48)",
            (str(tmp_path / "original.pdf"),),
        )
        original_id = cur.lastrowid
        conn.commit()

    return original_id


def test_check_duplicate_receipt_finds_same_merchant_date_total(db_with_processed_receipt):
    original_id = db_with_processed_receipt
    with db_setup.get_connection() as conn:
        found = process_llm._check_duplicate_receipt(conn, 99, "Amazon", "2026-08-15", 21.48)

    assert found == original_id


def test_check_duplicate_receipt_ignores_different_total(db_with_processed_receipt):
    with db_setup.get_connection() as conn:
        found = process_llm._check_duplicate_receipt(conn, 99, "Amazon", "2026-08-15", 55.00)

    assert found is None


def test_check_duplicate_receipt_ignores_different_date(db_with_processed_receipt):
    with db_setup.get_connection() as conn:
        found = process_llm._check_duplicate_receipt(conn, 99, "Amazon", "2026-08-16", 21.48)

    assert found is None


def test_check_duplicate_receipt_ignores_different_merchant(db_with_processed_receipt):
    with db_setup.get_connection() as conn:
        found = process_llm._check_duplicate_receipt(conn, 99, "Target", "2026-08-15", 21.48)

    assert found is None


def test_check_duplicate_receipt_matches_despite_merchant_name_punctuation(db_with_processed_receipt):
    """Same normalization robustness as merchant rules - "Amazon.com" should
    still match "Amazon"."""
    with db_setup.get_connection() as conn:
        found = process_llm._check_duplicate_receipt(conn, 99, "Amazon.com", "2026-08-15", 21.48)

    assert found is not None


def test_check_duplicate_receipt_returns_none_with_missing_fields(db_with_processed_receipt):
    with db_setup.get_connection() as conn:
        assert process_llm._check_duplicate_receipt(conn, 99, None, "2026-08-15", 21.48) is None
        assert process_llm._check_duplicate_receipt(conn, 99, "Amazon", None, 21.48) is None
        assert process_llm._check_duplicate_receipt(conn, 99, "Amazon", "2026-08-15", None) is None


def test_parse_receipts_flags_duplicate_and_excludes_from_matching(db_with_processed_receipt):
    original_id = db_with_processed_receipt
    with db_setup.get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO receipts (image_path, date, ocr_text_pass1, ocr_text_pass2, "
            "ocr_completed_at) VALUES (?, '2026-08-15', 'x', 'y', CURRENT_TIMESTAMP)",
            ("dummy_dup.pdf",),
        )
        new_receipt_id = cur.lastrowid
        conn.commit()

    extraction_response = {
        "merchant_name": "Amazon",
        "total": 21.48,
        "subtotal": None,
        "tax": None,
        "purchase_date": None,
        "items_pass1": [{"name": "Tide", "price": 21.48, "quantity": 1}],
        "items_pass2": [{"name": "Tide", "price": 21.48, "quantity": 1}],
    }
    cat_response = _make_cat_response(["Tide"], "Shopping")
    with patch(
        "hungryhungry.process_llm.llm_client.chat_json",
        side_effect=[extraction_response, cat_response],
    ):
        with db_setup.get_connection() as conn:
            process_llm.parse_receipts(conn)

    with db_setup.get_connection() as conn:
        row = conn.execute(
            "SELECT duplicate_of_receipt_id, match_status, needs_review FROM receipts WHERE id = ?",
            (new_receipt_id,),
        ).fetchone()

    assert row["duplicate_of_receipt_id"] == original_id
    assert row["match_status"] == "manually_unmatched"  # excluded from spend and auto-matching
    assert row["needs_review"] == 1  # surfaced for the user to confirm/reject
