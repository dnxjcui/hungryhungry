"""Category tree management, and merchant -> category rules.

Categories form an arbitrary-depth tree (parent_id NULL = root-level;
non-NULL = child of that category, with no depth limit). Seeded with a
starter set in schema.sql; the user or the LLM's suggestions
(process_llm.suggest_categories) can add more at any level.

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


FALLBACK_CATEGORY = "All Spending (Other By Default)"
INCOME_ROOT = "All Income"
_PROTECTED_ROOTS = {FALLBACK_CATEGORY, INCOME_ROOT}


def get_category_tree(include_inactive: bool = False) -> list[dict]:
    """Recursive category tree — every node has `id`, `name`, `is_active`,
    and a `children` list (which itself contains the same shape, to
    arbitrary depth). Used by the categorization prompt
    (include_inactive=False — inactive categories are never offered as a
    pick-list option), the tree UI (include_inactive=True, so inactive
    categories render with a "reactivate" control)."""
    with db_setup.get_connection() as conn:
        rows = conn.execute(
            "SELECT id, name, parent_id, is_active FROM categories ORDER BY name"
        ).fetchall()

    by_id: dict[int, dict] = {}
    for r in rows:
        by_id[r["id"]] = {
            "id": r["id"],
            "name": r["name"],
            "parent_id": r["parent_id"],
            "is_active": bool(r["is_active"]),
            "children": [],
        }

    roots: list[dict] = []
    for node in by_id.values():
        pid = node["parent_id"]
        if pid is None:
            roots.append(node)
        elif pid in by_id:
            by_id[pid]["children"].append(node)

    if not include_inactive:
        def _prune(nodes: list[dict]) -> list[dict]:
            kept: list[dict] = []
            for n in nodes:
                n["children"] = _prune(n["children"])
                if n["is_active"] or n["children"]:
                    kept.append(n)
            return kept
        roots = _prune(roots)

    def _clean(nodes: list[dict]) -> list[dict]:
        for n in nodes:
            n.pop("parent_id", None)
            _clean(n["children"])
        return sorted(nodes, key=lambda c: c["name"])

    return _clean(roots)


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
    """Walks up the tree to the root's direct child — the 'top-level
    category' in the user's mental model (Food, Transportation, etc.).
    Returns `name` unchanged if it's already top-level or unknown."""
    with db_setup.get_connection() as conn:
        rows = {
            r["name"]: (r["id"], r["parent_id"])
            for r in conn.execute("SELECT id, name, parent_id FROM categories")
        }
    if name not in rows:
        return name
    root_row = next(
        ((n, r) for n, r in rows.items() if n == FALLBACK_CATEGORY), None
    )
    root_id = root_row[1][0] if root_row else None

    current = name
    while current in rows:
        cat_id, parent_id = rows[current]
        if parent_id is None or parent_id == root_id:
            return current
        parent_name = next(
            (n for n, (cid, _) in rows.items() if cid == parent_id), None
        )
        if parent_name is None:
            return current
        current = parent_name
    return name


def add_category(name: str, parent_name: str | None = None) -> dict:
    name = name.strip()
    if not name:
        raise ValueError("Category name cannot be empty")

    rescan_count = 0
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

        if parent_name and parent_name != FALLBACK_CATEGORY:
            rescan_count = _trigger_rescan_for_parent(conn, parent_name)

        conn.commit()

    return {"added": name, "rescan_queued": rescan_count}


def _trigger_rescan_for_parent(conn, parent_name: str) -> int:
    """Clears llm_category on transactions and receipt item categories
    matching the parent from the last 30 days, so they get re-categorized
    with the new child available."""
    txn_result = conn.execute(
        "UPDATE transactions SET llm_category = NULL, updated_at = CURRENT_TIMESTAMP "
        "WHERE llm_category = ? AND date >= date('now', '-30 days') "
        "AND matched_receipt_id IS NULL",
        (parent_name,),
    )
    txn_count = txn_result.rowcount

    item_result = conn.execute(
        "UPDATE receipt_items SET category = NULL, updated_at = CURRENT_TIMESTAMP "
        "WHERE category = ? AND receipt_id IN ("
        "  SELECT id FROM receipts WHERE date >= date('now', '-30 days') "
        "  AND is_removed = 0"
        ")",
        (parent_name,),
    )
    item_count = item_result.rowcount

    total = txn_count + item_count
    if total:
        logger.info(
            f"Queued {txn_count} transactions + {item_count} receipt items "
            f"for re-categorization after adding child to '{parent_name}'"
        )
    return total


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


