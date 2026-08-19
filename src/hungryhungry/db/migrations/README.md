# Migrations

`schema.sql` is applied in full via `CREATE TABLE IF NOT EXISTS` — safe to
re-run against an existing database. Once the schema needs to change after
real data exists, add a numbered file here (e.g. `0002_add_x.sql`) containing
only the incremental `ALTER TABLE` / etc. statements, and bump
`CURRENT_SCHEMA_VERSION` in `db_setup.py`. `db_setup.init_db()` doesn't yet
apply these automatically — that will be added when the first real migration
is needed (see CLAUDE.md: ask before making that design call if it's not
obvious at the time).
