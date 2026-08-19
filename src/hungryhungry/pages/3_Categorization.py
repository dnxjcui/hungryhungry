"""Spend by category. Categorical colors assigned in a fixed order (never
cycled/recomputed), folding anything past 8 categories into "Other" - per
the dataviz skill's categorical rule."""

import datetime as dt

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from hungryhungry import analytics, categories
from hungryhungry.db import db_setup
from hungryhungry.process_llm import suggest_categories

st.set_page_config(page_title="Categorization - HungryHungry", layout="wide")
st.title("Categorization")

# Fixed hue order - see dataviz skill references/palette.md. Never cycle or
# reassign based on rank; a category always gets the same slot.
_CATEGORY_COLORS = [
    "#2a78d6",  # blue
    "#eb6834",  # orange
    "#1baf7a",  # aqua
    "#eda100",  # yellow
    "#e87ba4",  # magenta
    "#008300",  # green
    "#4a3aa7",  # violet
    "#e34948",  # red
]
_MAX_SLICES = len(_CATEGORY_COLORS)

range_label = st.radio("Range", ["This month", "30 days", "90 days", "365 days"], horizontal=True)
end = dt.date.today()
start = (
    end.replace(day=1)
    if range_label == "This month"
    else end - dt.timedelta(days={"30 days": 30, "90 days": 90, "365 days": 365}[range_label])
)

df = analytics.get_category_breakdown(start, end)

if df.empty:
    st.info("No categorized spend in this range yet.")
else:
    if len(df) > _MAX_SLICES:
        head = df.iloc[: _MAX_SLICES - 1]
        other_total = df.iloc[_MAX_SLICES - 1 :]["amount"].sum()
        df = pd.concat(
            [head, pd.DataFrame([{"category": "Other", "amount": other_total}])],
            ignore_index=True,
        )

    fig = go.Figure(
        data=[
            go.Pie(
                labels=df["category"],
                values=df["amount"],
                marker=dict(colors=_CATEGORY_COLORS[: len(df)]),
                hovertemplate="%{label}<br>$%{value:,.2f} (%{percent})<extra></extra>",
                textinfo="label+percent",
                textposition="outside",
            )
        ]
    )
    fig.update_layout(margin=dict(l=10, r=10, t=10, b=10), showlegend=True)
    st.plotly_chart(fig)

    st.metric("Total", f"${df['amount'].sum():,.2f}")

    with st.expander("Table view"):
        st.dataframe(
            df.rename(columns={"category": "Category", "amount": "Spend"}),
            hide_index=True,
            width="stretch",
            column_config={"Spend": st.column_config.NumberColumn(format="$%.2f")},
        )

st.divider()
st.subheader("Manage Categories")

tree = categories.get_category_tree()
st.write("**Current categories:**")
for parent in tree:
    pc1, pc2 = st.columns([5, 1])
    if parent["children"]:
        pc1.markdown(f"**{parent['name']}**  \n<small>{', '.join(parent['children'])}</small>", unsafe_allow_html=True)
    else:
        pc1.markdown(f"**{parent['name']}**")
    if pc2.button("Remove", key=f"remove_cat_{parent['id']}"):
        categories.remove_category(parent["id"])
        st.rerun()

st.write("")
c1, c2, c3 = st.columns([2, 2, 1])
with c1:
    new_category = st.text_input("New category name", placeholder="e.g. Food")
with c2:
    parent_options = ["(top-level)"] + [p["name"] for p in tree]
    parent_choice = st.selectbox("Parent (optional)", parent_options)
with c3:
    st.write("")
    st.write("")
    if st.button("Add Category", width="stretch") and new_category.strip():
        try:
            categories.add_category(
                new_category, parent_name=None if parent_choice == "(top-level)" else parent_choice
            )
            st.success(f'Added "{new_category.strip()}".')
            st.rerun()
        except ValueError as exc:
            st.warning(str(exc))

