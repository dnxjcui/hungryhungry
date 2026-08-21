# Projections Tab

## What it shows

A forward-looking net worth projection combining historical trend with known
recurring income/expenses.

### Projection chart

A Recharts ComposedChart showing:
- **Solid area**: historical net worth (last 90 days from `balance_history`)
- **Dashed line**: projected net worth for the next 30 days
- **"Today" reference line**: vertical line at the current date

### How projections work

1. Linear regression on the last 90 days of net worth history
2. The regression line is extended 30 days forward
3. Known recurring income/expenses from `config.py` (`UPCOMING_INCOME`,
   `UPCOMING_EXPENSES`) are overlaid cumulatively on the regression line
   on their respective day-of-month

Each entry in `UPCOMING_INCOME`/`UPCOMING_EXPENSES` is a tuple of
`(label, amount, day_of_month)` where positive = income.

## API endpoints

| Method | Path | Handler |
|--------|------|---------|
| GET | `/api/analytics/projection?days_ahead=30` | `analytics.get_projection()` |

## Frontend components

- `ProjectionsPage.tsx` — page layout, Recharts ComposedChart
- `ProjectionChart.tsx` — the actual chart with area + dashed line + reference
