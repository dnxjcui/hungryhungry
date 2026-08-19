"""Spend by category. Categorical colors assigned in a fixed order (never
cycled/recomputed), folding anything past 8 categories into "Other" - per
the dataviz skill's categorical rule."""

import datetime as dt

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from streamlit_flow import elements as flow_elements
from streamlit_flow import state as flow_state
from streamlit_flow import streamlit_flow
from streamlit_flow.layouts import TreeLayout

from hungryhungry import analytics, categories
from hungryhungry.db import db_setup
from hungryhungry.process_llm import suggest_categories

st.set_page_config(page_title="Categorization - HungryHungry", layout="wide")
st.title("Categorization")

# Rendered here (top of script) rather than inline right before st.rerun() -
# a message shown immediately before st.rerun() is unreliable in Streamlit,
# the rerun can cut it off before the frontend displays it (same pattern as
# pages/5_Link_Bank.py's unlink flow).
if "category_toggle_result" in st.session_state:
    name, active, result = st.session_state.pop("category_toggle_result")
    if active:
        if result.get("already_active"):
            st.info(f'"{name}" was already active.')
        else:
            cascade_note = (
                f' and {result["cascaded_children"]} child categor{"y" if result["cascaded_children"] == 1 else "ies"}'
                if result.get("cascaded_children")
                else ""
            )
            st.success(
                f'Reactivated "{name}"{cascade_note} - reverted {result["reverted"]} row(s) back '
                f'({result["skipped"]} left as-is, recategorized again since it was deactivated).'
            )
    else:
        if result.get("already_inactive"):
            st.info(f'"{name}" was already inactive.')
        else:
            moved = result["transactions"] + result["receipt_items"] + result["merchant_category_rules"]
            cascade_note = (
                f' (and {result["cascaded_children"]} child categor{"y" if result["cascaded_children"] == 1 else "ies"})'
                if result.get("cascaded_children")
                else ""
            )
            st.success(
                f'Deactivated "{name}"{cascade_note} - reassigned {moved} row(s) to '
                f'"{result["reassigned_to"]}". Reactivating will move them back.'
            )
if "category_save_result" in st.session_state:
    merchants_changed, total_updated = st.session_state.pop("category_save_result")
    st.success(f"Updated {merchants_changed} merchant(s), {total_updated} transaction(s) total.")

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
st.caption(
    "Click a category node to toggle it. Deactivating a parent deactivates "
    "all of its children too; reactivating it brings back only the "
    "children it took down (one it had already deactivated on its own "
    "stays off). Deactivating reassigns current transactions/items to the "
    "immediate parent (or \"Other\" if top-level, or if the parent is also "
    "being deactivated in the same click). Nothing is ever deleted."
)

_ACTIVE_NODE_STYLE = {"backgroundColor": "#2a78d6", "color": "#ffffff", "border": "1px solid #2a78d6"}
_INACTIVE_NODE_STYLE = {"backgroundColor": "transparent", "color": "#888888", "border": "1px dashed #888888"}


def _build_category_flow_state() -> flow_state.StreamlitFlowState:
    tree = categories.get_category_tree(include_inactive=True)
    nodes = []
    edges = []
    for parent in tree:
        nodes.append(
            flow_elements.StreamlitFlowNode(
                id=str(parent["id"]),
                pos=(0, 0),
                data={"content": parent["name"]},
                source_position="bottom",
                target_position="top",
                selectable=True,
                style=dict(_ACTIVE_NODE_STYLE if parent["is_active"] else _INACTIVE_NODE_STYLE),
            )
        )
        for child in parent["children"]:
            nodes.append(
                flow_elements.StreamlitFlowNode(
                    id=str(child["id"]),
                    pos=(0, 0),
                    data={"content": child["name"]},
                    source_position="bottom",
                    target_position="top",
                    selectable=True,
                    style=dict(_ACTIVE_NODE_STYLE if child["is_active"] else _INACTIVE_NODE_STYLE),
                )
            )
            edges.append(
                flow_elements.StreamlitFlowEdge(
                    f"{parent['id']}-{child['id']}", str(parent["id"]), str(child["id"])
                )
            )
    return flow_state.StreamlitFlowState(nodes, edges)


