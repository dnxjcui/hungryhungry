# Link Bank Tab

## What it shows

Management of linked financial institutions via Plaid.

### Add Account buttons

Two buttons at the top:
- **Add Bank Account**: opens Plaid Link for checking/savings accounts
  (products: transactions, auth)
- **Add Investment Account**: opens Plaid Link for brokerage accounts
  (products: transactions)

Both use pywebview's JS API bridge (`window.pywebview.api.open_link_window()`)
to open Plaid Link in a separate native window. This is required because Plaid
Link redirects the top-level window to OAuth bank login pages, which needs a
real browser window (not an iframe).

### Linked Institutions table

Lists all linked institutions with:
- Institution name
- Number of active accounts
- Access token environment variable name
- Last sync timestamp

### Unlink (with confirmation)

Each institution has an "Unlink" button. Clicking shows a confirmation dialog
before proceeding. Unlinking:
1. Calls Plaid's `/item/remove` to revoke the access token
2. Deactivates the `plaid_items` row (sets `is_active=0`)
3. Deactivates all associated accounts

**IMPORTANT**: Plaid Development has a cumulative 10-connection limit that does
NOT reset when connections are removed. Never unlink without explicit user
confirmation.

### Plaid Portal link

A link to Plaid's user portal where the user can manage their connected
accounts directly.

## API endpoints

| Method | Path | Handler |
|--------|------|---------|
| GET | `/api/institutions` | `institutions.list_linked_institutions()` |
| POST | `/api/institutions/{id}/unlink` | `institutions.unlink_institution()` |
| POST | `/api/plaid/create-link-token` | Creates a Plaid Link token |
| POST | `/api/plaid/exchange-public-token` | Exchanges public token for access token |
| GET | `/api/plaid/link?kind=bank` | Serves the Plaid Link HTML page |

## Frontend components

- `LinkBankPage.tsx` — page layout, add buttons, institutions table
