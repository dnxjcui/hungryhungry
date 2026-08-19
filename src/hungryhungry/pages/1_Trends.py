"""Daily spending trend. Single series (total spend/day), so no legend is
needed - one hue (blue) is enough per the dataviz skill's magnitude rule."""

import datetime as dt

import plotly.graph_objects as go
import streamlit as st

from hungryhungry import analytics

st.set_page_config(page_title="Trends - HungryHungry", layout="wide")
st.title("Trends")

range_label = st.radio("Range", ["30 days", "90 days", "365 days"], horizontal=True)
days = {"30 days": 30, "90 days": 90, "365 days": 365}[range_label]

end = dt.date.today()
start = end - dt.timedelta(days=days)
df = analytics.get_daily_spend(start, end)

if df.empty:
    st.info("No spend recorded in this range yet.")
else:
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=df["date"],
            y=df["amount"],
            mode="lines",
            line=dict(color="#2a78d6", width=2, shape="spline", smoothing=0.3),
            fill="tozeroy",
            fillcolor="rgba(42, 120, 214, 0.12)",
            hovertemplate="%{x|%b %d}<br>$%{y:,.2f}<extra></extra>",
        )
    )
    fig.update_layout(
        margin=dict(l=10, r=10, t=10, b=10),
        yaxis_title="Spend ($)",
        xaxis_title=None,
        hovermode="x unified",
        showlegend=False,
    )
    st.plotly_chart(fig)

    total = df["amount"].sum()
    avg = df["amount"].mean()
    c1, c2 = st.columns(2)
    c1.metric(f"Total ({range_label})", f"${total:,.2f}")
    c2.metric("Average per day with spend", f"${avg:,.2f}")

    with st.expander("Table view"):
        st.dataframe(
            df.rename(columns={"date": "Date", "amount": "Spend"}),
            hide_index=True,
            width="stretch",
            column_config={"Spend": st.column_config.NumberColumn(format="$%.2f")},
        )
