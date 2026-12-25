"""One run at a time per account, across processes, and with every step done."""

import subprocess
import sys
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, Mock, PropertyMock, patch

from selenium.common.exceptions import NoSuchWindowException, WebDriverException

from src.api import AutoRewarderAPI
from src.emulator.driver import DriverManager
from src.search import engine

LOGIN = "https://login.live.com/login.srf"
REWARDS = "https://rewards.bing.com/dashboard"
STEPS = ("_run_phase", "_run_daily_only", "_run_bing_app_tasks")

# Another AutoRewarder: reserves the account's Edge until its input closes.
OTHER_PROCESS = """
import sys
from unittest.mock import patch
from src.emulator.driver import DriverManager
with patch("src.emulator.driver.APP_DIR", sys.argv[1]):
    manager = DriverManager(sys.argv[2])
    print(manager.claim(), flush=True)
    sys.stdin.read()
"""


class RunLifecycleTests(TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = root.name
        self.profile = str(Path(root.name) / "accounts" / "a" / "EdgeProfile")
        self.replace("src.emulator.driver.APP_DIR", root.name)
        self.replace("src.api.BALANCE_READ_WAIT", 0.05)

        api = self.api = AutoRewarderAPI.__new__(AutoRewarderAPI)
        api._run_lock = threading.Lock()
        api._balance_lock = threading.Lock()
        api._stats_lock = threading.Lock()
        api._stop_event = threading.Event()
        api._run_seq = 0
        api._driver = None
        api._webview_window = None
        api.is_driver_loading = False
        api.log = Mock()
        api.account_manager = Mock()
        api.account_manager.current_id.return_value = "a"
        api.account_meta = Mock()
        api.account_meta.get_schedule.return_value = {}
        api.global_settings = Mock()
        api.global_settings.get_manual_search_delay.return_value = (0, 0)
        api.global_settings.get_daily_first.return_value = False
        api.daily_set = Mock(edge_minutes_remaining=12, live_progress={})
        api.history = None
        api.stats = Mock()
        api.driver_manager = DriverManager(self.profile)
        self.steps = []
        for name in STEPS:
            setattr(api, name, Mock(side_effect=self.step(name)))

    def replace(self, name, value):
        patcher = patch(name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def step(self, name):
        def record(**options):
            self.steps.append(name)
            if name == "_run_phase":
                kind = "mobile" if options["mobile"] else "pc"
                self.api._session_counts[kind] += options["count"]

        return record

    def logged(self):
        return " ".join(str(call.args[0]) for call in self.api.log.call_args_list)

    def other_process(self):
        """Reserve the account from a second process, as a scheduled run does."""
        child = subprocess.Popen(
            [sys.executable, "-B", "-c", OTHER_PROCESS, self.root, self.profile],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(child.communicate)
        self.addCleanup(child.kill)
        self.assertEqual(child.stdout.readline().strip(), "True")
        return child


class ScheduleTests(RunLifecycleTests):
    def run_schedule(self, advanced):
        self.api.account_meta.get_schedule.return_value = {
            "enabled": True,
            "advancedScheduling": advanced,
            "runDuration": 1,
            "queriesPerHour": 60,
        }
        self.api._run_edge_browse_if_needed = Mock(side_effect=self.step("edge"))
        self.api._sleep_with_stop = Mock(return_value=False)
        self.api.main(2, 1, run_context="scheduled")

    def test_both_kinds_of_schedule_finish_with_the_same_steps(self):
        for advanced in (False, True):
            with self.subTest(advanced=advanced):
                self.steps.clear()
                self.run_schedule(advanced)
                self.assertEqual(
                    self.steps[-3:], ["_run_daily_only", "_run_bing_app_tasks", "edge"]
                )
                self.assertEqual(self.steps.count("_run_daily_only"), 1)

    def test_stop_during_an_advanced_schedule_skips_the_last_steps(self):
        self.api._run_phase.side_effect = lambda **_: self.api._stop_event.set()
        self.run_schedule(True)
        self.assertEqual(self.steps, [])


class OneProcessPerAccountTests(RunLifecycleTests):
    def test_a_second_process_does_not_start_over_a_running_one(self):
        other = self.other_process()
        self.api.main(1, 0)
        self.assertEqual(self.steps, [])
        self.assertIn("Another AutoRewarder", self.logged())
        self.assertFalse(self.api._run_lock.locked())

        # The system frees the account even if that process is killed.
        other.kill()
        other.wait()
        self.api._run_edge_browse_if_needed = Mock()
        self.api.main(1, 0)
        self.assertIn("_run_phase", self.steps)

    def test_a_run_reserves_the_account_and_then_frees_it(self):
        elsewhere = DriverManager(self.profile)
        during = []
        self.api._run_phase.side_effect = lambda **_: during.append(elsewhere.claim())
        self.api._run_edge_browse_if_needed = Mock()
        self.api.main(1, 0)
        self.assertEqual(during, [False])
        self.assertTrue(elsewhere.claim())
        elsewhere.release()

    def test_a_failed_run_also_frees_the_account(self):
        self.api._run_phase.side_effect = RuntimeError("Edge did not start")
        with self.assertRaises(RuntimeError):
            self.api.main(1, 0)
        self.assertFalse(self.api._run_lock.locked())
        elsewhere = DriverManager(self.profile)
        self.assertTrue(elsewhere.claim())
        elsewhere.release()

    def test_an_unattended_run_waits_longer_than_a_person_would(self):
        self.replace("src.api.BALANCE_READ_WAIT", 0.3)
        self.api._run_edge_browse_if_needed = Mock()
        for context, expected in (("manual", 0), ("scheduled", 1), ("login", 1)):
            with self.subTest(context=context):
                self.steps.clear()
                elsewhere = DriverManager(self.profile)
                self.assertTrue(elsewhere.claim())
                finish = threading.Timer(0.6, elsewhere.release)
                finish.start()
                self.api.main(1, 0, run_context=context)
                finish.join()
                self.assertEqual(self.steps.count("_run_phase"), expected)

    def test_an_unwritable_folder_does_not_block_every_run(self):
        self.api._run_edge_browse_if_needed = Mock()
        with patch("src.storage.open", side_effect=PermissionError, create=True):
            self.api.main(1, 0)
        self.assertIn("_run_phase", self.steps)

    def test_opening_the_window_does_not_touch_a_run_in_another_process(self):
        self.other_process()
        self.api.driver_manager.setup_driver = Mock()
        self.api._set_stats_loading = Mock()
        self.assertEqual(
            self.api.refresh_balance(silent=True), {"ok": False, "error": "busy"}
        )
        self.api.driver_manager.setup_driver.assert_not_called()
        self.assertFalse(self.api._balance_lock.locked())
        self.assertEqual(self.api.start_block_reason()["error"], "already_running")

    def test_quest_detection_and_setup_wait_for_their_turn_too(self):
        self.other_process()
        self.api.driver_manager.setup_driver = Mock()
        self.api._manual_refresh_lock = threading.Lock()
        self.api._manual_refresh_lock.acquire()
        self.api._refresh_manual_tasks_worker("a")
        self.assertFalse(self.api._run_first_setup_for_current())
        self.api.driver_manager.setup_driver.assert_not_called()
        self.assertFalse(self.api._balance_lock.locked())

    def test_setup_lets_a_short_balance_read_finish(self):
        self.replace("src.api.BALANCE_READ_WAIT", 5)
        self.api._first_setup_in_edge = Mock(return_value=True)
        reading = DriverManager(self.profile)
        self.assertTrue(reading.claim())
        threading.Timer(0.1, reading.release).start()
        self.assertTrue(self.api._run_first_setup_for_current())
        self.assertTrue(reading.claim())
        reading.release()

    def sign_in(self, *addresses, handles=None, balance=2938):
        """Watch a setup window that shows one address per second."""
        self.replace("src.api.time.sleep", Mock())
        self.replace("src.api.scrape_points_balance", Mock(return_value=balance))
        driver = MagicMock()
        type(driver).window_handles = PropertyMock(
            side_effect=handles or [["tab"]] * len(addresses) + [[]]
        )
        type(driver).current_url = PropertyMock(side_effect=addresses)
        return self.api._wait_for_sign_in(driver), driver

    def test_setup_ends_by_itself_after_signing_in(self):
        self.assertTrue(self.sign_in(*[LOGIN] * 3, REWARDS)[0])

    def test_setup_leaves_a_profile_that_was_already_signed_in_open(self):
        self.assertFalse(self.sign_in(LOGIN, *[REWARDS] * 5)[0])

    def test_setup_waits_while_rewards_does_not_show_the_account(self):
        self.assertFalse(self.sign_in(*[LOGIN] * 3, *[REWARDS] * 3, balance=None)[0])

    def test_setup_goes_on_when_one_of_two_tabs_is_closed(self):
        signed_in, driver = self.sign_in(
            *[LOGIN] * 3,
            NoSuchWindowException("no such window"),
            REWARDS,
            handles=[["a", "b"]] * 3 + [["b"]] * 2,
        )
        self.assertTrue(signed_in)
        driver.switch_to.window.assert_called_once_with("b")

    def test_a_second_setup_shows_the_window_that_is_already_open(self):
        self.api._run_lock.acquire()
        for start in (
            lambda: self.api.rerun_setup("a"),
            lambda: self.api.create_account("b"),
        ):
            self.api._setup_open = False
            self.assertEqual(start(), {"ok": False, "error": "bot_running"})
            self.api._set_setup_open(True)
            self.assertEqual(start(), {"ok": False, "error": "setup_open"})
            self.assertTrue(self.api._setup_show)
        self.api.account_manager.create.assert_not_called()

    def test_points_are_read_once_after_a_successful_setup(self):
        self.api._broadcast_account_ui = Mock()
        self.api._read_points_after_setup = Mock()
        for worked in (False, True):
            self.api._first_setup_in_edge = Mock(return_value=worked)
            self.assertEqual(self.api.rerun_setup("a")["ok"], worked)
            self.assertFalse(self.api._setup_open)
            self.assertFalse(self.api._run_lock.locked())
        self.api._read_points_after_setup.assert_called_once_with()

    def test_an_account_in_use_is_not_deleted(self):
        self.api._remove_account_autostart = Mock()
        self.api._rebuild_account_context = Mock()
        self.api._broadcast_account_ui = Mock()
        with patch("src.api.edge_profile_path", return_value=self.profile):
            other = self.other_process()
            self.assertFalse(self.api.delete_account("a"))
            self.api.account_manager.delete.assert_not_called()
            other.kill()
            other.wait()
            self.assertTrue(self.api.delete_account("a"))
        self.api.account_manager.delete.assert_called_once_with("a")

    def test_deleting_another_account_keeps_the_running_one_intact(self):
        self.api._remove_account_autostart = Mock()
        self.api._rebuild_account_context = Mock()
        self.api._broadcast_account_ui = Mock()
        other = str(Path(self.profile).parents[1] / "b" / "EdgeProfile")
        with patch("src.api.edge_profile_path", return_value=other):
            self.assertTrue(self.api.delete_account("b"))
        self.api._rebuild_account_context.assert_not_called()

    def test_stop_while_waiting_for_the_account_starts_nothing(self):
        self.replace("src.api.BALANCE_READ_WAIT", 5)
        self.other_process()
        stop = threading.Timer(0.1, self.api.stop, (True,))
        stop.start()
        waiting = threading.Thread(target=self.api.main, args=(1, 0), daemon=True)
        waiting.start()
        waiting.join(2)
        self.assertFalse(waiting.is_alive())
        self.assertEqual(self.steps, [])
        self.assertFalse(self.api._run_lock.locked())


class ConnectionTests(TestCase):
    def search(self, error):
        """Search three times; opening Bing fails with `error` the first time."""
        driver = MagicMock()
        driver.get.side_effect = [WebDriverException(error), None, None]
        self.stop = threading.Event()
        self.waits = []
        with patch.multiple(
            engine,
            HumanBehavior=Mock(),
            human_typing=Mock(),
            wait_or_stop=lambda seconds, _stop: self.waits.append(seconds),
        ), patch.object(engine.random, "choices", return_value=[{"name": "All"}]):
            return engine.SearchEngine().perform_searches(
                driver, ["one", "two", "three"], stop_event=self.stop
            )

    def test_losing_the_connection_for_a_moment_does_not_end_the_run(self):
        done = self.search("unknown error: net::ERR_INTERNET_DISCONNECTED")
        self.assertEqual(done, 2)
        self.assertFalse(self.stop.is_set())
        self.assertIn(engine.OFFLINE_RETRY_WAIT, self.waits)

    def test_closing_the_browser_still_ends_the_run(self):
        for error in ("disconnected: not connected to DevTools", "no such window"):
            with self.subTest(error=error):
                self.assertEqual(self.search(error), 0)
                self.assertTrue(self.stop.is_set())


class EdgeMinutesTests(RunLifecycleTests):
    def setUp(self):
        super().setUp()
        self.browse = Mock()
        self.replace("src.dailytasks.new_dashboard.run_native_edge_streak", self.browse)
        self.replace("src.emulator.driver.DriverManager.close_running_edge", Mock())

    def test_the_phone_button_is_a_run_like_any_other(self):
        during = []
        self.browse.side_effect = lambda *_: during.append(
            (self.api._run_lock.locked(), DriverManager(self.profile).claim())
        )
        self.api.run_edge_minutes()
        self.assertEqual(during, [(True, False)])
        self.assertFalse(self.api._run_lock.locked())
        saved = self.api.stats.record_session.call_args.kwargs
        self.assertEqual(saved["edge_minutes"], 12)

    def test_it_never_interrupts_a_run_in_progress(self):
        with self.api._run_lock:
            self.api.run_edge_minutes()
        self.browse.assert_not_called()

    def test_the_bridge_uses_it(self):
        from src.phone_bridge import PhoneBridge

        api = Mock()
        api.start_block_reason.return_value = None
        with patch("src.phone_bridge.APP_DIR", self.root):
            PhoneBridge(api)._run_pc("edge", api.account_meta)
        api.run_edge_minutes.assert_called_once_with()
