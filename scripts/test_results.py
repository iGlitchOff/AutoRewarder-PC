"""Regression tests for the desktop's balance and log views."""

from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from unittest import TestCase
from unittest.mock import Mock, patch

from src.api import AutoRewarderAPI
from src.stats.manager import StatsManager


class ResultsTests(TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "stats.json"
        self.manager = StatsManager(str(self.path))
        self.api = AutoRewarderAPI.__new__(AutoRewarderAPI)
        self.api.stats = self.manager
        self.api.account_manager = Mock()
        self.api.account_manager.current_id.return_value = "a"
        self.api.account_manager.get_current.return_value = {"id": "a", "label": "A"}
        self.api._run_lock = threading.Lock()
        self.api._session_counts = {}
        self.today = datetime.now().date().isoformat()

    def view(self):
        with patch("src.api.stats_path", return_value=str(self.path)):
            return self.api.get_stats()

    def test_no_credit_is_zero_even_when_ten_searches_ran(self):
        self.manager.update_balance(1000)
        self.manager.record_session(pc_searches=10, balance=1000)
        data = self.view()
        self.assertEqual(data["derived"]["today_points"], 0)
        self.assertEqual(data["lifetime"]["pc_searches"], 10)
        self.manager.record_session(pc_searches=10, balance=1003)
        self.assertEqual(self.view()["derived"]["today_points"], 3)

    def test_activity_without_a_balance_is_not_verified(self):
        self.manager.record_session(pc_searches=10)
        data = self.view()["derived"]
        self.assertIsNone(data["today_points"])
        self.assertTrue(data["today_is_estimate"])

    def test_phone_retries_are_idempotent_and_do_not_set_balance(self):
        self.manager.update_balance(1000)
        for _ in range(3):
            self.manager.record_phone_activity("checkin", 5, 1, new_balance=5000)
            self.manager.record_phone_activity("news", 30, 10)
        data = self.view()
        self.assertEqual(data["lifetime"]["checkins"], 1)
        self.assertEqual(data["lifetime"]["news_reads"], 10)
        self.assertEqual(data["lifetime"]["points_estimate"], 35)
        self.assertEqual(data["derived"]["total_points"], 1000)
        self.assertEqual(data["derived"]["today_points"], 0)

    def test_unreliable_zero_never_replaces_saved_or_live_total(self):
        self.manager.update_balance(1000)
        self.api._live_balance_snapshot = (self.manager, 0, datetime.now().isoformat())
        with self.api._run_lock:
            self.assertEqual(self.view()["derived"]["total_points"], 1000)
        self.manager.record_session(balance=0, pc_searches=1)
        self.assertEqual(self.view()["derived"]["total_points"], 1000)

    def test_legacy_synthetic_phone_baseline_is_not_reused(self):
        data = self.manager.get_stats()
        data["daily"][self.today] = dict(
            pc=0,
            mobile=0,
            runs=1,
            cards=0,
            start_balance=965,
            end_balance=1000,
            verified_points=35,
            phone_points=35,
        )
        self.manager.save_stats(data)
        self.assertIsNone(self.view()["derived"]["today_points"])
        self.manager.update_balance(1000)
        self.assertEqual(self.view()["derived"]["today_points"], 0)

    def test_day_starts_on_first_read_not_yesterdays_balance(self):
        data = self.manager.update_balance(1000)
        data["daily"] = {}
        data["balance"]["updated_at"] = "2020-01-01T12:00:00"
        self.manager.save_stats(data)
        self.manager.update_balance(1050)
        self.assertEqual(self.view()["derived"]["today_points"], 0)
        self.api._live_balance_snapshot = (
            self.manager,
            1054,
            datetime.now().isoformat(),
        )
        with self.api._run_lock:
            view = self.view()
            self.assertEqual(view["derived"]["today_points"], 4)
            self.assertEqual(view["daily"][self.today]["verified_points"], 4)

    def test_log_tail_handles_utf8_and_unterminated_last_line(self):
        lines = [f"{i} · línea 中文" for i in range(6000)]
        self.path.write_bytes("\r\n".join(lines).encode())
        with patch("src.api.LOG_FILE_PATH", str(self.path)):
            self.assertEqual(
                self.api.get_background_logs()["content"], "\n".join(lines[-1000:])
            )

    def test_huge_single_line_is_bounded(self):
        self.path.write_bytes(b"x" * 3_000_000)
        with patch("src.api.LOG_FILE_PATH", str(self.path)):
            self.assertLessEqual(
                len(self.api.get_background_logs()["content"]), 1024 * 1024
            )

    def test_mixed_schedule_does_not_drop_last_mobile_batch(self):
        self.api._stop_event = threading.Event()
        self.api.log = Mock()
        self.api._sleep_with_stop = Mock(return_value=False)
        self.api._run_phase = Mock()
        self.api._run_advanced_schedule(1, 2, 1, 18)
        counts = [
            (call.kwargs["mobile"], call.kwargs["count"])
            for call in self.api._run_phase.call_args_list
        ]
        self.assertEqual(counts, [(False, 1), (True, 2)])

    def test_first_page_supplies_baseline_without_extra_navigation(self):
        self.api._notify_stats_refresh = Mock()
        self.api._stats_lock = threading.Lock()
        self.api._driver = Mock()
        self.api._last_scraped_balance = None
        self.api._live_balance_snapshot = None
        with patch("src.api.scrape_points_balance_debug", return_value={"value": 1000}):
            self.api._capture_initial_balance()
        self.api._driver.get.assert_not_called()
        self.manager.record_session(pc_searches=7, balance=1003)
        self.assertEqual(self.view()["derived"]["today_points"], 3)

    def test_invalid_reset_does_not_wipe_data(self):
        self.manager.record_session(pc_searches=2)
        with self.assertRaises(ValueError):
            self.manager.reset_stats("typo")
        self.assertEqual(self.manager.get_stats()["lifetime"]["pc_searches"], 2)

    def test_cli_sends_one_complete_schedule_to_shared_runner(self):
        import AutoRewarder_CLI as cli

        api = Mock()
        api.account_manager.current_id.return_value = "a"
        account = {"id": "a", "label": "A", "first_setup_done": True}
        meta = Mock()
        meta.get_schedule.return_value = {
            "enabled": True,
            "advancedScheduling": True,
            "queries_pc": 1,
            "queries_mobile": 2,
            "queriesPerHour": 18,
        }
        with patch.object(cli, "AccountMetaManager", return_value=meta), patch.object(
            cli, "make_account_logger"
        ), patch("time.sleep"):
            self.assertTrue(cli._run_account(api, account))
        api.main.assert_called_once_with(1, 2, run_context="scheduled")
        meta.set_schedule.assert_not_called()

    def test_late_session_does_not_overwrite_newer_read(self):
        self.manager.update_balance(1100)
        self.manager.record_session(
            pc_searches=2, balance=900, observed_at="2020-01-01T01:00:00"
        )
        self.assertEqual(self.view()["derived"]["total_points"], 1100)

    def test_local_queries_preserve_text(self):
        self.api.global_settings = Mock()
        self.api.global_settings.get_llm_config.return_value = {
            "use_llm_queries": False
        }
        self.api.search_engine = Mock()
        expected = ["historia de Bogotá", "café de Colombia"]
        self.api.search_engine.load_queries_from_json.return_value = expected
        self.assertEqual(self.api._build_queries(2), expected)
