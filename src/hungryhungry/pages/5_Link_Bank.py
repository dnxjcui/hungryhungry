"""Plaid Link flow. Works for any institution Plaid Link supports - not
limited to a fixed bank list.

Opens Link in a real new browser tab (via the Plaid Link helper's own
GET /link page) rather than embedding it in this page's iframe - OAuth
institutions (Chase, BofA, most large US banks) redirect the whole tab to
the bank's login page and back, and that redirect is silently blocked
inside Streamlit's sandboxed components.html iframe, which left Link stuck
on a loading spinner. See plaid_link_server.py's module docstring.

Requires both local servers running (scripts/run_dev_servers.sh starts both):
    - this Streamlit app
    - the Plaid Link helper: uvicorn hungryhungry.plaid_link_server:app --port 8765
"""

import urllib.parse

import streamlit as st

st.set_page_config(page_title="Link Bank - HungryHungry")
st.title("Link Bank")

st.markdown(
    "Make sure both dev servers are running: `bash scripts/run_dev_servers.sh`."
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
    query = urllib.parse.urlencode({"institution_name": institution_name, "kind": kind})
    link_url = f"https://localhost:8765/link?{query}"

    st.write(f"Ready to link **{institution_name}** ({kind_label}).")
    st.link_button("Open Plaid Link in a new tab", link_url)
    st.caption(
        "Opens in a real browser tab (required for banks that use OAuth login, "
        "like Chase and Bank of America). The tab uses a self-signed local "
        "cert, so your browser will warn about it once - see "
        "docs/setup_plaid.md. Complete the login there, then come back and "
        "restart Streamlit to pick up the newly linked account."
    )
