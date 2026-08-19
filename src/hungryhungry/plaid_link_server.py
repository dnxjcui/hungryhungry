"""Tiny local FastAPI helper for the Plaid Link OAuth handshake.

Plaid Link's JS widget needs a backend to (1) create a link_token before it
opens, and (2) exchange the public_token it returns for a permanent
access_token. Streamlit can't host these endpoints itself, so this small
service runs alongside it. pages/5_Link_Bank.py calls it via fetch() from the
embedded Link widget.

Run with: uvicorn hungryhungry.plaid_link_server:app --port 8765
"""

from __future__ import annotations

from dotenv import set_key
from fastapi import FastAPI, HTTPException
from plaid.model.products import Products
from pydantic import BaseModel

from hungryhungry import config, plaid_client
from hungryhungry.db import db_setup
from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)
app = FastAPI(title="HungryHungry Plaid Link helper")

_PRODUCTS_BY_INSTITUTION_KIND = {
    "bank": [Products("transactions")],
    "brokerage": [Products("investments")],
}


class CreateLinkTokenRequest(BaseModel):
    institution_nickname: str  # e.g. "bofa", "chase", "fidelity"
    kind: str = "bank"  # "bank" or "brokerage"


class ExchangePublicTokenRequest(BaseModel):
    public_token: str
    institution_nickname: str
    institution_name: str


@app.post("/create_link_token")
def create_link_token(req: CreateLinkTokenRequest) -> dict:
    products = _PRODUCTS_BY_INSTITUTION_KIND.get(req.kind)
    if products is None:
        raise HTTPException(400, f"Unknown institution kind: {req.kind}")
    client = plaid_client.get_client()
    token = plaid_client.create_link_token(
        client, client_user_id=req.institution_nickname, products=products
    )
    return {"link_token": token}


@app.post("/exchange_public_token")
def exchange_public_token(req: ExchangePublicTokenRequest) -> dict:
    env_var = config.PLAID_ACCESS_TOKEN_ENV_VARS.get(req.institution_nickname)
    if env_var is None:
        raise HTTPException(
            400,
            f"'{req.institution_nickname}' isn't in PLAID_ACCESS_TOKEN_ENV_VARS "
            "(config.py) - add it there first.",
        )

    client = plaid_client.get_client()
    result = plaid_client.exchange_public_token(client, req.public_token)

    if not config.ENV_PATH.exists():
        config.ENV_PATH.touch()
    set_key(str(config.ENV_PATH), env_var, result["access_token"])
    import os

    os.environ[env_var] = result["access_token"]  # immediate in-process effect

    with db_setup.get_connection() as conn:
        conn.execute(
            "INSERT INTO plaid_items (item_id, institution_name, access_token_env_var) "
            "VALUES (?, ?, ?) ON CONFLICT(item_id) DO NOTHING",
            (result["item_id"], req.institution_name, env_var),
        )
        conn.commit()

    logger.info(f"Linked {req.institution_name} -> {env_var}")
    return {"status": "linked", "item_id": result["item_id"]}
