# Plaid Setup

_Status: placeholder — to be completed in Phase 2 (Plaid integration) once the
Link flow is built and tested against real accounts._

## Planned outline

- Creating a Plaid Development-environment API key (client ID + secret).
- Only read-only products are requested: Transactions, Auth, Balance. Never
  add Payment Initiation / Transfer without explicit user sign-off.
- Running the Link flow once per institution (BofA, Chase, Fidelity) via the
  "Link Bank" dashboard page — what to expect, where the resulting access
  token gets written (`.env`), and the "restart Streamlit to pick up a newly
  linked institution" caveat.
- Re-authenticating an institution if Plaid returns `ITEM_LOGIN_REQUIRED`
  (Link's "update mode").
- Development-tier item limits, if relevant with three institutions linked.
