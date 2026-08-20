"""Integration test for the Receipts page's All Receipts table, using
Streamlit's AppTest harness (runs the real page script headlessly). The
per-row expand is a native HTML <details>/<summary> element rendered as
static markup (no Streamlit widget, no server round-trip needed to reveal
it) - so there's nothing to click-and-rerun to test; instead this confirms
the itemized breakdown is actually present in the rendered HTML (just
visually collapsed by default), and that a receipt with no items renders
its empty-state message instead of crashing.

Always runs against an isolated temp DB (never config.DB_PATH's real file).
"""

from streamlit.testing.v1 import AppTest

from hungryhungry import config
from hungryhungry.db import db_setup

PAGE_PATH = "../src/hungryhungry/pages/4_Receipts.py"


def test_receipt_itemization_is_present_in_the_rendered_html(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    db_setup.init_db(config.DB_PATH)
    with db_setup.get_connection() as conn:
        conn.execute(
            "INSERT INTO receipts (image_path, date, llm_processed, llm_merchant_name, "
            "llm_receipt_total, match_status) VALUES (?, '2026-08-15', 1, 'Costco', 42.50, 'unmatched')",
            (str(tmp_path / "r.jpg"),),
        )
        receipt_id = conn.execute("SELECT id FROM receipts").fetchone()["id"]
        conn.execute(
            "INSERT INTO receipt_items (receipt_id, item_name, category, price_final, quantity) "
            "VALUES (?, 'Paper Towels', 'Shopping', 12.5, 1)",
            (receipt_id,),
        )
        conn.commit()

    at = AppTest.from_file(PAGE_PATH, default_timeout=30)
    at.run()

    assert not at.exception
    rendered = "\n".join(m.value for m in at.markdown)
    assert "Paper Towels" in rendered
    assert "Costco" in rendered
    assert "<details" in rendered  # the expand affordance is real markup, not a Streamlit widget


def test_receipt_with_no_items_shows_empty_state_instead_of_crashing(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    db_setup.init_db(config.DB_PATH)
    with db_setup.get_connection() as conn:
        conn.execute(
            "INSERT INTO receipts (image_path, date, llm_processed, match_status) "
            "VALUES (?, '2026-08-15', 0, 'unmatched')",
            (str(tmp_path / "r.jpg"),),
        )
        conn.commit()

    at = AppTest.from_file(PAGE_PATH, default_timeout=30)
    at.run()

    assert not at.exception
    rendered = "\n".join(m.value for m in at.markdown)
    assert "No items parsed yet" in rendered
