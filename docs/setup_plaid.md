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
2. **HTTPS for the redirect target, trusted (no warnings).** Plaid rejects
   `http://` redirect URIs even for localhost (`"redirect_uri must use
   HTTPS"` - confirmed), and a plain self-signed cert triggers a "Not
   secure" browser/webview warning. Using
   [mkcert](https://github.com/FiloSottile/mkcert) instead avoids the
   warning entirely by installing a local CA into the OS trust store, then
   issuing a cert signed by it:
   ```
   # one-time: download mkcert (already done on this machine, via gh release download)
   # then install its local CA into the trust store - INTERACTIVE, must be run
   # by a real logged-in user, not from an automated/non-interactive shell:
   mkcert -install
   ```
   `mkcert -install` pops up a Windows confirmation dialog ("Do you want to
   install this certificate?") - this is a genuine OS security gate around
   installing a trusted root CA, and cannot be scripted or clicked through
   non-interactively. **This is the one manual step required.**
   Then generate the localhost cert (already done on this machine):
   ```
   mkdir -p data/certs
   mkcert -cert-file data/certs/localhost-cert.pem \
          -key-file data/certs/localhost-key.pem \
          localhost 127.0.0.1
   ```
   (`data/` is gitignored - each machine running this needs its own
   `mkcert -install` + cert generation.) `scripts/run_dev_servers.sh` and
   `native_app.py` both pass this cert to uvicorn automatically.
3. **Until `mkcert -install` is done**, the cert is signed by an untrusted
   CA and Link windows will show a certificate error instead of the real
   page (confirmed: no request reaches the server log when this happens -
   it's blocked client-side before the HTTP layer). After running
   `mkcert -install` once, no warning appears anywhere, ever, for any
   `https://localhost:*` page this app serves.

## Running the Link flow (any institution)

Not limited to a fixed bank list — any institution Plaid Link supports can be
linked. The access token's `.env` var name is derived automatically from the
institution name (see `config.env_var_for_institution`), e.g. "Bank of
America" → `PLAID_ACCESS_TOKEN_BANK_OF_AMERICA`.

1. Run `python scripts/launch_app.py` (from the `hungryhungry` conda env) —
   this is the primary way to run HungryHungry. It starts both backend
   servers itself and opens the dashboard in a single native window; no
   manual server-juggling, no browser tabs for the main app.
2. In that window, go to **Add an Account** in the sidebar and click **"Add
   a Bank Account"** or **"Add an Investment Account"** — no institution
   name to type; that choice only determines which Plaid product
   (`transactions` vs. `investments`) gets requested, since Plaid's API
   requires that upfront and a checking-account bank and a pure brokerage
   like Fidelity don't share one.
3. A second native window opens (`native_app.py`'s IPC poll loop reacts to
   the button click - see `ipc.py`) showing Plaid's own institution search.
   Pick the real institution there and complete the real login — this has
   to be a genuine top-level window, not an embedded widget: OAuth banks
   redirect the whole window to their own login page and back, which a
   sandboxed iframe silently blocks (the original "stuck on loading" bug —
   see `docs/decisions.md`).
4. On success, the real institution name (from Plaid Link's own metadata,
   not anything typed) is used to derive the `.env` var, the token is
   written there, and a `plaid_items` row is inserted automatically; the
   window shows "Linked!".
5. **Restart the app** afterward so `config.py` picks up the newly written
   `.env` var (it's only read at process start) — repeat steps 2-5 for each
   additional institution.

(`scripts/run_dev_servers.sh` still exists for headless/browser-based
testing without the native shell, e.g. while iterating on backend code, but
`launch_app.py` is the documented way to actually use the app.)

## Troubleshooting

- **Certificate error instead of the real Link page**: `mkcert -install`
  hasn't been run yet (or wasn't completed) — see "One-time OAuth setup"
  above. Confirmed on this machine: when the cert is untrusted, no request
  reaches the server log at all (blocked client-side before the HTTP layer).
- **Stuck on a loading spinner after picking a bank**: means Link ended up
  in an iframe instead of a real window somehow, or the redirect URI isn't
  registered (Plaid returns a clear `INVALID_FIELD` error in that case,
  visible in the Link window's status text and in the uvicorn server log).
- **`OAuth redirect URI must be configured in the developer dashboard`**:
  `https://localhost:8765/link` hasn't been added to the Plaid Dashboard's
  Allowed redirect URIs yet (step 1 of "One-time OAuth setup").
- **`ITEM_LOGIN_REQUIRED`**: re-run the Link flow for that institution in
  Plaid's "update mode" to re-authenticate (not yet automated).
