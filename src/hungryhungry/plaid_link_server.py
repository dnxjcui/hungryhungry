"""Tiny local FastAPI helper for the Plaid Link OAuth handshake.

Plaid Link's JS widget needs a backend to (1) create a link_token before it
opens, and (2) exchange the public_token it returns for a permanent
access_token. Streamlit can't host these endpoints itself, so this small
service runs alongside it. pages/5_Link_Bank.py calls it via fetch() from the
embedded Link widget - CORS is enabled below since that page (localhost:8501)
and this server (localhost:8765) are different origins.

Not limited to a fixed list of banks - any institution name works; the
access token env var is derived deterministically from it (see
config.env_var_for_institution).

Run with: uvicorn hungryhungry.plaid_link_server:app --port 8765
(or scripts/run_dev_servers.sh, which starts this alongside Streamlit)
"""

from __future__ import annotations

import os

from dotenv import set_key
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from plaid.model.products import Products
from pydantic import BaseModel

from hungryhungry import config, plaid_client
from hungryhungry.db import db_setup
from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)
app = FastAPI(title="HungryHungry Plaid Link helper")

# Local-only tool - the dashboard (Streamlit) and this helper run on
# different localhost ports, which browsers treat as different origins.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:8501", "http://127.0.0.1:8501"],
    allow_methods=["POST"],
    allow_headers=["*"],
)

_PRODUCTS_BY_KIND = {
    "bank": [Products("transactions")],
    "brokerage": [Products("investments")],
}


class CreateLinkTokenRequest(BaseModel):
    institution_name: str
    kind: str = "bank"  # "bank" (checking/savings/credit) or "brokerage" (investments)


class ExchangePublicTokenRequest(BaseModel):
    public_token: str
    institution_name: str


@app.post("/create_link_token")
def create_link_token(req: CreateLinkTokenRequest) -> dict:
    products = _PRODUCTS_BY_KIND.get(req.kind)
    if products is None:
        raise HTTPException(400, f"Unknown kind: {req.kind!r} (expected 'bank' or 'brokerage')")
    client = plaid_client.get_client()
    token = plaid_client.create_link_token(
        client, client_user_id=req.institution_name, products=products
    )
    return {"link_token": token}


@app.post("/exchange_public_token")
def exchange_public_token(req: ExchangePublicTokenRequest) -> dict:
    try:
        env_var = config.env_var_for_institution(req.institution_name)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    client = plaid_client.get_client()
    result = plaid_client.exchange_public_token(client, req.public_token)

    if not config.ENV_PATH.exists():
        config.ENV_PATH.touch()
    set_key(str(config.ENV_PATH), env_var, result["access_token"])
    os.environ[env_var] = result["access_token"]  # immediate in-process effect

    with db_setup.get_connection() as conn:
        conn.execute(
            "INSERT INTO plaid_items (item_id, institution_name, access_token_env_var) "
            "VALUES (?, ?, ?) ON CONFLICT(item_id) DO NOTHING",
            (result["item_id"], req.institution_name, env_var),
        )
        conn.commit()

    logger.info(f"Linked {req.institution_name} -> {env_var}")
    return {"status": "linked", "item_id": result["item_id"], "env_var": env_var}
