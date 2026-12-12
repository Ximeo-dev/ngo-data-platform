"""HTTP interface, scheduler and Excel delivery for the PostgreSQL data platform."""
import argparse
import contextlib
import csv
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import logging
import mimetypes
import os
from pathlib import Path
import re
import threading
from urllib.parse import parse_qs, urlparse
import uuid

from psycopg import Error as DatabaseError, sql

from backend.packet_watcher import watch_sources
from backend.auth import Accounts, REALM
from backend.db import connect
from backend.connectors_catalog import CATALOG, SOURCE_DESCRIPTIONS, SOURCE_NAMES
from backend.workbook import build_workbook, query_expression
from backend.workbook_feed import odata_response
from backend.reports import archive_download, build_xlsx
from backend.store import Store

BASE = Path(__file__).resolve().parent
WEB = BASE / "web"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MOSCOW = timezone(timedelta(hours=3))


def now():
    return datetime.now(MOSCOW).isoformat(timespec="seconds")


def totals(data):
    paid = [p for p in data["payments"] if p["status"] == "paid"]
    donations = [p for p in paid if p["kind"] == "payment"]
    net = sum(p["amount"] - p["fee"] for p in donations) - sum(
        p["amount"] for p in paid if p["kind"] == "refund"
    )
    return net, len(donations)


def payment_csv(data):
    out = io.StringIO(newline="")
    writer = csv.writer(out, delimiter=";")
    writer.writerow(["ID", "Дата операции", "Донор", "Канал", "Программа", "Тип", "Статус",
                     "Сумма, ₽", "Комиссия, ₽", "К зачислению, ₽", "Регулярный", "Исходный платёж"])
    def rub(n):
        return ("-" if n < 0 else "") + f"{abs(n)//100},{abs(n)%100:02d}"
    for p in data["payments"]:
        sign = -1 if p["kind"] == "refund" else 1
        net = (sign * p["amount"] - p["fee"]) if p["status"] == "paid" else 0
        writer.writerow([p["id"], p["date"], p["donor_id"], p["channel"], p["program"],
                         "Возврат" if sign == -1 else "Оплата",
                         {"paid": "Исполнен", "failed": "Ошибка", "pending": "В обработке"}[p["status"]],
                         rub(p["amount"]), rub(p["fee"]), rub(net), "Да" if p["recurring"] else "Нет",
                         p.get("original_id") or ""])
    return out.getvalue().encode("utf-8-sig")


def json_value(value):
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"Неподдерживаемый тип: {type(value).__name__}")


def parse_public_origin(value):
    if not value:
        return ""
    if not re.fullmatch(r"https://(?:[a-zA-Z0-9.-]+|\[[a-fA-F0-9:.]+\])(?::[0-9]+)?/?", value):
        raise ValueError("RYADOM_PUBLIC_ORIGIN должен быть HTTPS-адресом без пути, параметров и логина.")
    parsed = urlparse(value)
    if parsed.port == 0:
        raise ValueError("Некорректный порт RYADOM_PUBLIC_ORIGIN.")
    authority = parsed.netloc.lower()
    if parsed.port == 443:
        authority = authority.rsplit(":", 1)[0]
    return "https://" + authority


