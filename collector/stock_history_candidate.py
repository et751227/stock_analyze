#!/usr/bin/env python3

import argparse
import fcntl
import os
import hashlib
import json
import time

from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import collector_candidate as collector
import persistence_candidate as persistence
import database_executor as database
from trading_calendar import trading_status
from durable_evidence import sync_directory, write_evidence, replace_record

BASE = Path(__file__).resolve().parent
DATA_ROOT = Path(os.environ.get(
    "STOCK_HISTORY_DATA_DIR",
    str(BASE)
)).resolve()

RAW = DATA_ROOT / "raw"
PLANS = DATA_ROOT / "plans"
RUNS = DATA_ROOT / "runs"
RUNS.mkdir(mode=0o700, exist_ok=True)
PLANS.mkdir(mode=0o700, exist_ok=True)
sync_directory(DATA_ROOT)

TZ = ZoneInfo("Asia/Taipei")


def load_owned_raw(dataset, day):
    target = day.replace("-", "")

    files = sorted(
        p for p in RAW.glob(
            f"{dataset}-{target}-*.json"
        )
        if not p.name.endswith(".meta.json")
    )

    if not files:
        raise ValueError(f"RAW_MISSING:{dataset}")

    path = files[-1]
    raw = path.read_bytes()

    metadata = json.loads(
        path.with_suffix(".meta.json").read_text()
    )

    digest = hashlib.sha256(raw).hexdigest()

    if digest != metadata["sha256"]:
        raise ValueError("RAW_CHECKSUM_MISMATCH")

    data = json.loads(raw)

    if data.get("stat") != "OK":
        raise ValueError("SOURCE_NOT_OK")

    if str(data.get("date")) != target:
        raise ValueError("SOURCE_DATE_MISMATCH")

    print(f"RAW_VERIFIED={path.name}")

    return data


def validate_datasets(day, market, fundamentals):
    if not market or not fundamentals:
        raise ValueError("EMPTY_DATASET")

    min_market = 1200
    min_fundamentals = 950

    if len(market) < min_market:
        raise ValueError(
            f"MARKET_INCOMPLETE:{len(market)}<{min_market}"
        )

    if len(fundamentals) < min_fundamentals:
        raise ValueError(
            f"FUNDAMENTAL_INCOMPLETE:"
            f"{len(fundamentals)}<{min_fundamentals}"
        )

    if len({r["code"] for r in market}) != len(market):
        raise ValueError("MARKET_DUPLICATE_CODE")

    if len({r["code"] for r in fundamentals}) != len(fundamentals):
        raise ValueError("FUNDAMENTAL_DUPLICATE_CODE")

    print("DATASET_VOLUME_QC=PASS")

    market_codes = {r["code"] for r in market}
    fundamental_codes = {
        r["code"] for r in fundamentals
    }

    if not {"0050", "2330"}.issubset(market_codes):
        raise ValueError("MARKET_REFERENCE_MISSING")

    if "2330" not in fundamental_codes:
        raise ValueError("FUNDAMENTAL_REFERENCE_MISSING")

    for row in market + fundamentals:
        if row["snapshot_date"] != day:
            raise ValueError("ROW_DATE_MISMATCH")

    print("MINIMUM_DATASET_QC=PASS")


RUN_ID = datetime.now(TZ).strftime(
    "%Y%m%dT%H%M%S%f"
)
RUN_DATE = None
RUN_PLAN_SHA256 = None
RUN_PLAN_FILE = None
RUN_STATUS = None


def save_run_result(day, status, error=None):
    global RUN_STATUS

    record = {
        "run_id": RUN_ID,
        "target_date": day,
        "recorded_at": datetime.now(TZ).isoformat(),
        "status": status,
        "error": error,
        "plan_sha256": RUN_PLAN_SHA256,
        "plan_file": RUN_PLAN_FILE,
        "raw_evidence": dict(collector.EVIDENCE)
    }

    path = RUNS / f"run-{RUN_ID}.json"
    replace_record(path, json.dumps(
        record, ensure_ascii=False, indent=2
    ).encode("utf-8"))

    RUN_STATUS = status
    print(f"RUN_RECORD={path}")


def check_unresolved_runs():
    for path in sorted(RUNS.glob("run-*.tmp")):
        raise PermissionError(f"UNRESOLVED_TEMP_RECORD:{path.name}")
    for path in sorted(RUNS.glob("run-*.json")):
        record = json.loads(
            path.read_text(encoding="utf-8")
        )

        if record.get("status") not in {
            "COMMITTED",
            "DRY_RUN_PASS",
            "FAILED",
            "BLOCKED",
            "SKIPPED"
        }:
            raise PermissionError(
                f"UNRESOLVED_TRANSACTION:{path.name}"
            )


