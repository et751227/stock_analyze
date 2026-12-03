# TWSE historical collector (release candidate)

Date-specific daily market and fundamental ingestion, using TWSE RWD endpoints and the existing PostgreSQL schema in `../db/migrations/001_create_market_history.sql`. This is a research/data-engineering candidate, not investment advice or a deployment authorization.

## Local configuration

- Python 3.10+ and the repository `requirements.txt`.
- `STOCK_HISTORY_DATA_DIR`: private writable directory for raw responses, plans, run records and the process lock. Defaults to this directory for local development.
- `STOCK_HISTORY_CALENDAR_FILE`: path to a locally verified TWSE trading-calendar JSON file; defaults to `twse-calendar.json` beside the scripts. Actual calendar data is not distributed here. Obtain and retain the official source and verify the year and checksum before use.
- `STOCK_HISTORY_POSTGRES_CONTAINER`: target PostgreSQL container name (required for apply).
- `STOCK_HISTORY_ALLOW_WRITE=1` and `--apply` are both required for a write. Offline apply is blocked. The flags are not a database privilege boundary.

Calendar shape: `schema_version: 1`, `market: TWSE`, `years: {year: {days: {ISO-date: OPEN | EXPECTED_OPEN | CLOSED}}}`. Missing dates/years are unknown and blocked. Use a locally verified annual calendar; unscheduled closures require separate confirmation.

From the repository root:

```sh
python -m unittest discover -s collector/tests -v
python collector/stock_history_candidate.py --date YYYY-MM-DD --offline
```

The default mode creates a rollback-only SQL plan. Offline mode requires locally owned raw JSON and matching SHA256 metadata for both datasets. The test suite uses synthetic data and mocked database calls, not live TWSE or PostgreSQL.

## Release boundaries

This is a public-safe derivative of a locally regression-tested release candidate, not the byte-identical original archive. Runtime-specific container configuration and the actual calendar are excluded. No schema migration, scheduler change or deployment is authorized by this branch. The collector refuses to complete when the target date has database-only securities; historical reconciliation and any removals require a separate reviewed process.

Before production: verify the real runtime sandbox, evidence backup and restore, isolated database commit and failure behavior, and unresolved-transaction reconciliation. On `COMMIT_PENDING` or `COMMIT_UNCONFIRMED`, stop writes, verify database contents against the exact plan and raw evidence, and do not clear the record automatically. No production credentials or operational data belong in this repository.
