"""Regression tests for the Windows sign-in and scheduled entry points."""

import ctypes
import json
import multiprocessing
import os
import runpy
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from src.api import AutoRewarderAPI

ENTRY = Path(__file__).resolve().parents[1] / "AutoRewarder.py"


def _open_real_window(steps):
    """Run the whole app in its own process, with only the Edge work replaced."""

    def search(api, mobile, count, **_options):
        steps.put("mobile searches" if mobile else "PC searches")
        api._session_counts["mobile" if mobile else "pc"] += count

    with patch.multiple(
        AutoRewarderAPI,
        _run_phase=search,
        _run_daily_only=lambda api: steps.put("daily tasks"),
        _run_bing_app_tasks=lambda api: steps.put("check-in and news"),
        _run_edge_browse_if_needed=lambda api: steps.put("Edge minutes"),
    ):
        sys.argv = [str(ENTRY), "--from-login"]
        runpy.run_path(str(ENTRY), run_name="__main__")


class LoginStartupTests(unittest.TestCase):
    def launch(self, api, *arguments):
        api._login_autorun = AutoRewarderAPI._login_autorun.__get__(api)
        api.is_driver_loading = False
        api._webview_window = None
        api._manual_stop_requested = False
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(os.environ, {"LOCALAPPDATA": folder}),
            patch.object(sys, "argv", [str(ENTRY), *arguments]),
            patch.object(sys, "excepthook"),
            patch.object(threading, "excepthook"),
            patch("AutoRewarder_CLI._create_headless_api", return_value=api),
            patch("AutoRewarder_CLI.console_log"),
            self.assertRaises(SystemExit) as result,
        ):
            runpy.run_path(str(ENTRY), run_name="__main__")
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
        api.driver_manager = Mock()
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


class LoginWindowTests(unittest.TestCase):
    """The window Windows opens at sign-in: work first, then close by itself."""

    def setUp(self):
        api = self.api = AutoRewarderAPI.__new__(AutoRewarderAPI)
        api._from_login = False
        api._manual_stop_requested = False
        api._login_thread_started = False
        api._update_notice = None
        api._driver = None
        api._run_seq = 0
        api._run_lock = threading.Lock()
        api._stop_event = threading.Event()
        api.is_driver_loading = False
        api.driver_manager = None
        api.account_manager = Mock()
        api.account_manager.get_current.return_value = {"first_setup_done": True}
        api.log = Mock()
        api.main = Mock()
        api._remaining_work = Mock(
            return_value={
                "pending": True,
                "pc": 3,
                "mobile": 2,
                "reasons": ["PC 3", "Mobile 2", "daily tasks"],
            }
        )
        self.closed = threading.Event()
        api._webview_window = Mock()
        api._webview_window.destroy.side_effect = self.closed.set
        self.connect = self.replace("socket.create_connection")
        self.replace("LOGIN_CLOSE_DELAY", 0)
        self.replace("LOGIN_NETWORK_RETRY", 0.01)

    def replace(self, name, *value):
        patcher = patch("src.api." + name, *value)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def sign_in(self):
        """Do what the page does once it has loaded, and wait for the outcome."""
        self.api.enable_login_autorun()
        self.assertTrue(self.api.gui_ready())
        self.assertFalse(self.api.gui_ready())
        for worker in threading.enumerate():
            if worker.name == "sign-in-run":
                worker.join(5)
                self.assertFalse(worker.is_alive())

    def closes(self):
        return self.closed.wait(0.5)

    def logged(self):
        return " ".join(str(call.args[0]) for call in self.api.log.call_args_list)

    def test_only_the_sign_in_launch_starts_work_by_itself(self):
        for arguments, expected in ((["--from-login"], 1), ([], 0)):
            with (
                self.subTest(arguments=arguments),
                tempfile.TemporaryDirectory() as tmp,
            ):
                api = Mock()
                api.get_close_to_tray.return_value = False
                with (
                    patch.dict(os.environ, {"LOCALAPPDATA": tmp}),
                    patch.dict(sys.modules, {"webview": MagicMock(windows=[])}),
                    patch.object(sys, "argv", [str(ENTRY), *arguments]),
                    patch.object(sys, "excepthook"),
                    patch.object(threading, "excepthook"),
                    patch("src.gui_assets.repair_bundled_gui", return_value=0),
                    patch("src.api.AutoRewarderAPI", return_value=api),
                    # The real single-instance lock would find an AutoRewarder
                    # already open on this PC and bring its window forward.
                    patch.object(ctypes, "WinDLL", create=True),
                    patch.object(ctypes, "get_last_error", create=True, return_value=0),
                ):
                    runpy.run_path(str(ENTRY), run_name="__main__")
                self.assertEqual(api.enable_login_autorun.call_count, expected)

    def test_runs_everything_pending_and_then_closes_the_window(self):
        order = Mock()
        self.api.main.side_effect = order.run
        self.api._webview_window.destroy.side_effect = lambda: (
            order.close(),
            self.closed.set(),
        )
        self.sign_in()
        self.assertTrue(self.closes())
        self.assertEqual([c[0] for c in order.mock_calls], ["run", "close"])
        self.api.main.assert_called_once_with(
            3, 2, daily_only=False, run_context="login"
        )

    def test_closes_without_working_when_today_is_complete(self):
        self.api._remaining_work.return_value = {"pending": False}
        self.sign_in()
        self.assertTrue(self.closes())
        self.api.main.assert_not_called()

    def test_stop_during_the_run_leaves_the_window_open(self):
        self.api.main.side_effect = lambda *_a, **_k: self.api.stop(True)
        self.sign_in()
        self.assertFalse(self.closes())
        self.assertFalse(self.api._from_login)

    def test_a_failed_run_stays_open_with_its_error(self):
        self.api.main.side_effect = RuntimeError("Edge did not start")
        self.sign_in()
        self.assertFalse(self.closes())
        self.assertIn("Edge did not start", self.logged())

    def test_waits_for_the_connection_before_searching(self):
        self.connect.side_effect = [OSError("offline"), OSError("offline"), Mock()]
        self.sign_in()
        self.assertEqual(self.connect.call_count, 3)
        self.api.main.assert_called_once()
        self.assertTrue(self.closes())

    def test_a_hidden_connection_does_not_block_the_run_forever(self):
        self.connect.side_effect = OSError("only a proxy can go out")
        self.replace("LOGIN_NETWORK_WAIT", 0.05)
        self.sign_in()
        self.api.main.assert_called_once()

    def test_stop_while_waiting_for_the_connection_starts_nothing(self):
        def offline(*_args, **_kwargs):
            self.api.stop(True)
            raise OSError("offline")

        self.connect.side_effect = offline
        self.sign_in()
        self.api.main.assert_not_called()
        self.assertFalse(self.closes())

    def test_a_run_started_by_the_user_is_not_closed(self):
        self.api._run_lock.acquire()
        self.sign_in()
        self.assertFalse(self.closes())

    def test_a_waiting_update_is_installed_after_the_run_without_reopening(self):
        release = {"kind": "custom", "tag": "v9.9.9"}
        self.api._update_notice = release
        self.api._update_launched = False
        self.api._update_launch_lock = threading.Lock()
        order = []
        self.api.main.side_effect = lambda *_a, **_k: order.append("run")
        self.replace("automatic_asset").return_value = ("v9.9.9", "url", "n", "d")
        self.replace("installed_helper_matches").return_value = True
        self.replace("download_release_asset").return_value = "/x/y/package.zip"
        self.api._launch_windows_updater = Mock(
            side_effect=lambda *_a, **_k: order.append("update") or {"ok": True}
        )
        with tempfile.TemporaryDirectory() as folder:
            self.replace("APP_DIR", folder)
            with patch("src.api.sys.executable", str(Path(folder) / "app.exe")):
                self.api.enable_login_autorun()
                self.assertFalse(self.api._try_automatic_update(release))
                self.assertEqual(order, [])
                self.sign_in()
        self.assertEqual(order, ["run", "update"])
        options = self.api._launch_windows_updater.call_args.kwargs
        self.assertEqual(options, {"automatic": True, "restart": False})


