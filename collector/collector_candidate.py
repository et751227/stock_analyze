#!/usr/bin/env python3

import argparse
import hashlib
import json
import re
import time
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from durable_evidence import write_evidence

BASE = "https://www.twse.com.tw/rwd/zh/afterTrading"
import os
DATA_ROOT = Path(os.environ.get(
    "STOCK_HISTORY_DATA_DIR",
    str(Path(__file__).resolve().parent)
)).resolve()

RAW = DATA_ROOT / "raw"
RAW.mkdir(mode=0o700, exist_ok=True)
EVIDENCE = {}

def fetch(dataset, day, params):
    response = requests.get(
        f"{BASE}/{dataset}",
        params={
            "date": day,
            "response": "json",
            **params
        },
        timeout=45
    )

    raw = response.content
    digest = hashlib.sha256(raw).hexdigest()

    stamp = datetime.now(
        ZoneInfo("Asia/Taipei")
    ).strftime("%Y%m%dT%H%M%S%f")

    path = RAW / f"{dataset}-{day}-{stamp}.json"
    write_evidence(path, raw)

    metadata = {
        "dataset": dataset,
        "requested_date": day,
        "url": response.url,
        "http_status": response.status_code,
        "sha256": digest,
        "fetched_at": datetime.now(
            ZoneInfo("Asia/Taipei")
        ).isoformat()
    }

    meta_path = path.with_suffix(".meta.json")
    write_evidence(meta_path, json.dumps(
        metadata, ensure_ascii=False, indent=2
    ).encode("utf-8"))
    EVIDENCE[dataset] = {
        "raw_file": path.name,
        "sha256": digest,
        "metadata_file": meta_path.name,
        "metadata_sha256": hashlib.sha256(meta_path.read_bytes()).hexdigest()
    }

    print(f"RAW_FILE={path.name}")
    print(f"SHA256={digest}")

    response.raise_for_status()
    data = response.json()

    if data.get("stat") != "OK":
        print(f"SOURCE_NOT_OK={data.get('stat')}")
        return None

    if str(data.get("date")) != day:
        raise ValueError("RETURNED_DATE_MISMATCH")

    return data


def number(value):
    value = str(value).strip().replace(",", "")

    if value in ("", "-", "--", "---", "N/A"):
        return None

    result = Decimal(value)

    if not result.is_finite():
        raise ValueError("INVALID_NUMBER")

    return str(result)


def signed_change(sign, value):
    sign = re.sub(r"<[^>]+>", "", str(sign)).strip()
    value = number(value)

    if value is None:
        return None

    if sign == "X":
        return None

    if sign == "-":
        return str(-abs(Decimal(value)))

    if sign == "+":
        return str(abs(Decimal(value)))

    if sign == "" and Decimal(value) == 0:
        return "0"

    raise ValueError(f"UNKNOWN_CHANGE_SIGN:{sign}")


def validate_unique(rows):
    codes = [row["code"] for row in rows]

    if not codes or any(not code for code in codes):
        raise ValueError("EMPTY_DATA_OR_CODE")

    if len(codes) != len(set(codes)):
        raise ValueError("DUPLICATE_SECURITY_CODE")


def parse_market(data, day):
    matches = [
        table for table in data.get("tables", [])
        if "證券代號" in table.get("fields", [])
        and "收盤價" in table.get("fields", [])
    ]

    if len(matches) != 1:
        raise ValueError("MARKET_TABLE_NOT_UNIQUE")

    table = matches[0]
    fields = table["fields"]
    rows = []

    for row in table["data"]:
        if len(row) != len(fields):
            raise ValueError("ROW_FIELD_MISMATCH")

        x = dict(zip(fields, row))

        rows.append({
            "snapshot_date": day,
            "code": x["證券代號"].strip(),
            "name": x["證券名稱"].strip(),
            "open_price": number(x["開盤價"]),
            "high_price": number(x["最高價"]),
            "low_price": number(x["最低價"]),
            "close_price": number(x["收盤價"]),
            "change_value": signed_change(
                x["漲跌(+/-)"],
                x["漲跌價差"]
            ),
            "trade_volume": number(x["成交股數"]),
            "trade_value": number(x["成交金額"]),
            "transaction_count": number(x["成交筆數"]),
            "source": "TWSE_RWD_MI_INDEX"
        })

    validate_unique(rows)
    return rows


def parse_fundamental(data, day):
    fields = data["fields"]
    rows = []

    for row in data["data"]:
        if len(row) != len(fields):
            raise ValueError("ROW_FIELD_MISMATCH")

        x = dict(zip(fields, row))

        rows.append({
            "snapshot_date": day,
            "code": x["證券代號"].strip(),
            "name": x["證券名稱"].strip(),
            "dividend_yield": number(x["殖利率(%)"]),
            "pe_ratio": number(x["本益比"]),
            "pb_ratio": number(x["股價淨值比"]),
            "fiscal_year_quarter": x["財報年/季"],
            "source": "TWSE_RWD_BWIBBU_D"
        })

    validate_unique(rows)
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True)
    args = ap.parse_args()

    target = date.fromisoformat(args.date)
    day = target.strftime("%Y%m%d")

    print(f"TARGET_DATE={target}")
    print("MODE=DRY_RUN_NO_DATABASE_WRITE")

    from trading_calendar import trading_status

    status = trading_status(target)
    print(f"CALENDAR_STATUS={status}")

    if status == "CLOSED":
        print("RESULT=SKIPPED_NON_TRADING_DAY")
        print("API_CALLS=0")
        print("DATABASE_WRITE=0")
        return 0

    if status == "UNKNOWN":
        print("RESULT=BLOCKED_CALENDAR_UNKNOWN")
        print("API_CALLS=0")
        print("DATABASE_WRITE=0")
        return 3

    market = fetch(
        "MI_INDEX", day,
        {"type": "ALLBUT0999"}
    )

    time.sleep(5)

    fundamental = fetch(
        "BWIBBU_d", day,
        {"selectType": "ALL"}
    )

    if market is None or fundamental is None:
        print("QC=SOURCE_UNAVAILABLE_OR_NON_TRADING_DAY")
        print("DATABASE_WRITE=0")
        return 2

    prices = parse_market(market, target.isoformat())
    fundamentals = parse_fundamental(
        fundamental, target.isoformat()
    )

    print(f"MARKET_ROWS={len(prices)}")
    print(f"FUNDAMENTAL_ROWS={len(fundamentals)}")

    for row in prices:
        if row["code"] in ("0050", "2330"):
            print("MARKET_SAMPLE=", json.dumps(
                row, ensure_ascii=False
            ))

    for row in fundamentals:
        if row["code"] == "2330":
            print("FUNDAMENTAL_SAMPLE=", json.dumps(
                row, ensure_ascii=False
            ))

    print("STRUCTURAL_QC=PASS")
    print("DATABASE_WRITE=0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
