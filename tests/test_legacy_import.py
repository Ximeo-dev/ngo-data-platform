"""A v1 installation keeps both the last published report and its pending source changes."""

from contextlib import closing
import hashlib
import json
from pathlib import Path
import random
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from backend.db import connect
from backend.seed import payment_record, payment_seed, program_seed, refund_record
from backend.store import Store
from deploy.import_legacy import migrate
from server import Application
from tests.pg_case import isolated_database


def make_legacy(path):
    def write_business(conn, kind, payload):
        columns = list(payload)
        conn.execute(
            f"CREATE TABLE IF NOT EXISTS {kind} ({','.join('id TEXT PRIMARY KEY' if k == 'id' else k for k in columns)})"
        )
        conn.execute(
            f"INSERT OR REPLACE INTO {kind} ({','.join(columns)}) VALUES({','.join('?' for _ in columns)})",
            tuple(payload.values()),
        )

    def event(conn, source, kind, value, published):
        seq = conn.execute(
            "INSERT INTO provider_events(source,kind,external_id,payload) VALUES(?,?,?,?)",
            (source, kind, value["id"], json.dumps(value)),
        ).lastrowid
        if published:
            write_business(conn, kind, value)
            conn.execute("UPDATE sources SET cursor=? WHERE source=?", (seq, source))
        return seq

    with closing(sqlite3.connect(path)) as conn:
        with conn:
            conn.executescript("""
                CREATE TABLE provider_events(seq INTEGER PRIMARY KEY,source,kind,external_id,payload);
                CREATE TABLE sources(source PRIMARY KEY,cursor,state);
                CREATE TABLE history(source,run_id,provider_seq);
                CREATE TABLE runs(id PRIMARY KEY,trigger,status);
                CREATE TABLE report_files(id,version,month,created_at,net,donations,workbook);
            """)
            for idx, source in enumerate(("payments", "programs"), 1):
                conn.execute("INSERT INTO sources VALUES(?,0,'ok')", (source,))
                conn.execute("INSERT INTO runs VALUES(?,'initial','ok')", (idx,))
                if source == "payments":
                    records = (("payments", p) for p in payment_seed())
                else:
                    records = (
                        (kind, p)
                        for expense, aid in program_seed()
                        for kind, p in (("expenses", expense), ("aid", aid))
                        if p
                    )
                for kind, p in records:
                    seq = event(conn, source, kind, p, True)
                conn.execute("INSERT INTO history VALUES(?,?,?)", (source, idx, seq))
            donation = payment_record(random.Random(42), 9, 22, 702, status="paid")
            donation["id"] = "old-user-payment"
            event(conn, "payments", "payments", donation, True)
            event(conn, "payments", "payments", refund_record(donation, "2026-09-24"), False)
            original = Path("backend/monthly_report.xlsx").read_bytes()
            conn.execute(
                "INSERT INTO report_files VALUES('kept',1,'2026-09','2026-12-11T12:00:00+03:00',1000,1,?)",
                (original,),
            )
            return original


class ImportTest(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.dsn = self.enterContext(isolated_database())
        self.provider_dir = self.temp / "sources"
        self.path = self.temp / "old.sqlite3"
        self.workbook = make_legacy(self.path)
        self.app = Application(self.dsn, 60, self.provider_dir)

    def test_partial_retry_preserves_archives_and_pending_rows(self):
        digest = hashlib.sha256(self.path.read_bytes()).digest()
        with patch.object(Store, "_receive", side_effect=RuntimeError("test interruption after rename")):
            with self.assertRaises(RuntimeError):
                migrate(self.path, self.dsn, self.provider_dir)
        self.assertTrue((self.provider_dir / "legacy-import").is_dir())
        self.assertFalse(self.app.exports("2026-09"))
        self.assertEqual((1, 2), migrate(self.path, self.dsn, self.provider_dir))
        self.assertEqual((0, 2), migrate(self.path, self.dsn, self.provider_dir))
        ids = {r["id"] for r in self.app.snapshot("2026-09")["payments"]}
        self.assertIn("old-user-payment", ids)
        self.assertNotIn("RF-old-user-payment", ids)
        self.assertFalse(self.app.store.reconcile()["ok"])
        self.assertEqual(1, self.app.store.sync()["inserted"])
        self.assertTrue(self.app.store.reconcile()["ok"])
        with connect(self.dsn) as conn:
            row = conn.execute("SELECT id,workbook FROM report_files").fetchone()
        self.assertEqual(("kept", self.workbook), (row["id"], bytes(row["workbook"])))
        self.assertEqual(digest, hashlib.sha256(self.path.read_bytes()).digest())

    def test_conflict_keeps_newer_platform_and_does_not_add_archive(self):
        self.app.store.sync("new")
        before = self.app.snapshot("2026-09")["payments"]
        with self.assertRaisesRegex(ValueError, "пакет с тем же номером"):
            migrate(self.path, self.dsn, self.provider_dir)
        self.assertEqual(before, self.app.snapshot("2026-09")["payments"])
        self.assertFalse((self.provider_dir / "legacy-import").exists())
        self.assertFalse(self.app.exports("2026-09"))
