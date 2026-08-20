"""Upload receipts manually, and review anything the batch pipeline flagged:
per-item price discrepancies (dual-pass OCR disagreed) and ambiguous
receipt<->transaction matches (matching.py couldn't auto-link confidently).

Manual upload here is separate from the HFS/Tailscale phone-upload path
(docs/setup_hfs_tailscale.md) - both just insert a receipts row for the
batch to pick up; this one saves you needing HFS set up at all to test the
OCR/discrepancy pipeline.
"""

import datetime as dt
import html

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
    "Click the arrow to expand a receipt in place and see its full "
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
    # Real table alignment via CSS grid (not a literal <table>, which
    # doesn't play nicely with <details>/<summary> for a per-row expand),
    # rendered as static HTML matching the app's own dark theme rather than
    # a third-party widget with its own default look. The expand affordance
    # is a native <details>/<summary> element - a built-in browser feature,
    # not a JS component - so it's genuinely part of the static page.
    # Styles are injected once here; later st.markdown() calls for each
    # receipt are independent top-level HTML fragments (Streamlit renders
    # each markdown call as its own DOM node, so a wrapping <div> can't
    # span multiple calls), but the class selectors below apply page-wide
    # regardless, so no wrapper is needed.
    _GRID = "1.3fr 2.6fr 1fr 1fr 1.2fr 1.4fr 0.6fr"
    st.markdown(
        f"""<style>
.hh-row {{
    display: grid;
    grid-template-columns: {_GRID};
    gap: 0.6rem;
    align-items: center;
    padding: 0.55rem 0.75rem;
}}
.hh-header {{
    font-weight: 600;
    color: #9098a8;
    text-transform: uppercase;
    font-size: 0.72rem;
    letter-spacing: 0.03em;
    border-bottom: 1px solid #363945;
}}
details.hh-receipt {{ border-bottom: 1px solid #262730; }}
details.hh-receipt summary {{ list-style: none; cursor: pointer; }}
details.hh-receipt summary::-webkit-details-marker {{ display: none; }}
details.hh-receipt summary .hh-row:hover {{ background: #161b22; }}
.hh-arrow {{ display: inline-block; color: #9098a8; transition: transform 0.15s ease; }}
details.hh-receipt[open] .hh-arrow {{ transform: rotate(90deg); }}
.hh-removed {{ color: #e34948; font-size: 0.75rem; }}
.hh-items {{ padding: 0 0.75rem 0.6rem 2rem; }}
.hh-item-row {{
    display: grid;
    grid-template-columns: 3fr 1.3fr 0.6fr 0.9fr 1.2fr;
    gap: 0.6rem;
    padding: 0.3rem 0;
    font-size: 0.85rem;
    color: #d0d4dc;
    border-bottom: 1px solid #1c2027;
}}
.hh-item-header {{ color: #9098a8; font-size: 0.7rem; text-transform: uppercase; }}
.hh-empty {{ color: #6a7180; font-size: 0.85rem; padding: 0.4rem 0; }}
</style>
<div class="hh-row hh-header">
  <span>Date</span><span>Merchant</span><span>Total</span><span>Processed</span>
  <span>Discrepancy</span><span>Match status</span><span></span>
</div>""",
        unsafe_allow_html=True,
    )

    _ITEM_HEADER_HTML = (
        '<div class="hh-item-row hh-item-header">'
        + "".join(f"<span>{c}</span>" for c in ["Item", "Category", "Qty", "Price", "Status"])
        + "</div>"
    )

    def _item_row_html(item) -> str:
        price = f"${item['price_final']:,.2f}" if item["price_final"] is not None else "—"
        cells = [
            item["item_name"],
            item["category"] or "(uncategorized)",
            str(item["quantity"]),
            price,
            item["verification_status"] or "",
        ]
        spans = "".join(f"<span>{html.escape(str(c))}</span>" for c in cells)
        return f'<div class="hh-item-row">{spans}</div>'

    for r in all_receipts:
        with db_setup.get_connection() as item_conn:
            items = item_conn.execute(
                "SELECT item_name, category, price_final, quantity, verification_status "
                "FROM receipt_items WHERE receipt_id = ? ORDER BY sort_order",
                (r["id"],),
            ).fetchall()

        if items:
            items_html = _ITEM_HEADER_HTML + "".join(_item_row_html(i) for i in items)
        else:
            empty_text = "No items parsed yet." if not r["llm_processed"] else "No items on this receipt."
            items_html = f'<div class="hh-empty">{html.escape(empty_text)}</div>'

        merchant = html.escape(r["llm_merchant_name"] or "(not processed yet)")
        removed_html = ' <span class="hh-removed">(removed)</span>' if r["is_removed"] else ""
        total_text = f"${r['llm_receipt_total']:,.2f}" if r["llm_receipt_total"] is not None else "—"

        st.markdown(
            f"""<details class="hh-receipt">
  <summary>
    <div class="hh-row">
      <span>{html.escape(r['date'] or '—')}</span>
      <span>{merchant}{removed_html}</span>
      <span>{html.escape(total_text)}</span>
      <span>{"✅" if r['llm_processed'] else "—"}</span>
      <span>{"⚠️" if r['has_discrepancy'] else "—"}</span>
      <span>{html.escape(r['match_status'] or '—')}</span>
      <span class="hh-arrow">▶</span>
    </div>
  </summary>
  <div class="hh-items">{items_html}</div>
</details>""",
            unsafe_allow_html=True,
        )

        ac1, ac2, _ac3 = st.columns([1, 1, 5])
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
