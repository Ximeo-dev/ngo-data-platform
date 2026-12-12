import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from backend.db import connect
from backend.store import Store
from tests.pg_case import isolated_database


def totals(snapshot):
    paid = [p for p in snapshot["payments"] if p["kind"] == "payment" and p["status"] == "paid"]
    refunds = [p for p in snapshot["payments"] if p["kind"] == "refund" and p["status"] == "paid"]
    return {
        "net": sum(p["amount"] - p["fee"] for p in paid) - sum(r["amount"] for r in refunds),
        "expenses_total": sum(e["amount"] for e in snapshot["expenses"]),
        "donations": len(paid),
        "families": len({a["family_id"] for a in snapshot["aid"]}),
    }


class StoreTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.dsn = stack.enter_context(isolated_database())
        self.source_dir = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.store = Store(self.dsn, self.source_dir)

    def test_seed_and_monthly_control_totals(self):
        september = self.store.snapshot("2026-09")
        august = self.store.snapshot("2026-08")
        self.assertEqual(9, len(september["months"]))
        self.assertEqual(
            dict.fromkeys(("net", "expenses_total", "donations", "families")),
            self.store.snapshot("2026-01")["previous"],
        )
        self.assertEqual(24242920, september["previous"]["net"])
        self.assertEqual(totals(august), september["previous"])
        self.assertEqual(21, len(september["aid"]))
        self.assertTrue(all(isinstance(p["amount"], int) for p in september["payments"]))
        self.assertTrue(all(p["date"].startswith("2026-09") for p in september["payments"]))
        self.assertEqual(september["payments"], Store(self.dsn, self.source_dir).snapshot()["payments"])

    def test_staged_batch_is_published_once_even_by_two_workers(self):
        before = self.store.snapshot()
        self.store.stage("new", event_date="2026-09-30")
        self.assertEqual(before["payments"], self.store.snapshot()["payments"])
        with ThreadPoolExecutor(2) as pool:
            loads = list(pool.map(lambda _: self.store.sync(), range(2)))
        self.assertEqual([0, 3], sorted(r["inserted"] for r in loads))
        after = self.store.snapshot()
        self.assertEqual(before["revision"] + 3, after["revision"])
        self.assertEqual(len(after["payments"]), len({p["id"] for p in after["payments"]}))

    def test_failed_receiver_retains_snapshot_then_restarts_from_checkpoint(self):
        before = self.store.snapshot()
        failed = self.store.sync("failure", event_date="2026-09-30")
        self.assertEqual("error", failed["status"])
        self.assertEqual(0, failed["inserted"])
        during = self.store.snapshot()
        self.assertEqual(before["revision"], during["revision"])
        self.assertEqual(before["payments"], during["payments"])
        self.assertEqual("error", during["sources"][0]["status"])
        self.assertEqual(before["sources"][0]["last_success"], during["sources"][0]["last_success"])
        restored = Store(self.dsn, self.source_dir)
        self.assertEqual(3, restored.sync()["inserted"])
        self.assertEqual(0, restored.sync()["inserted"])
        self.assertEqual("ok", restored.snapshot()["sources"][0]["status"])

    def test_file_notification_does_not_bypass_a_failed_delivery(self):
        failed = self.store.sync("failure", event_date="2026-09-30")
        notice = self.store.sync(trigger="packet", packet_number=2)
        self.assertEqual("error", notice["status"])
        self.assertEqual(failed["id"], self.store.snapshot()["runs"][0]["id"])
        self.store.stage("new", event_date="2026-09-30")
        self.assertEqual(6, self.store.sync(trigger="retry")["inserted"])
        self.assertIsNone(self.store.sync(trigger="packet", packet_number=3))

    def test_refund_cannot_predate_or_outlive_its_paid_charge(self):
        self.store.sync("new", event_date="2026-10-04")
        original = list(self.store.files.read("payments"))[-1][2]
        self.store.sync("refund", event_date="2026-10-05", payment_id=original["id"])
        refund = list(self.store.files.read("payments"))[-1][2]
        for invalid in (dict(refund, date="2026-10-03"), dict(original, status="failed"),
                        dict(original, amount=original["amount"] + 1)):
            with self.subTest(id=invalid["id"]), patch.object(
                self.store.files, "read", return_value=[(400001, "payments", invalid)]
            ):
                self.assertEqual("error", self.store.sync()["status"])
        self.assertEqual("ok", self.store.sync()["status"])

    def test_redelivered_record_is_ignored_and_invalid_page_is_atomic(self):
        before = self.store.snapshot()
        all_events = list(self.store.files.read("payments"))
        _, kind, payload = all_events[0]
        self.store.files._write("payments", 2, [(kind, payload)])
        self.assertEqual(0, self.store.sync()["updated"])
        self.assertEqual(before["revision"], self.store.snapshot()["revision"])
        cursor = list(self.store.files.read("payments"))[-1][0]

        self.store.stage("new", event_date="2026-09-30")
        batch = list(self.store.files.read("payments", after=cursor))
        self.assertGreater(len(batch), 1)
        seq, kind, payload = batch[-1]
        batch[-1] = (seq, kind, {**payload, "date": "2026-09-31"})
        with patch.object(self.store.files, "read", return_value=batch):
            self.assertEqual("error", self.store.sync()["status"])
        self.assertEqual(before["payments"], self.store.snapshot()["payments"])
        self.assertEqual(3, self.store.sync()["inserted"])

    def test_refund_is_a_linked_financial_event_and_correction_preserves_history(self):
        before = self.store.snapshot()
        known = {p["id"]: p for p in before["payments"]}
        result = self.store.sync("refund", event_date="2026-09-30")
        self.assertEqual(1, result["inserted"])
        after = self.store.snapshot()
        (refund,) = [p for p in after["payments"] if p["id"] not in known]
        original = known[refund["original_id"]]
        self.assertEqual(
            ("refund", "paid", 0, original["amount"]),
            (refund["kind"], refund["status"], refund["fee"], refund["amount"]),
        )
        self.assertEqual(totals(before)["net"] - refund["amount"], totals(after)["net"])
        self.assertEqual(1, self.store.sync("correction", event_date="2026-09-30")["updated"])
        corrected = self.store.snapshot()
        (changed,) = [p for p in corrected["payments"] if p["id"] in known and p != known[p["id"]]]
        self.assertEqual("pending", known[changed["id"]]["status"])
        self.assertEqual("paid", changed["status"])
        with connect(self.dsn) as conn:
            states = [
                r["status"]
                for r in conn.execute(
                    "SELECT payload->>'status' AS status FROM history WHERE external_id=%s ORDER BY revision",
                    (changed["id"],),
                )
            ]
        self.assertEqual(["pending", "paid"], states)

    def test_broken_payment_source_does_not_block_independent_traffic_update(self):
        baseline = {s["id"]: s for s in self.store.snapshot()["sources"]}
        self.assertEqual({"payments", "programs", "crm", "traffic"}, set(baseline))
        self.assertTrue(all(s["rows"] > 0 and s["status"] == "ok" for s in baseline.values()))
        error = self.store.sync("failure", event_date="2026-09-30")
        self.assertEqual("error", error["status"])
        loaded = self.store.sync("new", event_date="2026-09-30", source="traffic", trigger="schedule")
        self.assertEqual(("ok", 1, 0), (loaded["status"], loaded["updated"], loaded["inserted"]))
        sources = {s["id"]: s for s in self.store.snapshot()["sources"]}
        self.assertEqual("error", sources["payments"]["status"])
        self.assertEqual("ok", sources["traffic"]["status"])
        self.assertEqual(baseline["traffic"]["rows"], sources["traffic"]["rows"])

    def test_reconciliation_compares_independent_source_and_published_versions(self):
        for month in ("2026-08", "2026-09"):
            report = self.store.reconcile(month)
            self.assertTrue(report["ok"])
            (net,) = (r for r in report["rows"] if r["key"] == "net")
            self.assertEqual(totals(self.store.snapshot(month))["net"], net["published"])
        for scenario in ("new", "correction", "refund"):
            self.store.stage(scenario, event_date="2026-09-30")
            pending = self.store.reconcile("2026-09")
            self.assertFalse(pending["ok"])
            self.assertTrue(self.store.reconcile("2026-08")["ok"])
            self.assertTrue(any(r["source"] != r["published"] for r in pending["rows"]))
            self.store.sync()
            self.assertTrue(self.store.reconcile("2026-09")["ok"])

    def test_reopening_keeps_published_and_staged_changes(self):
        self.store.sync("new", event_date="2026-09-30")
        before = self.store.snapshot()
        self.store.stage("refund", event_date="2026-09-30")
        reopened = Store(self.dsn, self.source_dir)
        for key in ("payments", "aid", "expenses", "previous", "revision"):
            self.assertEqual(before[key], reopened.snapshot()[key])
        self.assertFalse(reopened.reconcile()["ok"])
        self.assertEqual(1, reopened.sync()["inserted"])
        self.assertTrue(reopened.reconcile()["ok"])


if __name__ == "__main__":
    unittest.main()
