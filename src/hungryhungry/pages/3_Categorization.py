"""Spend by category. Categorical colors assigned in a fixed order (never
cycled/recomputed), folding anything past 8 categories into "Other" - per
the dataviz skill's categorical rule."""

import datetime as dt

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from hungryhungry import analytics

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
