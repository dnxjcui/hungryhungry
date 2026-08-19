"""Local FastAPI helper hosting the Plaid Link flow as a real page/window.

Plaid Link needs a backend to (1) create a link_token before it opens, and
(2) exchange the public_token it returns for a permanent access_token.
GET /link serves the actual Link UI as a plain page - important because
OAuth institutions (Chase, BofA, and most large US banks) redirect the whole
top-level window to the bank's login page and back, and that redirect is
silently blocked inside a sandboxed iframe. native_app.py opens this in its
own native window (via pywebview); a plain browser tab also works as a
fallback when running without the native shell.

No institution name is collected upfront - Plaid's own institution search
(inside the Link widget) handles that, and the real institution name comes
back from Link's onSuccess metadata, not a user-typed field. The only choice
still needed is "bank" vs "brokerage" account type, because Plaid's
`products` field filters which institutions are selectable at all (an
institution must support *every* listed product to appear) - a checking
account bank and a pure brokerage like Fidelity don't share a product, so a
single link_token can't cover both without hiding one from search.

The same /link URL doubles as the OAuth redirect target (Plaid's documented
pattern): on return from the bank, the page detects an oauth_state_id query
param, pulls the original link_token back out of sessionStorage, and resumes
Link with receivedRedirectUri set.

Run with: uvicorn hungryhungry.plaid_link_server:app --port 8765 --ssl-certfile ... --ssl-keyfile ...
(scripts/run_dev_servers.sh and native_app.py both do this automatically)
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

# Kept for robustness even though the primary flow (native window / GET
# /link) is same-origin with these endpoints - harmless, covers any other
# local caller (e.g. the browser-tab fallback path).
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
_LABEL_BY_KIND = {
    "bank": "Bank Account",
    "brokerage": "Investment Account",
}


class CreateLinkTokenRequest(BaseModel):
    kind: str = "bank"  # "bank" (checking/savings/credit) or "brokerage" (investments)


class ExchangePublicTokenRequest(BaseModel):
    public_token: str
    institution_name: str  # from Plaid Link's own onSuccess metadata


@app.post("/create_link_token")
def create_link_token(req: CreateLinkTokenRequest) -> dict:
    products = _PRODUCTS_BY_KIND.get(req.kind)
    if products is None:
        raise HTTPException(400, f"Unknown kind: {req.kind!r} (expected 'bank' or 'brokerage')")
    client = plaid_client.get_client()
    token = plaid_client.create_link_token(
        client,
        client_user_id="hungryhungry-local-user",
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
def link_page(kind: str = "bank") -> str:
    """Serves the actual Link UI. Also doubles as the OAuth redirect target -
    config.PLAID_REDIRECT_URI must equal this exact URL (no query string)."""
    label = _LABEL_BY_KIND.get(kind, "Account")
    return f"""
    <!doctype html>
    <html>
    <head><meta charset="utf-8"><title>HungryHungry - Add {label}</title></head>
    <body style="font-family: sans-serif; max-width: 500px; margin: 3em auto; text-align: center;">
    <h2>Add {label}</h2>
    <button id="link-button" style="padding: 0.6em 1.2em; font-size: 1em;">Continue with Plaid</button>
    <p id="status"></p>
    <script src="https://cdn.plaid.com/link/v2/stable/link-initialize.js"></script>
    <script>
    const statusEl = document.getElementById("status");
    const kind = {json.dumps(kind)};

    async function startLink() {{
        try {{
            statusEl.textContent = "Creating link token...";
            const resp = await fetch("/create_link_token", {{
                method: "POST",
                headers: {{"Content-Type": "application/json"}},
                body: JSON.stringify({{kind: kind}}),
            }});
            if (!resp.ok) {{
                statusEl.textContent = "Failed to create link token (" + resp.status + "): " + await resp.text();
                return;
            }}
            const {{link_token}} = await resp.json();
            sessionStorage.setItem("hh_link_token", link_token);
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
                    const institutionName = (metadata && metadata.institution && metadata.institution.name) || "Unknown Institution";
                    const exchangeResp = await fetch("/exchange_public_token", {{
                        method: "POST",
                        headers: {{"Content-Type": "application/json"}},
                        body: JSON.stringify({{
                            public_token: public_token,
                            institution_name: institutionName,
                        }}),
                    }});
                    if (exchangeResp.ok) {{
                        statusEl.textContent = "Linked " + institutionName + "! You can close this window and restart Streamlit.";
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
            statusEl.textContent = "Lost the Link session (sessionStorage was cleared) - close this window and try again.";
        }}
    }} else {{
        document.getElementById("link-button").onclick = startLink;
    }}
    </script>
    </body>
    </html>
    """
