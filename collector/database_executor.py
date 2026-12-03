import os
import re
import subprocess


def require_container():
    name = os.environ.get("STOCK_HISTORY_POSTGRES_CONTAINER", "")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name):
        raise PermissionError("POSTGRES_CONTAINER_NOT_CONFIGURED")
    return name

def execute_transaction(sql, apply=False):

    if not sql.startswith("BEGIN;"):
        raise ValueError("INVALID_TRANSACTION_START")

    if not sql.rstrip().endswith("ROLLBACK;"):
        raise ValueError("INVALID_TRANSACTION_END")

    if not apply:
        print("DB_EXECUTION=SKIPPED_DRY_RUN")
        return

    if os.environ.get("STOCK_HISTORY_ALLOW_WRITE") != "1":
        raise PermissionError("DATABASE_WRITE_NOT_AUTHORIZED")

    payload = sql.rstrip()[:-len("ROLLBACK;")] + "COMMIT;\n"

    command = [
        "/usr/bin/docker",
        "exec",
        "-i",
        require_container(),
        "sh",
        "-lc",
        'psql -X -At -v ON_ERROR_STOP=1 '
        '-U "$POSTGRES_USER" -d "$POSTGRES_DB"'
    ]

    result = subprocess.run(
        command,
        input=payload,
        text=True,
        capture_output=True,
        timeout=300
    )

    if result.returncode != 0:
        raise RuntimeError(
            "DATABASE_TRANSACTION_FAILED"
        )

    if "COMMIT" not in result.stdout.splitlines():
        raise RuntimeError(
            "DATABASE_COMMIT_UNCONFIRMED"
        )

    print("DATABASE_TRANSACTION=COMMITTED")
