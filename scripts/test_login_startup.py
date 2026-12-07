"""Regression tests for the Windows sign-in and scheduled entry points."""

import os
import runpy
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.api import AutoRewarderAPI


class LoginStartupTests(unittest.TestCase):
    def launch(self, api, *arguments):
        entry = Path(__file__).resolve().parents[1] / "AutoRewarder.py"
        api._login_autorun = AutoRewarderAPI._login_autorun.__get__(api)
        api.is_driver_loading = False
        api._webview_window = None
        api._manual_stop_requested = False
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(os.environ, {"LOCALAPPDATA": folder}),
            patch.object(sys, "argv", [str(entry), *arguments]),
            patch.object(sys, "excepthook"),
            patch.object(threading, "excepthook"),
            patch("AutoRewarder_CLI._create_headless_api", return_value=api),
            patch("AutoRewarder_CLI.console_log"),
            self.assertRaises(SystemExit) as result,
        ):
            runpy.run_path(str(entry), run_name="__main__")
        self.assertEqual(result.exception.code, 0)

    def test_sign_in_uses_pending_work_even_without_an_account_schedule(self):
        api = Mock()
        api.account_manager.get_current.return_value = {"first_setup_done": True}
        api.account_manager.list.return_value = []
        api._remaining_work.return_value = {
            "pending": True,
            "pc": 12,
            "mobile": 7,
            "reasons": ["PC 12", "Mobile 7"],
        }

        self.launch(api, "--headless", "--from-login")

        api.main.assert_called_once_with(12, 7, daily_only=False, run_context="login")
        api.account_manager.list.assert_not_called()
        api.shutdown.assert_called_once_with()

    def test_sign_in_runs_pending_daily_tasks_with_zero_searches(self):
        api = Mock()
        api.account_manager.get_current.return_value = {"first_setup_done": True}
        api.account_manager.list.return_value = []
        api._remaining_work.return_value = {
            "pending": True,
            "pc": 0,
            "mobile": 0,
            "reasons": ["daily tasks"],
        }

        self.launch(api, "--headless", "--from-login")

        api.main.assert_called_once_with(0, 0, daily_only=True, run_context="login")

    def test_sign_in_skips_when_today_is_complete(self):
        api = Mock()
        api.account_manager.get_current.return_value = {"first_setup_done": True}
        api.account_manager.list.return_value = []
        api._remaining_work.return_value = {"pending": False}

        self.launch(api, "--headless", "--from-login")

        api._remaining_work.assert_called_once_with()
        api.main.assert_not_called()
        api.shutdown.assert_called_once_with()

    def test_pending_work_uses_only_todays_searches(self):
        api = AutoRewarderAPI.__new__(AutoRewarderAPI)
        api.global_settings = Mock()
        api.global_settings.get_settings.return_value = {
            "queries_pc": 20,
            "queries_mobile": 20,
        }
        api.stats = Mock()
        api.stats.get_stats.return_value = {
            "daily": {
                "2026-12-01": {"pc": 20, "mobile": 20},
                "2026-12-02": {"pc": 8, "mobile": 13},
            }
        }
        api.daily_set = None
        with patch("src.api.datetime") as clock:
            clock.now.return_value.date.return_value.isoformat.return_value = (
                "2026-12-02"
            )
            work = api._remaining_work()
        self.assertEqual((work["pc"], work["mobile"]), (12, 7))
        self.assertTrue(work["pending"])

    def test_scheduled_launch_still_uses_account_schedule(self):
        api = Mock()
        account = {"id": "example", "label": "Example"}
        api.account_manager.list.return_value = [account]
        with patch("AutoRewarder_CLI._run_account", return_value=True) as scheduled:
            self.launch(api, "--headless", "--account", "example")
        scheduled.assert_called_once_with(
            api, account, pc_override=None, mobile_override=None, force=False
        )
        api._remaining_work.assert_not_called()

    def test_main_initializes_counters_needed_by_later_tasks(self):
        api = AutoRewarderAPI.__new__(AutoRewarderAPI)
        api.account_manager = Mock()
        api.account_meta = Mock()
        api._webview_window = None
        api._run_lock = threading.Lock()
        api._run_seq = 0
        api._stop_event = threading.Event()
        api.global_settings = Mock()
        api.log = Mock()
        api._report = Mock()
        api._phone_bridge = Mock(return_value=None)
        api._run_daily_only = Mock()
        api._run_edge_browse_if_needed = Mock()
        api._record_session_stats = Mock()

        def record_mobile_activity():
            api._session_counts["checkins"] += 1
            api._session_counts["news"] += 1

        api._run_bing_app_tasks = Mock(side_effect=record_mobile_activity)

        api.main(0, 0, daily_only=True, run_context="login")

        api._run_edge_browse_if_needed.assert_called_once_with()
        self.assertEqual(api._session_counts["checkins"], 1)
        self.assertEqual(api._session_counts["news"], 1)
        api.account_meta.set_schedule.assert_not_called()
