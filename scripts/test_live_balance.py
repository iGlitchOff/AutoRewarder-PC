"""Keep balance reads responsive without repeatedly consulting the service."""

from unittest import TestCase
from unittest.mock import Mock, patch

from src.api import AutoRewarderAPI


class LiveBalanceTests(TestCase):
    def setUp(self):
        self.api = AutoRewarderAPI.__new__(AutoRewarderAPI)
        self.api.log = Mock()
        self.driver = Mock()
        self.driver.current_url = "https://rewards.bing.com/dashboard"

    def test_loaded_value_needs_no_sleep_or_extra_network_fallback(self):
        with (
            patch(
                "src.api.scrape_points_balance_debug", return_value={"value": 940}
            ) as scrape,
            patch("src.api.time.sleep") as wait,
        ):
            self.assertEqual(self.api._fetch_balance_with_driver(self.driver), 940)
        scrape.assert_called_once_with(self.driver, include_api=False)
        wait.assert_not_called()
        self.driver.get.assert_called_once()

    def test_existing_dashboard_redirect_is_not_loaded_again(self):
        reads = [{"value": None}, {"value": 510}]
        with patch("src.api.scrape_points_balance_debug", side_effect=reads) as scrape:
            self.assertEqual(
                self.api._fetch_balance_with_driver(self.driver, attempts=1), 510
            )
        self.driver.get.assert_called_once()
        self.assertEqual(
            sum("api_timeout" in call.kwargs for call in scrape.call_args_list), 1
        )

    def test_sign_in_does_not_trigger_second_navigation_or_overwrite_balance(self):
        import threading

        self.api.account_manager = Mock()
        self.api.account_meta = Mock()
        self.api._run_lock = threading.Lock()
        self.api._balance_lock = threading.Lock()
        self.api.is_driver_loading = False
        self.api.stats = Mock()
        self.api._set_stats_loading = Mock()
        self.api.driver_manager = Mock()
        self.api.driver_manager.setup_driver.return_value = self.driver
        self.driver.current_url = "https://login.live.com/?state=private"
        with (
            patch("src.api.time.sleep"),
            patch(
                "src.api.scrape_points_balance_debug",
                return_value={"value": None, "error": "sign_in"},
            ) as scrape,
        ):
            self.assertEqual(
                self.api.refresh_balance(), {"ok": False, "error": "sign_in"}
            )
        self.assertTrue(all(not c.kwargs["include_api"] for c in scrape.call_args_list))
        self.driver.get.assert_called_once()
        self.driver.quit.assert_called_once()
        self.api.stats.update_balance.assert_not_called()
        self.assertFalse(self.api._balance_lock.locked())
        self.assertNotIn("private", str(self.api.log.call_args_list))

    def test_transient_login_redirect_can_complete(self):
        reads = [{"error": "sign_in"}, {"value": 140}]
        with (
            patch("src.api.scrape_points_balance_debug", side_effect=reads),
            patch("src.api.time.sleep"),
        ):
            self.assertEqual(self.api._fetch_balance_with_driver(self.driver), 140)
        self.driver.get.assert_called_once()

    def test_missing_or_non_numeric_balance_is_never_published(self):
        with patch("src.api.scrape_points_balance_debug", return_value={"value": True}):
            self.assertIsNone(
                self.api._fetch_balance_with_driver(self.driver, attempts=1)
            )

    def test_active_run_pushes_updates_only_on_confirmed_value_changes(self):
        self.api._driver = self.driver
        self.api._live_balance_snapshot = None
        self.api._last_scraped_balance = None
        self.api.stats = Mock()
        self.api._notify_stats_refresh = Mock()
        with patch("src.api.scrape_points_balance", side_effect=[None, 52, 52, 57]):
            for _ in range(4):
                self.api._try_scrape_balance()
        self.assertEqual(self.api._live_balance_snapshot[1], 57)
        self.assertEqual(self.api._notify_stats_refresh.call_count, 2)
