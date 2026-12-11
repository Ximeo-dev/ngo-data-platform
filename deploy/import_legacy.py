"""One-way import of a local v1 database into an initialized PostgreSQL platform."""

import argparse
from contextlib import closing
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

import psycopg

# Docker invokes this file from /app/deploy; make the application package available.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.connectors import SourceFiles
from backend.db import connect
from backend.seed import RECEIVED_SERVICES
from backend.store import Store, _publish, _now

_SOURCES = ("payments", "programs")
_TABLES = {"payments": ("payments",), "programs": ("expenses", "aid")}


def open_legacy(path):
    if not path.is_file():
        raise ValueError(f"Файл старой базы не найден: {path.name}")
    uri = path.resolve().as_uri() + "?mode=ro"
    # A stopped WAL-mode database on a read-only mount can lack its -shm file.
    # An immutable read is safe for the stopped, checkpointed copy only when there is no non-empty WAL.
    wal = Path(str(path) + "-wal")
    if not wal.exists() or wal.stat().st_size == 0:
        uri += "&immutable=1"
    connection = sqlite3.connect(uri, uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("BEGIN")
    if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
        connection.close()
        raise ValueError("Исходная SQLite не прошла проверку целостности.")
    return connection


def business_values(kind, payload):
    """The original v1 aid register used expense captions before the confirmation text was added."""
    result = dict(payload)
    if kind == "payments":
        result.pop("campaign_id", None)
    if kind == "aid":
        result["result"] = RECEIVED_SERVICES.get(result["result"], result["result"])
    return result


def legacy_changes(old, disk, source):
    boundary = old.execute(
        """SELECT max(h.provider_seq) FROM history h JOIN runs r ON r.id=h.run_id
           WHERE h.source=? AND r.trigger='initial' AND r.status='ok'""",
        (source,),
    ).fetchone()[0]
    state = old.execute("SELECT cursor FROM sources WHERE source=?", (source,)).fetchone()
    if boundary is None or state is None or state["cursor"] < boundary:
        raise ValueError(f"Не удалось подтвердить первоначальную загрузку {source}.")
    base_file = disk._packets(source)[0]
    if int(base_file.stem) != 1:
        raise ValueError(f"Первый пакет {source} отсутствует.")
    # SourceFiles has a packet-level cursor, unlike the global SQLite sequence.
    base = {}
    base_cursor = 0
    for new_seq, kind, payload in disk.read(source):
        if new_seq // 100_000 != 1:
            break
        base[kind, payload["id"]] = business_values(kind, payload)
        base_cursor = new_seq
    initial, published, changes = {}, {}, []
    committed_rows = 0
    for row in old.execute(
        "SELECT seq,kind,external_id,payload FROM provider_events WHERE source=? ORDER BY seq", (source,)
    ):
        kind = row["kind"]
        payload = json.loads(row["payload"])
        if kind not in _TABLES[source] or payload["id"] != row["external_id"]:
            raise ValueError("Неподдерживаемая старая запись или конфликт исходного ID.")
        key = (kind, row["external_id"])
        if row["seq"] <= boundary:
            initial[key] = business_values(kind, payload)
        else:
            changes.append((kind, payload))
            committed_rows += int(row["seq"] <= state["cursor"])
        if row["seq"] <= state["cursor"]:
            published[key] = business_values(kind, payload)
    if initial != base:
        raise ValueError(f"Начальный набор {source} отличается от синтетической базы этой версии.")
    # A direct edit outside the original event stream cannot be reconstructed reliably.
    actual = {}
    for kind in _TABLES[source]:
        for row in old.execute(f"SELECT * FROM {kind}"):
            actual[kind, row["id"]] = business_values(kind, row)
    if actual != published:
        raise ValueError(f"Опубликованные строки {source} расходятся с исходной лентой SQLite.")
    return base_cursor, changes, committed_rows, base_file


def copy_versions(old, conn):
    added = 0
    for row in old.execute(
        "SELECT id,version,month,created_at,net,donations,workbook FROM report_files ORDER BY month,version"
    ):
        known = conn.execute(
            "SELECT * FROM report_files WHERE id=%s OR (month=%s AND version=%s)",
            (row["id"], row["month"], row["version"]),
        ).fetchall()
        if known:
            match = known[0]
            if (
                len(known) != 1
                or any(match[k] != row[k] for k in ("id", "version", "month", "net", "donations"))
                or match["created_at"] != datetime.fromisoformat(row["created_at"])
                or bytes(match["workbook"]) != row["workbook"]
            ):
                raise ValueError(f"Конфликт сохранённого отчёта {row['month']} v{row['version']}.")
            continue
        conn.execute(
            """INSERT INTO report_files(id,version,month,created_at,net,donations,workbook)
               VALUES(%s,%s,%s,%s,%s,%s,%s)""",
            tuple(row),
        )
        added += 1
    return added


def fingerprints(directory):
    return {
        f.relative_to(directory): hashlib.sha256(f.read_bytes()).digest()
        for f in directory.rglob("*")
        if f.is_file()
    }


def migrate(path, dsn, source_dir):
    disk = SourceFiles(source_dir)
    store = Store(dsn, source_dir=source_dir)
    with closing(open_legacy(path)) as old, connect(dsn) as conn:
        old_sources = {r[0] for r in old.execute("SELECT source FROM sources")}
        if old_sources != set(_SOURCES):
            raise ValueError("Состав источников отличается от поддерживаемой версии SQLite.")
        conn.execute("SELECT pg_advisory_xact_lock(71038, 2)")
        checkpoints = {s: store._lock_source(conn, s) for s in _SOURCES}
        report_count = copy_versions(old, conn)
        with tempfile.TemporaryDirectory(prefix=".prepare-v1-", dir=source_dir) as temporary:
            work = Path(temporary)
            staged = work / "packets"
            validation = SourceFiles(work / "validation")
            validation.root.mkdir()
            staged.mkdir()
            # This private view combines the original first packet with the proposed immutable overlay.
            (validation.root / "legacy-import").symlink_to(staged, target_is_directory=True)
            disk_keys = {}
            totals = {}
            for source in _SOURCES:
                base_cursor, records, committed_rows, first_packet = legacy_changes(old, disk, source)
                totals[source] = len(records)
                if not records:
                    continue
                (staged / source).mkdir()
                (validation.root / source).mkdir()
                os.link(first_packet, validation.root / source / first_packet.name)
                writer = SourceFiles(staged)
                for index in range(0, len(records), 10_000):
                    writer._write(source, 2 + index // 10_000, records[index : index + 10_000])
                local = disk.root / source
                if any((local / packet.name).exists() for packet in (staged / source).iterdir()):
                    raise ValueError(f"В источнике {source} уже есть свой пакет с тем же номером.")
                ready = []
                for i, (seq, kind, payload) in enumerate(validation.read(source, after=base_cursor)):
                    if business_values(kind, payload) != business_values(kind, records[i][1]):
                        raise ValueError(f"Формат нового источника не сохраняет запись {payload['id']}.")
                    ready.append((seq, kind, payload))
                if len(ready) != len(records):
                    raise ValueError(f"Расходится число записей источника {source}.")
                if checkpoints[source] > base_cursor and not (disk.root / "legacy-import").exists():
                    raise ValueError(f"В PostgreSQL уже есть собственные изменения {source}.")
                # Prove the entire import can be represented, including pending records, before
                # making the new external files visible. This savepoint is always rolled back.
                run_id = conn.execute("SELECT min(id) AS id FROM runs WHERE source=%s", (source,)).fetchone()[
                    "id"
                ]
                with conn.transaction(force_rollback=True):
                    for seq, kind, payload in ready:
                        if seq > checkpoints[source]:
                            _publish(conn, source, seq, kind, payload, run_id, _now())
                if committed_rows:
                    disk_keys[source] = ready[committed_rows - 1][0]

            if any(totals.values()):
                live = disk.root / "legacy-import"
                if live.exists():
                    if fingerprints(staged) != fingerprints(live):
                        raise ValueError(
                            "Уже перенесена другая версия исходной ленты. Требуется сверка изменений."
                        )
                else:
                    # All sources' packets become visible together. A killed process can repeat the
                    # import after this rename and before PostgreSQL commit, matching identical files.
                    os.rename(staged, live)
                for source, through in disk_keys.items():
                    if checkpoints[source] < through:
                        run = store._receive(conn, source, "migration", checkpoints[source], through=through)
                        if run["status"] != "ok" or store._lock_source(conn, source) != through:
                            raise ValueError(f"Не удалось опубликовать перенесённые записи: {run['message']}")
        return report_count, sum(totals.values())


def main():
    parser = argparse.ArgumentParser(
        description="Перенос синтетических событий и сохранённых Excel из SQLite"
    )
    parser.add_argument("database", type=Path, help="Старая, остановленная база или её согласованная копия")
    args = parser.parse_args()
    reports, events = migrate(
        args.database, os.environ.get("DATABASE_URL", ""), Path(os.environ.get("SOURCE_DIR", "var/sources"))
    )
    print(f"Добавлено архивных версий: {reports}. Проверено событий после начальной загрузки: {events}.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, sqlite3.Error, psycopg.Error, ValueError, KeyError) as error:
        sys.exit(f"Перенос остановлен: {error}")
