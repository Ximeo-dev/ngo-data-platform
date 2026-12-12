"""Internal HTTP simulation of the payment portal and CRM; contains only synthetic data."""

from datetime import datetime, timedelta, timezone
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
import threading
from urllib.parse import parse_qs, urlsplit

from .connectors import SourceFiles, SOURCE_KINDS, crm_entries, _MOSCOW, _PACKET_WIDTH
from .connectors_http import HTTP_SOURCES, PAGE_SIZE


class Provider:
    def __init__(self, root):
        self.files = SourceFiles(root)
        self.files.ensure_seeded()

    def events(self, source, scenario, event_date=None, payment_id=None):
        count = self.files.stage(source, scenario, event_date, payment_id)
        return {"source": source, "records": count}

    def generate(self, stop, interval):
        while interval and not stop.wait(interval):
            moment = datetime.now(timezone.utc)
            for source in HTTP_SOURCES:
                try:
                    self.files.stage_live(source, moment)
                except (OSError, ValueError):
                    logging.exception("Не удалось создать событие источника %s", source)

    def maintain_calendar(self, stop, follow, ready=None):
        covered = {}
        while not stop.is_set():
            now = datetime.now(_MOSCOW)
            failed = False
            for source in SOURCE_KINDS:
                try:
                    self.files.fill_calendar(source, now, after=covered.get(source))
                    covered[source] = now
                except (OSError, ValueError):
                    failed = True
                    logging.exception("Не удалось дополнить историю источника %s", source)
            if ready is not None:
                ready.set()
            if not follow and not failed:
                return
            next_hour = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
            delay = max(0, (next_hour - datetime.now(_MOSCOW)).total_seconds())
            if stop.wait(min(delay, 30) if failed else delay):
                return

    def changes(self, source, after, until, limit):
        if (
            after < 0
            or (until is not None and until < after)
            or not 1 <= limit <= PAGE_SIZE
        ):
            raise ValueError("Некорректный диапазон HTTP-страницы")
        items, remaining, head = [], 0, 0
        packets = self.files._packets(source)
        if not packets:
            raise ValueError("Отсутствует исходная поставка")
        for number, path in enumerate(packets, 1):
            if number != int(path.stem):
                raise ValueError(f"Отсутствует пакет {number:08}")
            if number < after // _PACKET_WIDTH:
                continue
            if until is not None and number > until // _PACKET_WIDTH:
                break
            with path.open(encoding="utf-8-sig", newline="") as file:
                rows = (
                    (("payments", json.loads(line)) for line in file)
                    if source == "payments"
                    else crm_entries(json.load(file)["result"])
                )
                last_row = 0
                for index, (entity, record) in enumerate(rows, 1):
                    last_row = index
                    if index >= _PACKET_WIDTH:
                        raise ValueError("Превышен размер пакета")
                    seq = number * _PACKET_WIDTH + index
                    if until is not None and seq > until:
                        break
                    head = seq
                    if seq > after:
                        remaining += 1
                        if len(items) < limit:
                            items.append(
                                {"cursor": seq, "entity": entity, "record": record}
                            )
                if not last_row:
                    raise ValueError(f"Пустой пакет {number:08}")
                if (
                    number == after // _PACKET_WIDTH
                    and last_row < after % _PACKET_WIDTH
                ):
                    raise ValueError("Недоступен ранее выданный курсор поставщика")
        if head < after or (until is not None and head != until):
            raise ValueError("Недоступна запрошенная верхняя граница поставки")
        return {
            "source": source,
            "after": after,
            "head": head,
            "remaining": remaining,
            "items": items,
            "next": items[-1]["cursor"] if remaining > len(items) else None,
        }


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, provider, **kwargs):
        self.provider = provider
        super().__init__(*args, **kwargs)

    def json(self, status, data):
        encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def dispatch(self):
        url = urlsplit(self.path)
        if url.path == "/health" and self.command == "GET":
            return self.json(200, {"status": "ok"})
        path = url.path.strip("/").split("/")
        if len(path) != 3 or path[0] != "v1" or path[1] not in HTTP_SOURCES:
            return self.json(404, {"error": "Неизвестный учебный кабинет"})
        source, method = path[1:]
        try:
            if self.command == "GET" and method == "changes":
                query = parse_qs(url.query)
                after = int(query.get("after", ["0"])[0])
                until = int(query["until"][0]) if "until" in query else None
                limit = int(query.get("limit", [str(PAGE_SIZE)])[0])
                return self.json(
                    200, self.provider.changes(source, after, until, limit)
                )
            if self.command == "POST" and method == "events":
                size = int(self.headers.get("Content-Length", "0"))
                if not 1 <= size <= 1024:
                    raise ValueError("Некорректный размер события")
                body = json.loads(self.rfile.read(size))
                return self.json(201, self.provider.events(source, body["scenario"], body.get("date"), body.get("payment_id")))
            return self.json(404, {"error": "Неизвестный метод кабинета"})
        except (KeyError, ValueError, IndexError, TypeError, OSError) as exc:
            return self.json(400, {"error": str(exc)})

    do_GET = dispatch
    do_POST = dispatch

    def log_message(self, *_):
        pass


def make_server(provider, host="127.0.0.1", port=0):
    return ThreadingHTTPServer((host, port), partial(Handler, provider=provider))


if __name__ == "__main__":
    interval = int(os.getenv("EVENT_INTERVAL", "30"))
    if interval < 0:
        raise SystemExit("Интервал генерации должен быть равен нулю или больше")
    root = os.getenv("SOURCE_DIR", "var/sources")
    provider = Provider(root)
    server = make_server(provider, "0.0.0.0", int(os.getenv("PROVIDER_PORT", "8090")))
    stop = threading.Event()
    worker = threading.Thread(target=provider.generate, args=(stop, interval), daemon=True)
    if os.getenv("DEFER_CALENDAR") != "1":
        ready = threading.Event()
        calendar_worker = threading.Thread(target=provider.maintain_calendar, args=(stop, interval > 0, ready), daemon=True)
        calendar_worker.start()
        if not ready.wait(75):
            raise SystemExit("Не удалось подготовить календарную историю источников")
    worker.start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
        worker.join(timeout=5)
