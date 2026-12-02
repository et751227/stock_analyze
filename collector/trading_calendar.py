import json
import os
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent
CALENDAR = Path(os.environ.get(
    "STOCK_HISTORY_CALENDAR_FILE",
    str(BASE / "twse-calendar.json")
)).resolve()

def trading_status(target):
    day = date.fromisoformat(str(target))
    data = json.loads(CALENDAR.read_text(encoding="utf-8"))

    if data.get("schema_version") != 1:
        raise ValueError("CALENDAR_SCHEMA_MISMATCH")

    if data.get("market") != "TWSE":
        raise ValueError("CALENDAR_MARKET_MISMATCH")

    year = data["years"].get(str(day.year))

    if year is None:
        return "UNKNOWN"

    status = year["days"].get(day.isoformat(), "UNKNOWN")

    if status not in {
        "OPEN", "EXPECTED_OPEN", "CLOSED", "UNKNOWN"
    }:
        raise ValueError("INVALID_CALENDAR_STATUS")

    return status


if __name__ == "__main__":
    tests = {
        "2025-10-24": "CLOSED",
        "2025-10-27": "EXPECTED_OPEN",
        "2026-02-11": "OPEN",
        "2026-02-12": "CLOSED",
        "2026-02-23": "OPEN",
        "2026-12-01": "EXPECTED_OPEN",
        "2026-12-02": "EXPECTED_OPEN",
        "2027-01-04": "OPEN"
    }

    for day, expected in tests.items():
        actual = trading_status(day)
        print(f"{day} STATUS={actual} EXPECTED={expected}")
        assert actual == expected, f"FAIL:{day}"

    print("CALENDAR_QC=PASS")
