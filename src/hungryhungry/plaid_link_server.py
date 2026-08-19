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

from hungryhungry import config, institutions, plaid_client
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
    kind: str = "bank"  # same as the create_link_token call - determines what sync can do later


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

    # If this institution was already linked (e.g. a retry after an earlier
    # error, or an intentional reconnect), replace the old link instead of
    # creating a duplicate - confirmed the hard way: a real second link
    # doubled every synced balance and transaction (see docs/decisions.md).
    # Must happen BEFORE .env is overwritten below, while the old token is
    # still readable, since institutions.unlink_institution() needs it to
    # revoke the right Item with Plaid.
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
    os.environ[env_var] = result["access_token"]  # immediate in-process effect

    with db_setup.get_connection() as conn:
        conn.execute(
            "INSERT INTO plaid_items (item_id, institution_name, access_token_env_var, kind) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(item_id) DO NOTHING",
            (result["item_id"], req.institution_name, env_var, req.kind),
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
            const resp = await fetch("/create_link_token", {{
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
                    const exchangeResp = await fetch("/exchange_public_token", {{
                        method: "POST",
                        headers: {{"Content-Type": "application/json"}},
                        body: JSON.stringify({{
                            public_token: public_token,
                            institution_name: institutionName,
                            kind: kind,
                        }}),
                    }});
                    if (exchangeResp.ok) {{
                        setStatus("Linked " + institutionName + "! You can close this window and restart the app.", "success");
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
        // Returning from the bank's OAuth login - resume the same session.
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
