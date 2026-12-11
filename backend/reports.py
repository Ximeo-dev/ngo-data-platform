"""Fill the styled Excel template from one immutable monthly snapshot, without Excel or network access."""

from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile


_TEMPLATE = Path(__file__).with_name("monthly_report.xlsx")
_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_FIRST = 7  # Detail rows begin immediately below the filter header in the template.
_EPOCH = date(1899, 12, 30)
_MOSCOW = timezone(timedelta(hours=3))
_STATUS = {"paid": "Оплачено", "pending": "В обработке", "failed": "Ошибка"}
_KIND = {"payment": "Пожертвование", "refund": "Возврат"}
_TAB_NAMES = ("Сверка", "Программы", "Каналы", "Платежи", "Расходы", "Помощь", "Правила", "Доноры")
ET.register_namespace("x", _NS[1:-1])


@dataclass(frozen=True)
class _Formula:
    expression: str
    value: object


def _rubles(kopecks):
    return Decimal(kopecks).scaleb(-2)


def _day(iso_date):
    return (date.fromisoformat(iso_date) - _EPOCH).days


def _timestamp(iso_value):
    moment = datetime.fromisoformat(iso_value.replace("Z", "+00:00"))
    if moment.tzinfo:
        moment = moment.astimezone(_MOSCOW)
    return (moment.date() - _EPOCH).days + (moment.hour * 3600 + moment.minute * 60 + moment.second) / 86400


def _write(cell, value):
    for child in list(cell):
        cell.remove(child)
    cell.attrib.pop("t", None)
    if value is None:
        return
    if isinstance(value, _Formula):
        ET.SubElement(cell, _NS + "f").text = value.expression
        value = value.value
        if isinstance(value, str):
            cell.set("t", "str")
            ET.SubElement(cell, _NS + "v").text = value
            return
    if isinstance(value, str):
        # Literal inline strings preserve identifiers (also those starting with an equals sign).
        cell.set("t", "inlineStr")
        ET.SubElement(ET.SubElement(cell, _NS + "is"), _NS + "t").text = value
    else:
        ET.SubElement(cell, _NS + "v").text = str(value)


class _Worksheet:
    """Keep authored layout and number formats while expanding the template's detail row."""

    def __init__(self, source):
        self.root = ET.fromstring(source)
        self.data = self.root.find(_NS + "sheetData")

    def set(self, address, value):
        _write(self.data.find(f".//{_NS}c[@r='{address}']"), value)

    def fill(self, rows, *, filters=True, first=_FIRST):
        template = self.data.find(f"{_NS}row[@r='{first}']")
        self.data.remove(template)
        for number, values in enumerate(rows, first):
            row = deepcopy(template)
            row.set("r", str(number))
            for cell, value in zip(row.findall(_NS + "c"), values):
                col = cell.attrib["r"].rstrip("0123456789")
                cell.set("r", f"{col}{number}")
                _write(cell, value)
            self.data.append(row)
        last_col = template[-1].attrib["r"].rstrip("0123456789")
        end = first + len(rows) - 1
        if filters:
            pos = list(self.root).index(self.data) + 1
            self.root.insert(pos, ET.Element(_NS + "autoFilter", {"ref": f"B{first - 1}:{last_col}{end}"}))
        dimension = self.root.find(_NS + "dimension")
        if dimension is not None:
            dimension.set("ref", f"B2:{last_col}{end}")

    def bytes(self):
        return ET.tostring(self.root, encoding="utf-8", xml_declaration=True)


def _range(sheet, column, count):
    return f"'{sheet}'!${column}${_FIRST}:${column}${_FIRST + max(1, count) - 1}"


def _payment_totals(records):
    totals = Counter()
    for p in records:
        if p["status"] != "paid":
            continue
        if p["kind"] == "refund":
            totals["refunds"] += p["amount"]
            totals["refund_count"] += 1
        else:
            totals["gross"] += p["amount"]
            totals["fee"] += p["fee"]
            totals["donations"] += 1
            totals["recurring"] += int(bool(p["recurring"]))
    totals["net"] = totals["gross"] - totals["fee"] - totals["refunds"]
    return totals


