"""Transactional data service for the fictional «Рядом» foundation (PostgreSQL)."""

import calendar
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

from .connectors import (
    EXTRA_FIELDS,
    _PACKET_WIDTH,
    SOURCE_KINDS,
    SOURCE_NAMES,
    validate_extra,
)
from .connectors_http import SourceAdapters
from .db import connect, json_row
from .seed import CHANNELS, PROGRAMS

_FIELDS = {
    "payments": (
        "id",
        "date",
        "time",
        "program",
        "campaign",
        "campaign_id",
        "channel",
        "donor",
        "amount",
        "fee",
        "status",
        "recurring",
        "kind",
        "original_id",
    ),
    "expenses": ("id", "date", "program", "category", "amount"),
    "aid": ("id", "date", "program", "recipient", "expense_id", "result"),
}
_FIELDS.update(EXTRA_FIELDS)
_PROGRAM_LABELS = dict(PROGRAMS)
_CHANNEL_LABELS = dict(CHANNELS)
_DESCRIPTIONS = {
    "medicine": "Обследования и курсы реабилитации для детей.",
    "travel": "Проезд и проживание семей во время лечения.",
    "family": "Помощь семьям и консультации специалистов.",
}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _month_bounds(month):
    first = date.fromisoformat(month + "-01")
    return first, first.replace(day=calendar.monthrange(first.year, first.month)[1])


def _validate_record(conn, source, kind, payload):
    non_text_fields = {"amount", "fee", "recurring", "registrations", "visits"}
    for field in _FIELDS[kind]:
        value = payload[field]
        if field in non_text_fields or (field == "original_id" and value is None):
            continue
        if not isinstance(value, str):
            raise ValueError(f"В поле {field} ожидается текст.")
    if not isinstance(payload.get("id"), str) or not payload["id"]:
        raise ValueError("Источник передал запись без идентификатора.")
    if "program" in payload and payload["program"] not in _PROGRAM_LABELS:
        raise ValueError("Неизвестная программа.")
    if "date" in payload:
        try:
            event_date = date.fromisoformat(payload["date"])
        except (TypeError, ValueError):
            raise ValueError("Неверная календарная дата операции.") from None
        if event_date.isoformat() != payload["date"]:
            raise ValueError("Дата операции должна быть в формате ГГГГ-ММ-ДД.")
    if kind in EXTRA_FIELDS:
        validate_extra(source, kind, payload)
    if kind in ("payments", "expenses") and type(payload["amount"]) is not int:
        raise ValueError("Сумма должна быть целым числом копеек.")
    if kind == "payments":
        if payload["channel"] not in _CHANNEL_LABELS or type(payload["fee"]) is not int:
            raise ValueError("Неверный канал или комиссия платежа.")
        if type(payload["recurring"]) is not bool:
            raise ValueError("Признак регулярного платежа должен быть логическим.")
        if payload["kind"] == "refund":
            original = conn.execute(
                "SELECT amount,date FROM payments WHERE id=%s AND kind='payment' AND status='paid'",
                (payload["original_id"],),
            ).fetchone()
            if original is None or original["amount"] != payload["amount"] or payload["status"] != "paid":
                raise ValueError("Возврат должен быть связан с успешным платежом на ту же сумму.")
            if event_date < original["date"]:
                raise ValueError("Дата возврата не может быть раньше даты платежа.")


def _publish(conn, source, seq, kind, payload, run_id, stamp):
    if kind not in SOURCE_KINDS[source]:
        raise ValueError("Источник передал неизвестный тип записи.")
    _validate_record(conn, source, kind, payload)
    existing = conn.execute(
        """SELECT payload,provider_seq FROM history WHERE source=%s AND kind=%s AND external_id=%s
           ORDER BY provider_seq DESC LIMIT 1""",
        (source, kind, payload["id"]),
    ).fetchone()
    if existing and (existing["provider_seq"] >= seq or existing["payload"] == payload):
        return None
    if existing and kind == "payments":
        prior = existing["payload"]
        if (payload["kind"], payload["original_id"]) != (prior["kind"], prior["original_id"]):
            raise ValueError("Нельзя менять тип операции или привязку возврата.")
        refund = conn.execute(
            "SELECT amount,date FROM payments WHERE original_id=%s AND kind='refund'", (payload["id"],)
        ).fetchone()
        if refund and (payload["status"] != "paid" or payload["amount"] != refund["amount"]
                       or payload["date"] > refund["date"].isoformat()):
            raise ValueError("Изменение платежа противоречит проведённому возврату.")
    # Fields and table names come only from the registered connector schema.
    fields = _FIELDS[kind]
    columns = ",".join(fields)
    placeholders = ",".join("%s" for _ in fields)
    assignments = ",".join(f"{key}=excluded.{key}" for key in fields if key != "id")
    conn.execute(
        f"INSERT INTO {kind} ({columns}) VALUES ({placeholders}) ON CONFLICT(id) DO UPDATE SET {assignments}",
        tuple(payload[field] for field in fields),
    )
    conn.execute(
        """INSERT INTO history(source,kind,external_id,provider_seq,run_id,loaded_at,transform_version,payload)
           VALUES(%s,%s,%s,%s,%s,%s,1,%s)""",
        (source, kind, payload["id"], seq, run_id, stamp, Jsonb(payload)),
    )
    return bool(existing)


