"""Check that stopping AutoRewarder never claims a personal Edge session."""

import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from src.api import AutoRewarderAPI
from src.emulator.driver import DriverManager


class EdgeOwnershipTests(TestCase):
    def test_only_an_exact_marked_profile_matches(self):
        profile = (
            r"C:\Users\Test User\AppData\Local\AutoRewarder\accounts\a[1]\EdgeProfile"
        )
        path, marker = DriverManager._edge_command_patterns(profile)

        def matches(cmd):
            return bool(re.search(path, cmd, re.I) and re.search(marker, cmd, re.I))

        self.assertTrue(
            matches(f'msedge.exe "--user-data-dir={profile}" --autorewarder-session')
        )
        self.assertTrue(
            matches(f'msedge.exe --user-data-dir="{profile}" --autorewarder-session')
        )
        self.assertFalse(
            matches(
                f'msedge.exe "--user-data-dir={profile}-other" --autorewarder-session'
            )
        )
        self.assertFalse(matches(f'msedge.exe "--user-data-dir={profile}"'))
        self.assertFalse(
            matches(
                f'msedge.exe "--user-data-dir={profile}" --autorewarder-session-other'
            )
        )
        self.assertFalse(
            matches(
                r'msedge.exe "--user-data-dir=C:\Users\Test User\Microsoft\EdgeProfile"'
            )
        )

    def test_personal_profile_is_not_managed(self):
        with TemporaryDirectory() as folder:
            tmp = os.path.realpath(folder)  # Windows may hand out a short name.
            with patch("src.emulator.driver.APP_DIR", tmp):
                personal = DriverManager(Path(tmp) / "EdgeProfile")
                own = DriverManager(Path(tmp) / "accounts" / "demo" / "EdgeProfile")
                self.assertIsNone(personal._managed_profile())
                self.assertEqual(Path(own._managed_profile()), Path(own.profile_path))

    def test_stop_uses_only_the_owned_process_handle_once(self):
        manager = DriverManager()
        own = Mock()
        own.poll.return_value = None
        manager._driver_processes = [own, own]
        with patch("src.emulator.driver.subprocess.run") as command:
            manager.kill_now()
        own.kill.assert_called_once_with()
        command.assert_not_called()

    def test_newest_version_wins_over_alphabetical_order(self):
        with TemporaryDirectory() as root:
            edge = Path(root) / "Edge"
            cache = Path(root) / ".cache" / "selenium" / "msedgedriver" / "win64"
            for version in ("152.0.4191.66", "152.0.4191.100", "99.0.1150.30"):
                (edge / version).mkdir(parents=True)
            for version in ("152.0.4191.9", "152.0.4191.70"):
                (cache / version).mkdir(parents=True)
                (cache / version / "msedgedriver.exe").touch()
            with patch.object(
                DriverManager,
                "edge_binary",
                staticmethod(lambda: str(edge / "msedge.exe")),
            ), patch("os.path.expanduser", return_value=root):
                self.assertEqual(DriverManager._edge_version(), "152.0.4191.100")
                self.assertEqual(
                    DriverManager(None)._msedgedriver_path(),
                    str(cache / "152.0.4191.70" / "msedgedriver.exe"),
                )

    def test_opening_the_app_does_not_run_edge_warmup(self):
        api = AutoRewarderAPI.__new__(AutoRewarderAPI)
        api._driver_loader_thread_started = False
        api.start_update_check = Mock()
        api.start_points_refresh = Mock()
        api.load_driver_in_background = Mock()
        with patch("src.phone_bridge.start_bridge"), patch(
            "src.api.threading.Thread"
        ) as thread:
            api.set_window(Mock())
        api.load_driver_in_background.assert_not_called()
        thread.assert_not_called()
