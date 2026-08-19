"""Managing linked institutions: listing and unlinking.

Unlinking deactivates the institution's accounts and plaid_items row
(is_active=0 - historical transactions/balances are kept, never deleted,
per CLAUDE.md rule 2), clears the .env access token if nothing else still
needs it, and attempts to revoke access with Plaid - but that last part can
fail silently from the caller's perspective if not checked: a missing or
already-dead token means Plaid is never actually contacted, even though the
local removal still succeeds. unlink_institution() returns an UnlinkResult
specifically so callers can tell the difference and report it honestly
instead of implying "removed" always means "revoked with Plaid" too (see
docs/decisions.md - this exact gap caused real confusion).
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import set_key

from hungryhungry import config, plaid_client
from hungryhungry.db import db_setup
from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)


@dataclass
class UnlinkResult:
    institution_name: str
    revoked_via_plaid: bool
    reason_not_revoked: str | None = None  # set when revoked_via_plaid is False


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
) -> UnlinkResult:
    """Unlinks the given plaid_items row.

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

    Returns an UnlinkResult so callers (the UI in particular) can tell
    whether Plaid was actually contacted - "removed" and "revoked with
    Plaid" are NOT the same thing, and reporting the former as if it
    guaranteed the latter caused real confusion once a token had already
    been lost (see docs/decisions.md): the local removal always succeeds,
    but a missing/dead token means Plaid's own connection count is
    untouched, and only https://my.plaid.com/ can fix that case.
    """
    reason_not_revoked: str | None = None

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
        revoked_via_plaid = False
        if token_to_revoke:
            try:
                plaid_client.remove_item(plaid_client.get_client(), token_to_revoke)
                revoked_via_plaid = True
            except Exception as exc:
                logger.exception(
                    f"Failed to revoke Plaid access for {item['institution_name']} "
                    "(continuing to remove it locally)"
                )
                reason_not_revoked = f"Plaid API call failed: {exc}"
        elif not revoke:
            reason_not_revoked = "revocation intentionally skipped (revoke=False)"
        else:
            logger.warning(
                f"No access token available to revoke for {item['institution_name']} "
                "- removing locally only"
            )
            reason_not_revoked = "no access token was available (likely already lost/overwritten)"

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
        config.backup_env_file()
        set_key(str(config.ENV_PATH), item["access_token_env_var"], "")
        os.environ.pop(item["access_token_env_var"], None)
    else:
        logger.info(
            f"Leaving {item['access_token_env_var']} in .env - still used by "
            f"{other_active_users} other active link(s)"
        )
    logger.info(
        f"Unlinked {item['institution_name']} (plaid_items id={plaid_item_id}, "
        f"revoked_via_plaid={revoked_via_plaid})"
    )
    return UnlinkResult(
        institution_name=item["institution_name"],
        revoked_via_plaid=revoked_via_plaid,
        reason_not_revoked=reason_not_revoked,
    )
