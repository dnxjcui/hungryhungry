"""Add an account. No institution name to type - Plaid's own institution
search (inside the window that opens) handles that; the real institution
name comes back from Link's own metadata once you pick one. The only choice
here is bank vs. investment account, because Plaid's API requires a single
link_token to declare its product(s) upfront, and a checking-account bank
and a pure brokerage like Fidelity don't share one - see
plaid_link_server.py's module docstring for why.

When running under the native app shell (scripts/launch_app.py /
hungryhungry.native_app), clicking a button here just drops a small request
file that native_app.py's poll loop picks up and turns into a new native
window - see ipc.py. If Streamlit is somehow running standalone (not via the
native shell), the request file is still written but nothing will be
polling it; docs/architecture.md documents the native shell as the primary
way to run this app.
"""

import streamlit as st

from hungryhungry import ipc

st.set_page_config(page_title="Link Bank - HungryHungry")
st.title("Add an Account")

st.write(
    "Opens a separate window to securely log into your bank or brokerage "
    "through Plaid. Works for any institution - search for it there."
)

col1, col2 = st.columns(2)
with col1:
    if st.button("Add a Bank Account", use_container_width=True):
        ipc.request_open_link("bank")
        st.success("Opening a window for Plaid Link...")
with col2:
    if st.button("Add an Investment Account", use_container_width=True):
        ipc.request_open_link("brokerage")
        st.success("Opening a window for Plaid Link...")

st.caption(
    "After linking, restart the app to pick up the newly linked account "
    "(config.py only reads .env at startup)."
)
