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

c1, c2 = st.columns([2, 1])
with c1:
    new_category = st.text_input("Add a category", placeholder="e.g. Food", label_visibility="collapsed")
with c2:
    if st.button("Add Category", width="stretch") and new_category.strip():
        try:
            categories.add_custom_category(new_category)
            st.success(f'Added "{new_category.strip()}". It will be used on the next Categorize Now run.')
            st.rerun()
        except ValueError as exc:
            st.warning(str(exc))

custom = categories.list_custom_categories()
if custom:
    st.caption("Your custom categories:")
    for cat in custom:
        cc1, cc2 = st.columns([5, 1])
        cc1.write(cat["name"])
        if cc2.button("Remove", key=f"remove_cat_{cat['id']}"):
            categories.remove_custom_category(cat["id"])
            st.rerun()

if st.button("Suggest Categories with LLM"):
    with st.spinner("Analyzing your recent transactions..."):
        suggestions = suggest_categories()
    if not suggestions:
        st.caption("No suggestions - either not enough categorized history yet, or nothing stood out.")
    else:
        st.session_state["category_suggestions"] = suggestions

if st.session_state.get("category_suggestions"):
    st.write("Suggested categories, based on your actual transaction history:")
    for suggestion in st.session_state["category_suggestions"]:
        sc1, sc2 = st.columns([5, 1])
        sc1.write(suggestion)
        if sc2.button("Add", key=f"add_suggestion_{suggestion}"):
            categories.add_custom_category(suggestion)
            st.session_state["category_suggestions"].remove(suggestion)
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
        if st.button("Save Category Changes", type="primary"):
            changed = 0
            original_by_id = dict(zip(browse_df["ID"], browse_df["Category"]))
            for _, row in edited.iterrows():
                if row["Category"] != original_by_id.get(row["ID"]):
                    categories.set_transaction_category(int(row["ID"]), row["Category"])
                    changed += 1
            st.success(f"Updated {changed} transaction(s).")
            st.rerun()
