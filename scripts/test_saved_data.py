"""Only finished work counts as done, and saves never erase each other."""

import json
import threading
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from src.accounts import settings as settings_module
from src.accounts.settings import GlobalSettingsManager
from src.api import AutoRewarderAPI
from src.dailytasks.runner import DailySet
from src.search.history import HistoryManager


class SavedDataTests(TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.log = Mock()
        self.tasks = DailySet(str(self.root / "status.json"), logger=self.log)
        self.history = HistoryManager(str(self.root / "history.json"), self.log)
        patcher = patch.multiple(
            settings_module,
            APP_DIR=root.name,
            GLOBAL_SETTINGS_PATH=str(self.root / "settings.json"),
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.settings = GlobalSettingsManager()

    def status(self):
        return json.loads((self.root / "status.json").read_text(encoding="utf-8"))

    def together(self, *saves):
        """Run every save at the same moment, like separate threads do."""
        gate = threading.Barrier(len(saves))
        errors = []

        def run(save):
            gate.wait()
            try:
                save()
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=run, args=(save,)) for save in saves]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])


class DailyStatusTests(SavedDataTests):
    def daily(self):
        return self.tasks.get_task_status()["daily"]

    def test_what_the_phone_did_does_not_finish_the_daily_set(self):
        self.tasks.save_live_snapshot({"checkin": [1, 1], "news": [30, 30]})
        self.tasks.mark_checkin_as_completed()
        self.tasks.mark_news_as_completed()
        self.assertEqual(self.daily(), "pending")

        # So the window opened at sign-in still has something to do.
        api = AutoRewarderAPI.__new__(AutoRewarderAPI)
        api.daily_set = self.tasks
        api.stats = None
        api.global_settings = Mock()
        api.global_settings.get_settings.return_value = {}
        self.assertEqual(api._remaining_work()["reasons"], ["daily tasks"])

    def test_open_cards_on_the_legacy_dashboard_are_not_done(self):
        self.tasks.save_live_snapshot({})
        self.tasks.save_daily_progress({"total": 5, "final": 2})
        self.assertNotEqual(self.daily(), "done")

        # A finished pass earlier in the day does not hide them either.
        self.tasks.mark_as_completed()
        self.tasks.save_daily_progress({"total": 5, "final": 2})
        self.assertEqual(self.daily(), "partial")

    def test_finished_day_is_done(self):
        self.tasks.save_live_snapshot({"daily": [3, 3]})
        self.assertEqual(self.daily(), "done")

        # The legacy dashboard has no counter, only its own cards.
        legacy = DailySet(str(self.root / "legacy.json"))
        legacy.save_live_snapshot({})
        legacy.save_daily_progress({"total": 5, "final": 5})
        self.assertEqual(legacy.get_task_status()["daily"], "done")

    def test_empty_counter_is_unknown_instead_of_complete(self):
        self.tasks.save_live_snapshot(
            {"daily": [0, 0], "checkin": [0, 0], "news": [0, 0]}
        )
        status = self.tasks.get_task_status()
        self.assertEqual(
            (status["daily"], status["checkin"], status["news"]), ("pending",) * 3
        )


class SimultaneousSaveTests(SavedDataTests):
    def test_task_results_are_all_kept(self):
        for _ in range(10):
            self.tasks.save_used_visual_search_images([])
            (self.root / "status.json").unlink()
            self.together(
                self.tasks.mark_checkin_as_completed,
                self.tasks.mark_news_as_completed,
                self.tasks.mark_visual_search_as_completed,
                lambda: self.tasks.save_live_snapshot({"daily": [1, 3]}),
                lambda: self.tasks.save_used_visual_search_images([7]),
            )
            saved = self.status()
            today = str(date.today())
            self.assertEqual(saved.get("last_checkin_date"), today)
            self.assertEqual(saved.get("last_news_date"), today)
            self.assertEqual(saved.get("last_visual_search_date"), today)
            self.assertEqual(saved.get("live"), {"date": today, "daily": [1, 3]})
            self.assertEqual(saved.get("used_visual_search_images"), [7])

    def test_settings_are_all_kept(self):
        # The Save button stores several settings without waiting between them.
        self.settings.get_settings()
        for value in (True, False) * 5:
            self.together(
                lambda: self.settings.set_close_to_tray(value),
                lambda: self.settings.set_hide_browser(value),
                lambda: self.settings.set_queries_pc(int(value)),
            )
            saved = self.settings.get_settings()
            self.assertEqual(
                (saved["close_to_tray"], saved["hide_browser"], saved["queries_pc"]),
                (value, value, int(value)),
            )

    def test_history_entries_are_all_kept(self):
        names = [f"Search {number}" for number in range(8)]
        self.together(
            *(lambda name=name: self.history.add_activity(name, "OK") for name in names)
        )
        saved = [entry["query"] for entry in self.history.get_history()]
        self.assertCountEqual(saved, names)


class BusyFileTests(SavedDataTests):
    """Windows refuses to replace a file while an antivirus has it open."""

    def test_short_wait_is_enough(self):
        replace, calls = settings_module.os.replace, []

        def busy_once(source, target):
            calls.append(target)
            if len(calls) == 1:
                raise PermissionError("in use")
            replace(source, target)

        with patch("os.replace", busy_once):
            self.assertEqual(
                self.tasks.save_daily_progress({"total": 3, "final": 3}), 0
            )
        self.assertEqual(self.status()["last_daily_set_date"], str(date.today()))

    def test_run_goes_on_if_the_file_stays_busy(self):
        self.tasks.save_used_visual_search_images([7])
        before = self.status()
        with patch("os.replace", side_effect=PermissionError("in use")), patch(
            "time.sleep"
        ):
            self.assertEqual(
                self.tasks.save_daily_progress({"total": 3, "final": 1}), 2
            )
            self.tasks.mark_checkin_as_completed()
            self.history.add_to_history("Search: weather", "Success")
        self.assertEqual(self.status(), before)
        self.assertEqual(str(self.log.call_args_list).count("[WARNING]"), 3)
        self.assertEqual(list(self.root.glob("*.tmp")), [])
