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


FALLBACK_CATEGORY = "Other"


def get_category_tree(include_inactive: bool = False) -> list[dict]:
    """Top-level categories, each with `id`, `is_active`, and a `children`
    list of `{"id", "name", "is_active"}` dicts. Used by the categorization
    prompt (include_inactive=False - inactive categories are never offered
    as a pick-list option), the suggestion UI's parent/child display, and the
    Manage Categories UI (include_inactive=True, so inactive categories still
    show up with a "reactivate" control instead of just disappearing)."""
    with db_setup.get_connection() as conn:
        rows = conn.execute(
            "SELECT id, name, parent_id, is_active FROM categories ORDER BY name"
        ).fetchall()

    rows = [dict(r) for r in rows]
    tree: dict[int, dict] = {}
    for r in rows:
        if r["parent_id"] is None:
            if not include_inactive and not r["is_active"]:
                continue
            tree.setdefault(
                r["id"], {"id": r["id"], "name": r["name"], "is_active": bool(r["is_active"]), "children": []}
            )
    for r in rows:
        if r["parent_id"] is not None and r["parent_id"] in tree:
            if not include_inactive and not r["is_active"]:
                continue
            tree[r["parent_id"]]["children"].append(
                {"id": r["id"], "name": r["name"], "is_active": bool(r["is_active"])}
            )
    return sorted(tree.values(), key=lambda c: c["name"])


def get_all_category_names(active_only: bool = True) -> list[str]:
    """Every category name (parent and child), flattened - the exact list
    offered to the LLM and shown in dropdowns. active_only=True (the
    default) excludes deactivated categories, since they should never be
    assignable to a transaction going forward - pass False for admin/history
    views that need to show everything."""
    query = "SELECT name FROM categories"
    if active_only:
        query += " WHERE is_active = 1"
    query += " ORDER BY name"
    with db_setup.get_connection() as conn:
        rows = conn.execute(query).fetchall()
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


_REASSIGNABLE_TABLES = {
    "transactions": "llm_category",
    "receipt_items": "category",
    "merchant_category_rules": "category",
}


def deactivate_category(category_id: int) -> dict:
    """Deactivates a single category (parent OR child - each is toggled
    independently, a parent staying active/inactive has no effect on its
    children). Every current usage of this exact category name - in
    transactions, receipt_items, and merchant_category_rules - is reassigned
    to its immediate parent, or to FALLBACK_CATEGORY ("Other") if it has none
    (per explicit request: "it should automatically get sorted into its
    immediate upper-level category, or misc if there is none"). Every
    reassigned row is recorded in category_deactivation_rows so
    reactivate_category() can undo exactly this event later, even across
    repeated deactivate/reactivate cycles."""
    with db_setup.get_connection() as conn:
        row = conn.execute(
            "SELECT id, name, parent_id, is_active FROM categories WHERE id = ?",
            (category_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"No category with id={category_id}")
        if not row["is_active"]:
            return {"already_inactive": True}
        if row["name"] == FALLBACK_CATEGORY:
            raise ValueError(
                f'"{FALLBACK_CATEGORY}" is the fallback every other deactivation reassigns '
                "into - it can't be deactivated itself."
            )

        if row["parent_id"] is not None:
            parent = conn.execute(
                "SELECT name FROM categories WHERE id = ?", (row["parent_id"],)
            ).fetchone()
            reassigned_to = parent["name"] if parent else FALLBACK_CATEGORY
        else:
            reassigned_to = FALLBACK_CATEGORY

        cursor = conn.execute(
            "INSERT INTO category_deactivations (category_id, category_name, reassigned_to) "
            "VALUES (?, ?, ?)",
            (category_id, row["name"], reassigned_to),
        )
        deactivation_id = cursor.lastrowid

        counts = {}
        for table, column in _REASSIGNABLE_TABLES.items():
            matching_rows = conn.execute(
                f"SELECT id FROM {table} WHERE {column} = ?", (row["name"],)
            ).fetchall()
            for r in matching_rows:
                conn.execute(
                    "INSERT INTO category_deactivation_rows (deactivation_id, table_name, row_id) "
                    "VALUES (?, ?, ?)",
                    (deactivation_id, table, r["id"]),
                )
            if matching_rows:
                conn.execute(
                    f"UPDATE {table} SET {column}=?, updated_at=CURRENT_TIMESTAMP WHERE {column} = ?",
                    (reassigned_to, row["name"]),
                )
            counts[table] = len(matching_rows)

        conn.execute("UPDATE categories SET is_active = 0 WHERE id = ?", (category_id,))
        conn.commit()
        return {"reassigned_to": reassigned_to, **counts}


def reactivate_category(category_id: int) -> dict:
    """Reverts the most recent (un-reverted) deactivation of this category:
    every row it reassigned is set back to this category's name, UNLESS that
    row's category has since been changed again to something other than the
    reassignment target (a later manual recategorization is never
    clobbered)."""
    with db_setup.get_connection() as conn:
        row = conn.execute(
            "SELECT id, name, is_active FROM categories WHERE id = ?", (category_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"No category with id={category_id}")
        if row["is_active"]:
            return {"already_active": True}

        deactivation = conn.execute(
            "SELECT id, reassigned_to FROM category_deactivations "
            "WHERE category_id = ? AND reverted_at IS NULL "
            "ORDER BY deactivated_at DESC LIMIT 1",
            (category_id,),
        ).fetchone()

        reverted = 0
        skipped = 0
        if deactivation is not None:
            tracked_rows = conn.execute(
                "SELECT table_name, row_id FROM category_deactivation_rows WHERE deactivation_id = ?",
                (deactivation["id"],),
            ).fetchall()
            for tracked in tracked_rows:
                table = tracked["table_name"]
                column = _REASSIGNABLE_TABLES[table]
                current = conn.execute(
                    f"SELECT {column} FROM {table} WHERE id = ?", (tracked["row_id"],)
                ).fetchone()
                if current is None:
                    continue
                if current[column] == deactivation["reassigned_to"]:
                    conn.execute(
                        f"UPDATE {table} SET {column}=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (row["name"], tracked["row_id"]),
                    )
                    reverted += 1
                else:
                    skipped += 1  # changed again since deactivation - leave it alone
            conn.execute(
                "UPDATE category_deactivations SET reverted_at = CURRENT_TIMESTAMP WHERE id = ?",
                (deactivation["id"],),
            )

        conn.execute("UPDATE categories SET is_active = 1 WHERE id = ?", (category_id,))
        conn.commit()
        return {"reverted": reverted, "skipped": skipped}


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
