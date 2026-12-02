import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
import database_executor as db
import persistence_candidate as persistence
from durable_evidence import write_evidence, replace_record

DAY = "2020-01-02"


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = os.environ.copy()
        self.env.update(STOCK_HISTORY_DATA_DIR=str(self.root),
                        STOCK_HISTORY_CALENDAR_FILE=str(self.root / "calendar.json"))
        self.env.pop("STOCK_HISTORY_ALLOW_WRITE", None)
        self.env.pop("STOCK_HISTORY_POSTGRES_CONTAINER", None)
        (self.root / "calendar.json").write_text(json.dumps({
            "schema_version": 1, "market": "TWSE", "years": {"2020": {
                "days": {DAY: "OPEN", "2020-01-03": "CLOSED"}}}}))
        (self.root / "raw").mkdir()
        codes = ["0050", "2330"] + [f"T{i:04d}" for i in range(1198)]
        fields = ["證券代號", "證券名稱", "開盤價", "最高價", "最低價", "收盤價",
                  "漲跌(+/-)", "漲跌價差", "成交股數", "成交金額", "成交筆數"]
        self.raw("MI_INDEX", {"tables": [{"fields": fields, "data": [
            [code, "Synthetic", "10", "11", "9", "10", "", "0", "100", "1000", "1"]
            for code in codes]}]})
        self.raw("BWIBBU_d", {"fields": ["證券代號", "證券名稱", "殖利率(%)", "本益比",
                 "股價淨值比", "財報年/季"], "data": [
            [code, "Synthetic", "2", "10", "1", "108/4"] for code in codes[:950]]})

    def raw(self, dataset, payload):
        payload.update(stat="OK", date="20200102")
        data = json.dumps(payload, ensure_ascii=False).encode()
        path = self.root / "raw" / f"{dataset}-20200102-fixture.json"
        path.write_bytes(data)
        path.with_suffix(".meta.json").write_text(json.dumps({
            "sha256": hashlib.sha256(data).hexdigest()}))

    def cli(self, *args, day=DAY, code=0):
        result = subprocess.run([sys.executable, str(BASE / "stock_history_candidate.py"),
                                 "--date", day, *args], env=self.env,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout

    def test_offline_plan(self):
        out = self.cli("--offline")
        self.assertIn("RESULT=DRY_RUN_PASS", out)
        plan = next((self.root / "plans").glob("*.sql")).read_text()
        self.assertTrue(plan.startswith("BEGIN;"))
        self.assertTrue(plan.rstrip().endswith("ROLLBACK;"))
        self.assertIn("MARKET_DB_ONLY_ROWS", plan)
        self.assertIn("FUNDAMENTAL_DB_ONLY_ROWS", plan)
        self.assertIn("pg_advisory_xact_lock(hashtext('stock_history.ingestion'), 1)", plan)

    def test_calendar_and_write_gate(self):
        self.assertIn("SKIPPED_NON_TRADING_DAY", self.cli("--offline", day="2020-01-03"))
        self.assertIn("BLOCKED_CALENDAR_UNKNOWN", self.cli("--offline", day="2019-12-31", code=3))
        self.assertIn("DATABASE_WRITE_NOT_AUTHORIZED", self.cli("--apply", code=1))
        self.assertIn("OFFLINE_APPLY_FORBIDDEN", self.cli("--offline", "--apply", code=1))
        self.env["STOCK_HISTORY_ALLOW_WRITE"] = "1"
        self.assertIn("POSTGRES_CONTAINER_NOT_CONFIGURED", self.cli("--apply", code=1))

    def test_unresolved_gate(self):
        runs = self.root / "runs"
        runs.mkdir()
        (runs / "run-pending.json").write_text(json.dumps({"status": "COMMIT_PENDING"}))
        self.env.update(STOCK_HISTORY_ALLOW_WRITE="1", STOCK_HISTORY_POSTGRES_CONTAINER="test-db")
        self.assertIn("UNRESOLVED_TRANSACTION", self.cli("--apply", code=1))

    def test_copy_control_character(self):
        row = {col: "1" for col in persistence.MARKET_COLUMNS}
        row.update(snapshot_date=DAY, code="0050", name="bad\nvalue", source="TWSE_RWD_MI_INDEX")
        with self.assertRaisesRegex(ValueError, "INVALID_COPY_CONTROL_CHARACTER"):
            persistence.build_upsert("stock_day_snapshots", persistence.MARKET_COLUMNS, [row], DAY)

    def test_durable_evidence(self):
        path = self.root / "evidence.bin"
        write_evidence(path, b"original")
        self.assertEqual(path.read_bytes(), b"original")
        with self.assertRaises(FileExistsError):
            write_evidence(path, b"replacement")
        record = self.root / "record.json"
        replace_record(record, b"pending")
        replace_record(record, b"committed")
        self.assertEqual(record.read_bytes(), b"committed")
        self.assertFalse(record.with_suffix(".tmp").exists())

    def test_leftover_record_blocks_apply(self):
        runs = self.root / "runs"
        runs.mkdir()
        (runs / "run-interrupted.tmp").write_text("partial")
        self.env.update(STOCK_HISTORY_ALLOW_WRITE="1",
                        STOCK_HISTORY_POSTGRES_CONTAINER="test-db")
        self.assertIn("UNRESOLVED_TEMP_RECORD", self.cli("--apply", code=1))

    def test_executor_mock(self):
        with patch.dict(os.environ, {"STOCK_HISTORY_ALLOW_WRITE": "1",
                                    "STOCK_HISTORY_POSTGRES_CONTAINER": "test-db"}), \
             patch.object(db.subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, "BEGIN\nCOMMIT\n", "")
            db.execute_transaction("BEGIN;\nROLLBACK;\n", apply=True)
            self.assertIn("test-db", run.call_args.args[0])
            self.assertTrue(run.call_args.kwargs["input"].endswith("COMMIT;\n"))
        with patch.dict(os.environ, {"STOCK_HISTORY_POSTGRES_CONTAINER": "-invalid"}):
            with self.assertRaises(PermissionError):
                db.require_container()


if __name__ == "__main__":
    unittest.main()
