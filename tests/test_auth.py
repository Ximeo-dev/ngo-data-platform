import base64
from functools import partial
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
import os
import secrets
import tempfile
import threading
import unittest
from unittest.mock import patch

from backend.auth import Accounts, credentials, main as manage_account, REALM
from server import Application, Handler, parse_public_origin
from tests.pg_case import isolated_database


def basic(login, password):
    token = base64.b64encode(f"{login}:{password}".encode()).decode("ascii")
    return "Basic " + token


class BasicHeaderTests(unittest.TestCase):
    def test_reads_utf8_and_rejects_malformed_credentials(self):
        password = secrets.token_hex() + ":я"
        self.assertEqual(credentials(basic("сотрудник", password)), ("сотрудник", password))
        for header in (None, "Bearer token", "Basic %%%", "Basic /w==",
                       basic("", password), basic("a\nb", password), basic("reader", "")):
            self.assertIsNone(credentials(header))

    def test_public_feed_requires_an_https_origin_without_credentials(self):
        self.assertEqual(parse_public_origin("https://DATA.example.org:443/"), "https://data.example.org")
        for origin in ("http://data.example.org", "https://tester@data.example.org", "https://host/path",
                       "https://host:72000", "https://host/?query"):
            with self.assertRaises(ValueError):
                parse_public_origin(origin)


class HttpAccountTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = cls.enterClassContext(isolated_database())
        folder = cls.enterClassContext(tempfile.TemporaryDirectory())
        cls.password = secrets.token_urlsafe(24)
        cls.pg_password = secrets.token_urlsafe(24)
        with patch.dict(os.environ, ODATA_USER="demo", ODATA_PASSWORD=cls.password, EXCEL_READER_PASSWORD=cls.pg_password):
            cls.app = Application(cls.dsn, 60, folder)
        cls.operator = basic("demo", cls.password)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, app=cls.app))
        worker = threading.Thread(target=cls.server.serve_forever, daemon=True)
        worker.start()
        cls.addClassCleanup(worker.join, 3)
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)

    def request(self, method, path, auth=None, **headers):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=15)
        try:
            if auth:
                headers["Authorization"] = auth
            body = None
            if method == "POST":
                headers["Content-Type"] = "application/json"
                body = b"{}"
            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()
            return response.status, response.headers, response.read()
        finally:
            conn.close()

    def test_only_odata_challenges_excel(self):
        for path in ("/odata", "/odata/", "/odata/$metadata", "/odata/payments"):
            for method in ("HEAD", "GET"):
                with self.subTest(path=path, method=method):
                    code, headers, body = self.request(method, path)
                    self.assertEqual(code, 401)
                    self.assertEqual(headers["WWW-Authenticate"], REALM)
                    if method == "HEAD":
                        self.assertEqual(body, b"")
            self.assertEqual(self.request("GET", path, basic("demo", "wrong"))[0], 401)
            self.assertEqual(self.request("GET", path, self.operator)[0], 200)
        code, headers, _ = self.request("POST", "/odata/payments", self.operator)
        self.assertEqual((code, headers["Allow"]), (405, "GET, HEAD"))

    def test_website_downloads_and_actions_open_without_login(self):
        for path in ("/", "/catalog.js", "/api/health", "/api/snapshot", "/api/reconcile", "/api/catalog",
                     "/api/workbook?mode=postgres", "/api/download?format=csv", "/api/tables/payments?format=csv",
                     "/api/exports"):
            with self.subTest(path=path):
                code, headers, _ = self.request("GET", path)
                self.assertEqual(code, 200)
                self.assertIsNone(headers["WWW-Authenticate"])
        self.assertEqual(self.request("GET", "/", basic("demo", "old-password"))[0], 200)
        for path in ("/api/stage", "/api/sync", "/api/exports"):
            self.assertEqual(self.request("POST", path, Origin="https://another.example")[0], 403)
        code, _, body = self.request("POST", "/api/exports")
        self.assertEqual(code, 201)
        self.assertEqual(self.request("GET", json.loads(body)["url"])[0], 200)

    def test_connection_details_return_only_the_selected_local_excel_login(self):
        for mode, login, password in (("mac", "demo", self.password), ("postgres", "excel_reader", self.pg_password)):
            path = "/api/excel-credentials?mode=" + mode
            code, headers, body = self.request("GET", path)
            self.assertEqual((code, headers["Cache-Control"]), (200, "no-store"))
            self.assertTrue(json.loads(body) == {"login": login, "password": password})
            self.assertEqual(self.request("GET", path, Origin="https://another.example")[0], 403)
            self.assertEqual(self.request("GET", path, **{"Sec-Fetch-Site":"cross-site"})[0], 403)
            self.assertEqual(self.request("GET", path, Host="other.example.org")[0], 403)
            with patch.object(self.app, "public_origin", "https://data.example.org"):
                for host in ("data.example.org", f"127.0.0.1:{self.server.server_port}"):
                    self.assertEqual(set(json.loads(self.request("GET", path, Host=host)[2])), {"message"})
        with patch.object(self.app, "odata_password", "previous-password"):
            self.assertEqual(set(json.loads(self.request("GET", "/api/excel-credentials?mode=mac")[2])), {"message"})
        self.assertEqual(self.request("GET", "/api/excel-credentials?mode=other")[0], 400)
        for path in ("/api/catalog", "/api/snapshot"):
            body = self.request("GET", path)[2]
            self.assertFalse(any(value.encode() in body for value in (self.password, self.pg_password)))

    def test_password_change_and_disable_apply_to_next_request_and_after_restart(self):
        old, new = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        self.app.accounts.create("аналитик", old)
        path = "/odata/"
        self.assertEqual(self.request("GET", path, basic("аналитик", old))[0], 200)
        self.app.accounts.change_password("аналитик", new)
        self.assertEqual(self.request("GET", path, basic("аналитик", old))[0], 401)
        self.assertEqual(self.request("GET", path, basic("аналитик", new))[0], 200)
        self.app.accounts.disable("аналитик")
        self.assertEqual(self.request("GET", path, basic("аналитик", new))[0], 401)
        fresh = Accounts(self.dsn)
        fresh.initialize("аналитик", old)
        self.assertIsNone(fresh.verify(basic("аналитик", old)))
        self.assertIsNone(fresh.verify(basic("аналитик", new)))
        fresh.initialize("demo", new)
        self.assertIsNone(fresh.verify(basic("demo", new)))
        self.assertEqual(fresh.verify(self.operator), "reader")

    def test_unconfigured_store_fails_closed(self):
        with isolated_database() as dsn:
            accounts = Accounts(dsn)
            accounts.initialize()
            self.assertIsNone(accounts.verify(self.operator))
            with self.assertRaises(ValueError):
                accounts.initialize("demo", None)

    def test_account_admin_commands_persist_changes(self):
        old, new = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        with patch.dict(os.environ, DATABASE_URL=self.dsn), patch("builtins.print"):
            for args, prompts in ((["create", "support", "--operator"], [old, old]),
                                  (["passwd", "support"], [new, new]), (["disable", "support"], [])):
                with patch("sys.argv", ["backend.auth", *args]), patch("getpass.getpass", side_effect=prompts):
                    manage_account()
                if args[0] == "create":
                    self.assertEqual(self.app.accounts.verify(basic("support", old)), "operator")
                elif args[0] == "passwd":
                    self.assertIsNone(self.app.accounts.verify(basic("support", old)))
                    self.assertEqual(self.app.accounts.verify(basic("support", new)), "operator")
                else:
                    self.assertIsNone(self.app.accounts.verify(basic("support", new)))

    def test_proxy_feed_addresses_and_write_origin_use_configured_https_host(self):
        origin = "https://data.example.org"
        with patch.object(self.app, "public_origin", origin):
            external = {"Host": "data.example.org"}
            code, _, body = self.request("GET", "/odata/", self.operator, **external)
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body)["@odata.context"], origin + "/odata/$metadata")
            code, _, body = self.request("GET", "/api/catalog", self.operator, **external)
            self.assertEqual(json.loads(body)["odata"], origin + "/odata/")
            self.assertEqual(self.request("GET", "/odata/", self.operator, Host="other.example.org")[0], 403)
            self.assertEqual(self.request("POST", "/api/exports", self.operator, Origin=origin, **external)[0], 201)
            self.assertEqual(self.request("POST", "/api/exports", self.operator,
                                          Origin="http://data.example.org", **external)[0], 403)
