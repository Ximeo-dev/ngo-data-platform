"""The importer consumes paginated upstream HTTP responses independently of its published database."""

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from backend.connectors_http import SourceAdapters
from backend.db import connect
from backend.provider_service import Provider, make_server
from backend.store import Store
from tests.pg_case import isolated_database


@contextmanager
def cabinet(source_dir):
    provider = Provider(source_dir)
    server = make_server(provider)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield (
            f"http://127.0.0.1:{server.server_port}",
            provider,
        )
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=3)


class HttpSourceTests(unittest.TestCase):
    def test_empty_packet_cannot_be_skipped_by_later_deliveries(self):
        with tempfile.TemporaryDirectory() as upstream, cabinet(upstream) as (url, provider):
            provider.files._write("payments", 2, [])
            provider.files.stage("payments", "new", event_date="2026-10-04")
            for adapter in (provider.files, SourceAdapters(upstream, provider_url=url)):
                with self.subTest(adapter=type(adapter).__name__), self.assertRaisesRegex(ValueError, "Пустой пакет"):
                    list(adapter.read("payments"))

    def test_selected_date_and_payment_across_sources_and_months(self):
        with (
            isolated_database() as dsn,
            tempfile.TemporaryDirectory() as upstream,
            tempfile.TemporaryDirectory() as app_dir,
            cabinet(upstream) as (url, _),
        ):
            store = Store(dsn, app_dir, provider_url=url)
            day = "2028-02-29"
            for source in ("crm", "traffic", "programs", "payments"):
                store.sync("new", source=source, event_date=day)
                self.assertIn("2028-02", store.snapshot()["months"])
            february = store.snapshot("2028-02")
            for table, count in (("payments", 3), ("expenses", 1), ("aid", 1)):
                self.assertEqual([day] * count, [r["date"] for r in february[table]])
            with connect(dsn) as conn:
                for table in ("crm_events", "traffic_daily"):
                    self.assertEqual(1, conn.execute(f"SELECT count(*) AS n FROM {table} WHERE date=%s", (day,)).fetchone()["n"])
            target = february["payments"][1]
            self.assertTrue(any(r["id"] == target["id"] for r in store.payment_options("refund", datetime.fromisoformat(day).date())))
            store.sync("refund", event_date="2028-03-01", payment_id=target["id"])
            refund, = store.snapshot("2028-03")["payments"]
            self.assertEqual((target["id"], target["amount"]), (refund["original_id"], refund["amount"]))
            with self.assertRaises(ValueError):
                store.sync("refund", event_date="2028-03-02", payment_id=target["id"])
            store.sync("pending", event_date=day)
            candidate, = store.payment_options("correction", datetime.fromisoformat(day).date())
            self.assertEqual(1, store.sync("correction", event_date=day, payment_id=candidate["id"])["updated"])
            self.assertTrue(store.reconcile("2028-02")["ok"])
            self.assertTrue(store.reconcile("2028-03")["ok"])

    def test_live_events_pass_through_http_into_views_and_resume_after_restart(self):
        with (
            isolated_database() as dsn,
            tempfile.TemporaryDirectory() as upstream,
            tempfile.TemporaryDirectory() as app_dir,
            cabinet(upstream) as (url, provider),
        ):
            store = Store(dsn, app_dir, provider_url=url)
            before = store.snapshot("2026-09")["payments"]
            stop = Mock()
            provider.generate(stop, 0)
            stop.wait.assert_not_called()
            # One tick just after midnight in Moscow, the next after restarting the provider.
            moment = datetime(2026, 12, 31, 21, 12, tzinfo=timezone.utc)
            with patch("backend.provider_service.datetime") as clock:
                clock.now.return_value = moment
                for worker in (provider, Provider(upstream)):
                    stop.wait.side_effect = [False, True]
                    worker.generate(stop, 30)
            self.assertEqual([], store.snapshot("2027-01")["payments"])
            for source in ("payments", "crm"):
                self.assertEqual(2, store.sync(source=source)["inserted"])
                self.assertEqual(0, store.sync(source=source)["inserted"])
            rows = store.snapshot("2027-01")["payments"]
            self.assertEqual(["RD-L00000003", "RD-L00000002"], [p["id"] for p in rows])
            self.assertTrue(all((p["date"], p["time"]) == ("2027-01-01", "00:12") for p in rows))
            self.assertEqual(before, store.snapshot("2026-09")["payments"])
            with connect(dsn) as conn:
                events = conn.execute("SELECT event_date,registrations FROM analytics.crm_events WHERE event_id LIKE 'CRM-L%'").fetchall()
                self.assertEqual([("2027-01-01", 1)] * 2, [(str(e["event_date"]), e["registrations"]) for e in events])
                self.assertEqual(2, conn.execute("SELECT donations FROM analytics.monthly_finance WHERE month='2027-01-01'").fetchone()["donations"])

    def test_pagination_pins_head_while_new_source_records_arrive(self):
        with (
            tempfile.TemporaryDirectory() as upstream,
            tempfile.TemporaryDirectory() as client_dir,
            cabinet(upstream) as (url, _),
        ):
            adapter = SourceAdapters(client_dir, provider_url=url)
            items = adapter.read("payments")
            first = next(items)
            self.assertEqual(adapter.stage("payments", "new", event_date="2028-02-29"), 3)
            snapshot = [first, *items]
            self.assertEqual(1355, len(snapshot))
            more = list(adapter.read("payments", snapshot[-1][0]))
            self.assertEqual(3, len(more))
            self.assertTrue(all(p["date"] == "2028-02-29" for _, _, p in more))
            self.assertFalse((Path(client_dir) / "payments").exists())

    def test_broken_second_page_rolls_back_first_then_resumes(self):
        with (
            isolated_database() as dsn,
            tempfile.TemporaryDirectory() as upstream,
            tempfile.TemporaryDirectory() as app_dir,
            cabinet(upstream) as (url, provider),
        ):
            store = Store(dsn, app_dir, provider_url=url)
            original = store.snapshot()
            self.assertEqual(4, len(original["sources"]))
            self.assertTrue(all(s["status"] == "ok" for s in original["sources"]))
            store.stage(source="payments")
            upstream_page = provider.changes
            requests = 0

            def truncate_second_page(*args):
                nonlocal requests
                requests += 1
                result = upstream_page(*args)
                if requests == 2:
                    result["items"] = []
                return result

            with (
                patch("backend.connectors_http.PAGE_SIZE", 1),
                patch.object(provider, "changes", side_effect=truncate_second_page),
            ):
                failed = store.sync(source="payments")
            self.assertEqual("error", failed["status"])
            self.assertEqual(0, failed["inserted"])
            self.assertEqual(original["payments"], store.snapshot()["payments"])
            self.assertEqual(3, store.sync(source="payments")["inserted"])
            self.assertEqual(0, store.sync(source="payments")["inserted"])
            self.assertEqual(1, store.sync("new", source="crm")["inserted"])
            self.assertEqual(0, store.sync(source="crm")["inserted"])