class Application:
    def __init__(self, dsn, interval, source_dir=None):
        self.dsn = dsn
        self.public_origin = parse_public_origin(os.environ.get("RYADOM_PUBLIC_ORIGIN"))
        self.accounts = Accounts(dsn)
        self.odata_user = os.environ.get("ODATA_USER")
        self.odata_password = os.environ.get("ODATA_PASSWORD")
        self.excel_pg_password = os.environ.get("EXCEL_READER_PASSWORD")
        self.accounts.initialize(self.odata_user, self.odata_password)
        self.store = Store(dsn, source_dir=source_dir)
        self.retry_interval = interval
        self.event_interval = int(os.getenv("EVENT_INTERVAL", "30"))
        self.stop_event = threading.Event()
        self.pg_server = "127.0.0.1:" + os.environ.get("EXCEL_PG_PORT", "55432")
        with connect(dsn) as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS report_files (
                id text PRIMARY KEY, version integer NOT NULL, month text NOT NULL, created_at timestamptz NOT NULL,
                net bigint NOT NULL, donations integer NOT NULL, workbook bytea NOT NULL,
                UNIQUE (month,version))""")

    @contextlib.contextmanager
    def reader(self):
        # All sheets of a workbook use one committed PostgreSQL snapshot.
        with connect(self.dsn) as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            def read_view(name, limit=None):
                if name not in CATALOG:
                    raise ValueError("Таблица не найдена в каталоге")
                spec = CATALOG[name]
                fields = sql.SQL(", ").join(sql.Identifier(c["name"]) for c in spec["columns"])
                keys = sql.SQL(", ").join(sql.Identifier(key) for key in spec["keys"])
                if limit is not None:
                    date_field = next((c["name"] for c in spec["columns"] if c["type"] == "date"), None)
                    # Several events can share a minute. Source sequence breaks ties across
                    # calendar, manual and automatic IDs, which have different prefixes.
                    if name == "payments":
                        keys = sql.SQL("""payment_date DESC, paid_time DESC,
                            (SELECT max(provider_seq) FROM public.history WHERE source='payments'
                             AND kind='payments' AND external_id=payment_id) DESC NULLS LAST, payment_id DESC""")
                    elif name == "crm_events":
                        keys = sql.SQL("""event_date DESC,
                            (SELECT max(provider_seq) FROM public.history WHERE source='crm'
                             AND kind='crm_events' AND external_id=event_id) DESC NULLS LAST, event_id DESC""")
                    elif date_field:
                        keys = sql.SQL("{} DESC, {}").format(sql.Identifier(date_field), keys)
                statement = sql.SQL("SELECT {} FROM analytics.{} ORDER BY {}").format(fields, sql.Identifier(name), keys)
                if limit is None:
                    return conn.execute(statement).fetchall()
                return conn.execute(statement + sql.SQL(" LIMIT %s"), (limit,)).fetchall()
            yield read_view

    def snapshot(self, month):
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
            raise ValueError("Ожидается месяц в формате ГГГГ-ММ")
        data = self.store.snapshot(month)
        today = now()[:10]
        current = today[:7]
        if current not in data["months"]:
            data["months"] = sorted([*data["months"], current])
        if month not in data["months"]:
            raise ValueError("За выбранный месяц нет данных")
        for source in data["sources"]:
            source.update(SOURCE_DESCRIPTIONS[source["id"]])
        data["today"] = today
        data["event_seconds"] = self.event_interval
        data["retry_seconds"] = self.retry_interval
        return data

    def live_payment(self):
        today = datetime.now(MOSCOW).date()
        with connect(self.dsn) as conn:
            row = conn.execute(
                """SELECT id, date, time, amount FROM payments p
                   WHERE kind='payment' AND status='paid' AND date BETWEEN %s AND %s
                   ORDER BY date DESC, time DESC,
                     (SELECT max(provider_seq) FROM history
                      WHERE source='payments' AND kind='payments' AND external_id=p.id) DESC NULLS LAST,
                     id DESC LIMIT 1""", (today.replace(day=1), today)
            ).fetchone()
            sources = conn.execute("SELECT source AS id, state AS status, last_success FROM sources").fetchall()
        return {"month": today.isoformat()[:7], "payment": row, "event_seconds": self.event_interval,
                "sources": sources}

    def exports(self, month):
        with connect(self.dsn) as conn:
            rows = conn.execute("""SELECT id,version,month,created_at,net,donations FROM report_files
                                   WHERE month=%s ORDER BY version DESC""", (month,))
            return [dict(row, url="/api/files/" + row["id"]) for row in rows]

    def archive(self, month):
        with connect(self.dsn) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtext('ryadom:archive'),hashtext(%s))", (month,))
            data = self.snapshot(month)
            version = conn.execute("SELECT COALESCE(MAX(version),0)+1 AS version FROM report_files WHERE month=%s",
                                   (month,)).fetchone()["version"]
            net, count = totals(data)
            item = dict(id=uuid.uuid4().hex, version=version, month=month,
                        created_at=now(), net=net, donations=count)
            conn.execute("""INSERT INTO report_files (id,version,month,created_at,net,donations,workbook)
                            VALUES (%(id)s,%(version)s,%(month)s,%(created_at)s,%(net)s,%(donations)s,%(workbook)s)""",
                         dict(item, workbook=build_xlsx(data, version=version)))
        return dict(item, url="/api/files/" + item["id"])



class Handler(BaseHTTPRequestHandler):
    server_version = "Ryadom/2.8"

    def __init__(self, *args, app, **kwargs):
        self.app = app
        super().__init__(*args, **kwargs)

    def send_content(self, content, mime, status=200, name=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        if status == 401:
            self.send_header("WWW-Authenticate", REALM)
        if status == 405:
            self.send_header("Allow", "GET, HEAD")
        if self.path.startswith("/odata"):
            self.send_header("OData-Version", "4.0")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        if name:
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def send_json(self, result, status=200):
        self.send_content(json.dumps(result, ensure_ascii=False, default=json_value).encode(), "application/json; charset=utf-8", status)

    def request_origin(self):
        host = self.headers.get("Host", "").lower()
        if self.app.public_origin:
            public = urlparse(self.app.public_origin)
            if host == public.netloc or (not public.port and host == public.netloc + ":443"):
                return self.app.public_origin
        port = self.server.server_port
        if host in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            return "http://" + host
        return None

    def do_GET(self):
        self.process()

    def do_HEAD(self):
        self.process()

    def do_POST(self):
        self.process()

    def process(self):
        try:
            origin = self.request_origin()
            if not origin:
                return self.send_json({"error": "Адрес сервера не зарегистрирован в настройках платформы."}, 403)
            url = urlparse(self.path)
            if self.command in ("GET", "HEAD") and url.path == "/api/health":
                try:
                    with connect(self.app.dsn) as conn:
                        conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
                except DatabaseError:
                    return self.send_json({"app": "ryadom", "status": "unavailable"}, 503)
                return self.send_json({"app": "ryadom", "status": "ok"})
            query = parse_qs(url.query)
            month = query.get("month", [now()[:7]])[0]
            feed_url = (self.app.public_origin or origin) + "/odata/"
            if url.path == "/odata" or url.path.startswith("/odata/"):
                if not self.app.accounts.verify(self.headers.get("Authorization")):
                    return self.send_json({"error": "Введите логин и пароль для подключения Excel."}, 401)
                if self.command == "POST":
                    return self.send_json({"error": "Канал OData доступен только для чтения."}, 405)
                with self.app.reader() as read:
                    status, mime, body = odata_response(url.path, query, read, feed_url=feed_url,
                                                        accept=self.headers.get("Accept", ""))
                return self.send_content(body, mime, status)
            if self.command == "POST":
                if self.headers.get("Origin", origin) != origin:
                    return self.send_json({"error": "Используйте страницу платформы."}, 403)
                if self.headers.get_content_type() != "application/json":
                    return self.send_json({"error": "Требуется JSON"}, 415)
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 16384:
                    raise ValueError("Некорректный размер запроса")
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError("Некорректный формат запроса")
                if url.path == "/api/exports":
                    return self.send_json(self.app.archive(data.get("month", month)), 201)
                if url.path in ("/api/sync", "/api/stage"):
                    scenario, source = data.get("scenario", "normal"), data.get("source", "payments")
                    if source not in SOURCE_NAMES or scenario not in ("normal","new","pending","refund","correction","failure"):
                        raise ValueError("Неизвестный источник или сценарий")
                    fn = self.app.store.sync if url.path == "/api/sync" else self.app.store.stage
                    try:
                        result = fn(scenario=scenario, source=source, event_date=data.get("date"), payment_id=data.get("payment_id"))
                    except OSError:
                        return self.send_json({"error": "Источник недоступен. Проверьте подключение и повторите попытку."}, 503)
                    return self.send_json(result)
                return self.send_json({"error": "Действие не найдено"}, 404)
            if url.path == "/api/excel-credentials":
                if self.app.public_origin:
                    return self.send_json({"message": "Для подключения используйте персональные реквизиты, выданные администратором."})
                if (self.headers.get("Origin", origin) != origin or
                        self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site")):
                    return self.send_json({"error": "Откройте раздел «Как подключиться» на платформе."}, 403)
                mode = query.get("mode", [""])[0]
                if mode == "mac":
                    login, password = self.app.odata_user, self.app.odata_password
                    if not password or not self.app.accounts.verify_password(login, password):
                        return self.send_json({"message": "Для OData используйте актуальные реквизиты, выданные администратором."})
                elif mode == "postgres":
                    login, password = "excel_reader", self.app.excel_pg_password
                    if not password:
                        return self.send_json({"message": "Для PostgreSQL используйте реквизиты читателя, выданные администратором."})
                else:
                    raise ValueError("Выберите вариант Excel")
                return self.send_json({"login": login, "password": password})
            if url.path == "/api/payment-options":
                day = date.fromisoformat(query.get("date", [""])[0])
                return self.send_json(self.app.store.payment_options(query.get("scenario", [""])[0], day))
            if url.path == "/api/live":
                return self.send_json(self.app.live_payment())
            if url.path == "/api/catalog":
                return self.send_json({"tables": CATALOG, "server": self.app.pg_server,
                                       "database": "ryadom", "user": "excel_reader", "odata": feed_url})
            if url.path.startswith("/api/tables/"):
                name = url.path.removeprefix("/api/tables/")
                if name not in CATALOG:
                    return self.send_json({"error": "Витрина не найдена"}, 404)
                if query.get("format") == ["m"]:
                    mode = query.get("mode", ["postgres"])[0]
                    if mode not in ("postgres", "mac"):
                        raise ValueError("Выберите вариант Excel")
                    return self.send_json({"query": query_expression(name, mode, self.app.pg_server,
                                                                    "ryadom", feed_url)})
                download = query.get("format") == ["csv"]
                with self.app.reader() as read:
                    rows = read(name, None if download else 6)
                if download:
                    output = io.StringIO(newline="")
                    writer = csv.writer(output, delimiter=";")
                    columns = CATALOG[name]["columns"]
                    writer.writerow([c["label"] for c in columns])
                    for record in rows:
                        writer.writerow([str(record[c["name"]]).replace(".", ",") if c["type"]=="decimal"
                                         else record[c["name"]] for c in columns])
                    return self.send_content(output.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8",
                                             name="ryadom-" + name + ".csv")
                return self.send_json({"rows": rows})
            if url.path == "/api/workbook":
                mode = query.get("mode", ["postgres"])[0]
                if mode not in ("postgres", "mac"):
                    raise ValueError("Выберите вариант рабочей книги")
                with self.app.reader() as read:
                    content = build_workbook(mode, read, pg_server=self.app.pg_server, database="ryadom", feed_url=feed_url)
                return self.send_content(content, XLSX, name=f"ryadom-workspace-{mode}.xlsx")
            if url.path == "/api/reconcile":
                self.app.snapshot(month)
                try:
                    return self.send_json(self.app.store.reconcile(month))
                except OSError:
                    return self.send_json({"error": "Платёжный кабинет недоступен. Повторите сверку позже."}, 503)
            if url.path == "/api/snapshot":
                return self.send_json(self.app.snapshot(month))
            if url.path == "/api/exports":
                return self.send_json({"items": self.app.exports(month)})
            if url.path == "/api/download":
                data = self.app.snapshot(month)
                fmt = query.get("format", ["xlsx"])[0]
                if fmt == "csv":
                    return self.send_content(payment_csv(data), "text/csv; charset=utf-8",
                                             name=f"ryadom-payments-{month}.csv")
                if fmt != "xlsx":
                    raise ValueError("Неизвестный формат файла")
                return self.send_content(build_xlsx(data), XLSX, name=f"ryadom-{month}.xlsx")
            if re.fullmatch(r"/api/files/[a-f0-9]{32}", url.path):
                with connect(self.app.dsn) as conn:
                    row = conn.execute("SELECT workbook,month,version FROM report_files WHERE id=%s",
                                       (url.path.split("/")[-1],)).fetchone()
                if row:
                    return self.send_content(archive_download(row["workbook"]), XLSX, name=f"ryadom-{row['month']}-v{row['version']}.xlsx")
                return self.send_json({"error": "Версия не найдена"}, 404)
            asset = WEB / ("index.html" if url.path == "/" else url.path.lstrip("/"))
            if WEB not in asset.resolve().parents or not asset.is_file():
                return self.send_json({"error": "Страница не найдена"}, 404)
            mime = mimetypes.guess_type(asset.name)[0] or "application/octet-stream"
            self.send_content(asset.read_bytes(), mime + ("; charset=utf-8" if mime.startswith("text/") else ""))
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (TypeError, ValueError) as exc:
            self.send_json({"error": str(exc)}, 400)
        except Exception:
            logging.exception("Ошибка запроса")
            self.send_json({"error": "Не удалось выполнить операцию. Подробности в окне сервера."}, 500)

    def log_message(self, fmt, *args):
        if len(args) > 1 and str(args[1]).startswith(("4", "5")):
            super().log_message("%s %s", self.command, args[1])


def main():
    parser = argparse.ArgumentParser(description="Платформа данных фонда «Рядом»")
    parser.add_argument("--port", type=int, default=int(os.environ.get("HTTP_PORT", "8765")))
    parser.add_argument("--retry-interval", "--interval", type=int, default=int(os.environ.get("RETRY_INTERVAL", "30")))
    args = parser.parse_args()
    if args.retry_interval < 1:
        parser.error("Интервал должен быть положительным")
    app = Application(os.environ.get("DATABASE_URL", ""), args.retry_interval)
    server = ThreadingHTTPServer((os.environ.get("HTTP_BIND","127.0.0.1"), args.port), partial(Handler, app=app))
    ready = threading.Event()
    worker = threading.Thread(target=watch_sources, args=(app.store, app.stop_event, app.retry_interval, ready), daemon=True)
    worker.start()
    try:
        if not ready.wait(120):
            raise SystemExit("Не удалось завершить начальную проверку источников")
        print(f"Рядом · PostgreSQL · http://127.0.0.1:{server.server_port}/", flush=True)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.stop_event.set()
        server.server_close()
        worker.join(timeout=10)


if __name__ == "__main__":
    main()
