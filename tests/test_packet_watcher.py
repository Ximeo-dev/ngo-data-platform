from pathlib import Path
from queue import Empty, Queue
import tempfile
import threading
import unittest
from unittest.mock import Mock

from backend.connectors import SourceFiles, SOURCE_NAMES
from backend.packet_watcher import watch_sources


class PacketWatcherTests(unittest.TestCase):
    def test_idle_sources_and_retry_after_failed_delivery(self):
        with tempfile.TemporaryDirectory() as root:
            files = SourceFiles(Path(root))
            files.ensure_seeded()
            calls = Queue()

            def sync(*, source, trigger, packet_number):
                calls.put((source, trigger, packet_number))
                return {"status": "error" if trigger == "packet" else "ok"}

            store = Mock(files=files, sync=sync)
            stop = threading.Event()
            worker = threading.Thread(target=watch_sources, args=(store, stop, 1), daemon=True)
            worker.start()
            try:
                self.assertEqual({(s, "startup", None) for s in SOURCE_NAMES},
                                 {calls.get(timeout=5) for _ in SOURCE_NAMES})
                files.stage("traffic", "new", event_date="2027-01-03")
                self.assertEqual(("traffic", "packet", 2), calls.get(timeout=5))
                self.assertEqual(("traffic", "retry", None), calls.get(timeout=5))
                with self.assertRaises(Empty):
                    calls.get(timeout=1.2)
            finally:
                stop.set()
                worker.join(timeout=3)
                self.assertFalse(worker.is_alive())
