# Database migration strategy

## Today (MVP → pilot)

- On startup `init_db()` runs `create_all` (creates **new tables**) and `_add_missing_nullable_columns`
  (adds **new nullable columns** to existing tables). Nothing is ever dropped, renamed or rewritten.
- Therefore every schema change in P1 is **additive**:
  - new tables: `credentials`, `auth_sessions`, `plan_revisions`;
  - new nullable columns: `users.timezone`, `plans.revision`, `plan_tasks.deferred_minutes`.
  `NULL` is read as the old behaviour (`UTC`, revision 1, 0 deferred minutes), so existing rows need no backfill.
- Existing development databases keep working after `git pull` without any manual step. Tested in
  `tests/test_db.py` (an old database gains the new columns; running twice is a no-op).

## Rules for contributors until Alembic is introduced

1. Only add tables or nullable columns; give new columns a safe `NULL` meaning.
2. Never change a column type, drop or rename a column, or add a `NOT NULL` column to an existing table.
3. Changes that need data migration go through Alembic (next step), not through `init_db`.

## Before the public pilot

1. Add Alembic; generate a baseline revision from the current models (`alembic revision --autogenerate`) and
   `alembic stamp head` on existing databases.
2. Run `alembic upgrade head` in the container entrypoint instead of `create_all`.
3. Back up PostgreSQL (`pg_dump`) before each upgrade; keep the volume `pgdata` outside the container.
