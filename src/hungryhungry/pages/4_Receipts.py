"""Upload receipts manually, and review anything the batch pipeline flagged:
per-item price discrepancies (dual-pass OCR disagreed) and ambiguous
receipt<->transaction matches (matching.py couldn't auto-link confidently).

Manual upload here is separate from the HFS/Tailscale phone-upload path
(docs/setup_hfs_tailscale.md) - both just insert a receipts row for the
batch to pick up; this one saves you needing HFS set up at all to test the
OCR/discrepancy pipeline.
"""

import datetime as dt

import pandas as pd
import streamlit as st

from hungryhungry import matching, receipt_watcher
from hungryhungry.db import db_setup

st.set_page_config(page_title="Receipts - HungryHungry", layout="wide")
st.title("Receipts")

# Rendered here (top of script) rather than inline right before st.rerun() -
# a message shown immediately before st.rerun() is unreliable in Streamlit,
# the rerun can cut it off before the frontend displays it (same pattern as
# pages/5_Link_Bank.py's unlink flow).
if "upload_result" in st.session_state:
    saved, skipped = st.session_state.pop("upload_result")
    for name, reason in skipped:
        st.warning(f"Skipped {name}: {reason}")
    if saved:
        st.success(
            f"Saved {saved} receipt(s). Click **Categorize Now** on Overview "
            "to OCR and process them."
        )
if "corrections_result" in st.session_state:
    st.success(f"Saved {st.session_state.pop('corrections_result')} correction(s).")
if "receipt_action_result" in st.session_state:
    st.success(st.session_state.pop("receipt_action_result"))

st.subheader("Upload a Receipt")
uploaded_files = st.file_uploader(
    "Photo/scan of a receipt, or a PDF invoice (e.g. an Amazon order export)",
    type=["jpg", "jpeg", "png", "heic", "heif", "pdf"],
    accept_multiple_files=True,
)
if uploaded_files and st.button("Save Uploaded Receipt(s)", type="primary"):
    saved = 0
    skipped = []
    for f in uploaded_files:
        try:
            receipt_watcher.register_receipt_bytes(f.name, f.getvalue())
            saved += 1
        except ValueError as exc:
            skipped.append((f.name, str(exc)))
    st.session_state["upload_result"] = (saved, skipped)
    st.rerun()

st.divider()
st.subheader("Items Needing Price Review")
st.caption(
    "The two OCR passes disagreed on these prices - confirm or correct the "
    "amount to include them in your spending totals."
)

with db_setup.get_connection() as conn:
    flagged_items = conn.execute(
        "SELECT ri.id, r.date, r.llm_merchant_name, ri.item_name, "
        "ri.price_pass1, ri.price_pass2, ri.price_final "
        "FROM receipt_items ri JOIN receipts r ON r.id = ri.receipt_id "
        "WHERE ri.verification_status = 'needs_review' AND r.is_removed = 0 "
        "ORDER BY r.date DESC"
    ).fetchall()

if not flagged_items:
    st.caption("Nothing needs review right now.")
else:
    df = pd.DataFrame(
        [
            {
                "Item ID": row["id"],
                "Date": row["date"],
                "Merchant": row["llm_merchant_name"] or "(unknown)",
                "Item": row["item_name"],
                "Pass 1": row["price_pass1"],
                "Pass 2": row["price_pass2"],
                "Correct price": row["price_final"],
            }
            for row in flagged_items
        ]
    )
    edited = st.data_editor(
        df,
        hide_index=True,
        width="stretch",
        disabled=["Item ID", "Date", "Merchant", "Item", "Pass 1", "Pass 2"],
        column_config={
            "Pass 1": st.column_config.NumberColumn(format="$%.2f"),
            "Pass 2": st.column_config.NumberColumn(format="$%.2f"),
            "Correct price": st.column_config.NumberColumn(format="$%.2f"),
        },
        key="discrepancy_editor",
    )

    if st.button("Save Corrections"):
        updated = 0
        with db_setup.get_connection() as conn:
            for _, row in edited.iterrows():
                if pd.notna(row["Correct price"]):
                    conn.execute(
                        "UPDATE receipt_items SET price_final=?, verification_status='user_corrected', "
                        "verified_by='user', verified_at=?, include_in_totals=1, "
                        "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (float(row["Correct price"]), dt.datetime.now().isoformat(), int(row["Item ID"])),
                    )
                    updated += 1
            conn.commit()
        st.session_state["corrections_result"] = updated
        st.rerun()