def deactivate_category(category_id: int, _caused_by: int | None = None) -> dict:
    """Deactivates a single category AND, recursively, every active child it
    has - per explicit request, disabling a parent disables its children
    too, rather than leaving them independently active. Every current usage
    of this exact category name - in transactions, receipt_items, and
    merchant_category_rules - is reassigned to its immediate parent (or
    FALLBACK_CATEGORY "Other" if it has none, OR if that parent is itself
    being deactivated in this same cascade - reassigning into a category
    that's about to be hidden from every pick-list too would defeat the
    point). Every reassigned row is recorded in category_deactivation_rows,
    and every cascaded child's own deactivation event is linked back via
    caused_by_deactivation_id, so reactivate_category() can undo exactly
    this event (and only the children it caused) later, even across
    repeated deactivate/reactivate cycles.

    `_caused_by` is internal - set only by this function's own recursive
    cascade call, never pass it directly."""
    with db_setup.get_connection() as conn:
        row = conn.execute(
            "SELECT id, name, parent_id, is_active FROM categories WHERE id = ?",
            (category_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"No category with id={category_id}")
        if not row["is_active"]:
            return {"already_inactive": True}
        if row["name"] in _PROTECTED_ROOTS:
            raise ValueError(
                f'"{row["name"]}" is a root category and cannot be deactivated.'
            )

        if row["parent_id"] is not None:
            parent = conn.execute(
                "SELECT name, is_active FROM categories WHERE id = ?", (row["parent_id"],)
            ).fetchone()
            reassigned_to = parent["name"] if parent and parent["is_active"] else FALLBACK_CATEGORY
        else:
            reassigned_to = FALLBACK_CATEGORY

        cursor = conn.execute(
            "INSERT INTO category_deactivations (category_id, category_name, reassigned_to, "
            "caused_by_deactivation_id) VALUES (?, ?, ?, ?)",
            (category_id, row["name"], reassigned_to, _caused_by),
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

        child_ids = [
            r["id"]
            for r in conn.execute(
                "SELECT id FROM categories WHERE parent_id = ? AND is_active = 1", (category_id,)
            ).fetchall()
        ]

        # Commit and close this connection BEFORE recursing - the cascade
        # call below opens its own connection and writes, and SQLite only
        # allows one writer at a time; recursing while this transaction is
        # still open would deadlock against the child's own commit.
        conn.commit()

    cascaded_count = 0
    for child_id in child_ids:
        try:
            child_result = deactivate_category(child_id, _caused_by=deactivation_id)
        except ValueError:
            # e.g. a child literally named "Other" - skip it rather than
            # fail the parent's own deactivation over one odd child.
            continue
        cascaded_count += 1 + child_result.get("cascaded_children", 0)
        for key in _REASSIGNABLE_TABLES:
            counts[key] = counts.get(key, 0) + child_result.get(key, 0)

    return {"reassigned_to": reassigned_to, "cascaded_children": cascaded_count, **counts}


def reactivate_category(category_id: int) -> dict:
    """Reverts the most recent (un-reverted) deactivation of this category:
    every row it reassigned is set back to this category's name, UNLESS that
    row's category has since been changed again to something other than the
    reassignment target (a later manual recategorization is never
    clobbered). Also recursively reactivates every child that got
    deactivated AS PART OF THIS category's own deactivation (tracked via
    caused_by_deactivation_id) - but never a child that was independently
    inactive for its own unrelated reason before this deactivation, or that
    the user has separately kept off since."""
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
        deactivation_id = None
        if deactivation is not None:
            deactivation_id = deactivation["id"]
            tracked_rows = conn.execute(
                "SELECT table_name, row_id FROM category_deactivation_rows WHERE deactivation_id = ?",
                (deactivation_id,),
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
                (deactivation_id,),
            )

        conn.execute("UPDATE categories SET is_active = 1 WHERE id = ?", (category_id,))

        cascaded_child_ids = []
        if deactivation_id is not None:
            cascaded_child_ids = [
                r["category_id"]
                for r in conn.execute(
                    "SELECT category_id FROM category_deactivations "
                    "WHERE caused_by_deactivation_id = ? AND reverted_at IS NULL",
                    (deactivation_id,),
                ).fetchall()
            ]

        # Same reasoning as deactivate_category(): commit and close before
        # recursing, since the cascade call opens its own connection.
        conn.commit()

    cascaded_count = 0
    for child_id in cascaded_child_ids:
        child_result = reactivate_category(child_id)
        cascaded_count += 1 + child_result.get("cascaded_children", 0)
        reverted += child_result.get("reverted", 0)
        skipped += child_result.get("skipped", 0)

    return {"reverted": reverted, "skipped": skipped, "cascaded_children": cascaded_count}


def rename_category(category_id: int, new_name: str) -> dict:
    new_name = new_name.strip()
    if not new_name:
        raise ValueError("Category name cannot be empty")

    with db_setup.get_connection() as conn:
        row = conn.execute(
            "SELECT id, name FROM categories WHERE id = ?", (category_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"No category with id={category_id}")
        old_name = row["name"]
        if old_name == new_name:
            return {"renamed": False, "name": old_name}

        if conn.execute("SELECT 1 FROM categories WHERE name = ?", (new_name,)).fetchone():
            raise ValueError(f'"{new_name}" already exists')

        conn.execute(
            "UPDATE categories SET name = ? WHERE id = ?", (new_name, category_id)
        )
        for table, column in _REASSIGNABLE_TABLES.items():
            conn.execute(
                f"UPDATE {table} SET {column} = ? WHERE {column} = ?",
                (new_name, old_name),
            )
        conn.commit()

    return {"renamed": True, "old_name": old_name, "new_name": new_name}


def list_merchant_rules() -> list[dict]:
    with db_setup.get_connection() as conn:
        rows = conn.execute(
            "SELECT id, merchant_name, category FROM merchant_category_rules ORDER BY merchant_name"
        ).fetchall()
    return [dict(r) for r in rows]


def set_merchant_category(merchant_name: str, category: str) -> int:
    """Persists a merchant -> category rule and applies it retroactively
    to every existing transaction from that merchant that does NOT have a
    matched receipt (receipt items provide per-item categorization that
    takes priority). Returns the number updated."""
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
        updated = 0
        for txn_id in ids:
            row = conn.execute(
                "SELECT matched_receipt_id FROM transactions WHERE id = ?",
                (txn_id,),
            ).fetchone()
            if row and row["matched_receipt_id"] is not None:
                continue
            conn.execute(
                "UPDATE transactions SET llm_category = ?, updated_at = ? WHERE id = ?",
                (category, now, txn_id),
            )
            updated += 1
        conn.commit()
        return updated


def delete_category(category_id: int) -> dict:
    """Permanently deletes a category, reassigning all usages (transactions,
    receipt items, merchant rules) to its parent. Children are reparented
    to the deleted category's parent as well."""
    with db_setup.get_connection() as conn:
        row = conn.execute(
            "SELECT id, name, parent_id FROM categories WHERE id = ?",
            (category_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"No category with id={category_id}")
        if row["name"] in _PROTECTED_ROOTS:
            raise ValueError(
                f'"{row["name"]}" is a root category and cannot be deleted.'
            )

        parent_id = row["parent_id"]
        if parent_id is not None:
            parent = conn.execute(
                "SELECT name FROM categories WHERE id = ?", (parent_id,)
            ).fetchone()
            reassigned_to = parent["name"] if parent else FALLBACK_CATEGORY
        else:
            reassigned_to = FALLBACK_CATEGORY

        counts = {}
        for table, column in _REASSIGNABLE_TABLES.items():
            result = conn.execute(
                f"UPDATE {table} SET {column} = ?, updated_at = CURRENT_TIMESTAMP "
                f"WHERE {column} = ?",
                (reassigned_to, row["name"]),
            )
            counts[table] = result.rowcount

        conn.execute(
            "UPDATE categories SET parent_id = ? WHERE parent_id = ?",
            (parent_id, category_id),
        )

        deact_ids = [
            r["id"] for r in conn.execute(
                "SELECT id FROM category_deactivations WHERE category_id = ?",
                (category_id,),
            ).fetchall()
        ]
        if deact_ids:
            ph = ",".join("?" * len(deact_ids))
            conn.execute(
                f"DELETE FROM category_deactivation_rows WHERE deactivation_id IN ({ph})",
                deact_ids,
            )
            conn.execute(
                f"DELETE FROM category_deactivations WHERE id IN ({ph})",
                deact_ids,
            )

        conn.execute("DELETE FROM categories WHERE id = ?", (category_id,))
        conn.commit()

    return {"deleted": row["name"], "reassigned_to": reassigned_to, **counts}


def reparent_category(category_id: int, new_parent_id: int) -> dict:
    """Moves a category (and its subtree) under a new parent."""
    with db_setup.get_connection() as conn:
        row = conn.execute(
            "SELECT id, name, parent_id FROM categories WHERE id = ?",
            (category_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"No category with id={category_id}")
        if row["name"] in _PROTECTED_ROOTS:
            raise ValueError(f'"{row["name"]}" is a root and cannot be moved.')

        parent = conn.execute(
            "SELECT id, name FROM categories WHERE id = ?", (new_parent_id,)
        ).fetchone()
        if parent is None:
            raise ValueError(f"No category with id={new_parent_id}")

        if new_parent_id == category_id:
            raise ValueError("Cannot reparent a category under itself.")

        ancestor = new_parent_id
        while ancestor is not None:
            anc_row = conn.execute(
                "SELECT parent_id FROM categories WHERE id = ?", (ancestor,)
            ).fetchone()
            if anc_row is None:
                break
            if anc_row["parent_id"] == category_id:
                raise ValueError("Cannot reparent a category under one of its own descendants.")
            ancestor = anc_row["parent_id"]

        conn.execute(
            "UPDATE categories SET parent_id = ? WHERE id = ?",
            (new_parent_id, category_id),
        )
        conn.commit()

    return {"moved": row["name"], "new_parent": parent["name"]}


def remove_merchant_rule(rule_id: int) -> None:
    """Stops future auto-categorization for this merchant - does not revert
    transactions already categorized under the rule."""
    with db_setup.get_connection() as conn:
        conn.execute("DELETE FROM merchant_category_rules WHERE id = ?", (rule_id,))
        conn.commit()
