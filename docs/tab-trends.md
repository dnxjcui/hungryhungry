# Trends Tab

## What it shows

Historical spending and net worth trends over time, visualized as area charts.

### Daily Spend chart

An area chart showing total daily spend for the selected period. Spend excludes
internal transfers, credit card payments, and inactive accounts (via
`_SPEND_FILTER_SQL` in `analytics.py`). Includes unmatched receipt items as
additional spend (cash purchases not tied to a bank transaction).

### Net Worth chart

Total balance (net worth) across all active accounts per day, with credit/loan
balances sign-flipped. Data comes from `balance_history` table, which is
populated on each Plaid sync.

### Period selector

Buttons for 30, 60, and 90 day views. Changes the date range for both charts.

## Data flow

1. `analytics.get_daily_spend(start, end)` queries `active_transactions` for
   debit transactions (amount > 0), filtered by `_SPEND_FILTER_SQL`, grouped
   by date
2. Unmatched receipt items (cash purchases) are added as separate spend
3. `analytics.get_balance_history(days)` queries `balance_history` joined with
   `accounts`, summing per-day with credit/loan sign flip

## API endpoints

| Method | Path | Handler |
|--------|------|---------|
| GET | `/api/analytics/daily-spend?start=&end=` | `analytics.get_daily_spend()` |
| GET | `/api/analytics/balance-history?days=` | `analytics.get_balance_history()` |

## Frontend components

- `TrendsPage.tsx` — page layout, period selector, Recharts AreaChart
- `SpendChart.tsx` — daily spend chart (if split out)
