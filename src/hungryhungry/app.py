"""Streamlit entry point (Overview page).

Shows linked accounts/balances, a Sync Now control, and a Categorize Now
control (runs the same LLM batch the nightly wake window runs, on demand -
no need to wait for that window just to test/iterate). Adding/removing
linked institutions lives on the Add an Account page (pages/5_Link_Bank.py).
"""

import pandas as pd
import streamlit as st

from hungryhungry import analytics
from hungryhungry.db import db_setup
from hungryhungry.process_llm import run_batch
from hungryhungry.sync_plaid import run_sync

st.set_page_config(page_title="HungryHungry", layout="wide")

st.title("HungryHungry")
st.caption("Local personal finance dashboard")

col1, col2, col3 = st.columns([1, 1, 4])
with col1:
    if st.button("Sync Now", type="primary", width="stretch"):
        with st.spinner("Syncing with Plaid..."):
            summary = run_sync()
        if summary.errors:
            st.warning(f"Synced with {len(summary.errors)} issue(s): {'; '.join(summary.errors)}")
        else:
            st.success(
                f"Synced {summary.items_synced} institution(s), "
                f"{summary.transactions_added} new transaction(s)."
            )
with col2:
    if st.button("Categorize Now", width="stretch"):
        progress_bar = st.progress(0.0, text="Starting...")
        feed_container = st.container(height=220, border=True)
        feed_lines: list[str] = []

        def _on_progress(done: int, total: int, batch: list[dict]) -> None:
            progress_bar.progress(
                done / total if total else 1.0, text=f"Categorized {done}/{total} transactions"
            )
            for item in reversed(batch):  # most recent first
                feed_lines.insert(
                    0, f"**{item['category']}** - {item['normalized_merchant'] or item['raw_name']}"
                )
            feed_container.markdown("  \n".join(feed_lines[:50]))

        with st.spinner("Running the LLM batch (OCR, parse, match still run without a live feed)..."):
            summary = run_batch(progress_callback=_on_progress)
        progress_bar.empty()

        if summary.errors:
            st.warning(f"Ran with {len(summary.errors)} issue(s): {'; '.join(summary.errors)}")
        else:
            st.success(
                f"Categorized {summary.transactions_categorized} transaction(s), "
                f"OCR'd {summary.receipts_ocrd}, parsed {summary.receipts_parsed}, "
                f"matched {summary.receipts_matched} receipt(s)."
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

    m1, m2 = st.columns(2)
    m1.metric("Net worth", f"${analytics.get_net_worth():,.2f}")
    m2.metric("Month-to-date spend", f"${analytics.get_mtd_spend():,.2f}")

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
st.caption(
    "See **Trends**, **Projections**, and **Categorization** in the sidebar "
    "for charts, and **Receipts** to upload/review receipts. Manage or "
    "remove linked institutions from **Add an Account**."
)
