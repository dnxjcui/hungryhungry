# CLAUDE.md

Guidance for Claude Code when working in this repository.

## Project

HungryHungry is a fully local, privacy-first personal finance dashboard. It pulls
read-only bank/investment data via Plaid, OCRs physical receipts, categorizes
everything with a locally-hosted LLM (via Ollama), and displays it all through a
React frontend served by FastAPI inside a pywebview native window. Everything
runs on the user's own Windows laptop; nothing is sent to a cloud service except
the Plaid API calls themselves.

Full design: [docs/architecture.md](docs/architecture.md). Original plan:
`C:\Users\dnxjc\.claude\plans\here-are-some-notes-joyful-panda.md`.
Migration plan: `C:\Users\dnxjc\.claude\plans\i-want-you-to-precious-wigderson.md`.

## Standing rules (non-negotiable)

These apply to every session working in this repo, not just the initial build.

1. **Ask before deciding.** For any uncertain or unspecified design/implementation
   decision — even a small one — stop and use the `AskUserQuestion` tool, then wait
   for the actual answer. Do not guess, do not pick "the obvious choice" and move on.
   If a decision has already been recorded in `docs/decisions.md` or the plan file,
   follow that instead of re-asking.

   **Every time the user asks a question — including UI/UX feedback or a
   critique of something already built, not just an open build-order
   question — respond with `AskUserQuestion` laying out the concrete options
   and defer to their choice.** This applies even when a reasonable-seeming
   default exists; multiple rebuilds of the same page from guessed intent
   are expensive and have repeatedly missed what was actually wanted. Do not
   also implement anything in that same turn — the tool call itself pauses
   the work; wait for the real answer before touching code.



2. **Never delete without asking.** Never remove or overwrite files without the
   user's explicit confirmation first. This includes (not limited to): `rm -rf`,
   `git clean`, `git reset --hard`, `git checkout -- <path>`, `DROP TABLE`, an
   unfiltered SQL `DELETE`, or deleting/moving anything out of the HFS receipt
   upload folder. When in doubt, prefer a reversible action (rename, move aside,
   stash) and ask.

   **This extends to real linked-account state, not just files.** `.env`
   access tokens and `plaid_items`/`accounts` rows represent live,
   irreplaceable third-party credentials — a wrong write can silently break
   a working connection with no way to undo it (confirmed the hard way: an
   `unlink_institution()` call clobbered a *different*, still-active row's
   `.env` token because both shared one env var name — see
   `docs/decisions.md`). Before running ANY script that touches `.env`, the
   real database, or calls a Plaid write endpoint (`exchange_public_token`,
   `/item/remove`, etc.) against the user's actual linked data: show the
   **exact** code/command about to run and get explicit confirmation on
   that specific action — describing the intent and getting a "yes" is not
   enough, since a bug in the intended action can still cause unintended
   damage. Prefer read-only inspection first (query and print, don't
   mutate) so the user can see the actual state before anything changes.

3. **Commit liberally.** Use git often — after each meaningful working increment,
   not just at the end of a session. Clear, specific commit messages. Never
   `--amend` published commits, never force-push without being asked.

## Sensitive data

`.env`, `data/finance.db`, and everything under `data/receipts/` contain real
financial data and must never be committed. Double-check `git status` before
staging anything broad (`git add -A`/`.`); if a diff or new file looks like it
might contain a token, account number, or receipt image, stop and check before
adding it.

## Conventions

- **Environment:** conda (miniforge3), not venv. `environment.yml` at repo root.
  Scripts and scheduled tasks must reference the conda env's `python.exe` by full
  path (e.g. `%USERPROFILE%\miniforge3\envs\hungryhungry\python.exe`) — they do
  not run inside an activated shell.
- **DB access:** always go through `db_setup.get_connection()`
  (`src/hungryhungry/db/db_setup.py`) — don't call `sqlite3.connect()` directly
  elsewhere. It sets WAL mode, foreign keys, and busy_timeout consistently.
- **Amount sign convention:** matches Plaid's — positive `amount` = money out
  (a debit/expense), negative = money in (a credit/refund/deposit).
- **Secrets:** only ever loaded via `.env` through `config.py`. Never hardcode a
  token, key, or account identifier in source.
- **Shared logic, not duplicated:** e.g. `sync_plaid.run_sync()` is imported
  directly by both the CLI script and the FastAPI sync endpoint — don't fork
  logic between an entry point and its "real" implementation.
- **Tests mock external calls:** Plaid, Ollama, and pytesseract calls are mocked
  in `tests/` — no live network or model calls required to run the test suite.
- **Read-only banking only:** only Plaid's Transactions/Auth/Balance products are
  used. Never add Payment Initiation, Transfer, or any product that can move
  money, without explicit user sign-off (see rule 1).

## Layout

See [docs/architecture.md](docs/architecture.md) for the full component map.
Quick orientation: backend application code lives in `src/hungryhungry/`, FastAPI
routers in `src/hungryhungry/api/`, the React frontend in `frontend/` (Vite +
TypeScript, built to `frontend/dist/`), thin CLI/task entry points in `scripts/`,
all generated/local data in `data/` and `logs/` (both gitignored), design docs in
`docs/`. The native window entry point is `native_app.py` which starts a single
FastAPI server (port 8765, HTTPS via mkcert) serving both the API and the React
SPA build.
