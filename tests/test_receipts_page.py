"""Integration test for the Receipts page's per-row expand arrow, using
Streamlit's AppTest harness (runs the real page script headlessly). Confirms
clicking a row's ▶ button actually flips its expanded state in
st.session_state and the page still renders without error - the wiring a
render-only smoke test can't catch.

Always runs against an isolated temp DB (never config.DB_PATH's real file).
"""

from streamlit.testing.v1 import AppTest

from hungryhungry import config
from hungryhungry.db import db_setup

PAGE_PATH = "../src/hungryhungry/pages/4_Receipts.py"


def test_clicking_the_expand_arrow_flips_session_state_and_renders_items(tmp_path, monkeypatch):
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
    assert f"receipt_expanded_{receipt_id}" not in at.session_state

    at.button(key=f"toggle_expand_{receipt_id}").click().run()

    assert not at.exception
    assert at.session_state[f"receipt_expanded_{receipt_id}"] is True
    assert any("Paper Towels" in str(v) for df in at.dataframe for v in df.value.to_numpy().flatten())