st.divider()
st.subheader("Ambiguous Matches")
st.caption(
    "These receipts couldn't be confidently auto-matched to a bank "
    "transaction - pick the right one, or leave unmatched if none apply."
)

with db_setup.get_connection() as conn:
    ambiguous_receipts = conn.execute(
        "SELECT * FROM receipts WHERE match_status = 'unmatched' AND needs_review = 1 "
        "AND llm_processed = 1 AND is_removed = 0 ORDER BY date DESC"
    ).fetchall()

if not ambiguous_receipts:
    st.caption("Nothing ambiguous right now.")
else:
    with db_setup.get_connection() as conn:
        for receipt in ambiguous_receipts:
            receipt = dict(receipt)
            candidates = matching.find_candidate_transactions(conn, receipt)[:5]
            with st.expander(
                f"{receipt['llm_merchant_name'] or 'Unknown merchant'} - "
                f"{receipt['date']} - ${receipt['llm_receipt_total'] or 0:,.2f}"
            ):
                if not candidates:
                    st.caption("No candidate transactions found nearby.")
                for txn in candidates:
                    c1, c2 = st.columns([4, 1])
                    c1.write(
                        f"{txn['date']} - {txn['llm_normalized_merchant'] or txn['raw_name']} "
                        f"- ${txn['amount']:,.2f}"
                    )
                    if c2.button("Link", key=f"link_{receipt['id']}_{txn['id']}"):
                        conn.execute(
                            "UPDATE transactions SET matched_receipt_id=?, updated_at=CURRENT_TIMESTAMP "
                            "WHERE id=?",
                            (receipt["id"], txn["id"]),
                        )
                        conn.execute(
                            "UPDATE receipts SET match_status='matched', needs_review=0, "
                            "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                            (receipt["id"],),
                        )
                        conn.commit()
                        st.rerun()
                if st.button("Leave unmatched", key=f"skip_{receipt['id']}"):
                    conn.execute(
                        "UPDATE receipts SET match_status='manually_unmatched', needs_review=0, "
                        "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (receipt["id"],),
                    )
                    conn.commit()
                    st.rerun()

st.divider()
st.subheader("Possible Duplicates")
st.caption(
    "These look like a re-upload of an already-processed receipt (same "
    "merchant, date, and total) - excluded from your spend totals so it's "
    "not counted twice. Confirm to keep it excluded, or say it's not a "
    "duplicate to include it and let it match normally."
)

with db_setup.get_connection() as conn:
    possible_duplicates = conn.execute(
        "SELECT r.id, r.date, r.llm_merchant_name, r.llm_receipt_total, "
        "orig.id AS original_id, orig.date AS original_date "
        "FROM receipts r JOIN receipts orig ON orig.id = r.duplicate_of_receipt_id "
        "WHERE r.duplicate_of_receipt_id IS NOT NULL AND r.needs_review = 1 "
        "AND r.is_removed = 0 ORDER BY r.date DESC"
    ).fetchall()

if not possible_duplicates:
    st.caption("Nothing flagged as a possible duplicate right now.")
else:
    with db_setup.get_connection() as conn:
        for dup in possible_duplicates:
            c1, c2, c3 = st.columns([4, 1, 1])
            c1.markdown(
                f"{dup['llm_merchant_name'] or 'Unknown merchant'} - {dup['date']} - "
                f"${dup['llm_receipt_total'] or 0:,.2f}  \n"
                f"<small>Matches receipt #{dup['original_id']} from {dup['original_date']}</small>",
                unsafe_allow_html=True,
            )
            if c2.button("Confirm duplicate", key=f"confirm_dup_{dup['id']}"):
                conn.execute(
                    "UPDATE receipts SET needs_review=0, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (dup["id"],),
                )
                conn.commit()
                st.rerun()
            if c3.button("Not a duplicate", key=f"reject_dup_{dup['id']}"):
                conn.execute(
                    "UPDATE receipts SET duplicate_of_receipt_id=NULL, needs_review=0, "
                    "match_status='unmatched', updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (dup["id"],),
                )
                conn.commit()
                st.rerun()

