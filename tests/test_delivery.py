"""Cross-layer checks for financial exports and saved versions."""
import csv
from datetime import datetime
from io import BytesIO, StringIO
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from backend.db import connect
from backend.reports import archive_download
from server import Application, MOSCOW, payment_csv
from tests.pg_case import isolated_database


class ArchivePresentationTests(unittest.TestCase):
    def test_only_legacy_theme_names_change_on_download(self):
        theme = '<a:theme name="Earlier" xmlns:a="urn:theme"><a:clrScheme name="Earlier"/><a:fmtScheme name="Earlier"/></a:theme>'
        saved = BytesIO()
        with ZipFile(saved, "w") as archive:
            archive.writestr("xl/theme/theme1.xml", theme)
            archive.writestr("xl/worksheets/sheet1.xml", b"<worksheet/>")
        output = archive_download(saved.getvalue())
        with ZipFile(BytesIO(output)) as archive:
            self.assertEqual(archive.read("xl/theme/theme1.xml").decode(), theme.replace("Earlier", "Ryadom"))
            self.assertEqual(archive.read("xl/worksheets/sheet1.xml"), b"<worksheet/>")
        self.assertEqual(output, archive_download(output))


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.dsn = self.enterContext(isolated_database())
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.app = Application(self.dsn, 60, self.folder)

    def test_archived_workbooks_survive_a_refund_and_restart(self):
        first = self.app.archive("2026-09")
        with connect(self.dsn) as conn:
            record = conn.execute("SELECT workbook FROM report_files WHERE id=%s", (first["id"],)).fetchone()
        content = bytes(record["workbook"])
        with ZipFile(BytesIO(content)) as workbook:
            self.assertIsNone(workbook.testzip())
            self.assertIn(b"351847.55", workbook.read("xl/worksheets/sheet1.xml"))
        self.app.store.sync("refund", event_date="2026-09-30")
        second = self.app.archive("2026-09")
        self.assertEqual(second["version"], 2)
        self.assertLess(second["net"], first["net"])
        restarted = Application(self.dsn, 60, self.folder)
        self.assertEqual([second["id"], first["id"]], [r["id"] for r in restarted.exports("2026-09")])
        with connect(self.dsn) as conn:
            row = conn.execute("SELECT workbook FROM report_files WHERE id=%s", (first["id"],)).fetchone()
        self.assertEqual(content, bytes(row["workbook"]))

    def test_csv_rows_reconcile_to_month(self):
        report = self.app.snapshot("2026-09")
        rows = list(csv.DictReader(StringIO(payment_csv(report).decode("utf-8-sig")), delimiter=";"))
        self.assertEqual(len(report["payments"]), len(rows))
        net = sum(int(r["К зачислению, ₽"].replace(",", "")) for r in rows)
        self.assertEqual(35184755, net)

    def test_latest_receipt_shows_only_committed_payments_for_current_month(self):
        moment = datetime(2026, 12, 12, 9, 15, tzinfo=MOSCOW)
        self.enterContext(patch("server.datetime")).now.return_value = moment
        self.assertIsNone(self.app.live_payment()["payment"])
        self.app.store.files.stage_live("payments", moment)
        self.assertIsNone(self.app.live_payment()["payment"])
        self.app.store.sync(source="payments")
        live = self.app.live_payment()
        self.assertEqual(moment.strftime("%Y-%m"), live["month"])
        self.assertEqual("RD-L00000002", live["payment"]["id"])

    def test_preview_includes_latest_posted_events_even_with_same_minute_ties(self):
        moment = datetime(2028, 3, 5, 10, 15, tzinfo=MOSCOW)
        for source in ("payments", "crm"):
            for _ in range(8):
                self.app.store.files.stage_live(source, moment)
            self.app.store.sync(source=source)
        with self.app.reader() as read:
            payments = read("payments", 6)
            crm = read("crm_events", 6)
        self.assertEqual("RD-L00000009", payments[0]["payment_id"])
        self.assertEqual("CRM-L00000009", crm[0]["event_id"])
        self.assertEqual([p["id"] for p in self.app.snapshot("2028-03")["payments"][:6]],
                         [r["payment_id"] for r in payments])

    def test_manual_receipt_uses_current_time_and_is_visible_in_live_and_preview(self):
        moment = datetime(2027, 1, 1, 0, 1, tzinfo=MOSCOW)
        self.enterContext(patch("server.datetime")).now.return_value = moment
        self.app.store.files.stage_live("payments", moment)
        with patch("backend.connectors.datetime", wraps=datetime) as clock:
            clock.now.return_value = moment
            self.app.store.sync("new")
        live = self.app.live_payment()
        self.assertEqual("RD-202701-D00000003-3", live["payment"]["id"])
        with self.app.reader() as read:
            first = read("payments", 1)[0]
        self.assertEqual(moment.date(), first["payment_date"])
        self.assertEqual(moment.time(), first["paid_time"])
        self.assertEqual(live["payment"]["id"], first["payment_id"])
