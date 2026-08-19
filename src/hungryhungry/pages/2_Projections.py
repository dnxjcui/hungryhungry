"""30-day net worth projection: linear regression over balance_history,
overlaid with config.py's hardcoded recurring income/expenses. Historical
and projected are the same metric (net worth) in two temporal regimes, so
they share one hue (blue) and are distinguished by line style (solid vs.
dashed), not a second competing color - per the dataviz skill's rule that
color follows the entity, not an arbitrary split."""

import streamlit as st

from hungryhungry import analytics, config

st.set_page_config(page_title="Projections - HungryHungry", layout="wide")
st.title("Projections")

days_ahead = st.slider("Days ahead", min_value=7, max_value=90, value=30, step=7)
df = analytics.get_projection(days_ahead=days_ahead)

if df.empty:
    st.info(
        "Not enough balance history yet to project - need at least two days "
        "of synced balances. Click **Sync Now** on Overview, then come back "
        "tomorrow (or after another sync) once there's a second data point."
    )
else:
    import plotly.graph_objects as go

    historical = df[~df["is_projected"]]
    projected = df[df["is_projected"]]

    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=historical["date"],
            y=historical["balance"],
            mode="lines",
            name="Actual",
            line=dict(color="#2a78d6", width=2),
            hovertemplate="%{x|%b %d}<br>$%{y:,.2f}<extra></extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=projected["date"],
            y=projected["balance"],
            mode="lines",
            name="Projected",
            line=dict(color="#2a78d6", width=2, dash="dash"),
            hovertemplate="%{x|%b %d}<br>$%{y:,.2f} (projected)<extra></extra>",
        )
    )
    fig.update_layout(
        margin=dict(l=10, r=10, t=10, b=10),
        yaxis_title="Net worth ($)",
        xaxis_title=None,
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
    )
    st.plotly_chart(fig)

    projected_end = projected.iloc[-1]["balance"]
    current = historical.iloc[-1]["balance"]
    st.metric(
        f"Projected net worth in {days_ahead} days",
        f"${projected_end:,.2f}",
        delta=f"${projected_end - current:,.2f}",
    )

    if not config.UPCOMING_INCOME and not config.UPCOMING_EXPENSES:
        st.caption(
            "This is a pure trend projection - fill in `UPCOMING_INCOME` / "
            "`UPCOMING_EXPENSES` in `src/hungryhungry/config.py` with real "
            "recurring amounts (e.g. paycheck, rent) to factor them in."
        )
