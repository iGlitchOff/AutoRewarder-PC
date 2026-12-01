"""Regression coverage for account-scoped quest detection."""

import threading
import unittest
from unittest.mock import Mock, patch

from src.api import AutoRewarderAPI
from src.dailytasks.new_dashboard import EARN_URL, NewDashboardDailySet
from src.dailytasks.runner import DailySet


class ManualQuestTests(unittest.TestCase):
    def test_collector_loads_rewards_before_merging_incomplete_quests(self):
        driver = Mock()
        driver.current_url = "about:blank"
        quest_url = EARN_URL + "/quest/example"
        incomplete = {"url": quest_url, "title": "Example quest", "done": 1, "total": 2}
        complete = {
            "url": EARN_URL + "/quest/completed",
            "title": "Completed quest",
            "done": 2,
            "total": 2,
        }
        driver.execute_script.return_value = [incomplete, complete]

        def navigate(browser, url):
            self.assertIs(browser, driver)
            self.assertEqual(url, EARN_URL)
            browser.current_url = url
            return True

        def fetch(browser):
            self.assertEqual(browser.current_url, EARN_URL)

        with (
            patch.object(NewDashboardDailySet, "_safe_get", side_effect=navigate),
            patch.object(NewDashboardDailySet, "_wait_ready"),
            patch.object(NewDashboardDailySet, "_expand_all"),
            patch("src.dailytasks.new_dashboard.fetch_userinfo", side_effect=fetch),
            patch(
                "src.dailytasks.new_dashboard.parse_userinfo",
                return_value={"punchcards": [incomplete, complete]},
            ),
        ):
            tasks = DailySet("unused-status.json").collect_for_you(driver)

        self.assertEqual([task["url"] for task in tasks], [quest_url])
        self.assertEqual(tasks[0]["detail"], "1/2 tasks")

    def test_background_refresh_saves_the_detected_quests(self):
        api = self.make_api()
        api._manual_refresh_lock.acquire()
        driver = api.driver_manager.setup_driver.return_value
        quests = [{"id": "example"}]
        with patch.object(
            NewDashboardDailySet, "collect_for_you", return_value=quests
        ) as collect:
            api._refresh_manual_tasks_worker("first")

        collect.assert_called_once_with(driver)
        api.account_meta.set_live_manual_tasks.assert_called_once_with(quests)
        self.assertEqual(api.daily_set.for_you_tasks, quests)
        driver.quit.assert_called_once()
        self.assertFalse(api._manual_refresh_lock.locked())

    def test_warmup_saves_quests_and_records_a_successful_refresh(self):
        api = self.make_api()
        api._manual_last_refresh_at = {}
        api._refresh_balance_on_launch = Mock()
        api._webview_window = None
        quests = [{"id": "warmup"}]
        with (
            patch.object(NewDashboardDailySet, "collect_for_you", return_value=quests),
            patch("src.api.time.sleep"),
        ):
            api.load_driver_in_background()

        api.account_meta.set_live_manual_tasks.assert_called_once_with(quests)
        self.assertEqual(api.daily_set.for_you_tasks, quests)
        self.assertIn("first", api._manual_last_refresh_at)
        self.assertFalse(api.is_driver_loading)

    def test_switching_accounts_during_detection_discards_the_snapshot(self):
        api = self.make_api()
        old_meta = api.account_meta
        old_daily_set = api.daily_set

        def switch_account(_driver):
            api.account_manager.current_id.return_value = "second"
            api.account_meta = Mock()
            api.daily_set = DailySet("unused-other-status.json")
            return [{"id": "belongs-to-first"}]

        with patch.object(
            NewDashboardDailySet, "collect_for_you", side_effect=switch_account
        ):
            self.assertIsNone(
                api._collect_manual_quests(Mock(), "first", api.driver_manager)
            )

        old_meta.set_live_manual_tasks.assert_not_called()
        api.account_meta.set_live_manual_tasks.assert_not_called()
        self.assertEqual(old_daily_set.for_you_tasks, [])
        self.assertEqual(api.daily_set.for_you_tasks, [])

    @staticmethod
    def make_api():
        api = AutoRewarderAPI.__new__(AutoRewarderAPI)
        api.account_manager = Mock()
        api.account_manager.current_id.return_value = "first"
        api.account_meta = Mock()
        api.daily_set = DailySet("unused-status.json")
        api.driver_manager = Mock()
        api.is_driver_loading = False
        api._run_lock = threading.Lock()
        api._balance_lock = threading.Lock()
        api._manual_refresh_lock = threading.Lock()
        api._safe_log = Mock()
        return api
