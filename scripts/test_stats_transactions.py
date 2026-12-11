"""Exercise the statistics store with cooperating Python processes."""

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

from src.stats.manager import StatsManager


class StatsTransactionTests(TestCase):
    def test_two_processes_do_not_drop_writes(self):
        worker = (
            "from src.stats.manager import StatsManager; import sys;"
            "m=StatsManager(sys.argv[1]);"
            "[m.record_session(pc_searches=1) for _ in range(20)]"
        )
        with TemporaryDirectory() as root:
            path = str(Path(root) / "stats.json")
            children = [
                subprocess.Popen(
                    [sys.executable, "-B", "-c", worker, path],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                for _ in range(2)
            ]
            try:
                for child in children:
                    out, err = child.communicate(timeout=30)
                    self.assertEqual(child.returncode, 0, out + err)
            finally:
                for child in children:
                    if child.poll() is None:
                        child.kill()
                        child.communicate()
            data = StatsManager(path).get_stats()
            self.assertEqual(data["lifetime"]["pc_searches"], 40)
            self.assertEqual(data["lifetime"]["runs"], 40)
            self.assertEqual(list(Path(root).glob(".stats-*")), [])

    def test_corrupt_file_recovery_keeps_a_backup_under_lock(self):
        with TemporaryDirectory() as root:
            f = Path(root) / "stats.json"
            f.write_text("not JSON", encoding="utf-8")
            manager = StatsManager(str(f))
            self.assertEqual(manager.get_stats()["lifetime"]["runs"], 0)
            self.assertEqual(
                (Path(root) / "stats.json.backup").read_text(encoding="utf-8"),
                "not JSON",
            )
            manager.record_session(pc_searches=1)
            self.assertEqual(manager.get_stats()["lifetime"]["pc_searches"], 1)

    def test_temporary_windows_file_lock_retries_same_snapshot(self):
        import os
        from unittest.mock import patch

        with TemporaryDirectory() as root:
            manager = StatsManager(str(Path(root) / "stats.json"))
            manager.update_balance(1000)
            replace = os.replace
            calls = []

            def busy_once(source, dest):
                calls.append(source)
                if len(calls) == 1:
                    raise PermissionError("brief sharing violation")
                replace(source, dest)

            with patch("src.stats.manager.os.replace", side_effect=busy_once):
                manager.record_session(pc_searches=1)
            self.assertEqual(calls[0], calls[1])
            self.assertEqual(manager.get_stats()["lifetime"]["pc_searches"], 1)
