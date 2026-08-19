"""Streamlit entry point (Overview page).

Shows linked accounts/balances and a Sync Now control so linking can
actually be verified - full net-worth/spend charts are still Phase 6, once
analytics.py exists.
"""

import pandas as pd
import streamlit as st

from hungryhungry import institutions
from hungryhungry.db import db_setup
from hungryhungry.sync_plaid import run_sync

st.set_page_config(page_title="HungryHungry", layout="wide")

st.title("HungryHungry")
st.caption("Local personal finance dashboard")

col1, col2 = st.columns([1, 5])
with col1:
    if st.button("Sync Now", type="primary"):
        with st.spinner("Syncing with Plaid..."):
            summary = run_sync()
        if summary.errors:
            st.warning(f"Synced with {len(summary.errors)} issue(s): {'; '.join(summary.errors)}")
        else:
            st.success(
                f"Synced {summary.items_synced} institution(s), "
                f"{summary.transactions_added} new transaction(s)."
            )

with db_setup.get_connection() as conn:
    accounts = conn.execute(
        "SELECT a.name, a.type, a.subtype, a.current_balance, a.available_balance, "
        "a.mask, p.institution_name, a.updated_at "
        "FROM accounts a JOIN plaid_items p ON a.plaid_item_id = p.id "
        "WHERE a.is_active = 1 ORDER BY p.institution_name, a.name"
    ).fetchall()
    last_sync = conn.execute(
        "SELECT institution_name, last_synced_at FROM plaid_items "
        "WHERE last_synced_at IS NOT NULL ORDER BY last_synced_at DESC LIMIT 1"
    ).fetchone()

if not accounts:
    st.info(
        "No accounts linked yet. Use **Add an Account** in the sidebar to "
        "connect a bank or brokerage via Plaid."
    )
else:
    if last_sync:
        st.caption(f"Last synced: {last_sync['last_synced_at']} ({last_sync['institution_name']})")

    net_worth = sum(
        (a["current_balance"] or 0) * (-1 if a["type"] in ("credit", "loan") else 1)
        for a in accounts
    )
    st.metric("Net worth", f"${net_worth:,.2f}")

    df = pd.DataFrame(
        [
            {
                "Institution": a["institution_name"],
                "Account": a["name"],
                "Type": a["type"].capitalize(),
                "Mask": f"...{a['mask']}" if a["mask"] else "",
                "Balance": a["current_balance"],
                "Available": a["available_balance"],
            }
            for a in accounts
        ]
    )
    st.dataframe(
        df,
        width="stretch",
        hide_index=True,
        column_config={
            "Balance": st.column_config.NumberColumn(format="$%.2f"),
            "Available": st.column_config.NumberColumn(format="$%.2f"),
        },
    )

st.divider()
st.subheader("Linked Institutions")

linked = institutions.list_linked_institutions()
if not linked:
    st.caption("Nothing linked yet.")
else:
    for inst in linked:
        confirm_key = f"confirm_unlink_{inst['id']}"
        c1, c2, c3 = st.columns([3, 3, 2])
        c1.write(f"**{inst['institution_name']}**")
        c2.caption(
            f"{inst['account_count']} account(s) - last synced: "
            f"{inst['last_synced_at'] or 'never'}"
        )
        if st.session_state.get(confirm_key):
            with c3:
                cc1, cc2 = st.columns(2)
                if cc1.button("Confirm", key=f"do_unlink_{inst['id']}", type="primary"):
                    name = institutions.unlink_institution(inst["id"])
                    st.session_state[confirm_key] = False
                    st.success(f"Unlinked {name}. Past transactions are kept.")
                    st.rerun()
                if cc2.button("Cancel", key=f"cancel_unlink_{inst['id']}"):
                    st.session_state[confirm_key] = False
                    st.rerun()
        else:
            if c3.button("Remove", key=f"remove_{inst['id']}"):
                st.session_state[confirm_key] = True
                st.rerun()

st.divider()
st.caption(
    "Trends / Projections / Categorization / Receipts review are still "
    "under construction (Phase 6)."
)