if "category_flow_state" not in st.session_state:
    st.session_state["category_flow_state"] = _build_category_flow_state()

new_flow_state = streamlit_flow(
    "category_tree",
    st.session_state["category_flow_state"],
    layout=TreeLayout(direction="down", node_node_spacing=70),
    fit_view=True,
    get_node_on_click=True,
    height=420,
    # Matches the app's own dark theme background so this doesn't look like
    # a bolted-on widget in its own visual world; minimap/watermark stay off
    # (minimap defaults off already) to keep the chrome minimal.
    style={"backgroundColor": "#0e1117"},
    show_minimap=False,
    hide_watermark=True,
)
st.session_state["category_flow_state"] = new_flow_state

clicked_id = new_flow_state.selected_id
# Keyed on the state's own timestamp (bumped by the component on every
# interaction), not just the clicked id - re-clicking the SAME node twice in
# a row would otherwise be indistinguishable from "already handled this
# click" if selecting toggles the same id on and off.
if clicked_id and new_flow_state.timestamp != st.session_state.get("category_flow_last_ts"):
    st.session_state["category_flow_last_ts"] = new_flow_state.timestamp
    category_id = int(clicked_id)
    with db_setup.get_connection() as conn:
        row = conn.execute(
            "SELECT name, is_active FROM categories WHERE id = ?", (category_id,)
        ).fetchone()
    if row is not None:
        is_active = bool(row["is_active"])
        result = (
            categories.deactivate_category(category_id)
            if is_active
            else categories.reactivate_category(category_id)
        )
        st.session_state["category_toggle_result"] = (row["name"], not is_active, result)
        st.session_state["category_flow_state"] = _build_category_flow_state()
        st.rerun()

if "add_category_result" in st.session_state:
    added_name, error = st.session_state.pop("add_category_result")
    if error:
        st.warning(error)
    else:
        st.success(f'Added "{added_name}".')

st.write("")
c1, c2, c3 = st.columns([2, 2, 1])
with c1:
    new_category = st.text_input("New category name", placeholder="e.g. Food")
with c2:
    parent_options = ["(top-level)"] + [p["name"] for p in categories.get_category_tree()]
    parent_choice = st.selectbox("Parent (optional)", parent_options)
with c3:
    st.write("")
    st.write("")
    if st.button("Add Category", width="stretch") and new_category.strip():
        try:
            categories.add_category(
                new_category, parent_name=None if parent_choice == "(top-level)" else parent_choice
            )
            st.session_state["add_category_result"] = (new_category.strip(), None)
        except ValueError as exc:
            st.session_state["add_category_result"] = (new_category.strip(), str(exc))
        st.rerun()

if st.button("Suggest Categories with LLM"):
    with st.spinner("Analyzing your recent transactions..."):
        st.session_state["category_suggestions"] = suggest_categories()
    if not st.session_state["category_suggestions"]:
        st.caption("No suggestions - either not enough categorized history yet, or nothing stood out.")

if st.session_state.get("category_suggestions"):
    st.write(
        "Suggested categories, based on your actual transaction history. "
        "**Bold** ones are new top-level categories; the rest nest under an "
        "existing one you already have:"
    )
    sugg_cols = st.columns(min(len(st.session_state["category_suggestions"]), 4))
    for i, suggestion in enumerate(st.session_state["category_suggestions"]):
        with sugg_cols[i % len(sugg_cols)]:
            if suggestion["parent"]:
                st.caption(f"Nested under existing **{suggestion['parent']}**")
                button_label = suggestion["name"]
            else:
                button_label = suggestion["name"]
                if suggestion["children"]:
                    button_label += "\n\n" + ", ".join(suggestion["children"])
            if st.button(button_label, key=f"add_suggestion_{suggestion['name']}", width="stretch"):
                if suggestion["parent"]:
                    categories.add_category(suggestion["name"], parent_name=suggestion["parent"])
                else:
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
            st.session_state["category_save_result"] = (merchants_changed, total_updated)
            st.rerun()