st.divider()
st.subheader("All Receipts")
st.caption(
    "Click the arrow on a row to expand it in place and see its full "
    "itemized breakdown - every line item, category, and price - plus "
    "Remove (soft-deletes it, excluding it from your spend without losing "
    "it) and Reprocess (re-runs OCR/parsing on just this one receipt)."
)

with db_setup.get_connection() as conn:
    all_receipts = conn.execute(
        "SELECT id, date, llm_merchant_name, llm_receipt_total, llm_processed, "
        "has_discrepancy, match_status, is_removed, image_path FROM receipts "
        "ORDER BY date DESC LIMIT 100"
    ).fetchall()

if not all_receipts:
    st.caption("No receipts uploaded yet.")
else:
    # A real table (st.dataframe) can't expand a single row's height to show
    # nested content - it's a fixed-height grid widget. Hand-rolled instead
    # with st.columns, using the SAME column ratios for the header and every
    # row so the columns still align like a table, with a real ▶/▼ button
    # per row that expands the itemization directly beneath that row.
    _COL_RATIOS = [1.3, 2.6, 1, 1, 1.2, 1.4, 0.6]
    header_cols = st.columns(_COL_RATIOS)
    for col, heading in zip(
        header_cols, ["Date", "Merchant", "Total", "Processed", "Discrepancy", "Match status", ""]
    ):
        col.markdown(f"**{heading}**")

    for r in all_receipts:
        row_cols = st.columns(_COL_RATIOS)
        row_cols[0].write(r["date"] or "—")
        row_cols[1].write((r["llm_merchant_name"] or "(not processed yet)") + (" (removed)" if r["is_removed"] else ""))
        row_cols[2].write(f"${r['llm_receipt_total']:,.2f}" if r["llm_receipt_total"] is not None else "—")
        row_cols[3].write("✅" if r["llm_processed"] else "—")
        row_cols[4].write("⚠️" if r["has_discrepancy"] else "—")
        row_cols[5].write(r["match_status"] or "—")

        expand_key = f"receipt_expanded_{r['id']}"
        is_expanded = st.session_state.get(expand_key, False)
        if row_cols[6].button("▼" if is_expanded else "▶", key=f"toggle_expand_{r['id']}"):
            st.session_state[expand_key] = not is_expanded
            st.rerun()

        if not is_expanded:
            continue

        with st.container(border=True):
            with db_setup.get_connection() as item_conn:
                items = item_conn.execute(
                    "SELECT item_name, category, price_final, quantity, verification_status "
                    "FROM receipt_items WHERE receipt_id = ? ORDER BY sort_order",
                    (r["id"],),
                ).fetchall()

            if not items:
                st.caption(
                    "No items parsed yet." if not r["llm_processed"] else "No items on this receipt."
                )
            else:
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                "Item": i["item_name"],
                                "Category": i["category"] or "(uncategorized)",
                                "Qty": i["quantity"],
                                "Price": i["price_final"],
                                "Status": i["verification_status"],
                            }
                            for i in items
                        ]
                    ),
                    hide_index=True,
                    width="stretch",
                    column_config={"Price": st.column_config.NumberColumn(format="$%.2f")},
                )

            ac1, ac2 = st.columns(2)
            if not r["is_removed"]:
                if ac1.button("Remove", key=f"remove_receipt_{r['id']}"):
                    receipt_watcher.remove_receipt(r["id"])
                    st.session_state["receipt_action_result"] = (
                        f"Removed the {r['date']} receipt from {r['llm_merchant_name'] or 'this merchant'}."
                    )
                    st.rerun()
                if r["llm_processed"] and ac2.button("Reprocess", key=f"reprocess_receipt_{r['id']}"):
                    receipt_watcher.reprocess_receipt(r["id"])
                    st.session_state["receipt_action_result"] = (
                        "Moved back to pending - click Categorize Now on Overview to reprocess it."
                    )
                    st.rerun()
            else:
                if ac1.button("Restore", key=f"restore_receipt_{r['id']}"):
                    with db_setup.get_connection() as restore_conn:
                        restore_conn.execute(
                            "UPDATE receipts SET is_removed = 0, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                            (r["id"],),
                        )
                        restore_conn.commit()
                    st.session_state["receipt_action_result"] = "Restored."
                    st.rerun()
