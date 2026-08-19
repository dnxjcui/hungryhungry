"""Category tree management, and merchant -> category rules.

Categories form a two-level tree (parent_id NULL = top-level, e.g. "Food";
non-NULL = a child of that category, e.g. "Groceries" under "Food"). Seeded
with a starter set in schema.sql; the user or the LLM's suggestions
(process_llm.suggest_categories) can add more at either level.

A merchant rule (merchant_category_rules) is a category the user has
explicitly assigned to a merchant via the Categorization page's edit table -
it applies retroactively to every existing transaction from that merchant
AND to every future one, which checks this table before ever calling the
LLM (see process_llm.categorize_transactions).
"""

from __future__ import annotations

import datetime as dt
import re

from hungryhungry.db import db_setup
from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)


def normalize_for_matching(text: str | None) -> str:
    """Strips everything but letters/digits and lowercases, so "Trader
    Joe's" matches the raw bank string "SQ *TRADER JOES #123" despite the
    apostrophe, spacing, and casing differences bank feeds routinely
    introduce - a literal substring match on the untouched strings misses
    this (confirmed by a real test failure), and this is real-world
    merchant text, not clean data."""
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def find_matching_transaction_ids(conn, merchant_name: str, only_uncategorized: bool = False) -> list[int]:
    """Transactions belonging to `merchant_name`, matched by normalized
    llm_normalized_merchant (exact) or raw_name (substring) - shared by
    set_merchant_category() (apply now) and process_llm._apply_merchant_rules
    (apply automatically to future transactions)."""
    normalized_target = normalize_for_matching(merchant_name)
    if not normalized_target:
        return []

    query = "SELECT id, raw_name, llm_normalized_merchant FROM transactions WHERE is_removed = 0"
    if only_uncategorized:
        query += " AND llm_category IS NULL"
    rows = conn.execute(query).fetchall()

    matches = []
    for row in rows:
        normalized_merchant = normalize_for_matching(row["llm_normalized_merchant"])
        if normalized_merchant and normalized_merchant == normalized_target:
            matches.append(row["id"])
        elif normalized_target in normalize_for_matching(row["raw_name"]):
            matches.append(row["id"])
    return matches


def get_category_tree() -> list[dict]:
    """Top-level categories, each with `id` and a `children` list of names.
    Used by the categorization prompt, the suggestion UI's parent/child
    display, and the management UI's remove buttons."""
    with db_setup.get_connection() as conn:
        rows = conn.execute(
            "SELECT id, name, parent_id FROM categories ORDER BY name"
        ).fetchall()

    rows = [dict(r) for r in rows]
    tree: dict[int, dict] = {}
    for r in rows:
        if r["parent_id"] is None:
            tree.setdefault(r["id"], {"id": r["id"], "name": r["name"], "children": []})
    for r in rows:
        if r["parent_id"] is not None and r["parent_id"] in tree:
            tree[r["parent_id"]]["children"].append(r["name"])
    return sorted(tree.values(), key=lambda c: c["name"])


def get_all_category_names() -> list[str]:
    """Every category name (parent and child), flattened - the exact list
    offered to the LLM and shown in dropdowns."""
    with db_setup.get_connection() as conn:
        rows = conn.execute("SELECT name FROM categories ORDER BY name").fetchall()
    return [r["name"] for r in rows]


def get_top_level_ancestor(name: str) -> str:
    """Walks up to the top of the tree - used for the Categorization page's
    "group by parent" rollup. Returns `name` unchanged if it's already
    top-level or unknown."""
    with db_setup.get_connection() as conn:
        row = conn.execute(
            "SELECT c.name, p.name AS parent_name FROM categories c "
            "LEFT JOIN categories p ON p.id = c.parent_id WHERE c.name = ?",
            (name,),
        ).fetchone()
    if row is None:
        return name
    return row["parent_name"] or row["name"]


def add_category(name: str, parent_name: str | None = None) -> None:
    name = name.strip()
    if not name:
        raise ValueError("Category name cannot be empty")

    with db_setup.get_connection() as conn:
        if conn.execute("SELECT 1 FROM categories WHERE name = ?", (name,)).fetchone():
            raise ValueError(f'"{name}" already exists')

        parent_id = None
        if parent_name:
            parent_row = conn.execute(
                "SELECT id FROM categories WHERE name = ?", (parent_name,)
            ).fetchone()
            if parent_row is None:
                conn.execute("INSERT INTO categories (name) VALUES (?)", (parent_name,))
                parent_id = conn.execute(
                    "SELECT id FROM categories WHERE name = ?", (parent_name,)
                ).fetchone()["id"]
            else:
                parent_id = parent_row["id"]

        conn.execute(
            "INSERT INTO categories (name, parent_id) VALUES (?, ?)",
            (name, parent_id),
        )
        conn.commit()


def add_category_with_children(name: str, children: list[str]) -> None:
    """Adds a top-level category plus its children in one call - used when
    the user accepts a suggest_categories() suggestion as a group."""
    add_category(name)
    for child in children:
        add_category(child, parent_name=name)


def remove_category(category_id: int) -> None:
    """Only removes it (and, if it's a parent, its children - a parent
    can't meaningfully outlive its children in a 2-level tree) from future
    pick-lists. Transactions already carrying that category string are
    untouched (llm_category is free text, not a foreign key)."""
    with db_setup.get_connection() as conn:
        conn.execute("DELETE FROM categories WHERE parent_id = ?", (category_id,))
        conn.execute("DELETE FROM categories WHERE id = ?", (category_id,))
        conn.commit()


def list_merchant_rules() -> list[dict]:
    with db_setup.get_connection() as conn:
        rows = conn.execute(
            "SELECT id, merchant_name, category FROM merchant_category_rules ORDER BY merchant_name"
        ).fetchall()
    return [dict(r) for r in rows]


def set_merchant_category(merchant_name: str, category: str) -> int:
    """Persists a merchant -> category rule and applies it to every
    existing transaction from that merchant right now (normalized match -
    see find_matching_transaction_ids). Returns the number updated."""
    now = dt.datetime.now().isoformat()
    with db_setup.get_connection() as conn:
        conn.execute(
            "INSERT INTO merchant_category_rules (merchant_name, category, updated_at) "
            "VALUES (?, ?, ?) "
            "ON CONFLICT(merchant_name) DO UPDATE SET category=excluded.category, "
            "updated_at=excluded.updated_at",
            (merchant_name, category, now),
        )
        ids = find_matching_transaction_ids(conn, merchant_name)
        for txn_id in ids:
            conn.execute(
                "UPDATE transactions SET llm_category = ?, updated_at = ? WHERE id = ?",
                (category, now, txn_id),
            )
        conn.commit()
        return len(ids)


def remove_merchant_rule(rule_id: int) -> None:
    """Stops future auto-categorization for this merchant - does not revert
    transactions already categorized under the rule."""
    with db_setup.get_connection() as conn:
        conn.execute("DELETE FROM merchant_category_rules WHERE id = ?", (rule_id,))
        conn.commit()
