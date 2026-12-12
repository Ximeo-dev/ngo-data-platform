"""Filesystem adapters for four independent offline providers.

A provider publishes immutable, consecutively numbered packets. A cursor combines
the packet number and row number. Replaying a packet yields identical IDs and values.
The source directories are mounted separately from the PostgreSQL data directory.
"""

from contextlib import contextmanager
import csv
import fcntl
import json
import os
import random
import re
import tempfile
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from .calendar_history import calendar_batches
from .connectors_catalog import SOURCE_NAMES
from .seed import (
    CAMPAIGNS,
    PROGRAMS,
    payment_record,
    payment_seed,
    processing_fee,
    program_seed,
    refund_record,
)

SOURCE_KINDS = {
    "payments": ("payments",),
    "programs": ("expenses", "aid"),
    "crm": ("crm_campaigns", "crm_events"),
    "traffic": ("traffic_daily",),
}
EXTRA_FIELDS = {
    "crm_campaigns": ("id", "program", "campaign", "owner", "start_date"),
    "crm_events": ("id", "date", "campaign_id", "event_type", "registrations"),
    "traffic_daily": ("id", "date", "campaign_id", "visits"),
}
_EXTENSIONS = {
    "payments": ".ndjson",
    "programs": ".csv",
    "crm": ".json",
    "traffic": ".tsv",
}
_STATUS = {"SUCCESS": "paid", "PENDING": "pending", "DECLINED": "failed"}
_OPERATIONS = {"charge": "payment", "reversal": "refund"}
_MOSCOW = timezone(timedelta(hours=3))
_PACKET_WIDTH = 100_000
_CRM_CAMPAIGNS = tuple(
    {
        "id": f"{program}-{index}",
        "campaign": name,
        "program": program,
        "owner": "Команда фандрайзинга" if index == 1 else "Команда программ",
        "start_date": "2026-01-01",
    }
    for program, names in CAMPAIGNS.items()
    for index, name in enumerate(names, 1)
)
_TAGS = {c["campaign"]: c["id"] for c in _CRM_CAMPAIGNS}
_PROGRAM_COLUMNS = (
    "Тип строки",
    "Номер документа",
    "Дата",
    "Код программы",
    "Вид услуги",
    "Сумма, ₽",
    "Код семьи",
    "Расход-основание",
)
_TRAFFIC_COLUMNS = ("ym:s:date", "ym:s:lastUTMCampaign", "ym:s:visits")


def _money(text):
    if not isinstance(text, str) or not re.fullmatch(r"[0-9]+([.,][0-9]{1,2})?", text):
        raise ValueError("Ожидается сумма в рублях с точностью до копейки")
    return int(Decimal(text.replace(",", ".")) * 100)


def _rub(amount):
    return format(Decimal(amount).scaleb(-2), ".2f")