@unittest.skipUnless(
    sys.platform == "win32" and os.environ.get("CI"), "opens the app's real window"
)
class RealWindowTests(unittest.TestCase):
    def test_sign_in_does_everything_and_then_the_app_closes(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
            data = Path(home, "AppData", "Local", "AutoRewarder")
            account = data / "accounts" / "a1"
            account.mkdir(parents=True)
            for path, content in (
                (data / "accounts.json", [{"id": "a1", "label": "Test"}]),
                (
                    data / "settings.json",
                    {"current_account_id": "a1", "queries_pc": 3, "queries_mobile": 2},
                ),
                (account / "meta.json", {"first_setup_done": True}),
            ):
                path.write_text(json.dumps(content), encoding="utf-8")

            process = multiprocessing.get_context("spawn")
            steps = process.Queue()
            app = process.Process(target=_open_real_window, args=(steps,))
            folders = {"USERPROFILE": home, "LOCALAPPDATA": str(data.parent)}
            with patch.dict(os.environ, folders):
                app.start()
            app.join(90)
            closed = app.exitcode is not None
            app.kill()
            app.join()
            log = "\n".join(
                path.read_text(encoding="utf-8")
                for path in (data / "boot.log", data / "background_log.txt")
                if path.is_file()
            )

        self.assertTrue(closed, f"The window stayed open.\n{log}")
        self.assertEqual(app.exitcode, 0, log)
        self.assertEqual(
            [steps.get(timeout=5) for _ in range(5)],
            [
                "PC searches",
                "mobile searches",
                "daily tasks",
                "check-in and news",
                "Edge minutes",
            ],
        )
        self.assertIn("Run finished.", log)
        self.assertIn("Sign-in run: finished. Closing.", log)


class UpdaterRestartTests(unittest.TestCase):
    def restart(self, *extra):
        import AutoRewarder_Updater as updater

        base = ["updater", "--url", "u", "--asset", "a", "--parent-pid", "0"]
        captured = {}
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(
                sys,
                "argv",
                [*base, "--target", folder + "/app.exe", "--automatic", *extra],
            ),
            patch.object(updater, "APP_DIR", folder),
            patch.object(updater.logging, "basicConfig"),
            patch.object(updater.subprocess, "Popen") as process,
            patch.object(
                updater.UpdaterAPI,
                "_resume_previous",
                lambda self: captured.update(done=self._restart() is None),
            ),
            patch.object(updater.logging, "error"),
        ):
            updater.main()
        self.assertTrue(captured["done"])
        return process.call_count

    def test_reopens_the_app_unless_it_was_already_closing(self):
        self.assertEqual(self.restart(), 1)
        self.assertEqual(self.restart("--no-restart"), 0)