def _payment_rows(payments):
    rows = []
    for n, p in enumerate(payments, _FIRST):
        totals = _payment_totals([p])
        credited = _Formula(f'IF(G{n}="Оплачено",IF(H{n}="Возврат",-J{n},J{n}-K{n}),0)', _rubles(totals["net"]))
        rows.append((p["id"], _day(p["date"]), p["donor_id"], p["program"], p["channel"],
                     _STATUS[p["status"]], _KIND[p["kind"]], "Регулярный" if p["recurring"] else "Разовый",
                     _rubles(p["amount"]), _rubles(p["fee"]), p.get("original_id"), credited, p.get("campaign")))
    return rows


def _aid_rows(entries):
    rows = []
    families, program_families = set(), set()
    for n, entry in enumerate(entries, _FIRST):
        family = entry["family_id"]
        program_family = (entry["program"], family)
        first = int(bool(family) and family not in families)
        program_first = int(bool(family) and program_family not in program_families)
        rows.append((entry["id"], _day(entry["date"]), entry["program"], family, entry["service"],
                     _Formula(f'IF(E{n}="",0,--(COUNTIFS($E$7:E{n},E{n})=1))', first),
                     _Formula(f'IF(E{n}="",0,--(COUNTIFS($E$7:E{n},E{n},$D$7:D{n},D{n})=1))', program_first),
                     entry.get("expense_id")))
        families.add(family)
        program_families.add(program_family)
    return rows


