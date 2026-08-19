"""Category list management: the fixed built-in categories plus any the
user has added, and reassigning a transaction's category from the UI.

Both built-in and custom categories are offered to the LLM when
categorizing (see process_llm.py's prompt builder) - custom categories let
the user steer the LLM toward specific buckets (e.g. "Food" instead of the
built-in "Dining"/"Groceries" split) without editing code.
"""

from __future__ import annotations

import datetime as dt

from hungryhungry.db import db_setup

BUILTIN_CATEGORIES = [
    "Groceries",
    "Dining",
    "Transportation",
    "Utilities",
    "Entertainment",
    "Shopping",
    "Health",
    "Housing",
    "Income",
    "Subscriptions",
    "Other",
]


def list_custom_categories() -> list[dict]:
    with db_setup.get_connection() as conn:
        rows = conn.execute(
            "SELECT id, name FROM custom_categories ORDER BY name"
        ).fetchall()
    return [dict(r) for r in rows]


def get_all_category_names() -> list[str]:
    """Built-in categories first, then custom ones, de-duplicated. This is
    the exact list offered to the LLM and shown in the UI's category
    picker."""
    custom = [c["name"] for c in list_custom_categories()]
    seen = set()
    ordered = []
    for name in BUILTIN_CATEGORIES + custom:
        if name not in seen:
            seen.add(name)
            ordered.append(name)
    return ordered


def add_custom_category(name: str) -> None:
    name = name.strip()
    if not name:
        raise ValueError("Category name cannot be empty")
    if name in BUILTIN_CATEGORIES:
        raise ValueError(f'"{name}" is already a built-in category')
    with db_setup.get_connection() as conn:
        conn.execute(
            "INSERT INTO custom_categories (name) VALUES (?) ON CONFLICT(name) DO NOTHING",
            (name,),
        )
        conn.commit()


def remove_custom_category(category_id: int) -> None:
    """Only removes it from the pick-list for future categorization -
    transactions already using this category string keep it (llm_category
    is free text, not a foreign key to this table)."""
    with db_setup.get_connection() as conn:
        conn.execute("DELETE FROM custom_categories WHERE id = ?", (category_id,))
        conn.commit()


def set_transaction_category(transaction_id: int, category: str) -> None:
    """Manual correction from the Categorization page's edit table."""
    with db_setup.get_connection() as conn:
        conn.execute(
            "UPDATE transactions SET llm_category = ?, updated_at = ? WHERE id = ?",
            (category, dt.datetime.now().isoformat(), transaction_id),
        )
        conn.commit()
