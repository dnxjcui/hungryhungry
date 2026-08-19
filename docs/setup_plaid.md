# Plaid Setup

## API keys

Created a Plaid Development-environment API key (client ID + secret) and put
them in `.env` as `PLAID_CLIENT_ID` / `PLAID_SECRET` (`PLAID_ENV=development`).
Only read-only products are requested: Transactions (checking/savings/credit)
and Investments (brokerage balances). Auth is deliberately not requested —
never add it, or Payment Initiation / Transfer, without explicit user
sign-off (see CLAUDE.md rule 1).

## Running the Link flow (any institution)

Not limited to a fixed bank list — any institution Plaid Link supports can be
linked. The access token's `.env` var name is derived automatically from the
institution name (see `config.env_var_for_institution`), e.g. "Bank of
America" → `PLAID_ACCESS_TOKEN_BANK_OF_AMERICA`.

1. Start both local dev servers: `bash scripts/run_dev_servers.sh` (starts
   the Plaid Link helper on :8765 and the Streamlit dashboard on :8501;
   Ctrl+C stops both).
2. Open http://localhost:8501, go to **Link Bank** in the sidebar.
3. Type the institution name, pick the account type (bank vs.
   brokerage/investments — determines which Plaid product is requested),
   and click "Open Plaid Link for ...".
4. Complete the real login in Plaid's hosted Link widget — this is the one
   step only the account owner can do.
5. On success the token is written to `.env` and a `plaid_items` row is
   inserted automatically.
6. **Restart Streamlit** afterward so `config.py` picks up the newly written
   `.env` var (it's only read at process start) — repeat steps 2-6 for each
   additional institution.

## Troubleshooting

- **CORS errors / the Link button silently does nothing**: the Plaid Link
  helper (`plaid_link_server.py`) only allows requests from
  `http://localhost:8501` — if the dashboard is somehow running on a
  different port, `create_link_token`/`exchange_public_token` calls will be
  blocked by the browser. Check the browser console for the actual error;
  the page's status text also surfaces fetch/HTTP failures directly.
- **`ITEM_LOGIN_REQUIRED`**: re-run the Link flow for that institution in
  Plaid's "update mode" to re-authenticate (not yet automated).
