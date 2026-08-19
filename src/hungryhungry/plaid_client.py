"""Thin wrapper over the Plaid SDK.

Only read-only products are requested: Transactions (checking/savings/credit)
and Investments (Fidelity, balance visibility only). Auth is deliberately not
requested — we don't need account/routing numbers since this app never moves
money, and requesting less scope than we need is the more privacy-first
choice. See CLAUDE.md rule 1: don't add Payment Initiation / Transfer without
explicit user sign-off.
"""

from __future__ import annotations

import plaid
from plaid.api import plaid_api
from plaid.model.accounts_get_request import AccountsGetRequest
from plaid.model.country_code import CountryCode
from plaid.model.item_get_request import ItemGetRequest
from plaid.model.item_public_token_exchange_request import (
    ItemPublicTokenExchangeRequest,
)
from plaid.model.item_remove_request import ItemRemoveRequest
from plaid.model.link_token_create_request import LinkTokenCreateRequest
from plaid.model.link_token_create_request_user import LinkTokenCreateRequestUser
from plaid.model.products import Products
from plaid.model.transactions_sync_request import TransactionsSyncRequest

from hungryhungry import config

_ENV_HOST = {
    "sandbox": plaid.Environment.Sandbox,
    "development": plaid.Environment.Production,  # Plaid merged Development into Production hosts; PLAID_ENV controls behavior via the secret used, not the host, for SDKs >= ~18. See docs/setup_plaid.md.
    "production": plaid.Environment.Production,
}


def get_client() -> plaid_api.PlaidApi:
    if not config.PLAID_CLIENT_ID or not config.PLAID_SECRET:
        raise RuntimeError(
            "PLAID_CLIENT_ID / PLAID_SECRET are not set. Copy .env.example to "
            ".env and fill them in — see docs/setup_plaid.md."
        )
    configuration = plaid.Configuration(
        host=_ENV_HOST.get(config.PLAID_ENV, plaid.Environment.Sandbox),
        api_key={
            "clientId": config.PLAID_CLIENT_ID,
            "secret": config.PLAID_SECRET,
        },
    )
    api_client = plaid.ApiClient(configuration)
    return plaid_api.PlaidApi(api_client)


def create_link_token(
    client: plaid_api.PlaidApi,
    client_user_id: str,
    products: list[Products],
    redirect_uri: str | None = None,
) -> str:
    """redirect_uri is required for OAuth institutions (most large US banks,
    e.g. Chase/BofA) - Link redirects the whole tab to the bank's login page
    and back. It must exactly match a URI registered in the Plaid Dashboard
    under Team Settings > API > Allowed redirect URIs. See
    docs/setup_plaid.md."""
    kwargs = dict(
        products=products,
        client_name="HungryHungry",
        country_codes=[CountryCode("US")],
        language="en",
        user=LinkTokenCreateRequestUser(client_user_id=client_user_id),
    )
    if redirect_uri:
        kwargs["redirect_uri"] = redirect_uri
    request = LinkTokenCreateRequest(**kwargs)
    response = client.link_token_create(request)
    return response.link_token


def exchange_public_token(client: plaid_api.PlaidApi, public_token: str) -> dict:
    request = ItemPublicTokenExchangeRequest(public_token=public_token)
    response = client.item_public_token_exchange(request)
    return {"access_token": response.access_token, "item_id": response.item_id}


def get_item(client: plaid_api.PlaidApi, access_token: str) -> dict:
    """Looks up the item_id for an access token already on hand - used to
    recover a plaid_items row if the exchange_public_token flow wrote the
    .env token but failed before inserting the DB row (see docs/decisions.md)."""
    request = ItemGetRequest(access_token=access_token)
    response = client.item_get(request)
    return {"item_id": response.item.item_id}


def remove_item(client: plaid_api.PlaidApi, access_token: str) -> None:
    """Revokes an Item's access with Plaid - used when unlinking an
    institution, and when replacing a duplicate link (see
    institutions.unlink_institution)."""
    request = ItemRemoveRequest(access_token=access_token)
    client.item_remove(request)


def get_accounts(client: plaid_api.PlaidApi, access_token: str) -> list[dict]:
    request = AccountsGetRequest(access_token=access_token)
    response = client.accounts_get(request)
    return [account.to_dict() for account in response.accounts]


def sync_transactions(client: plaid_api.PlaidApi, access_token: str, cursor: str | None) -> dict:
    """One page of /transactions/sync. Caller loops while has_more is True.

    cursor=None (first sync ever for this item) must OMIT the cursor kwarg
    entirely - the SDK's model validation rejects an explicit cursor=None,
    requiring str or nothing at all. Confirmed via a real first sync."""
    kwargs = {"access_token": access_token}
    if cursor is not None:
        kwargs["cursor"] = cursor
    request = TransactionsSyncRequest(**kwargs)
    response = client.transactions_sync(request)
    return {
        "added": [t.to_dict() for t in response.added],
        "modified": [t.to_dict() for t in response.modified],
        "removed": [t.to_dict() for t in response.removed],
        "next_cursor": response.next_cursor,
        "has_more": response.has_more,
    }
