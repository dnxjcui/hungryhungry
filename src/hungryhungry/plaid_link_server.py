"""Local FastAPI helper hosting the Plaid Link flow as a real page.

Plaid Link needs a backend to (1) create a link_token before it opens, and
(2) exchange the public_token it returns for a permanent access_token.
GET /link serves the actual Link UI as a plain, non-iframed HTML page -
important because OAuth institutions (Chase, BofA, and most large US banks)
redirect the whole browser tab to the bank's login page and back, and that
redirect is silently blocked inside a sandboxed iframe (which is what
Streamlit's components.html renders into). pages/5_Link_Bank.py links to
this page (st.link_button) so it opens in a real tab instead of an iframe.

The same /link URL doubles as the OAuth redirect target (Plaid's documented
pattern): on return from the bank, the page detects an oauth_state_id query
param, pulls the original link_token back out of sessionStorage, and resumes
Link with receivedRedirectUri set.

Not limited to a fixed list of banks - any institution name works; the
access token env var is derived deterministically from it (see
config.env_var_for_institution).

Run with: uvicorn hungryhungry.plaid_link_server:app --port 8765
(or scripts/run_dev_servers.sh, which starts this alongside Streamlit)
"""

from __future__ import annotations

import json
import os

from dotenv import set_key
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from plaid.model.products import Products
from pydantic import BaseModel

from hungryhungry import config, plaid_client
from hungryhungry.db import db_setup
from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)
app = FastAPI(title="HungryHungry Plaid Link helper")

# Kept for robustness even though the primary flow (GET /link) is same-origin
# with these endpoints now - harmless, and covers any other local caller.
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
        client,
        client_user_id=req.institution_name,
        products=products,
        redirect_uri=config.PLAID_REDIRECT_URI,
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


@app.get("/link", response_class=HTMLResponse)
def link_page(institution_name: str = "", kind: str = "bank") -> str:
    """Serves the actual Link UI as a real page (see module docstring for why
    this can't be an iframe). Also doubles as the OAuth redirect target -
    config.PLAID_REDIRECT_URI must equal this exact URL (no query string)."""
    return f"""
    <!doctype html>
    <html>
    <head><meta charset="utf-8"><title>HungryHungry - Link Bank</title></head>
    <body style="font-family: sans-serif; max-width: 500px; margin: 3em auto;">
    <h2>Linking your bank</h2>
    <button id="link-button" style="padding: 0.6em 1.2em; font-size: 1em;">Open Plaid Link</button>
    <p id="status"></p>
    <script src="https://cdn.plaid.com/link/v2/stable/link-initialize.js"></script>
    <script>
    const statusEl = document.getElementById("status");
    const institutionName = {json.dumps(institution_name)};
    const kind = {json.dumps(kind)};

    async function startLink() {{
        try {{
            statusEl.textContent = "Creating link token...";
            const resp = await fetch("/create_link_token", {{
                method: "POST",
                headers: {{"Content-Type": "application/json"}},
                body: JSON.stringify({{institution_name: institutionName, kind: kind}}),
            }});
            if (!resp.ok) {{
                statusEl.textContent = "Failed to create link token (" + resp.status + "): " + await resp.text();
                return;
            }}
            const {{link_token}} = await resp.json();
            sessionStorage.setItem("hh_link_token", link_token);
            sessionStorage.setItem("hh_institution_name", institutionName);
            openHandler(link_token, null);
        }} catch (err) {{
            statusEl.textContent = "Request failed: " + err;
        }}
    }}

    function openHandler(token, receivedRedirectUri) {{
        const cfg = {{
            token: token,
            onSuccess: async (public_token, metadata) => {{
                try {{
                    statusEl.textContent = "Exchanging token...";
                    const exchangeResp = await fetch("/exchange_public_token", {{
                        method: "POST",
                        headers: {{"Content-Type": "application/json"}},
                        body: JSON.stringify({{
                            public_token: public_token,
                            institution_name: sessionStorage.getItem("hh_institution_name") || institutionName,
                        }}),
                    }});
                    if (exchangeResp.ok) {{
                        statusEl.textContent = "Linked! You can close this tab and restart Streamlit.";
                    }} else {{
                        statusEl.textContent = "Exchange failed (" + exchangeResp.status + "): " + await exchangeResp.text();
                    }}
                }} catch (err) {{
                    statusEl.textContent = "Exchange request errored: " + err;
                }}
                sessionStorage.removeItem("hh_link_token");
            }},
            onExit: (err, metadata) => {{
                if (err) {{ statusEl.textContent = "Link exited with error: " + JSON.stringify(err); }}
            }},
        }};
        if (receivedRedirectUri) {{
            cfg.receivedRedirectUri = receivedRedirectUri;
        }}
        Plaid.create(cfg).open();
    }}

    if (window.location.href.includes("oauth_state_id=")) {{
        // Returning from the bank's OAuth login - resume the same session.
        const savedToken = sessionStorage.getItem("hh_link_token");
        if (savedToken) {{
            statusEl.textContent = "Resuming after bank login...";
            openHandler(savedToken, window.location.href);
        }} else {{
            statusEl.textContent = "Lost the Link session (sessionStorage was cleared) - close this tab and try again.";
        }}
    }} else {{
        document.getElementById("link-button").onclick = startLink;
        if (institutionName) {{
            document.getElementById("link-button").textContent = "Open Plaid Link for " + institutionName;
        }}
    }}
    </script>
    </body>
    </html>
    """
