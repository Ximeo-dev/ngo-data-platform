"""Verify what an Excel user sees after independent source deliveries."""

import csv
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from psycopg import sql

from backend.connectors_catalog import CATALOG
from backend.db import connect
from backend.store import Store
from tests.pg_case import isolated_database


class PublishedViewsTests(unittest.TestCase):
    def test_external_traffic_delivery_and_cross_source_views(self):
        with isolated_database() as dsn, tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            store = Store(dsn, folder)
            period = "2026-09-01"

            def metrics():
                with connect(dsn) as db:
                    return db.execute(
                        "SELECT * FROM analytics.campaign_performance WHERE month=%s AND campaign_id='medicine-1'",
                        (period,),
                    ).fetchone()

            with connect(dsn) as db:
                for view, description in CATALOG.items():
                    result = db.execute(
                        sql.SQL("SELECT * FROM analytics.{} LIMIT 1").format(
                            sql.Identifier(view)
                        )
                    )
                    self.assertIsNotNone(result.fetchone(), view)
                    self.assertEqual(
                        [field["name"] for field in description["columns"]],
                        [col.name for col in result.description],
                    )
                    keys = sql.SQL(",").join(
                        sql.Identifier(key) for key in description["keys"]
                    )
                    repeated = db.execute(
                        sql.SQL(
                            "SELECT {} FROM analytics.{} GROUP BY {} HAVING COUNT(*)>1 LIMIT 1"
                        ).format(keys, sql.Identifier(view), keys)
                    ).fetchone()
                    self.assertIsNone(repeated, view)
                monthly = db.execute(
                    "SELECT * FROM analytics.monthly_finance WHERE month=%s", (period,)
                ).fetchone()
                self.assertEqual(Decimal("351847.55"), monthly["net_rub"])
                self.assertEqual(190, monthly["donations"])
                self.assertEqual(19, monthly["families"])
                summed = db.execute(
                    "SELECT sum(net_rub) AS net, sum(donations) AS donations FROM analytics.campaign_performance WHERE month=%s",
                    (period,),
                ).fetchone()
                self.assertEqual(monthly["net_rub"], summed["net"])
                self.assertEqual(monthly["donations"], summed["donations"])
                channels = db.execute(
                    "SELECT sum(net_rub) AS net, sum(donations) AS donations, sum(fees_rub) AS fees, sum(refunds_rub) AS refunds FROM analytics.monthly_channels WHERE month=%s",
                    (period,),
                ).fetchone()
                self.assertEqual(monthly["net_rub"], channels["net"])
                self.assertEqual(monthly["fees_rub"], channels["fees"])
                self.assertEqual(monthly["refunds_rub"], channels["refunds"])
                self.assertEqual(monthly["donations"], channels["donations"])

            before = metrics()
            self.assertGreater(before["visits"], 0)
            self.assertGreater(before["online_donations"], 0)
            # Deliver the native file an external counter would publish, without using the demo-event helper.
            f = folder / "traffic" / "00000001.tsv"
            with f.open(encoding="utf-8-sig", newline="") as src:
                daily = next(
                    r
                    for r in csv.DictReader(src, delimiter="\t")
                    if r["ym:s:date"] == "2026-09-30"
                    and r["ym:s:lastUTMCampaign"] == "medicine-1"
                )
            packet = folder / "traffic" / "00000002.tsv"
            packet.write_text(
                "ym:s:date\tym:s:lastUTMCampaign\tym:s:visits\n"
                f"2026-09-30\tmedicine-1\t{int(daily['ym:s:visits']) + 19}\n",
                encoding="utf-8",
            )
            self.assertEqual(before, metrics())
            run = store.sync(source="traffic")
            self.assertEqual(
                ("ok", 0, 1), (run["status"], run["inserted"], run["updated"])
            )
            after = metrics()
            self.assertEqual(before["visits"] + 19, after["visits"])
            self.assertEqual(before["net_rub"], after["net_rub"])
            self.assertEqual(0, store.sync(source="traffic")["updated"])

            run = store.sync(scenario="new", event_date="2026-09-30", source="crm")
            self.assertEqual(1, run["inserted"])
            event_result = metrics()
            self.assertEqual(after["events"] + 1, event_result["events"])
            self.assertGreater(event_result["registrations"], after["registrations"])
            self.assertEqual(after["visits"], event_result["visits"])
            self.assertEqual(after["net_rub"], event_result["net_rub"])

            run = store.sync(scenario="new", event_date="2026-09-30", source="programs")
            self.assertEqual(2, run["inserted"])
            with connect(dsn) as db:
                updated = db.execute(
                    "SELECT * FROM analytics.monthly_finance WHERE month=%s", (period,)
                ).fetchone()
            self.assertEqual(monthly["families"] + 1, updated["families"])
            self.assertEqual(monthly["expenses_rub"] + 4250, updated["expenses_rub"])
            self.assertEqual(monthly["net_rub"], updated["net_rub"])