class Store:
    def __init__(self, dsn, source_dir=None, provider_url=None):
        self.dsn = dsn
        if provider_url is None and source_dir is None:
            provider_url = os.environ.get("PROVIDER_URL")
        self.files = SourceAdapters(
            Path(source_dir or os.environ.get("SOURCE_DIR", "var/sources")), provider_url
        )
        with connect(dsn) as conn:
            # One schema/fixture migration at a time, also when several app processes start simultaneously.
            conn.execute("SELECT pg_advisory_xact_lock(71038, 1)")
            self.files.ensure_seeded()
            for filename in ("schema.sql", "connectors.sql", "analytics.sql"):
                conn.execute(Path(__file__).with_name(filename).read_text(encoding="utf-8"))
            for source in SOURCE_NAMES:
                new = conn.execute(
                    "INSERT INTO sources(source) VALUES(%s) ON CONFLICT DO NOTHING RETURNING source",
                    (source,),
                ).fetchone()
                if new:
                    self._receive(conn, source, "initial", 0)
            conn.execute("INSERT INTO meta VALUES('schema_version','1') ON CONFLICT DO NOTHING")

    @staticmethod
    def _lock_source(conn, source):
        # Serialize this source's cursor and writes, allowing other sources to publish concurrently.
        return conn.execute(
            "SELECT cursor FROM sources WHERE source=%s FOR UPDATE",
            (source,),
        ).fetchone()["cursor"]

    def _receive(self, conn, source, trigger, cursor, partial=False, through=None):
        stamp = _now()
        run_id = conn.execute(
            """INSERT INTO runs(source,trigger,started_at,finished_at,status,records_read,inserted,updated,message)
               VALUES(%s,%s,%s,%s,'ok',0,0,0,'') RETURNING id""",
            (source, trigger, stamp, stamp),
        ).fetchone()["id"]
        inserted = updated = read = 0
        try:
            # psycopg creates a savepoint inside the outer transaction. A partial batch never leaks out.
            with conn.transaction():
                for seq, kind, payload in self.files.read(source, after=cursor):
                    if through is not None and seq > through:
                        break
                    read += 1
                    existed = _publish(conn, source, seq, kind, payload, run_id, stamp)
                    if partial:
                        raise ValueError(
                            "Источник прервал передачу пакета. Сохранена последняя полная загрузка."
                        )
                    if existed is not None:
                        updated += int(existed)
                        inserted += int(not existed)
                    cursor = seq
                if partial:
                    raise ValueError("Источник недоступен. Сохранена последняя полная загрузка.")
                conn.execute(
                    "UPDATE sources SET cursor=%s,last_success=%s,last_attempt=%s,state='ok' WHERE source=%s",
                    (cursor, stamp, stamp, source),
                )
        except (OSError, ValueError, KeyError, TypeError, psycopg.IntegrityError, psycopg.DataError) as error:
            status = "error"
            message = str(error).partition("\n")[0] or "Ошибка чтения источника."
            inserted = updated = 0
            conn.execute("UPDATE sources SET last_attempt=%s,state='error' WHERE source=%s", (stamp, source))
        else:
            status = "ok"
            message = (
                f"Добавлено записей: {inserted}. Обновлено: {updated}."
                if read
                else "Новых изменений в источнике нет."
            )
        row = conn.execute(
            """UPDATE runs SET status=%s,records_read=%s,inserted=%s,updated=%s,message=%s,finished_at=%s
               WHERE id=%s RETURNING *""",
            (status, read, inserted, updated, message, _now(), run_id),
        ).fetchone()
        return json_row(row)

    def sync(self, scenario="normal", source="payments", trigger="manual", *, event_date=None, payment_id=None, packet_number=None):
        if source not in SOURCE_NAMES:
            raise ValueError("Неизвестный источник.")
        if scenario not in ("normal", "new", "pending", "refund", "correction", "failure"):
            raise ValueError("Неизвестный сценарий загрузки.")
        if source != "payments" and scenario in ("pending", "refund", "correction"):
            raise ValueError("Этот сценарий доступен только для платёжного кабинета.")
        with connect(self.dsn) as conn:
            cursor = self._lock_source(conn, source)
            if packet_number is not None and cursor // _PACKET_WIDTH >= packet_number:
                return None  # The manual load or an earlier notification already consumed this packet.
            if trigger == "packet" and conn.execute(
                "SELECT state FROM sources WHERE source=%s", (source,)
            ).fetchone()["state"] == "error":
                # The notification from a failed manual load arrives after its transaction commits.
                # Leave the cursor untouched and ask the watcher to schedule the usual retry.
                return {"status": "error"}
            if scenario != "normal":
                self.files.stage(source, "new" if scenario == "failure" else scenario, event_date, payment_id)
            return self._receive(conn, source, trigger, cursor, partial=scenario == "failure")

    def payment_options(self, scenario, day):
        if scenario not in ("refund", "correction"):
            raise ValueError("Выберите возврат или исправление операции.")
        if scenario == "refund":
            earliest, status = date.min, "paid"
        else:
            earliest, status = day.replace(day=1), "pending"
        with connect(self.dsn) as conn:
            return conn.execute(
                """SELECT p.id, p.date, p.amount FROM payments p
                   WHERE p.date BETWEEN %s AND %s AND p.status=%s AND p.kind='payment'
                     AND NOT EXISTS (SELECT 1 FROM payments r WHERE r.original_id=p.id AND r.kind='refund')
                   ORDER BY p.date DESC, p.time DESC, p.id DESC""", (earliest, day, status)
            ).fetchall()

    def stage(self, scenario="new", source="payments", *, event_date=None, payment_id=None):
        if source not in SOURCE_NAMES or scenario not in ("new", "pending", "refund", "correction"):
            raise ValueError("Выберите допустимый источник и учебное событие.")
        if source != "payments" and scenario != "new":
            raise ValueError("Этот сценарий доступен только для платёжного кабинета.")
        with connect(self.dsn) as conn:
            self._lock_source(conn, source)
            self.files.stage(source, scenario, event_date, payment_id)
            return {
                "status": "ok",
                "source": source,
                "message": "Изменения готовы в источнике. Следующая загрузка перенесёт их в платформу.",
            }

    def snapshot(self, month="2026-09"):
        try:
            first_day = date.fromisoformat(month + "-01")
        except (TypeError, ValueError):
            raise ValueError("Выберите месяц в формате ГГГГ-ММ.") from None
        previous_month = (first_day - timedelta(days=1)).isoformat()[:7] if first_day > date.min else None
        with connect(self.dsn) as conn:
            # One read transaction supplies a consistent snapshot to UI and Excel during concurrent loads.
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            sources = self._sources(conn)
            runs = [
                json_row(row)
                for row in conn.execute(
                    "SELECT id,source,started_at,finished_at,status,inserted,updated,records_read,message,trigger FROM runs ORDER BY id DESC LIMIT 100"
                )
            ]
            months = [
                r["month"]
                for r in conn.execute("""
                SELECT DISTINCT to_char(date,'YYYY-MM') AS month FROM
                    (SELECT date FROM payments UNION ALL SELECT date FROM expenses UNION ALL SELECT date FROM aid
                     UNION ALL SELECT date FROM crm_events UNION ALL SELECT date FROM traffic_daily) AS periods
                ORDER BY month
            """)
            ]
            payments = self._payments(conn, month)
            expenses, aid = self._program_facts(conn, month)
            if previous_month in months:
                previous_expenses, previous_aid = self._program_facts(conn, previous_month)
                previous_payments = self._payments(conn, previous_month)
                received = [p for p in previous_payments if p["kind"] == "payment" and p["status"] == "paid"]
                returned = sum(
                    p["amount"] for p in previous_payments if p["kind"] == "refund" and p["status"] == "paid"
                )
                previous = {
                    "net": sum(p["amount"] - p["fee"] for p in received) - returned,
                    "expenses_total": sum(p["amount"] for p in previous_expenses),
                    "donations": len(received),
                    "families": len({a["family_id"] for a in previous_aid}),
                }
            else:
                previous = dict.fromkeys(("net", "expenses_total", "donations", "families"))
            return {
                "month": month,
                "months": months,
                "payments": payments,
                "expenses": expenses,
                "aid": aid,
                "programs": [{"name": name, "description": _DESCRIPTIONS[key]} for key, name in PROGRAMS],
                "sources": sources,
                "runs": runs,
                "previous": previous,
                "generated_at": _now(),
                "revision": conn.execute("SELECT count(*) AS version FROM history").fetchone()["version"],
            }

    @staticmethod
    def _payments(conn, month):
        data = []
        for record in conn.execute(
            """
            SELECT p.id,p.date,p.time,p.donor AS donor_id,p.channel,p.program,p.campaign,p.campaign_id,
                   p.amount,p.fee,p.status,p.kind,p.recurring,p.original_id,original.date AS original_date
            FROM payments p LEFT JOIN payments original ON original.id=p.original_id
            WHERE p.date>=%s AND p.date<=%s ORDER BY p.date DESC,p.time DESC,
                (SELECT max(provider_seq) FROM history
                 WHERE source='payments' AND kind='payments' AND external_id=p.id) DESC NULLS LAST, p.id DESC
        """,
            _month_bounds(month),
        ):
            item = json_row(record)
            item.update(
                channel=_CHANNEL_LABELS[item["channel"]],
                program=_PROGRAM_LABELS[item["program"]],
                recurring=bool(item["recurring"]),
            )
            data.append(item)
        return data

    @staticmethod
    def _program_facts(conn, month):
        period = _month_bounds(month)
        expenses = [
            json_row(row)
            for row in conn.execute(
                "SELECT id,date,program,category,amount FROM expenses WHERE date BETWEEN %s AND %s ORDER BY date DESC,id DESC",
                period,
            )
        ]
        aid = [
            json_row(row)
            for row in conn.execute(
                "SELECT id,date,program,recipient AS family_id,result AS service,expense_id FROM aid WHERE date BETWEEN %s AND %s ORDER BY date DESC,id DESC",
                period,
            )
        ]
        for record in expenses + aid:
            record["program"] = _PROGRAM_LABELS[record["program"]]
        return expenses, aid

    @staticmethod
    def _sources(conn):
        data = conn.execute(
            """SELECT s.source,s.last_success,s.state,
                      (SELECT COUNT(DISTINCT (h.kind,h.external_id)) FROM history h WHERE h.source=s.source) AS rows,
                      (SELECT message FROM runs r WHERE r.source=s.source ORDER BY id DESC LIMIT 1) AS message
               FROM sources s"""
        ).fetchall()
        by_id = {r["source"]: json_row(r) for r in data}
        return [
            {
                "id": key,
                "name": label,
                "last_success": by_id[key]["last_success"],
                "status": by_id[key]["state"],
                "rows": by_id[key]["rows"],
                "message": by_id[key]["message"] or "",
            }
            for key, label in SOURCE_NAMES.items()
        ]

    def reconcile(self, month="2026-09"):
        try:
            date.fromisoformat(month + "-01")
        except (TypeError, ValueError):
            raise ValueError("Выберите месяц в формате ГГГГ-ММ.") from None
        with connect(self.dsn) as conn:
            # Stage/receive lock the same cursor. The file snapshot and the published rows therefore
            # refer to the same point in the application's source timeline.
            conn.execute("SELECT cursor FROM sources WHERE source='payments' FOR SHARE")
            expected = {"donations": 0, "gross": 0, "fees": 0, "refunds": 0}
            for p in self.files.latest_payments().values():
                if p["date"][:7] != month or p["status"] != "paid":
                    continue
                if p["kind"] == "refund":
                    expected["refunds"] += p["amount"]
                else:
                    expected["donations"] += 1
                    expected["gross"] += p["amount"]
                    expected["fees"] += p["fee"]
            expected["net"] = expected["gross"] - expected["refunds"] - expected["fees"]
            published = {"donations": 0, "gross": 0, "fees": 0, "refunds": 0, "net": 0}
            for p in self._payments(conn, month):
                if p["status"] != "paid":
                    continue
                if p["kind"] == "refund":
                    published["refunds"] += p["amount"]
                    published["net"] -= p["amount"]
                else:
                    published["donations"] += 1
                    published["gross"] += p["amount"]
                    published["fees"] += p["fee"]
                    published["net"] += p["amount"] - p["fee"]
            labels = {
                "donations": "Успешные пожертвования",
                "gross": "Поступления до комиссии",
                "refunds": "Возвраты",
                "fees": "Комиссии",
                "net": "Чистые поступления",
            }
            rows = [
                {
                    "key": key,
                    "label": label,
                    "source": expected[key],
                    "published": published[key],
                    "unit": "count" if key == "donations" else "money",
                }
                for key, label in labels.items()
            ]
            return {"month": month, "ok": expected == published, "rows": rows, "checked_at": _now()}