def _iso_day(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("Дата должна иметь формат ГГГГ-ММ-ДД")
    return value


def _count(text):
    if isinstance(text, bool) or not re.fullmatch(r"[0-9]+", str(text)):
        raise ValueError("Ожидается неотрицательное целое число")
    return int(text)


def _write_payments(file, records):
    status_codes = {v: k for k, v in _STATUS.items()}
    for kind, p in records:
        raw = {
            "transaction": p["id"],
            "type": "charge" if p["kind"] == "payment" else "reversal",
            "timestamp": f"{p['date']}T{p['time']}:00+03:00",
            "state": status_codes[p["status"]],
            "project": p["program"],
            "purpose": p["campaign"],
            "donor": {"ref": p["donor"]},
            "attribution": {
                "channel": p["channel"],
                "utm_campaign": p.get("campaign_id") or _TAGS[p["campaign"]],
            },
            "payment": {
                "currency": "RUB",
                "sum": _rub(p["amount"]),
                "provider_fee": _rub(p["fee"]),
            },
            "recurring": p["recurring"],
            "reverses": p["original_id"],
        }
        file.write(json.dumps(raw, ensure_ascii=False, separators=(",", ":")) + "\n")


def decode_payment(raw):
    payment = raw["payment"]
    if payment["currency"] != "RUB" or type(raw["recurring"]) is not bool:
        raise ValueError("Неизвестная валюта или неверный признак подписки")
    moment = datetime.fromisoformat(raw["timestamp"])
    if moment.utcoffset() is None:
        raise ValueError("В timestamp отсутствует часовой пояс")
    moment = moment.astimezone(_MOSCOW)
    return (
        "payments",
        {
            "id": raw["transaction"],
            "kind": _OPERATIONS[raw["type"]],
            "date": moment.date().isoformat(),
            "time": moment.strftime("%H:%M"),
            "status": _STATUS[raw["state"]],
            "program": raw["project"],
            "campaign": raw["purpose"],
            "campaign_id": raw["attribution"].get("utm_campaign") or "unattributed",
            "channel": raw["attribution"]["channel"],
            "donor": raw["donor"]["ref"],
            "amount": _money(payment["sum"]),
            "fee": _money(payment["provider_fee"]),
            "original_id": raw.get("reverses"),
            "recurring": raw["recurring"],
        },
    )


def _read_payments(file):
    for line in file:
        yield decode_payment(json.loads(line))


def _write_programs(file, records):
    writer = csv.writer(file, delimiter=";")
    writer.writerow(_PROGRAM_COLUMNS)
    for kind, record in records:
        expense = kind == "expenses"
        writer.writerow(
            [
                "Оплата" if expense else "Подтверждение",
                record["id"],
                date.fromisoformat(record["date"]).strftime("%d.%m.%Y"),
                record["program"],
                record["category"] if expense else record["result"],
                _rub(record["amount"]).replace(".", ",") if expense else "",
                record.get("recipient", ""),
                record.get("expense_id", ""),
            ]
        )


def _read_programs(file):
    reader = csv.DictReader(file, delimiter=";", strict=True)
    if tuple(reader.fieldnames or ()) != _PROGRAM_COLUMNS:
        raise ValueError("Изменился заголовок реестра программ")
    for row in reader:
        result = {
            "id": row["Номер документа"],
            "date": datetime.strptime(row["Дата"], "%d.%m.%Y").date().isoformat(),
            "program": row["Код программы"],
        }
        kind = row["Тип строки"]
        if kind == "Оплата":
            yield (
                "expenses",
                dict(
                    result, category=row["Вид услуги"], amount=_money(row["Сумма, ₽"])
                ),
            )
        elif kind == "Подтверждение":
            yield (
                "aid",
                dict(
                    result,
                    result=row["Вид услуги"],
                    recipient=row["Код семьи"],
                    expense_id=row["Расход-основание"],
                ),
            )
        else:
            raise ValueError("Неизвестный тип строки реестра программ")


def _write_crm(file, records):
    result = {"campaigns": [], "activities": []}
    for kind, record in records:
        if kind == "crm_campaigns":
            result["campaigns"].append(
                {
                    "XML_ID": record["id"],
                    "TITLE": record["campaign"],
                    "UF_PROGRAM": record["program"],
                    "RESPONSIBLE_TEAM": record["owner"],
                    "DATE_START": record["start_date"],
                }
            )
        else:
            result["activities"].append(
                {
                    "ID": record["id"],
                    "DEADLINE": record["date"],
                    "BINDING": {"CAMPAIGN": record["campaign_id"]},
                    "SUBJECT": record["event_type"],
                    "UF_REGISTERED": str(record["registrations"]),
                }
            )
    json.dump({"result": result}, file, ensure_ascii=False, separators=(",", ":"))


def crm_entries(result):
    for entity in ("campaigns", "activities"):
        for row in result[entity]:
            yield entity, row


def decode_crm(entity, row):
    if entity == "campaigns":
        return "crm_campaigns", {
            "id": row["XML_ID"],
            "campaign": row["TITLE"],
            "program": row["UF_PROGRAM"],
            "owner": row["RESPONSIBLE_TEAM"],
            "start_date": _iso_day(row["DATE_START"]),
        }
    if entity != "activities":
        raise ValueError("Неизвестный тип объекта CRM")
    return "crm_events", {
        "id": row["ID"],
        "date": _iso_day(row["DEADLINE"]),
        "campaign_id": row["BINDING"]["CAMPAIGN"],
        "event_type": row["SUBJECT"],
        "registrations": _count(row["UF_REGISTERED"]),
    }


def _read_crm(file):
    for entity, record in crm_entries(json.load(file)["result"]):
        yield decode_crm(entity, record)


def _write_traffic(file, records):
    writer = csv.writer(file, delimiter="\t")
    writer.writerow(_TRAFFIC_COLUMNS)
    for kind, record in records:
        writer.writerow([record["date"], record["campaign_id"], record["visits"]])


def _read_traffic(file):
    reader = csv.DictReader(file, delimiter="\t", strict=True)
    if tuple(reader.fieldnames or ()) != _TRAFFIC_COLUMNS:
        raise ValueError("Изменился заголовок сводки посещаемости")
    for row in reader:
        day = _iso_day(row["ym:s:date"])
        campaign = row["ym:s:lastUTMCampaign"] or "unattributed"
        yield (
            "traffic_daily",
            {
                "id": f"{day}:{campaign}",
                "date": day,
                "campaign_id": campaign,
                "visits": _count(row["ym:s:visits"]),
            },
        )


def validate_extra(source, kind, payload):
    if kind not in SOURCE_KINDS[source]:
        raise ValueError("Неожиданный тип записи источника")
    if any(
        value == "" or value is None
        for value in (payload[k] for k in EXTRA_FIELDS[kind])
    ):
        raise ValueError("Пропущено обязательное поле в источнике")
    if kind == "crm_campaigns" and payload["program"] not in dict(PROGRAMS):
        raise ValueError("Неизвестный код программы")
    _iso_day(payload.get("date") or payload["start_date"])
    for key in ("registrations", "visits"):
        if key in payload and (type(payload[key]) is not int or payload[key] < 0):
            raise ValueError("Некорректное значение счётчика")


def _seed_records(source):
    if source == "payments":
        for row in payment_seed():
            yield "payments", row
    elif source == "programs":
        for expense, aid in program_seed():
            yield "expenses", expense
            if aid:
                yield "aid", aid
    elif source == "crm":
        for row in _CRM_CAMPAIGNS:
            yield "crm_campaigns", row
        for month in range(1, 10):
            for i, campaign in enumerate(_CRM_CAMPAIGNS):
                yield (
                    "crm_events",
                    {
                        "id": f"CRM-{month:02}-{i + 1}",
                        "date": f"2026-{month:02}-{4 + i * 3:02}",
                        "campaign_id": campaign["id"],
                        "event_type": (
                            "Встреча сообщества",
                            "Вебинар",
                            "Благотворительная акция",
                        )[i % 3],
                        "registrations": 8 + (month * 7 + i * 13) % 43,
                    },
                )
    elif source == "traffic":
        rng = random.Random(79123)
        day = date(2026, 1, 1)
        while day < date(2026, 10, 1):
            for campaign in _CRM_CAMPAIGNS:
                yield (
                    "traffic_daily",
                    {
                        "date": day.isoformat(),
                        "campaign_id": campaign["id"],
                        "visits": rng.randint(8, 41) + day.month,
                    },
                )
            day += timedelta(days=1)


_WRITERS = {
    "payments": _write_payments,
    "programs": _write_programs,
    "crm": _write_crm,
    "traffic": _write_traffic,
}
_READERS = {
    "payments": _read_payments,
    "programs": _read_programs,
    "crm": _read_crm,
    "traffic": _read_traffic,
}


class SourceFiles:
    def __init__(self, root):
        self.root = Path(root)

    def _packets(self, source):
        if source not in SOURCE_KINDS:
            raise ValueError("Неизвестный источник")
        folder = self.root / source
        if not folder.is_dir():
            raise ValueError(f"{SOURCE_NAMES[source]}: каталог поставщика недоступен")
        ext = _EXTENSIONS[source]
        imported = self.root / "legacy-import" / source
        folders = (folder, imported) if imported.is_dir() else (folder,)
        packets = sorted(
            (
                p
                for parent in folders
                for p in parent.iterdir()
                if re.fullmatch(r"[0-9]{8}" + re.escape(ext), p.name)
            ),
            key=lambda p: p.name,
        )
        if len(packets) != len({p.name for p in packets}):
            raise ValueError(
                f"{SOURCE_NAMES[source]}: номер пакета поставщика встречается дважды"
            )
        return packets

    def _write(self, source, number, records):
        folder = self.root / source
        target = folder / f"{number:08}{_EXTENSIONS[source]}"
        # A complete immutable packet becomes visible in one operation. Atomic hard-link publication
        # also prevents two providers from overwriting one another when independently delivering files.
        temp = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", dir=folder, encoding="utf-8", newline="", delete=False
            ) as file:
                temp = Path(file.name)
                _WRITERS[source](file, records)
                file.flush()
                os.fsync(file.fileno())
            os.link(temp, target)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)

    def ensure_seeded(self):
        for source in SOURCE_KINDS:
            folder = self.root / source
            folder.mkdir(parents=True, exist_ok=True)
            if not (folder / f"00000001{_EXTENSIONS[source]}").exists():
                try:
                    self._write(source, 1, _seed_records(source))
                except FileExistsError:
                    pass  # Another initializer has just published exactly the same deterministic packet.

    def read(self, source, after=0):
        packets = self._packets(source)
        if not packets:
            raise ValueError(f"{SOURCE_NAMES[source]}: поставка данных отсутствует")
        previous = 0
        for path in packets:
            number = int(path.stem)
            if number != previous + 1:
                raise ValueError(
                    f"{SOURCE_NAMES[source]}: отсутствует пакет {previous + 1:08}"
                )
            previous = number
            if number < after // _PACKET_WIDTH:
                continue
            try:
                with path.open(encoding="utf-8-sig", newline="") as file:
                    index = 0
                    for index, (kind, record) in enumerate(_READERS[source](file), 1):
                        if index >= _PACKET_WIDTH:
                            raise ValueError("Превышен размер пакета")
                        seq = number * _PACKET_WIDTH + index
                        if seq > after:
                            yield seq, kind, record
                    if not index:
                        raise ValueError(f"Пустой пакет {number:08}")
                    if (
                        number == after // _PACKET_WIDTH
                        and index < after % _PACKET_WIDTH
                    ):
                        raise ValueError("Ранее загруженный пакет был обрезан")
            except (
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                csv.Error,
                IndexError,
            ) as error:
                raise ValueError(
                    f"{SOURCE_NAMES[source]}, {path.name}: {error}"
                ) from error
        if previous < after // _PACKET_WIDTH:
            raise ValueError(
                f"{SOURCE_NAMES[source]}: отсутствует ранее загруженный пакет"
            )

    def latest_payments(self):
        return {p["id"]: p for seq, kind, p in self.read("payments")}

    def _payment_changes(self, scenario, day, number, payment_id):
        now = datetime.now(_MOSCOW)
        if scenario in ("new", "pending"):
            rng = random.Random(f"manual:{day}:{number}")
            for index in range(1, (3 if scenario == "new" else 1) + 1):
                payment = payment_record(rng, day.month, day.day, index,
                                         status="paid" if scenario == "new" else "pending")
                payment.update(id=f"RD-{day:%Y%m}-D{number:08}-{index}", date=day.isoformat())
                if day == now.date():
                    payment["time"] = now.strftime("%H:%M")
                yield "payments", payment
            return
        records = self.latest_payments()
        expected = "paid" if scenario == "refund" else "pending"
        reversed_ids = {row["original_id"] for row in records.values() if row["kind"] == "refund"}
        eligible = (row for row in records.values()
                    if row["kind"] == "payment" and row["status"] == expected
                    and row["date"] <= day.isoformat() and row["id"] not in reversed_ids
                    and (scenario == "refund" or row["date"][:7] == day.strftime("%Y-%m"))
                    and (payment_id is None or row["id"] == payment_id))
        row = max(eligible, key=lambda p: (p["date"], p["time"], p["id"]), default=None)
        if row is None:
            raise ValueError("Для выбранной даты и операции нет подходящего платежа.")
        if scenario == "refund":
            refund = refund_record(row, day.isoformat())
            if day == now.date():
                refund["time"] = now.strftime("%H:%M")
            yield "payments", refund
        else:
            yield "payments", dict(row, status="paid", fee=processing_fee(row["amount"], row["channel"]))

    def _next_number(self, source):
        packets = self._packets(source)
        if not packets:
            raise ValueError("Отсутствует исходная поставка")
        return int(packets[-1].stem) + 1

    @contextmanager
    def _writer(self, source):
        # Both Docker services publish into this volume. Lock allocation and publication together.
        if source not in SOURCE_KINDS:
            raise ValueError("Неизвестный источник")
        fd = os.open(self.root / source, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def fill_calendar(self, source, through, after=None):
        through = through.astimezone(_MOSCOW)
        batches = list(calendar_batches(source, through, after))
        if not batches:
            return 0
        with self._writer(source):
            wanted = {(kind, row["id"]) for batch in batches for kind, row in batch}
            # Input packets are the durable ledger, including any previous partial run and user corrections.
            for _, kind, row in self.read(source):
                wanted.discard((kind, row["id"]))
            number = self._next_number(source)
            added = 0
            for batch in batches:
                missing = [(kind, row) for kind, row in batch if (kind, row["id"]) in wanted]
                if missing:
                    self._write(source, number, missing)
                    added += len(missing)
                    number += 1
            return added

    def stage_live(self, source, moment):
        with self._writer(source):
            self._stage_live(source, moment)

    def _stage_live(self, source, moment):
        moment = moment.astimezone(_MOSCOW)
        day = moment.date().isoformat()
        number = self._next_number(source)
        rng = random.Random(f"{source}:{day}:{number}")
        if source == "payments":
            record = payment_record(rng, moment.month, moment.day, number, status="paid")
            record.update(id=f"RD-L{number:08}", date=day, time=moment.strftime("%H:%M"))
            kind = "payments"
        elif source == "crm":
            kind = "crm_events"
            record = {
                "id": f"CRM-L{number:08}",
                "date": day,
                "campaign_id": rng.choice(_CRM_CAMPAIGNS)["id"],
                "event_type": "Регистрация на мероприятие",
                "registrations": 1,
            }
        else:
            raise ValueError("Источник не поддерживает поток событий")
        self._write(source, number, [(kind, record)])

    def stage(self, source, scenario, event_date=None, payment_id=None):
        with self._writer(source):
            return self._stage(source, scenario, event_date, payment_id)

    def _stage(self, source, scenario, event_date, payment_id):
        if scenario not in ("new", "pending", "correction", "refund") or (
            source != "payments" and scenario != "new"
        ):
            raise ValueError("Выберите допустимое событие источника")
        day = datetime.now(_MOSCOW).date() if event_date is None else date.fromisoformat(_iso_day(event_date))
        number = self._next_number(source)
        if source == "payments":
            changes = list(self._payment_changes(scenario, day, number, payment_id))
        elif source == "programs":
            expense_id = f"EX-{day:%Y%m}-D{number:04}"
            changes = [
                (
                    "expenses",
                    {
                        "id": expense_id,
                        "date": day.isoformat(),
                        "program": "travel",
                        "category": "Проезд к месту лечения",
                        "amount": 425000,
                    },
                ),
                (
                    "aid",
                    {
                        "id": f"AH-{day:%Y%m}-D{number:04}",
                        "date": day.isoformat(),
                        "program": "travel",
                        "recipient": f"B-D{number:04}",
                        "expense_id": expense_id,
                        "result": "Состоялась поездка к врачу",
                    },
                ),
            ]
        elif source == "crm":
            changes = [
                (
                    "crm_events",
                    {
                        "id": f"CRM-D{number:04}",
                        "date": day.isoformat(),
                        "campaign_id": "medicine-1",
                        "event_type": "Встреча сообщества",
                        "registrations": 15 + number,
                    },
                )
            ]
        elif source == "traffic":
            key = f"{day}:medicine-1"
            current = next(
                (
                    p
                    for _, _, p in reversed(list(self.read("traffic")))
                    if p["id"] == key
                ),
                None,
            )
            visits = (current["visits"] if current else 0) + 25
            changes = [
                (
                    "traffic_daily",
                    {
                        "id": key,
                        "date": day.isoformat(),
                        "campaign_id": "medicine-1",
                        "visits": visits,
                    },
                )
            ]
        self._write(source, number, changes)
        return len(changes)