if st.button("Suggest Categories with LLM"):
    with st.spinner("Analyzing your recent transactions..."):
        st.session_state["category_suggestions"] = suggest_categories()
    if not st.session_state["category_suggestions"]:
        st.caption("No suggestions - either not enough categorized history yet, or nothing stood out.")

if st.session_state.get("category_suggestions"):
    st.write("Suggested categories, based on your actual transaction history:")
    sugg_cols = st.columns(min(len(st.session_state["category_suggestions"]), 4))
    for i, suggestion in enumerate(st.session_state["category_suggestions"]):
        with sugg_cols[i % len(sugg_cols)]:
            label = suggestion["name"]
            if suggestion["children"]:
                label += "\n\n" + ", ".join(suggestion["children"])
            if st.button(label, key=f"add_suggestion_{suggestion['name']}", width="stretch"):
                categories.add_category_with_children(suggestion["name"], suggestion["children"])
                st.session_state["category_suggestions"] = [
                    s for s in st.session_state["category_suggestions"] if s["name"] != suggestion["name"]
                ]
                st.rerun()

st.divider()
st.subheader("Browse & Edit Transactions")

browse_category = st.selectbox(
    "Category", ["All"] + categories.get_all_category_names() + [analytics.UNCATEGORIZED]
)
with db_setup.get_connection() as conn:
    if browse_category == "All":
        rows = conn.execute(
            "SELECT id, date, raw_name, llm_normalized_merchant, amount, llm_category "
            "FROM active_transactions WHERE amount > 0 ORDER BY date DESC LIMIT 200"
        ).fetchall()
    elif browse_category == analytics.UNCATEGORIZED:
        rows = conn.execute(
            "SELECT id, date, raw_name, llm_normalized_merchant, amount, llm_category "
            "FROM active_transactions WHERE amount > 0 AND llm_category IS NULL "
            "ORDER BY date DESC LIMIT 200"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT id, date, raw_name, llm_normalized_merchant, amount, llm_category "
            "FROM active_transactions WHERE amount > 0 AND llm_category = ? "
            "ORDER BY date DESC LIMIT 200",
            (browse_category,),
        ).fetchall()

if not rows:
    st.caption("No transactions in this category.")
else:
    browse_df = pd.DataFrame(
        [
            {
                "ID": r["id"],
                "Date": r["date"],
                "Merchant": r["llm_normalized_merchant"] or r["raw_name"],
                "Amount": r["amount"],
                "Category": r["llm_category"] or analytics.UNCATEGORIZED,
            }
            for r in rows
        ]
    )
    edit_mode = st.toggle("Edit categories")

    if not edit_mode:
        st.dataframe(
            browse_df.drop(columns=["ID"]),
            hide_index=True,
            width="stretch",
            column_config={"Amount": st.column_config.NumberColumn(format="$%.2f")},
        )
    else:
        edited = st.data_editor(
            browse_df,
            hide_index=True,
            width="stretch",
            disabled=["ID", "Date", "Merchant", "Amount"],
            column_config={
                "ID": None,  # hidden but kept in the dataframe for the save step below
                "Amount": st.column_config.NumberColumn(format="$%.2f"),
                "Category": st.column_config.SelectboxColumn(
                    options=categories.get_all_category_names()
                ),
            },
            key="category_editor",
        )
        st.caption(
            "Saving applies to every transaction from that merchant - past "
            "AND future (future transactions will use this category "
            "automatically, without waiting on the LLM)."
        )
        if st.button("Save Category Changes", type="primary"):
            original_by_id = dict(zip(browse_df["ID"], browse_df["Category"]))
            merchants_changed = 0
            total_updated = 0
            seen_merchants = set()
            for _, row in edited.iterrows():
                if row["Category"] == original_by_id.get(row["ID"]) or row["Merchant"] in seen_merchants:
                    continue
                seen_merchants.add(row["Merchant"])
                total_updated += categories.set_merchant_category(row["Merchant"], row["Category"])
                merchants_changed += 1
            st.success(
                f"Updated {merchants_changed} merchant(s), {total_updated} transaction(s) total."
            )
            st.rerun()
