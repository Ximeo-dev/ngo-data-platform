"""The importer consumes paginated upstream HTTP responses independently of its published database."""

from contextlib import contextmanager
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from backend.connectors_http import SourceAdapters
from backend.provider_service import make_server
from backend.store import Store
from tests.pg_case import isolated_database


@contextmanager
def cabinet(source_dir):
    server = make_server(source_dir)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield (
            f"http://127.0.0.1:{server.server_port}",
            server.RequestHandlerClass.keywords["provider"],
        )
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=3)


class HttpSourceTests(unittest.TestCase):
    def test_pagination_pins_head_while_new_source_records_arrive(self):
        with (
            tempfile.TemporaryDirectory() as upstream,
            tempfile.TemporaryDirectory() as client_dir,
            cabinet(upstream) as (url, _),
        ):
            adapter = SourceAdapters(client_dir, provider_url=url)
            items = adapter.read("payments")
            first = next(items)
            self.assertEqual(adapter.stage("payments", "new"), 3)
            snapshot = [first, *items]
            self.assertEqual(1355, len(snapshot))
            more = list(adapter.read("payments", snapshot[-1][0]))
            self.assertEqual(3, len(more))
            self.assertTrue(all(p["id"].startswith("RD-09-D") for _, _, p in more))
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
