import unittest
from datetime import datetime
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from backend.reports import build_xlsx


N = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def payment(identifier, amount, fee, status="paid", kind="payment", recurring=False):
    return {"id": identifier, "amount": amount, "fee": fee, "status": status, "kind": kind,
            "date": "2026-09-10", "program": "Лечение", "channel": "Сайт", "donor_id": "D01",
            "recurring": recurring, "original_id": "P1" if kind == "refund" else None}


def fixture():
    return {
        "month": "2026-09", "generated_at": "2026-12-11T12:05:00+00:00", "revision": 37,
        "programs": [{"name": "Лечение", "description": "Помощь детям"}, {"name": "Проезд", "description": "Билеты"}],
        "payments": [payment("P1", 21052, 200, recurring=True), payment("P2", 9000, 100),
                     payment("P3", 3000, 0, kind="refund"), payment("P4", 80000, 50, status="failed"),
                     payment("P5", 40000, 30, status="pending"), payment("=D1", 3000, 0, status="pending", kind="refund")],
        "expenses": [{"id": "E1", "date": "2026-09-12", "program": "Лечение", "category": "Посещение", "amount": 5000}],
        "aid": [{"id": f"A{i}", "date": "2026-09-20", "program": program, "family_id": family, "service": "Помощь"}
                for i, (program, family) in enumerate([("Лечение", "F1"), ("Лечение", "F1"), ("Проезд", "F1"), ("Проезд", "F2")])],
        "previous": {"net": 20200, "expenses_total": 2200, "donations": 1, "families": 3},
    }


def sheets(snapshot, version=None):
    with ZipFile(BytesIO(build_xlsx(snapshot, version))) as archive:
        assert archive.testzip() is None
        book = ET.fromstring(archive.read("xl/workbook.xml"))
        names = [s.get("name") for s in book.findall("s:sheets/s:sheet", N)]
        return {name: ET.fromstring(archive.read(f"xl/worksheets/sheet{i}.xml")) for i, name in enumerate(names, 1)}


def cell(sheet, address):
    return sheet.find(f".//s:c[@r='{address}']", N)


def value(sheet, address):
    return cell(sheet, address).findtext("s:v", namespaces=N)


class ReportTest(unittest.TestCase):
    def test_confirmed_activity_and_cached_reconciliation(self):
        wb = sheets(fixture(), version=2)
        summary = wb["Сверка"]
        expected = {"C8": 300.52, "C9": 3, "C10": 30, "C11": 267.52, "C12": 50, "C13": 217.52,
                    "C14": 2, "C15": 1, "C16": 1, "C17": 4, "C18": 2, "D11": 202, "E11": 65.52,
                    "E23": 0, "E24": 0, "E25": 0, "E26": 0, "C32": 1, "C33": 0, "C34": 1,
                    "C35": 0, "C36": 150.26}
        for address, number in expected.items():
            with self.subTest(address=address):
                self.assertEqual(float(value(summary, address)), number)
        self.assertIn("Платежи", cell(summary, "C8").findtext("s:f", namespaces=N))
        self.assertIn("Программы", cell(summary, "D23").findtext("s:f", namespaces=N))
        self.assertEqual(cell(summary, "E5").findtext("s:is/s:t", namespaces=N), "Версия 2")
        self.assertEqual(float(value(wb["Каналы"], "F7")), 267.52)
        self.assertEqual((value(wb["Программы"], "G7"), value(wb["Программы"], "G8")), ("1", "2"))
        self.assertEqual(value(wb["Помощь"], "G9"), "0")  # Same family crossed programs.
        self.assertEqual(value(wb["Помощь"], "H9"), "1")
        self.assertEqual(value(wb["Доноры"], "C7"), "2")
        self.assertEqual(float(value(wb["Платежи"], "M9")), -30)
        self.assertEqual(value(wb["Платежи"], "M12"), "0.00")
        self.assertEqual(cell(wb["Платежи"], "B12").get("t"), "inlineStr")
        self.assertIsNone(cell(wb["Платежи"], "B12").find("s:f", N))
        self.assertTrue(wb["Платежи"].find("s:autoFilter", N).get("ref").endswith("12"))

    def test_empty_month_keeps_zero_distinct_from_missing_comparison(self):
        data = fixture()
        data.update(payments=[], aid=[], expenses=[], previous=None)
        wb = sheets(data)
        for address in ("C8", "C11", "C12", "C14", "C17", "C18", "E23", "E24", "E25", "E26"):
            self.assertEqual(float(value(wb["Сверка"], address)), 0)
        self.assertIsNone(value(wb["Сверка"], "D11"))
        self.assertIsNone(value(wb["Сверка"], "E11"))
        self.assertEqual(cell(wb["Сверка"], "C36").get("t"), "str")
        self.assertEqual(value(wb["Сверка"], "C36"), "")
        self.assertEqual(cell(wb["Сверка"], "E5").findtext("s:is/s:t", namespaces=N), "Актуальная")
        self.assertIsNone(cell(wb["Платежи"], "B7"))

    def test_program_reconciliation_exposes_a_missing_group(self):
        data = fixture()
        data["expenses"][0]["program"] = "Нераспределённая"
        wb = sheets(data)
        self.assertEqual(float(value(wb["Сверка"], "E24")), 50)

    def test_source_error_keeps_success_time_and_warning_in_saved_version(self):
        data = fixture()
        data["sources"] = [
            {"name": "Платёжный кабинет", "last_success": "2026-09-11T22:15:00Z", "status": "error"},
            {"name": "Реестр программ", "last_success": "2026-09-12T02:30:00+03:00", "status": "ok"},
        ]
        summary = sheets(data, 1)["Сверка"]
        self.assertEqual(cell(summary, "B40").findtext("s:is/s:t", namespaces=N), "Платёжный кабинет")
        self.assertEqual(cell(summary, "D40").findtext("s:is/s:t", namespaces=N), "Ошибка загрузки")
        self.assertEqual(cell(summary, "E40").findtext("s:is/s:t", namespaces=N), "Показана последняя полная загрузка")
        self.assertEqual(cell(summary, "D41").findtext("s:is/s:t", namespaces=N), "Обновлён")
        self.assertIsNone(cell(summary, "E41").find("s:is", N))
        expected = (datetime(2026, 9, 12, 1, 15) - datetime(1899, 12, 30)).total_seconds() / 86400
        self.assertAlmostEqual(float(value(summary, "C40")), expected)


if __name__ == "__main__":
    unittest.main()
