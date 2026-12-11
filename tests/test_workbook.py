from base64 import b64decode
from datetime import date, time
from decimal import Decimal
from io import BytesIO
import json
from pathlib import PurePosixPath
import posixpath
import struct
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from backend.connectors_catalog import CATALOG
from backend.workbook import build_workbook, TEMPLATE, VIEWS, X
from backend.workbook_feed import odata_response, EDM


def records(view):
    types = {"date": date(2026, 9, 1), "time": time(21, 33), "boolean": False,
             "integer": 3, "text": "Кампания", "decimal": Decimal("1234567890123456.78")}
    row = {c["name"]: types[c["type"]] for c in CATALOG[view]["columns"]}
    if view == "campaign_performance":
        row.update(campaign_id="TEST", online_donations=4, visits=20)
    return [row]


def mashup_parts(document):
    raw = b64decode(ET.fromstring(document).text)
    offset = 4
    parts = []
    for _ in range(4):
        length, = struct.unpack_from("<I", raw, offset)
        parts.append(raw[offset + 4:offset + 4 + length])
        offset += length + 4
    if offset != len(raw):
        raise AssertionError("Unexpected trailing bytes in MS-QDEFF package")
    return parts


class WorkingBookTests(unittest.TestCase):
    def test_connections_queries_destinations_and_personal_formula(self):
        for mode, source in [("postgres", "PostgreSQL.Database"), ("mac", "OData.Feed")]:
            with self.subTest(mode=mode), ZipFile(BytesIO(build_workbook(mode, records))) as z:
                self.assertIsNone(z.testzip())
                for name in z.namelist():
                    if name.endswith((".xml", ".rels")):
                        root = ET.fromstring(z.read(name))
                        if name.endswith(".rels"):
                            folder = str(PurePosixPath(name).parent.parent)
                            for rel in root:
                                target = rel.attrib["Target"]
                                full = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(folder, target))
                                self.assertIn(full, z.namelist())
                content_types = ET.fromstring(z.read("[Content_Types].xml"))
                mashup_type = next(p.get("ContentType") for p in content_types if p.get("PartName") == "/customXml/item1.xml")
                self.assertEqual(mashup_type, "application/xml")
                pack, permissions, meta, binding = mashup_parts(z.read("customXml/item1.xml"))
                if mode == "mac":
                    with ZipFile(TEMPLATE.with_name("mac_queries.zip")) as native:
                        for name in native.namelist():
                            self.assertEqual(z.read(name), native.read(name))
                else:
                    self.assertEqual(binding, b"\0")
                self.assertEqual(ET.fromstring(permissions).findtext("FirewallEnabled"), "true")
                with ZipFile(BytesIO(pack)) as inner:
                    section = inner.read("Formulas/Section1.m").decode("utf-8-sig")
                    self.assertEqual(section.count(source + "("), 3)
                    self.assertEqual(section.count("Table.RenameColumns("), 3)
                    self.assertNotIn("password", section.lower())
                mlen, = struct.unpack_from("<I", meta, 4)
                saved_queries = ET.fromstring(meta[8:8 + mlen]).findall(".//Entry[@Type='FillTarget']")
                names = VIEWS.keys() if mode == "mac" else VIEWS.values()
                self.assertEqual({q.get("Value")[1:] for q in saved_queries}, set(names))
                connections = ET.fromstring(z.read("xl/connections.xml"))
                self.assertEqual(len(connections), len(VIEWS))
                for i, (view, query_name) in enumerate(VIEWS.items(), 1):
                    if mode == "mac":
                        query_name = view
                    query = ET.fromstring(z.read(f"xl/queryTables/queryTable{i}.xml"))
                    table = ET.fromstring(z.read(f"xl/tables/table{i}.xml"))
                    connection = next(c for c in connections if c.get("id") == query.get("connectionId"))
                    self.assertEqual(connection.get("id"), query.get("connectionId"))
                    self.assertIn("Location=" + query_name, connection.find(X+"dbPr").get("connection"))
                    self.assertEqual(table.get("tableType"), "queryTable")
                    self.assertEqual(table.get("displayName"), query_name)
                    fields = query.findall(".//"+X+"queryTableField")
                    columns = table.findall(".//"+X+"tableColumn")
                    for col, field in zip(columns, fields):
                        self.assertEqual((col.get("name"), col.get("queryTableFieldId")),
                                         (field.get("name"), field.get("id")))
                    self.assertEqual(len(columns), len(CATALOG[view]["columns"]))
                personal = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
                value = personal.find(f".//{X}c[@r='C11']")
                self.assertEqual(value.findtext(X+"v"), "20")
                self.assertIn("C10/C9", value.findtext(X+"f"))
                self.assertIsNone(personal.find(X+"tableParts"))

    def test_refreshable_table_headers_and_saved_user_calculation(self):
        def traffic(visits):
            def read(view):
                rows = records(view)
                if view == "campaign_performance":
                    rows[0].update(campaign_id="medicine-1", visits=visits, online_donations=41)
                    rows.append(dict(rows[0], month=date(2027, 1, 1), visits=0, online_donations=2))
                return rows
            return read

        for mode in ("mac", "postgres"):
            with self.subTest(mode=mode):
                formulas = []
                for visits in (989, 1014):
                    with ZipFile(BytesIO(build_workbook(mode, traffic(visits)))) as z:
                        sheet = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
                        def cell(address):
                            return sheet.find(f".//{X}c[@r='{address}']")
                        self.assertEqual(cell("C6").findtext(".//" + X + "t"), "medicine-1")
                        self.assertEqual(cell("C9").findtext(X+"v"), str(visits))
                        self.assertEqual(cell("C10").findtext(X+"v"), "41")
                        self.assertAlmostEqual(float(cell("C11").findtext(X+"v")), 4100 / visits)
                        formulas.append(tuple(cell(a).findtext(X + "f") for a in ("C9", "C10", "C11")))
                self.assertEqual(*formulas)

    def test_nonstandard_mac_port_requires_a_new_native_connection(self):
        url = "http://127.0.0.1:8766/odata/"
        with self.assertRaisesRegex(ValueError, "8766/odata"):
            build_workbook("mac", records, feed_url=url)

    def test_mac_feed_can_navigate_and_refresh_with_typed_values(self):
        metadata = odata_response("/odata/$metadata", {}, records)
        self.assertEqual(metadata[0], 200)
        edmx = ET.fromstring(metadata[2])
        self.assertEqual(set(CATALOG), {v.get("Name") for v in edmx.findall(".//{" + EDM + "}EntitySet")})
        opts = {"$select": ["payment_id,gross_rub,payment_date"], "$top": ["1"], "$count": ["true"]}
        url = "/odata/payments"
        code, ct, body = odata_response(url, opts, records)
        self.assertEqual(code, 200)
        value = json.loads(body, parse_float=Decimal)
        self.assertEqual(value["@odata.count"], 1)
        self.assertEqual(value["value"][0]["gross_rub"], Decimal("1234567890123456.78"))
        self.assertEqual(value["value"][0]["payment_date"], "2026-09-01")
        wire = odata_response(url, opts, records, accept="application/json;IEEE754Compatible=true")
        self.assertIn("IEEE754Compatible=true", wire[1])
        self.assertEqual(json.loads(wire[2])["value"][0]["gross_rub"], "1234567890123456.78")
        self.assertEqual(odata_response("/odata/payments/$count", {}, records)[2], b"1")
        self.assertEqual(odata_response(url, {"$select": ["unknown"]}, records)[0], 400)
        self.assertEqual(odata_response("/odata/private", {}, records)[0], 404)
