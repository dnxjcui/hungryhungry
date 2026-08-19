# Plaid Setup

## API keys

Created a Plaid Development-environment API key (client ID + secret) and put
them in `.env` as `PLAID_CLIENT_ID` / `PLAID_SECRET` (`PLAID_ENV=development`).
Only read-only products are requested: Transactions (checking/savings/credit)
and Investments (brokerage balances). Auth is deliberately not requested —
never add it, or Payment Initiation / Transfer, without explicit user
sign-off (see CLAUDE.md rule 1).

## One-time OAuth setup (required before linking OAuth banks like Chase/BofA)

Most large US banks route Plaid Link through OAuth: the browser tab
redirects to the bank's own login page, then back. That requires:

1. **A registered redirect URI.** In the
   [Plaid Dashboard](https://dashboard.plaid.com/) under Team Settings > API
   > Allowed redirect URIs, add exactly: `https://localhost:8765/link`
   (must match `config.PLAID_REDIRECT_URI` exactly, no trailing slash).
   Without this, `create_link_token` fails with
   `"OAuth redirect URI must be configured in the developer dashboard"` -
   confirmed on this machine, this is a real one-time step only the account
   owner can do.
2. **HTTPS for the redirect target.** Plaid rejects `http://` redirect URIs
   even for localhost (`"redirect_uri must use HTTPS"` - also confirmed).
   A self-signed cert for the Plaid Link helper server was generated once via:
   ```
   mkdir -p data/certs
   MSYS_NO_PATHCONV=1 openssl req -x509 -newkey rsa:2048 -nodes \
     -keyout data/certs/localhost-key.pem \
     -out data/certs/localhost-cert.pem \
     -days 825 -subj "/CN=localhost" \
     -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"
   ```
   (`data/` is gitignored - each machine running this needs its own cert,
   regenerated with the command above if missing.)
   `scripts/run_dev_servers.sh` passes this cert to uvicorn automatically.
3. **Trust the cert in your browser once.** Since it's self-signed, the
   first visit to `https://localhost:8765` will show a security warning -
   click through it ("Advanced > Proceed to localhost"). Doing this once at
   `https://localhost:8765/docs` before using Link avoids hitting the
   warning mid-OAuth-flow.

## Running the Link flow (any institution)

Not limited to a fixed bank list — any institution Plaid Link supports can be
linked. The access token's `.env` var name is derived automatically from the
institution name (see `config.env_var_for_institution`), e.g. "Bank of
America" → `PLAID_ACCESS_TOKEN_BANK_OF_AMERICA`.

1. Start both local dev servers: `bash scripts/run_dev_servers.sh` (starts
   the Plaid Link helper on https://localhost:8765 and the Streamlit
   dashboard on http://localhost:8501; Ctrl+C stops both).
2. Open http://localhost:8501, go to **Link Bank** in the sidebar.
3. Type the institution name, pick the account type (bank vs.
   brokerage/investments — determines which Plaid product is requested),
   and click **"Open Plaid Link in a new tab"**.
4. A real browser tab opens (`https://localhost:8765/link?...`) — click
   "Open Plaid Link" there, then complete the real login. This has to be a
   real top-level tab, not an embedded widget: OAuth banks redirect the
   whole tab to their own login page and back, which a sandboxed iframe
   silently blocks (this was the original "stuck on loading" bug — see
   `docs/decisions.md`).
5. On success the token is written to `.env` and a `plaid_items` row is
   inserted automatically; the tab shows "Linked!".
6. **Restart Streamlit** afterward so `config.py` picks up the newly written
   `.env` var (it's only read at process start) — repeat steps 2-6 for each
   additional institution.

## Troubleshooting

- **Stuck on a loading spinner after picking a bank**: almost always means
  Link is running inside an iframe instead of a real tab (see step 4 above),
  or the redirect URI isn't registered / isn't HTTPS (see "One-time OAuth
  setup" above — Plaid returns a clear `INVALID_FIELD` error in that case,
  visible in the `/link` page's status text and in the uvicorn server log).
- **`redirect_uri must use HTTPS`**: the self-signed cert wasn't found or
  `run_dev_servers.sh` didn't pick it up — confirm `data/certs/localhost-*.pem`
  exist (regenerate per "One-time OAuth setup" above if not).
- **`OAuth redirect URI must be configured in the developer dashboard`**:
  `https://localhost:8765/link` hasn't been added to the Plaid Dashboard's
  Allowed redirect URIs yet (step 1 above).
- **Browser security warning on `https://localhost:8765`**: expected, it's a
  self-signed cert for local dev only — click through it once.
- **`ITEM_LOGIN_REQUIRED`**: re-run the Link flow for that institution in
  Plaid's "update mode" to re-authenticate (not yet automated).
