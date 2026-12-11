from datetime import datetime
import tempfile
import unittest
from unittest.mock import patch

from backend.connectors import SOURCE_KINDS, SourceFiles, _MOSCOW
from backend.db import connect
from backend.store import Store
from tests.pg_case import isolated_database


class CalendarHistoryTests(unittest.TestCase):
    def test_existing_volume_catches_up_without_replacing_manual_records(self):
        through = datetime(2026, 12, 11, 12, 15, tzinfo=_MOSCOW)
        with isolated_database() as dsn, tempfile.TemporaryDirectory() as root:
            store = Store(dsn, root)
            files = store.files
            september = store.snapshot()["payments"]
            # October traffic already has a manual delivery, and December already has a live donation.
            store.sync("new", source="traffic", event_date="2026-10-01")
            files.stage_live("payments", through)
            store.sync()
            for source in SOURCE_KINDS:
                self.assertGreater(files.fill_calendar(source, through), 0)
                self.assertEqual("ok", store.sync(source=source)["status"])
            self.assertEqual([f"2026-{m:02}" for m in range(1, 13)], store.snapshot()["months"])
            self.assertEqual(september, store.snapshot()["payments"])
            for month in ("2026-10", "2026-11", "2026-12"):
                snapshot = store.snapshot(month)
                for key in ("payments", "expenses", "aid"):
                    self.assertTrue(snapshot[key], (month, key))
                self.assertTrue(store.reconcile(month)["ok"])
            with connect(dsn) as conn:
                self.assertEqual(25, conn.execute("SELECT visits FROM traffic_daily WHERE id='2026-10-01:medicine-1'").fetchone()["visits"])
                for table in ("payments", "expenses", "aid", "crm_events", "traffic_daily"):
                    row = conn.execute(f"SELECT count(DISTINCT date_trunc('month',date)) AS months, max(date) AS last FROM {table}").fetchone()
                    self.assertEqual(12, row["months"], table)
                    self.assertLessEqual(row["last"], through.date(), table)
                self.assertEqual(0, conn.execute("SELECT count(*) AS n FROM payments WHERE date+time > %s", (through.replace(tzinfo=None),)).fetchone()["n"])
            files = SourceFiles(root)
            for source in SOURCE_KINDS:
                self.assertEqual(0, files.fill_calendar(source, through))
                self.assertEqual(0, store.sync(source=source)["records_read"])

    def test_interrupted_months_resume_and_moscow_new_year_rolls_forward(self):
        cutoff = datetime(2026, 12, 31, 23, 58, tzinfo=_MOSCOW)
        midnight = datetime.fromisoformat("2026-12-31T21:00:00+00:00")
        with tempfile.TemporaryDirectory() as root:
            files = SourceFiles(root)
            files.ensure_seeded()
            write = files._write

            def interrupt(source, number, records):
                if number == 3:
                    raise OSError("Interrupted between monthly packets")
                write(source, number, records)

            with patch.object(files, "_write", side_effect=interrupt), self.assertRaises(OSError):
                files.fill_calendar("payments", cutoff)
            files.fill_calendar("payments", cutoff)
            self.assertEqual(1, files.fill_calendar("payments", midnight, after=cutoff))
            rows = [r for _, _, r in files.read("payments")]
            self.assertEqual(len(rows), len({r["id"] for r in rows}))
            self.assertEqual("2027-01-01", rows[-1]["date"])
            self.assertEqual("00:00", rows[-1]["time"])
            self.assertEqual(0, files.fill_calendar("payments", midnight))
