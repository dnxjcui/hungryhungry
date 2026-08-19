"""Streamlit entry point (Overview page).

Full Overview view (net worth, balances, MTD spend) is built in Phase 6 once
analytics.py exists. For now this just confirms the app boots and points at
Link Bank, which is needed earlier (Phase 2) to actually link institutions.
"""

import streamlit as st

st.set_page_config(page_title="HungryHungry", layout="wide")

st.title("HungryHungry")
st.caption("Local personal finance dashboard")

st.info(
    "Overview is under construction (Phase 6). Use **Link Bank** in the "
    "sidebar to connect BofA / Chase / Fidelity via Plaid, or **Sync Now** "
    "once at least one institution is linked."
)
