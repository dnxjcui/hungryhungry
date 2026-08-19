"""Plaid Link flow. Run once per institution (BofA, Chase, Fidelity).

Requires the local Plaid Link helper server to be running:
    uvicorn hungryhungry.plaid_link_server:app --port 8765

After a successful link, restart Streamlit so config.py picks up the new
access token env var from .env (documented caveat - see docs/setup_plaid.md).
"""

import streamlit as st
import streamlit.components.v1 as components

st.set_page_config(page_title="Link Bank - HungryHungry")
st.title("Link Bank")

st.markdown(
    "Make sure the Plaid Link helper server is running first:\n\n"
    "```\nconda activate hungryhungry\n"
    "uvicorn hungryhungry.plaid_link_server:app --port 8765\n```"
)

institution = st.selectbox(
    "Institution",
    options=[
        ("bofa", "Bank of America", "bank"),
        ("chase", "Chase", "bank"),
        ("fidelity", "Fidelity", "brokerage"),
    ],
    format_func=lambda opt: opt[1],
)
nickname, institution_name, kind = institution

st.write(f"Linking **{institution_name}** ({kind}).")

components.html(
    f"""
    <script src="https://cdn.plaid.com/link/v2/stable/link-initialize.js"></script>
    <button id="link-button" style="padding: 0.5em 1em; font-size: 1em;">
        Open Plaid Link for {institution_name}
    </button>
    <p id="status"></p>
    <script>
    const statusEl = document.getElementById("status");
    const helperBase = "http://localhost:8765";

    document.getElementById("link-button").onclick = async () => {{
        statusEl.textContent = "Creating link token...";
        const tokenResp = await fetch(`${{helperBase}}/create_link_token`, {{
            method: "POST",
            headers: {{"Content-Type": "application/json"}},
            body: JSON.stringify({{institution_nickname: "{nickname}", kind: "{kind}"}}),
        }});
        if (!tokenResp.ok) {{
            statusEl.textContent = "Failed to create link token: " + await tokenResp.text();
            return;
        }}
        const {{link_token}} = await tokenResp.json();

        const handler = Plaid.create({{
            token: link_token,
            onSuccess: async (public_token, metadata) => {{
                statusEl.textContent = "Exchanging token...";
                const exchangeResp = await fetch(`${{helperBase}}/exchange_public_token`, {{
                    method: "POST",
                    headers: {{"Content-Type": "application/json"}},
                    body: JSON.stringify({{
                        public_token: public_token,
                        institution_nickname: "{nickname}",
                        institution_name: "{institution_name}",
                    }}),
                }});
                if (exchangeResp.ok) {{
                    statusEl.textContent = "Linked! Restart Streamlit to pick up the new account.";
                }} else {{
                    statusEl.textContent = "Exchange failed: " + await exchangeResp.text();
                }}
            }},
            onExit: (err, metadata) => {{
                if (err) {{ statusEl.textContent = "Link exited with error: " + JSON.stringify(err); }}
            }},
        }});
        handler.open();
    }};
    </script>
    """,
    height=200,
)
