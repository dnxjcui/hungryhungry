"""Streamlit entry point (Overview page).

Shows linked accounts/balances, a Sync Now control, and a Categorize Now
control (runs the same LLM batch the nightly wake window runs, on demand -
no need to wait for that window just to test/iterate). Adding/removing
linked institutions lives on the Add an Account page (pages/5_Link_Bank.py).

Categorize Now runs on a background thread (see batch_status.py) rather than
blocking this script, so navigating to another page while it's running
doesn't freeze that page - and coming back to Overview shows the batch's
live progress, auto-refreshing every couple seconds via st.fragment, exactly
as if you'd never left.
"""

import threading

import pandas as pd
import streamlit as st

from hungryhungry import analytics, batch_status
from hungryhungry.db import db_setup
from hungryhungry.logging_setup import get_logger
from hungryhungry.process_llm import run_batch
from hungryhungry.sync_plaid import run_sync

logger = get_logger(__name__)

st.set_page_config(page_title="HungryHungry", layout="wide")

st.title("HungryHungry")
st.caption("Local personal finance dashboard")


def _run_categorize_in_background() -> None:
    try:
        summary = run_batch(progress_callback=batch_status.update_progress)
        batch_status.finish(summary)
    except Exception as exc:  # noqa: BLE001 - surface to the UI, don't crash a daemon thread silently
        logger.exception("Background LLM batch failed")
        batch_status.fail(str(exc))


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
    if batch_status.is_running():
        st.button("Categorize Now", width="stretch", disabled=True)
    elif st.button("Categorize Now", width="stretch"):
        if batch_status.start():
            threading.Thread(target=_run_categorize_in_background, daemon=True).start()
        st.rerun()


@st.fragment(run_every=2)
def _render_batch_status() -> None:
    snap = batch_status.get_snapshot()
    if snap["running"]:
        done, total = snap["done"], snap["total"]
        st.progress(
            done / total if total else 0.0,
            text=f"Categorizing... {done}/{total} transactions (OCR, parse, and match run after, without a live count)",
        )
        if snap["feed"]:
            with st.container(height=220, border=True):
                st.markdown("  \n".join(snap["feed"]))
        return

    summary = snap["summary"]
    error = snap["error"]
    if summary is None and error is None:
        return

    if error is not None:
        st.error(f"Batch failed: {error}")
    elif summary.errors:
        st.warning(f"Ran with {len(summary.errors)} issue(s): {'; '.join(summary.errors)}")
    else:
        st.success(
            f"Categorized {summary.transactions_categorized} transaction(s), "
            f"OCR'd {summary.receipts_ocrd}, parsed {summary.receipts_parsed}, "
            f"matched {summary.receipts_matched} receipt(s)."
        )
    if st.button("Dismiss", key="dismiss_batch_result"):
        batch_status.clear_result()
        st.rerun(scope="fragment")


_render_batch_status()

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
