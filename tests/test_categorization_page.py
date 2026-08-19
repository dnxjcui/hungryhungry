"""Integration tests for the Categorization page's Manage Categories tree
(streamlit_flow), using Streamlit's AppTest harness (runs the real page
script headlessly, no browser). Business logic (deactivate/reactivate
cascade, auto-revert) is already covered thoroughly in test_categories.py -
these tests exist to catch UI-wiring bugs the unit tests can't: does a node
click actually call the right toggle, does the result message render.

AppTest can't execute streamlit_flow's real frontend JS (it's a custom
bidirectional component - no browser here), so a real node click can't be
physically simulated. Instead these tests exploit the component's own
contract: streamlit_flow() returns the SAME state it was given whenever the
frontend hasn't sent back a new value (see streamlit_flow/__init__.py -
`if component_value is None: return state`), so seeding
session_state["category_flow_state"] with selected_id/timestamp set - the
exact shape the page reads after a real click - before calling at.run()
reruns the page exactly as if that click had just come back from the
frontend.

Always runs against an isolated temp DB (never config.DB_PATH's real file) -
this page's node clicks write to the database, and CLAUDE.md prohibits
touching real state without explicit per-action confirmation.
"""

from streamlit.testing.v1 import AppTest

from hungryhungry import categories, config
from hungryhungry.db import db_setup

PAGE_PATH = "../src/hungryhungry/pages/3_Categorization.py"


def _run(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    db_setup.init_db(config.DB_PATH)
    at = AppTest.from_file(PAGE_PATH, default_timeout=30)
    at.run()
    return at


def _food_id() -> int:
    return next(c["id"] for c in categories.get_category_tree() if c["name"] == "Food")


def _simulate_node_click(at: AppTest, category_id: int) -> None:
    state = at.session_state["category_flow_state"]
    state.selected_id = str(category_id)
    state.timestamp += 1
    at.session_state["category_flow_state"] = state
    at.run()


def test_clicking_an_active_node_deactivates_it(tmp_path, monkeypatch):
    at = _run(tmp_path, monkeypatch)
    food_id = _food_id()

    _simulate_node_click(at, food_id)

    with db_setup.get_connection() as conn:
        row = conn.execute("SELECT is_active FROM categories WHERE id = ?", (food_id,)).fetchone()
    assert row["is_active"] == 0
    assert not at.exception


def test_clicking_an_inactive_node_reactivates_it(tmp_path, monkeypatch):
    at = _run(tmp_path, monkeypatch)
    food_id = _food_id()
    _simulate_node_click(at, food_id)  # deactivate first

    _simulate_node_click(at, food_id)  # click again to reactivate

    with db_setup.get_connection() as conn:
        row = conn.execute("SELECT is_active FROM categories WHERE id = ?", (food_id,)).fetchone()
    assert row["is_active"] == 1
    assert not at.exception
