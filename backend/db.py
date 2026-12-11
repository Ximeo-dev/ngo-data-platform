"""PostgreSQL connections shared by ingestion, reporting, and export archival."""

from datetime import date, datetime, time
from decimal import Decimal

import psycopg
from psycopg.rows import dict_row


def connect(dsn):
    return psycopg.connect(dsn, row_factory=dict_row, connect_timeout=10)


def json_row(row):
    """Convert a typed PostgreSQL row into the public JSON response format."""
    result = dict(row)
    for name, value in result.items():
        if isinstance(value, time):
            result[name] = value.isoformat(timespec="minutes")
        elif isinstance(value, (datetime, date)):
            result[name] = value.isoformat()
        elif isinstance(value, Decimal):
            # API monetary columns use integer kopecks, including sums of bigint.
            result[name] = int(value) if value == value.to_integral_value() else float(value)
    return result
