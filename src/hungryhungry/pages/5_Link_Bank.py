"""Plaid Link flow. Works for any institution Plaid Link supports - not
limited to a fixed bank list.

Requires both local servers running (scripts/run_dev_servers.sh starts both):
    - this Streamlit app
    - the Plaid Link helper: uvicorn hungryhungry.plaid_link_server:app --port 8765

After a successful link, restart Streamlit so config.py picks up the new
access token env var from .env (documented caveat - see docs/setup_plaid.md).
"""

import streamlit as st
import streamlit.components.v1 as components

st.set_page_config(page_title="Link Bank - HungryHungry")
st.title("Link Bank")

st.markdown(
    "Make sure both dev servers are running "
    "(`bash scripts/run_dev_servers.sh`, or the Plaid helper manually: "
    "`conda activate hungryhungry && uvicorn hungryhungry.plaid_link_server:app --port 8765`)."
)

institution_name = st.text_input(
    "Institution name", placeholder="e.g. Bank of America, Chase, Fidelity, ..."
)
kind_label = st.selectbox(
    "Account type",
    options=["Checking / Savings / Credit Card", "Investments / Brokerage"],
)
kind = "bank" if kind_label.startswith("Checking") else "brokerage"

if not institution_name.strip():
    st.info("Enter an institution name above to continue.")
else:
    st.write(f"Linking **{institution_name}** ({kind_label}).")

    components.html(
        f"""
        <script src="https://cdn.plaid.com/link/v2/stable/link-initialize.js"></script>
        <button id="link-button" style="padding: 0.5em 1em; font-size: 1em;">
            Open Plaid Link for {institution_name}
        </button>
        <p id="status" style="font-family: sans-serif;"></p>
        <script>
        const statusEl = document.getElementById("status");
        const helperBase = "http://localhost:8765";

        document.getElementById("link-button").onclick = async () => {{
            try {{
                statusEl.textContent = "Creating link token...";
                const tokenResp = await fetch(`${{helperBase}}/create_link_token`, {{
                    method: "POST",
                    headers: {{"Content-Type": "application/json"}},
                    body: JSON.stringify({{
                        institution_name: {institution_name!r},
                        kind: {kind!r},
                    }}),
                }});
                if (!tokenResp.ok) {{
                    statusEl.textContent = "Failed to create link token (" + tokenResp.status + "): " + await tokenResp.text();
                    return;
                }}
                const {{link_token}} = await tokenResp.json();

                const handler = Plaid.create({{
                    token: link_token,
                    onSuccess: async (public_token, metadata) => {{
                        try {{
                            statusEl.textContent = "Exchanging token...";
                            const exchangeResp = await fetch(`${{helperBase}}/exchange_public_token`, {{
                                method: "POST",
                                headers: {{"Content-Type": "application/json"}},
                                body: JSON.stringify({{
                                    public_token: public_token,
                                    institution_name: {institution_name!r},
                                }}),
                            }});
                            if (exchangeResp.ok) {{
                                statusEl.textContent = "Linked! Restart Streamlit to pick up the new account.";
                            }} else {{
                                statusEl.textContent = "Exchange failed (" + exchangeResp.status + "): " + await exchangeResp.text();
                            }}
                        }} catch (err) {{
                            statusEl.textContent = "Exchange request errored: " + err;
                        }}
                    }},
                    onExit: (err, metadata) => {{
                        if (err) {{ statusEl.textContent = "Link exited with error: " + JSON.stringify(err); }}
                    }},
                }});
                handler.open();
            }} catch (err) {{
                statusEl.textContent = "Request to the Plaid helper server failed: " + err +
                    " -- is it running on port 8765? (see scripts/run_dev_servers.sh)";
            }}
        }};
        </script>
        """,
        height=220,
    )
