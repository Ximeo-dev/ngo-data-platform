"""Integration tests use a uniquely named disposable PostgreSQL database."""

import os
import unittest
from contextlib import contextmanager
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo


@contextmanager
def isolated_database(dsn=None):
    admin_dsn = dsn or os.environ.get("TEST_DATABASE_URL")
    if not admin_dsn:
        raise unittest.SkipTest("Задайте TEST_DATABASE_URL для интеграционных тестов PostgreSQL.")
    name = "ryadom_test_" + uuid4().hex
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            yield make_conninfo(admin_dsn, dbname=name)
        finally:
            # Drop only the database this invocation created, including after a failed assertion.
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