class _MonthlyData:
    def __init__(self, snapshot):
        self.snapshot = snapshot
        self.payments = snapshot["payments"]
        self.expenses = snapshot["expenses"]
        self.aid = snapshot["aid"]
        self.programs = snapshot["programs"]
        self.cash = _payment_totals(self.payments)
        self.spend = sum(e["amount"] for e in self.expenses)
        self.families = len({a["family_id"] for a in self.aid if a["family_id"]})
        self.donor_payments = defaultdict(list)
        for payment in self.payments:
            if payment["status"] == "paid" and payment["kind"] == "payment" and payment["donor_id"]:
                self.donor_payments[payment["donor_id"]].append(payment)

    def pay_range(self, col):
        return _range("Платежи", col, len(self.payments))

    def aid_range(self, col):
        return _range("Помощь", col, len(self.aid))

    def expense_range(self, col):
        return _range("Расходы", col, len(self.expenses))

    def _paid_filter(self, kind):
        return f'{self.pay_range("G")},"Оплачено",{self.pay_range("H")},"{_KIND[kind]}"'

    def _paid_sum(self, column, kind, condition=""):
        return f"SUMIFS({self.pay_range(column)},{self._paid_filter(kind)}{condition})"

    def donor_rows(self):
        rows = []
        # Include every known ID in this period so changing a pending payment in Excel updates the summary.
        donors = sorted({p["donor_id"] for p in self.payments if p["donor_id"]})
        for n, donor in enumerate(donors, _FIRST):
            payments = self.donor_payments.get(donor, ())
            condition = f",{self.pay_range('D')},B{n}"
            criteria = self._paid_filter("payment") + condition
            rows.append((
                donor, _Formula(f"COUNTIFS({criteria})", len(payments)),
                _Formula(f'COUNTIFS({criteria},{self.pay_range("I")},"Регулярный")', sum(bool(p["recurring"]) for p in payments)),
                _Formula(self._paid_sum("J", "payment", condition), _rubles(sum(p["amount"] for p in payments))),
            ))
        return rows

    def channel_rows(self):
        rows = []
        for n, channel in enumerate(sorted({p["channel"] for p in self.payments}), _FIRST):
            totals = _payment_totals(p for p in self.payments if p["channel"] == channel)
            condition = f",{self.pay_range('F')},B{n}"
            criteria = self._paid_filter("payment") + condition
            rows.append((
                channel,
                _Formula(self._paid_sum("J", "payment", condition), _rubles(totals["gross"])),
                _Formula(self._paid_sum("K", "payment", condition), _rubles(totals["fee"])),
                _Formula(self._paid_sum("J", "refund", condition), _rubles(totals["refunds"])),
                _Formula(f"C{n}-D{n}-E{n}", _rubles(totals["net"])),
                _Formula(f'COUNTIFS({criteria},{self.pay_range("I")},"Разовый")', totals["donations"] - totals["recurring"]),
                _Formula(f'COUNTIFS({criteria},{self.pay_range("I")},"Регулярный")', totals["recurring"]),
            ))
        return rows

    def program_rows(self):
        rows = []
        for n, program in enumerate(self.programs, _FIRST):
            name = program["name"]
            cash = _payment_totals(p for p in self.payments if p["program"] == name)
            spend = sum(e["amount"] for e in self.expenses if e["program"] == name)
            aid = [a for a in self.aid if a["program"] == name]
            families = len({a["family_id"] for a in aid if a["family_id"]})
            rows.append((
                name,
                _Formula(f"SUMIFS({self.pay_range('M')},{self.pay_range('E')},B{n})", _rubles(cash["net"])),
                _Formula(f"SUMIFS({self.expense_range('F')},{self.expense_range('D')},B{n})", _rubles(spend)),
                _Formula(f"COUNTIFS({self._paid_filter('payment')},{self.pay_range('E')},B{n})", cash["donations"]),
                _Formula(f"COUNTIFS({self.aid_range('D')},B{n})", len(aid)),
                _Formula(f"SUMIFS({self.aid_range('H')},{self.aid_range('D')},B{n})", families),
                program["description"],
            ))
        return rows

    def summary(self, sheet, version, programs, donors):
        cash = self.cash
        sheet.set("C5", _day(self.snapshot["month"] + "-01"))
        sheet.set("E5", "Актуальная" if version is None else f"Версия {version}")
        values = {
            8: _Formula(self._paid_sum("J", "payment"), _rubles(cash["gross"])),
            9: _Formula(self._paid_sum("K", "payment"), _rubles(cash["fee"])),
            10: _Formula(self._paid_sum("J", "refund"), _rubles(cash["refunds"])),
            11: _Formula("C8-C9-C10", _rubles(cash["net"])),
            12: _Formula(f"SUM({self.expense_range('F')})", _rubles(self.spend)),
            13: _Formula("C11-C12", _rubles(cash["net"] - self.spend)),
            14: _Formula(f"COUNTIFS({self._paid_filter('payment')})", cash["donations"]),
            15: _Formula(f'COUNTIFS({self._paid_filter("payment")},{self.pay_range("I")},"Регулярный")', cash["recurring"]),
            16: _Formula(f"COUNTIFS({self._paid_filter('refund')})", cash["refund_count"]),
            17: _Formula(f"COUNTA({self.aid_range('B')})", len(self.aid)),
            18: _Formula(f"SUM({self.aid_range('G')})", self.families),
        }
        for n, amount in values.items():
            sheet.set(f"C{n}", amount)
        previous = self.snapshot.get("previous") or {}
        for n, key in [(11, "net"), (12, "expenses_total"), (14, "donations"), (18, "families")]:
            if previous.get(key) is not None:
                before = _rubles(previous[key]) if n in (11, 12) else previous[key]
                sheet.set(f"D{n}", before)
                sheet.set(f"E{n}", _Formula(f"C{n}-D{n}", values[n].value - before))
        for n, orig, col, idx in [(23, 11, "C", 1), (24, 12, "D", 2), (25, 14, "E", 3), (26, 17, "F", 4)]:
            grouped = sum(row[idx].value for row in programs)
            sheet.set(f"C{n}", _Formula(f"C{orig}", values[orig].value))
            sheet.set(f"D{n}", _Formula(f"SUM({_range('Программы', col, len(programs))})", grouped))
            sheet.set(f"E{n}", _Formula(f"ROUND(C{n}-D{n},2)", values[orig].value - grouped))
        sheet.set("E28", self.snapshot["revision"])
        sheet.set("B29", "Сформировано (МСК)")
        sheet.set("C29", _timestamp(self.snapshot["generated_at"]))
        counts = [len(payments) for payments in self.donor_payments.values()]
        frequencies = Counter(counts)
        frequency_rows = [
            (32, ">0", len(counts)), (33, "=1", frequencies[1]),
            (34, "=2", frequencies[2]), (35, ">=3", sum(count > 2 for count in counts)),
        ]
        for n, condition, value in frequency_rows:
            sheet.set(f"C{n}", _Formula(f'COUNTIFS({_range("Доноры", "C", len(donors))},"{condition}")', value))
        mean = ""
        if cash["donations"]:
            mean = (_rubles(cash["gross"]) / cash["donations"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        sheet.set("C36", _Formula('IFERROR(ROUND(C8/C14,2),"")', mean))
        sources = []
        for source in self.snapshot.get("sources") or ():
            last_success = source.get("last_success")
            state = source.get("status")
            status = {"ok": "Обновлён", "error": "Ошибка загрузки"}.get(state, "Нет сведений")
            note = None
            if state == "error":
                note = "Показана последняя полная загрузка" if last_success else "Полных загрузок ещё не было"
            sources.append((source["name"], _timestamp(last_success) if last_success else None, status, note))
        if not sources:
            sources.append(("Сведения об источниках отсутствуют", None, None, None))
        sheet.fill(sources, filters=False, first=40)


_RULES = [
    ("Отчётный период", "Календарный месяц по дате операции, расхода или подтверждения оказанной помощи."),
    ("Источник финансовых данных", "Синтетический платёжный кабинет фонда «Рядом». Все денежные показатели приведены в рублях."),
    ("Успешные пожертвования", "Количество оплаченных операций с типом «Пожертвование». Возвраты учитываются отдельными строками."),
    ("Сумма пожертвований", "Полная сумма успешных пожертвований до комиссий и возвратов."),
    ("Комиссии", "Сумма комиссий по успешным пожертвованиям."),
    ("Возвращено", "Сумма оплаченных операций с типом «Возврат». Код исходной операции указан в реестре платежей."),
    ("Чистые поступления", "Сумма успешных пожертвований за вычетом комиссий и возвратов."),
    ("Регулярные пожертвования", "Успешные пожертвования с признаком регулярного платежа."),
    ("Доноры и частота", "Считаются разные коды доноров с успешными пожертвованиями за месяц. Операции без кода входят в общую сумму."),
    ("Среднее пожертвование", "Полная сумма успешных пожертвований, делённая на их число. При отсутствии таких платежей ячейка пуста."),
    ("Расходы", "Фактические расходы по дате записи в отдельном реестре программ."),
    ("Случаи оказания помощи", "Количество подтверждений в реестре помощи за выбранный месяц."),
    ("Семьи, получившие помощь", "Каждый код семьи учитывается один раз за месяц, в разрезе программ — один раз в каждой программе."),
    ("Предыдущий месяц", "Сравнение доступно для четырёх показателей. Изменение равно текущему значению за вычетом предыдущего."),
    ("Сверка по программам", "Разница между расчётом по реестрам и суммой по программам. Ноль означает совпадение итогов."),
]


def archive_download(workbook):
    """Use the product theme labels when serving a report saved with an earlier template."""
    theme_path = "xl/theme/theme1.xml"
    with ZipFile(BytesIO(workbook)) as source:
        if theme_path not in source.namelist():
            return workbook
        theme = source.read(theme_path)
        updated = re.sub(rb'(<a:(?:theme|clrScheme|fmtScheme)\b[^>]*?\bname=")[^"]*"',
                         rb'\g<1>Ryadom"', theme)
        if updated == theme:
            return workbook
        result = BytesIO()
        with ZipFile(result, "w") as target:
            for part in source.infolist():
                target.writestr(part, updated if part.filename == theme_path else source.read(part))
            target.comment = source.comment
        return result.getvalue()


def build_xlsx(snapshot, version=None):
    """Export the supplied period exactly as stored, including the detail of a saved version."""
    data = _MonthlyData(snapshot)
    programs = data.program_rows()
    donors = data.donor_rows()
    contents = {
        "Программы": programs,
        "Каналы": data.channel_rows(),
        "Платежи": _payment_rows(data.payments),
        "Расходы": [(e["id"], _day(e["date"]), e["program"], e["category"], _rubles(e["amount"])) for e in data.expenses],
        "Помощь": _aid_rows(data.aid),
        "Правила": _RULES,
        "Доноры": donors,
    }
    buffer = BytesIO()
    with ZipFile(_TEMPLATE) as template, ZipFile(buffer, "w") as out:
        paths = {f"xl/worksheets/sheet{i}.xml": name for i, name in enumerate(_TAB_NAMES, 1)}
        for part in template.infolist():
            content = template.read(part)
            name = paths.get(part.filename)
            if name:
                sheet = _Worksheet(content)
                if name == "Сверка":
                    data.summary(sheet, version, programs, donors)
                else:
                    sheet.set("C5", _Formula("'Сверка'!C5", _day(snapshot["month"] + "-01")))
                    sheet.fill(contents[name], filters=name != "Правила")
                content = sheet.bytes()
            out.writestr(part, content)
    return buffer.getvalue()