def main():
    global RUN_DATE, RUN_PLAN_SHA256, RUN_PLAN_FILE, RUN_STATUS
    ap = argparse.ArgumentParser()

    ap.add_argument(
        "--date",
        default=datetime.now(TZ).date().isoformat()
    )

    ap.add_argument(
        "--offline",
        action="store_true"
    )

    ap.add_argument("--apply", action="store_true")

    args = ap.parse_args()
    RUN_DATE = args.date

    if args.apply and args.offline:
        raise PermissionError("OFFLINE_APPLY_FORBIDDEN")

    if args.apply and os.environ.get(
        "STOCK_HISTORY_ALLOW_WRITE"
    ) != "1":
        raise PermissionError("DATABASE_WRITE_NOT_AUTHORIZED")

    if args.apply:
        database.require_container()
        check_unresolved_runs()

    target = date.fromisoformat(args.date)
    day = target.isoformat()

    print(f"TARGET_DATE={day}")
    print("MODE=APPLY" if args.apply else "MODE=DRY_RUN")

    if target > datetime.now(TZ).date():
        save_run_result(day, "BLOCKED", "FUTURE_DATE")
        print("RESULT=BLOCKED_FUTURE_DATE")
        return 3

    status = trading_status(target)

    print(f"CALENDAR_STATUS={status}")

    if status == "CLOSED":
        save_run_result(day, "SKIPPED", "NON_TRADING_DAY")
        print("RESULT=SKIPPED_NON_TRADING_DAY")
        return 0

    if status == "UNKNOWN":
        save_run_result(day, "BLOCKED", "CALENDAR_UNKNOWN")
        print("RESULT=BLOCKED_CALENDAR_UNKNOWN")
        return 3

    if args.offline:
        market_raw = load_owned_raw(
            "MI_INDEX", day
        )

        fundamental_raw = load_owned_raw(
            "BWIBBU_d", day
        )

    else:
        compact = target.strftime("%Y%m%d")

        market_raw = collector.fetch(
            "MI_INDEX",
            compact,
            {"type": "ALLBUT0999"}
        )

        time.sleep(5)

        fundamental_raw = collector.fetch(
            "BWIBBU_d",
            compact,
            {"selectType": "ALL"}
        )

    if market_raw is None or fundamental_raw is None:
        raise ValueError("EXPECTED_TRADING_DATA_UNAVAILABLE")

    market = collector.parse_market(
        market_raw, day
    )

    fundamentals = collector.parse_fundamental(
        fundamental_raw, day
    )

    validate_datasets(day, market, fundamentals)

    sql = persistence.build_transaction(
        day, market, fundamentals
    )

    if not sql.strip().endswith("ROLLBACK;"):
        raise ValueError("UNSAFE_TRANSACTION")

    stamp = datetime.now(TZ).strftime(
        "%Y%m%dT%H%M%S%f"
    )

    path = PLANS / f"stock-plan-{day}-{stamp}.sql"

    payload = sql.encode("utf-8")
    write_evidence(path, payload)
    digest = hashlib.sha256(payload).hexdigest()
    RUN_PLAN_FILE = path.name

    print(f"MARKET_ROWS={len(market)}")
    print(f"FUNDAMENTAL_ROWS={len(fundamentals)}")
    print(f"PLAN_FILE={path}")
    RUN_PLAN_SHA256 = digest
    print(f"PLAN_SHA256={digest}")
    if args.apply:
        if set(collector.EVIDENCE) != {"MI_INDEX", "BWIBBU_d"}:
            raise ValueError("MISSING_RAW_EVIDENCE")
        RUN_STATUS = "COMMIT_PENDING"
        save_run_result(day, "COMMIT_PENDING")
        try:
            database.execute_transaction(sql, apply=True)
        except Exception as exc:
            save_run_result(
                day, "COMMIT_UNCONFIRMED",
                type(exc).__name__
            )
            raise

        print("DATABASE_WRITE=COMMITTED")
        save_run_result(day, "COMMITTED")
        print("RESULT=APPLY_PASS")
    else:
        database.execute_transaction(sql, apply=False)
        save_run_result(day, "DRY_RUN_PASS")
        print("RESULT=DRY_RUN_PASS")
        print("DATABASE_WRITE=0")

    return 0


def acquire_runtime_lock():
    path = DATA_ROOT / "collector.lock"
    handle = path.open("a")

    try:
        fcntl.flock(
            handle,
            fcntl.LOCK_EX | fcntl.LOCK_NB
        )
    except BlockingIOError:
        handle.close()
        raise RuntimeError("COLLECTOR_ALREADY_RUNNING")

    return handle


def run_cli():
    try:
        runtime_lock = acquire_runtime_lock()
    except Exception as e:
        print(f"RESULT=BLOCKED:{e}")
        return 1

    try:
        try:
            return main()

        except Exception as e:
            print(f"RESULT=FAILED:{type(e).__name__}:{e}")

            if RUN_STATUS in {
                "COMMIT_PENDING",
                "COMMIT_UNCONFIRMED"
            }:
                save_run_result(
                    RUN_DATE,
                    "COMMIT_UNCONFIRMED",
                    type(e).__name__
                )

            elif RUN_STATUS != "COMMITTED":
                status = (
                    "BLOCKED"
                    if isinstance(e, PermissionError)
                    else "FAILED"
                )

                save_run_result(
                    RUN_DATE,
                    status,
                    f"{type(e).__name__}:{e}"
                )

            return 1

    finally:
        runtime_lock.close()


if __name__ == "__main__":
    raise SystemExit(run_cli())
