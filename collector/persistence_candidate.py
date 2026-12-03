import csv
import io
from datetime import date

MARKET_COLUMNS = [
    "snapshot_date", "code", "name",
    "open_price", "high_price", "low_price",
    "close_price", "change_value",
    "trade_volume", "trade_value",
    "transaction_count", "source"
]

FUNDAMENTAL_COLUMNS = [
    "snapshot_date", "code", "name",
    "dividend_yield", "pe_ratio", "pb_ratio",
    "fiscal_year_quarter", "source"
]

def build_upsert(table, columns, rows, target):
    if not rows:
        raise ValueError("EMPTY_DATASET")

    codes = set()

    for row in rows:
        if row["snapshot_date"] != target:
            raise ValueError("ROW_DATE_MISMATCH")

        if not row["code"] or row["code"] in codes:
            raise ValueError("INVALID_OR_DUPLICATE_CODE")

        if any(key not in row for key in columns):
            raise ValueError("MISSING_COLUMN")

        codes.add(row["code"])

    temp = "tmp_" + table
    cols = ",".join(columns)

    updates = ",".join(
        f"{col}=EXCLUDED.{col}"
        for col in columns
        if col not in ("snapshot_date", "code")
    )

    buf = io.StringIO()

    writer = csv.writer(
        buf,
        lineterminator="\n",
        quoting=csv.QUOTE_ALL
    )

    # Unquoted \N represents SQL NULL.
    # Quoted values preserve literal text.
    for row in rows:
        fields = []

        for col in columns:
            value = row[col]

            if value is None:
                fields.append(r"\N")
            else:
                value = str(value)
                if any(ch in value for ch in ("\x00", "\r", "\n")):
                    raise ValueError("INVALID_COPY_CONTROL_CHARACTER")
                fields.append(
                    '"' + value.replace('"', '""') + '"'
                )

        buf.write(",".join(fields) + "\n")

    return (
        f"CREATE TEMP TABLE {temp} "
        f"(LIKE stock_history.{table} INCLUDING DEFAULTS) "
        "ON COMMIT DROP;\n"

        f"COPY {temp} ({cols}) FROM STDIN "
        "WITH (FORMAT CSV, NULL '\\N');\n"

        + buf.getvalue()
        + "\\.\n"

        + f"INSERT INTO stock_history.{table} ({cols}) "
        f"SELECT {cols} FROM {temp} "
        "ON CONFLICT (snapshot_date,code) "
        f"DO UPDATE SET {updates},ingested_at=NOW() "
        "WHERE "
        + " OR ".join(
            f"stock_history.{table}.{col} "
            f"IS DISTINCT FROM EXCLUDED.{col}"
            for col in columns
            if col not in ("snapshot_date", "code")
        )
        + ";\n"
    )


def build_run(dataset, target, count, source):
    allowed = {
        "STOCK_DAY_ALL": "TWSE_RWD_MI_INDEX",
        "BWIBBU": "TWSE_RWD_BWIBBU_D"
    }

    if allowed.get(dataset) != source:
        raise ValueError("INVALID_DATASET_SOURCE")

    return f"""
INSERT INTO stock_history.ingestion_runs
(dataset,snapshot_date,source,row_count,status,
 started_at,completed_at,error_code)
VALUES
('{dataset}','{target}','{source}',{count},
 'COMPLETE',NOW(),NOW(),NULL)
ON CONFLICT (dataset,snapshot_date)
DO UPDATE SET
 source=EXCLUDED.source,
 row_count=EXCLUDED.row_count,
 status=EXCLUDED.status,
 started_at=EXCLUDED.started_at,
 completed_at=EXCLUDED.completed_at,
 error_code=NULL;
"""


def build_transaction(target, market, fundamentals):
    target = date.fromisoformat(target).isoformat()

    if any(
        r.get("source") != "TWSE_RWD_MI_INDEX"
        for r in market
    ):
        raise ValueError("MARKET_SOURCE_MISMATCH")

    if any(
        r.get("source") != "TWSE_RWD_BWIBBU_D"
        for r in fundamentals
    ):
        raise ValueError("FUNDAMENTAL_SOURCE_MISMATCH")

    sql = (
        "BEGIN;\n"
        "SET LOCAL lock_timeout = '10s';\n"
        "SET LOCAL statement_timeout = '180s';\n"
        "SELECT pg_advisory_xact_lock(hashtext('stock_history.ingestion'), 1);\n"
    )

    sql += build_upsert(
        "stock_day_snapshots",
        MARKET_COLUMNS,
        market,
        target
    )

    sql += build_upsert(
        "bwibbu_snapshots",
        FUNDAMENTAL_COLUMNS,
        fundamentals,
        target
    )

    sql += f"""
DO $coverage$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM stock_history.stock_day_snapshots s
        WHERE s.snapshot_date = '{target}'
        AND NOT EXISTS (
            SELECT 1
            FROM tmp_stock_day_snapshots t
            WHERE t.snapshot_date = s.snapshot_date
            AND t.code = s.code
        )
    ) THEN
        RAISE EXCEPTION 'MARKET_DB_ONLY_ROWS';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM stock_history.bwibbu_snapshots s
        WHERE s.snapshot_date = '{target}'
        AND NOT EXISTS (
            SELECT 1
            FROM tmp_bwibbu_snapshots t
            WHERE t.snapshot_date = s.snapshot_date
            AND t.code = s.code
        )
    ) THEN
        RAISE EXCEPTION 'FUNDAMENTAL_DB_ONLY_ROWS';
    END IF;
END
$coverage$;
"""

    sql += build_run(
        "STOCK_DAY_ALL", target,
        len(market), "TWSE_RWD_MI_INDEX"
    )

    sql += build_run(
        "BWIBBU", target,
        len(fundamentals), "TWSE_RWD_BWIBBU_D"
    )

    sql += "\nROLLBACK;\n"

    return sql
