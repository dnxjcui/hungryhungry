"""Plaid Link endpoints — migrated from the standalone plaid_link_server.py.

Three routes: create a link token, exchange the public token after Link
completes, and serve the Link HTML page (which doubles as the OAuth
redirect target for banks like Chase/BofA that redirect the whole window).
"""

from __future__ import annotations

import json
import os

from dotenv import set_key
from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from plaid.model.products import Products
from pydantic import BaseModel

from hungryhungry import config, institutions, plaid_client
from hungryhungry.db import db_setup
from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/plaid", tags=["plaid-link"])

_PRODUCTS_BY_KIND = {
    "bank": [Products("transactions")],
    "brokerage": [Products("investments")],
}
_LABEL_BY_KIND = {
    "bank": "Bank Account",
    "brokerage": "Investment Account",
}


class CreateLinkTokenRequest(BaseModel):
    kind: str = "bank"


class ExchangePublicTokenRequest(BaseModel):
    public_token: str
    institution_name: str
    kind: str = "bank"


@router.post("/create-link-token")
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


@router.post("/exchange-public-token")
def exchange_public_token(req: ExchangePublicTokenRequest) -> dict:
    try:
        env_var = config.env_var_for_institution(req.institution_name)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    client = plaid_client.get_client()
    result = plaid_client.exchange_public_token(client, req.public_token)

    with db_setup.get_connection() as conn:
        existing_rows = conn.execute(
            "SELECT id FROM plaid_items WHERE access_token_env_var = ? AND is_active = 1",
            (env_var,),
        ).fetchall()
    old_access_token = os.environ.get(env_var)
    for row in existing_rows:
        institutions.unlink_institution(row["id"], access_token=old_access_token)

    if not config.ENV_PATH.exists():
        config.ENV_PATH.touch()
    config.backup_env_file()
    set_key(str(config.ENV_PATH), env_var, result["access_token"])
    os.environ[env_var] = result["access_token"]

    with db_setup.get_connection() as conn:
        conn.execute(
            "INSERT INTO plaid_items (item_id, institution_name, access_token_env_var, kind) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(item_id) DO NOTHING",
            (result["item_id"], req.institution_name, env_var, req.kind),
        )
        conn.commit()

    logger.info(f"Linked {req.institution_name} -> {env_var}")
    return {"status": "linked", "item_id": result["item_id"], "env_var": env_var}


@router.get("/link", response_class=HTMLResponse)
def link_page(kind: str = "bank") -> str:
    label = _LABEL_BY_KIND.get(kind, "Account")
    return f"""
    <!doctype html>
    <html>
    <head>
    <meta charset="utf-8">
    <title>HungryHungry - Add {label}</title>
    <style>
        :root {{
            --bg: #f4f5f7;
            --card-bg: #ffffff;
            --text: #1f2430;
            --muted: #6b7280;
            --brand: #2563eb;
            --brand-hover: #1d4ed8;
            --error: #dc2626;
            --success: #16a34a;
            --border: #e5e7eb;
        }}
        * {{ box-sizing: border-box; }}
        html, body {{
            height: 100%;
            margin: 0;
            background: var(--bg);
            font-family: -apple-system, "Segoe UI", Roboto, sans-serif;
            color: var(--text);
        }}
        body {{
            display: flex;
            align-items: center;
            justify-content: center;
        }}
        .card {{
            background: var(--card-bg);
            border: 1px solid var(--border);
            border-radius: 12px;
            box-shadow: 0 4px 16px rgba(0, 0, 0, 0.06);
            padding: 2.5em 2em;
            width: 380px;
            text-align: center;
        }}
        .card h2 {{
            margin: 0 0 0.3em;
            font-size: 1.3em;
        }}
        .card p.subtitle {{
            margin: 0 0 1.5em;
            color: var(--muted);
            font-size: 0.9em;
        }}
        button {{
            background: var(--brand);
            color: white;
            border: none;
            border-radius: 8px;
            padding: 0.7em 1.4em;
            font-size: 1em;
            font-weight: 600;
            cursor: pointer;
            transition: background 0.15s ease;
        }}
        button:hover {{ background: var(--brand-hover); }}
        button:active {{ transform: translateY(1px); }}
        #status {{
            margin-top: 1.2em;
            font-size: 0.9em;
            color: var(--muted);
            min-height: 1.2em;
        }}
        #status.error {{ color: var(--error); }}
        #status.success {{ color: var(--success); }}
    </style>
    </head>
    <body>
    <div class="card">
    <h2>Add {label}</h2>
    <p class="subtitle">Securely connect through Plaid - your bank credentials never touch this app.</p>
    <button id="link-button">Continue with Plaid</button>
    <p id="status"></p>
    </div>
    <script src="https://cdn.plaid.com/link/v2/stable/link-initialize.js"></script>
    <script>
    const statusEl = document.getElementById("status");
    const kind = {json.dumps(kind)};

    function setStatus(text, level) {{
        statusEl.textContent = text;
        statusEl.className = level || "";
    }}

    async function startLink() {{
        try {{
            setStatus("Creating link token...");
            const resp = await fetch("/api/plaid/create-link-token", {{
                method: "POST",
                headers: {{"Content-Type": "application/json"}},
                body: JSON.stringify({{kind: kind}}),
            }});
            if (!resp.ok) {{
                setStatus("Failed to create link token (" + resp.status + "): " + await resp.text(), "error");
                return;
            }}
            const {{link_token}} = await resp.json();
            sessionStorage.setItem("hh_link_token", link_token);
            openHandler(link_token, null);
        }} catch (err) {{
            setStatus("Request failed: " + err, "error");
        }}
    }}

    function openHandler(token, receivedRedirectUri) {{
        const cfg = {{
            token: token,
            onSuccess: async (public_token, metadata) => {{
                try {{
                    setStatus("Exchanging token...");
                    const institutionName = (metadata && metadata.institution && metadata.institution.name) || "Unknown Institution";
                    const exchangeResp = await fetch("/api/plaid/exchange-public-token", {{
                        method: "POST",
                        headers: {{"Content-Type": "application/json"}},
                        body: JSON.stringify({{
                            public_token: public_token,
                            institution_name: institutionName,
                            kind: kind,
                        }}),
                    }});
                    if (exchangeResp.ok) {{
                        setStatus("Linked " + institutionName + "! You can close this window and sync from the Overview page.", "success");
                    }} else {{
                        setStatus("Exchange failed (" + exchangeResp.status + "): " + await exchangeResp.text(), "error");
                    }}
                }} catch (err) {{
                    setStatus("Exchange request errored: " + err, "error");
                }}
                sessionStorage.removeItem("hh_link_token");
            }},
            onExit: (err, metadata) => {{
                if (err) {{ setStatus("Link exited with error: " + JSON.stringify(err), "error"); }}
            }},
        }};
        if (receivedRedirectUri) {{
            cfg.receivedRedirectUri = receivedRedirectUri;
        }}
        Plaid.create(cfg).open();
    }}

    if (window.location.href.includes("oauth_state_id=")) {{
        const savedToken = sessionStorage.getItem("hh_link_token");
        if (savedToken) {{
            setStatus("Resuming after bank login...");
            openHandler(savedToken, window.location.href);
        }} else {{
            setStatus("Lost the Link session (sessionStorage was cleared) - close this window and try again.", "error");
        }}
    }} else {{
        document.getElementById("link-button").onclick = startLink;
    }}
    </script>
    </body>
    </html>
    """
