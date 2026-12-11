"""Cross-layer checks for financial exports and saved versions."""
import csv
from io import BytesIO, StringIO
import tempfile
import unittest
from zipfile import ZipFile

from backend.db import connect
from backend.reports import archive_download
from server import Application, payment_csv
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
        self.app.store.sync("refund")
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
