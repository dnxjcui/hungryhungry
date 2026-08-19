"""Managing linked institutions: listing and unlinking.

Unlinking revokes Plaid access, deactivates the institution's accounts
(is_active=0 - historical transactions/balances are kept, never deleted,
per CLAUDE.md rule 2), removes its plaid_items row, and clears the
associated .env access token.
"""

from __future__ import annotations

import os

from dotenv import set_key

from hungryhungry import config, plaid_client
from hungryhungry.db import db_setup
from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)


def list_linked_institutions() -> list[dict]:
    with db_setup.get_connection() as conn:
        rows = conn.execute(
            "SELECT p.id, p.institution_name, p.access_token_env_var, p.last_synced_at, "
            "COUNT(a.id) AS account_count "
            "FROM plaid_items p LEFT JOIN accounts a "
            "ON a.plaid_item_id = p.id AND a.is_active = 1 "
            "WHERE p.is_active = 1 "
            "GROUP BY p.id ORDER BY p.institution_name"
        ).fetchall()
    return [dict(r) for r in rows]


def unlink_institution(
    plaid_item_id: int, access_token: str | None = None, revoke: bool = True
) -> str:
    """Unlinks the given plaid_items row. Returns the institution name.

    Deactivates rather than deletes the plaid_items row itself too (not
    just its accounts) - a hard DELETE fails the accounts.plaid_item_id
    foreign key anyway (accounts are deliberately kept for history), and
    deactivating is the more consistent, safer choice regardless.

    access_token: pass explicitly when the caller already has the correct
    token in hand (used when replacing a duplicate link mid-relink, before
    .env gets overwritten with the new token) - otherwise it's looked up via
    the stored env var name.

    revoke: set False to skip calling Plaid entirely - required when
    cleaning up a stale duplicate row whose original token was already
    overwritten by a later relink sharing the same env var name (see
    docs/decisions.md): looking the token up via the env var in that case
    would find the *other*, still-active item's token and wrongly revoke
    the connection you meant to keep.
    """
    with db_setup.get_connection() as conn:
        item = conn.execute(
            "SELECT * FROM plaid_items WHERE id = ?", (plaid_item_id,)
        ).fetchone()
        if item is None:
            raise ValueError(f"No plaid_items row with id={plaid_item_id}")
        item = dict(item)

        token_to_revoke = (
            (access_token or os.environ.get(item["access_token_env_var"]))
            if revoke
            else None
        )
        if token_to_revoke:
            try:
                plaid_client.remove_item(plaid_client.get_client(), token_to_revoke)
            except Exception:
                logger.exception(
                    f"Failed to revoke Plaid access for {item['institution_name']} "
                    "(continuing to remove it locally)"
                )
        else:
            logger.warning(
                f"No access token available to revoke for {item['institution_name']} "
                "- removing locally only"
            )

        conn.execute(
            "UPDATE accounts SET is_active = 0, updated_at = CURRENT_TIMESTAMP "
            "WHERE plaid_item_id = ?",
            (plaid_item_id,),
        )
        conn.execute(
            "UPDATE plaid_items SET is_active = 0 WHERE id = ?", (plaid_item_id,)
        )
        # Only clear the .env token if no OTHER active row still shares this
        # env var name - found the hard way: unconditionally clearing it
        # here wiped out a still-live sibling row's token too, since
        # duplicate links (the bug this module exists to clean up after)
        # share one env var name by construction.
        other_active_users = conn.execute(
            "SELECT COUNT(*) AS c FROM plaid_items "
            "WHERE access_token_env_var = ? AND is_active = 1 AND id != ?",
            (item["access_token_env_var"], plaid_item_id),
        ).fetchone()["c"]
        conn.commit()

    if other_active_users == 0:
        set_key(str(config.ENV_PATH), item["access_token_env_var"], "")
        os.environ.pop(item["access_token_env_var"], None)
    else:
        logger.info(
            f"Leaving {item['access_token_env_var']} in .env - still used by "
            f"{other_active_users} other active link(s)"
        )
    logger.info(f"Unlinked {item['institution_name']} (plaid_items id={plaid_item_id})")
    return item["institution_name"]
