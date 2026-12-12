"""Wake the existing connectors when an immutable packet appears on the shared Docker volume."""

import logging
import re
from time import monotonic

from inotify_simple import INotify, flags

from .connectors import SOURCE_NAMES, _EXTENSIONS


def watch_sources(store, stop, retry_seconds, ready=None):
    mask = flags.CREATE | flags.MOVED_TO | flags.CLOSE_WRITE | flags.DELETE_SELF | flags.MOVE_SELF
    while not stop.is_set():
        try:
            with INotify() as watcher:
                root_watch = watcher.add_watch(store.files.root, flags.CREATE | flags.MOVED_TO)
                names = {}
                for source in SOURCE_NAMES:
                    try:
                        names[watcher.add_watch(store.files.root / source, mask)] = source
                    except FileNotFoundError:
                        pass  # The root watch will notice this directory's return.
                # Register watches first, then recover packets published while the application was down.
                pending = {source: ("startup", None) for source in SOURCE_NAMES}
                retry_at = {}
                while not stop.is_set():
                    for source, (trigger, number) in pending.items():
                        try:
                            result = store.sync(source=source, trigger=trigger, packet_number=number)
                            failed = result is not None and result["status"] == "error"
                        except Exception:
                            logging.exception("Ошибка загрузки источника %s", source)
                            failed = True
                        if failed:
                            retry_at[source] = monotonic() + retry_seconds
                        else:
                            retry_at.pop(source, None)
                    if ready is not None:
                        ready.set()
                    pending = {}
                    # The timeout only checks shutdown and failed jobs; idle sources are never queried here.
                    delay = max(0, min(retry_at.values()) - monotonic()) if retry_at else 1
                    for event in watcher.read(timeout=min(1000, int(delay * 1000) + 1)):
                        if event.mask & flags.Q_OVERFLOW:
                            pending = {source: ("startup", None) for source in SOURCE_NAMES}
                            break
                        if event.wd == root_watch:
                            if event.name in SOURCE_NAMES and event.mask & flags.ISDIR:
                                source = event.name
                                names[watcher.add_watch(store.files.root / source, mask)] = source
                                pending[source] = ("startup", None)
                            continue
                        if event.mask & (flags.IGNORED | flags.DELETE_SELF | flags.MOVE_SELF):
                            source = names.pop(event.wd, None)
                            if source:
                                pending[source] = ("startup", None)
                            continue
                        if event.wd not in names:
                            continue
                        source = names[event.wd]
                        match = re.fullmatch(r"([0-9]{8})" + re.escape(_EXTENSIONS[source]), event.name)
                        if match and source not in retry_at:
                            number = int(match[1])
                            previous = pending.get(source)
                            if previous is None or (previous[1] is not None and number > previous[1]):
                                pending[source] = ("packet", number)
                    for source, at in retry_at.items():
                        if at <= monotonic():
                            pending[source] = ("retry", None)
        except OSError:
            logging.exception("Не удалось наблюдать за каталогами источников")
            stop.wait(retry_seconds)
