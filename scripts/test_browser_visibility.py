"""Headless mode never starts an off-screen or foreground window."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from src.api import AutoRewarderAPI
from src.dailytasks.new_dashboard import run_native_edge_streak
from src.emulator.driver import DriverManager


class BrowserVisibilityTests(TestCase):
    def test_hidden_driver_uses_native_headless_flag_without_window_position(self):
        with TemporaryDirectory() as root, patch("src.emulator.driver.APP_DIR", root):
            manager = DriverManager(Path(root) / "accounts" / "a" / "EdgeProfile", True)
            with (
                patch.object(manager, "close_running_edge"),
                patch.object(manager, "_edge_service"),
                patch("src.emulator.driver.time.sleep"),
                patch("src.emulator.driver.webdriver.Edge") as launch,
            ):
                manager.setup_driver()
            args = launch.call_args.kwargs["options"].arguments
            self.assertIn("--headless=new", args)
            self.assertFalse(any(arg.startswith("--window-position") for arg in args))

    def test_hidden_failure_does_not_fall_back_to_a_visible_window(self):
        with TemporaryDirectory() as root, patch("src.emulator.driver.APP_DIR", root):
            manager = DriverManager(Path(root) / "accounts" / "a" / "EdgeProfile", True)
            with (
                patch.object(manager, "close_running_edge"),
                patch.object(manager, "_edge_service"),
                patch.object(manager, "_attach_fallback") as fallback,
                patch("src.emulator.driver.time.sleep"),
                patch(
                    "src.emulator.driver.webdriver.Edge",
                    side_effect=RuntimeError("chrome instance exited"),
                ),
            ):
                with self.assertRaisesRegex(RuntimeError, "chrome instance exited"):
                    manager.setup_driver()
            fallback.assert_not_called()

    def test_native_launch_refuses_hidden_mode_before_opening_any_process(self):
        with patch("src.emulator.driver.subprocess.Popen") as launch:
            with self.assertRaisesRegex(RuntimeError, "visible Edge window"):
                DriverManager().start_native_edge("about:blank", hide=True)
        launch.assert_not_called()

    def test_visible_only_activity_is_not_reported_completed_in_hidden_mode(self):
        api = AutoRewarderAPI.__new__(AutoRewarderAPI)
        api.daily_set = Mock(edge_minutes_remaining=10)
        api.driver_manager = Mock(hide_browser=True)
        api._report = Mock()
        with patch("src.dailytasks.new_dashboard.run_native_edge_streak") as run:
            api._run_edge_browse_if_needed()
        run.assert_not_called()
        api.driver_manager.close_running_edge.assert_not_called()
        self.assertEqual(api._report.call_args.args[1], "skip")

    def test_direct_visible_only_entry_does_not_launch_in_hidden_mode(self):
        manager = DriverManager(hide_browser=True)
        log = Mock()
        with patch.object(manager, "start_native_edge") as start:
            run_native_edge_streak(log, None, 10, manager)
        start.assert_not_called()
        self.assertIn("hidden mode", log.call_args.args[0])
