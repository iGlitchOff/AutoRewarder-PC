"""Regression checks for cache-first, account-scoped statistics."""

import threading
from unittest import TestCase
from unittest.mock import Mock, patch

from src.api import AutoRewarderAPI
from src.config import stats_path
from src.utils import release_is_newer


class StatsCacheTests(TestCase):
    def setUp(self):
        self.api = AutoRewarderAPI.__new__(AutoRewarderAPI)
        self.api.account_manager = Mock()
        self.api.account_manager.current_id.return_value = "a"
        self.api.account_manager.get_current.return_value = {"id": "a", "label": "A"}
        self.api.stats = Mock()
        self.api.stats.stats_file = stats_path("a")
        self.api.stats.get_stats.return_value = {
            "balance": {"current": 250, "updated_at": "2026-12-07T12:00:00"},
            "last_session": {},
            "daily": {},
        }
        self.api._with_inflight_stats = lambda data: data

    def test_cached_balance_and_timestamp_are_returned(self):
        data = self.api.get_stats()
        self.assertEqual(data["derived"]["total_points"], 250)
        self.assertEqual(data["balance"]["updated_at"], "2026-12-07T12:00:00")
        self.assertEqual(data["account"]["id"], "a")

    def test_mismatched_manager_is_not_read(self):
        self.api.stats.stats_file = stats_path("b")
        self.assertIsNone(self.api.get_stats())
        self.api.stats.get_stats.assert_not_called()

    def test_switch_during_read_does_not_relabel_points(self):
        def read():
            self.api.account_manager.current_id.return_value = "b"
            return {"balance": {"current": 250}, "last_session": {}, "daily": {}}

        self.api.stats.get_stats.side_effect = read
        self.assertIsNone(self.api.get_stats())

    def test_account_switch_broadcasts_cache_without_browser_worker(self):
        self.api._run_lock = threading.Lock()
        self.api.account_manager.exists.return_value = True
        self.api._rebuild_account_context = Mock()
        self.api._broadcast_account_ui = Mock()
        self.api._notify_stats_refresh = Mock()
        self.api.log = Mock()
        self.api.account_meta = Mock()
        with patch("src.api.threading.Thread") as thread:
            self.assertTrue(self.api.switch_account("b"))
        thread.assert_not_called()
        self.api._notify_stats_refresh.assert_called_once_with()

    def test_two_digit_patch_versions_are_newer(self):
        self.assertTrue(release_is_newer("v4.5.10", "4.5.9"))
