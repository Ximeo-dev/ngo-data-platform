"""Paginated connectors for the synthetic payment and CRM HTTP providers."""

import http.client
import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import build_opener, ProxyHandler, Request

from .connectors import SourceFiles, decode_crm, decode_payment
from .connectors_catalog import SOURCE_NAMES

HTTP_SOURCES = ("payments", "crm")
PAGE_SIZE = 200
_MAX_BYTES = 2 * 1024 * 1024


class SourceAdapters(SourceFiles):
    def __init__(self, root, provider_url=""):
        super().__init__(root)
        self.provider_url = (provider_url or "").rstrip("/")
        # Container-internal service names must not go through a host's corporate HTTP proxy.
        self._opener = build_opener(ProxyHandler({}))

    def _request(self, source, resource, args=None, body=None):
        url = f"{self.provider_url}/v1/{source}/{resource}"
        if args:
            url += "?" + urlencode(args)
        request = Request(
            url,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
        )
        try:
            with self._opener.open(request, timeout=5) as response:
                content = response.read(_MAX_BYTES + 1)
                if (
                    len(content) > _MAX_BYTES
                    or response.headers.get_content_type() != "application/json"
                ):
                    raise ValueError("Неверный формат или размер страницы")
            return json.loads(content)
        except HTTPError as exc:
            with exc:
                detail = ""
                try:
                    detail = json.loads(exc.read(4096)).get("error", "")
                except (ValueError, TypeError, AttributeError):
                    pass
            raise ValueError(
                f"{SOURCE_NAMES[source]}: ошибка HTTP {exc.code}. {detail}".strip()
            ) from exc
        except (URLError, OSError, http.client.HTTPException) as exc:
            raise OSError(
                f"{SOURCE_NAMES[source]}: не удалось получить полную HTTP-страницу"
            ) from exc

    def read(self, source, after=0):
        if source not in HTTP_SOURCES or not self.provider_url:
            yield from super().read(source, after)
            return
        cursor, head, expected = after, None, None
        while True:
            args = {"after": cursor, "limit": PAGE_SIZE}
            if head is not None:
                args["until"] = head
            page = self._request(source, "changes", args)
            remaining, items = page["remaining"], page["items"]
            if (
                page["source"] != source
                or page["after"] != cursor
                or type(page["head"]) is not int
                or type(remaining) is not int
                or remaining < 0
                or not isinstance(items, list)
                or len(items) != min(remaining, PAGE_SIZE)
            ):
                raise ValueError("Источник передал неполную HTTP-страницу")
            if head is None:
                head, expected = page["head"], remaining
            if page["head"] != head or expected != remaining or head < cursor:
                raise ValueError("Изменилась верхняя граница или размер HTTP-выборки")
            for item in items:
                seq = item["cursor"]
                if type(seq) is not int or not cursor < seq <= head:
                    raise ValueError(
                        "Нарушена последовательность курсоров HTTP-страницы"
                    )
                try:
                    kind, payload = (
                        decode_payment(item["record"])
                        if source == "payments"
                        else decode_crm(item["entity"], item["record"])
                    )
                except (TypeError, AttributeError, KeyError, ValueError) as exc:
                    raise ValueError(
                        f"Некорректная запись HTTP-источника {SOURCE_NAMES[source]}"
                    ) from exc
                yield seq, kind, payload
                cursor = seq
            expected -= len(items)
            if expected == 0:
                if page["next"] is not None or cursor != head:
                    raise ValueError("Источник не подтвердил конец HTTP-выборки")
                return
            if not items or page["next"] != cursor:
                raise ValueError("Отсутствует продолжение HTTP-страницы")

    def stage(self, source, scenario, event_date=None, payment_id=None):
        if source not in HTTP_SOURCES or not self.provider_url:
            return super().stage(source, scenario, event_date, payment_id)
        response = self._request(source, "events", body={"scenario": scenario, "date": event_date, "payment_id": payment_id})
        return response["records"]
