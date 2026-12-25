"""The day's points are measured, claims reach the button, and runs leave a log."""

from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from unittest import TestCase
from unittest.mock import Mock, patch

from src import utils
from src.api import AutoRewarderAPI
from src.dailytasks import DailySet, new_dashboard
from src.stats.manager import StatsManager

DASHBOARD = "https://rewards.bing.com/dashboard"


class Browser:
    """Shows the balance on the Rewards dashboard only, like the real site."""

    def __init__(self, balance):
        self.balance = balance
        self.current_url = "https://rewards.bing.com/earn"
        self.page_timeout = 20

    def get(self, url):
        self.current_url = DASHBOARD if "rewards.bing.com" in url else url

    def set_page_load_timeout(self, seconds):
        self.page_timeout = seconds

    def set_script_timeout(self, _seconds):
        pass


def read_page(driver, **_kwargs):
    on_dashboard = driver.current_url == DASHBOARD
    return {"value": driver.balance if on_dashboard else None}


class PointsTests(TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "stats.json"
        self.api = AutoRewarderAPI.__new__(AutoRewarderAPI)
        self.api.stats = StatsManager(str(self.path))
        self.api.account_manager = Mock()
        self.api.account_manager.current_id.return_value = "a"
        self.api.account_manager.get_current.return_value = {"id": "a", "label": "A"}
        self.api.log = Mock()
        self.api._notify_stats_refresh = Mock()
        self.api._run_lock = threading.Lock()
        self.api._stats_lock = threading.Lock()
        self.api._stop_event = threading.Event()
        self.api._session_counts = {}
        self.api._last_scraped_balance = None
        self.api._live_balance_snapshot = None
        self.api._driver = Browser(2000)
        for target, stub in (
            ("src.api.scrape_points_balance_debug", read_page),
            ("src.api.time.sleep", Mock()),
        ):
            patcher = patch(target, stub)
            patcher.start()
            self.addCleanup(patcher.stop)

    def today_points(self):
        with patch("src.api.stats_path", return_value=str(self.path)):
            return self.api.get_stats()["derived"]["today_points"]

    def test_points_from_searches_and_tasks_count_toward_the_day(self):
        self.api._driver.current_url = "https://www.bing.com/"
        self.api._capture_initial_balance(navigate=True)
        self.api._driver.balance = 2117
        self.api._driver.current_url = "https://rewards.bing.com/earn"
        self.api._read_final_balance()
        self.api._session_counts = {"pc": 20}
        self.api._record_session_stats()
        self.assertEqual(self.today_points(), 117)

    def test_tasks_alone_count_on_every_dashboard_setting(self):
        self.api.is_driver_loading = False
        self.api.history = None
        self.api.account_meta = Mock()
        self.api.global_settings = Mock()
        self.api.driver_manager = Mock()
        self.api._quit_driver = Mock()
        self.api._notify_progress = Mock()
        self.api._run_visual_search_if_needed = Mock()
        browser = self.api._driver
        browser.window_handles = ["main"]

        def visit(_driver):
            browser.get(DASHBOARD)
            return "legacy"

        def finish_cards(_driver, _human, stop_event=None):
            browser.balance += 30
            return True

        for variant in ("auto", "legacy"):
            with self.subTest(variant=variant), patch(
                "src.api.HumanBehavior"
            ), TemporaryDirectory() as root:
                self.path = Path(root) / "stats.json"
                self.api.stats = StatsManager(str(self.path))
                self.api._baseline_day = None
                self.api._session_counts = dict.fromkeys(("cards", "earn", "quests"), 0)
                browser.current_url = "about:blank"
                self.api.driver_manager.setup_driver.return_value = browser
                tasks = DailySet(str(Path(root) / "status.json"), None, variant)
                tasks._detect_variant = visit
                tasks._perform_legacy = finish_cards
                self.api.daily_set = tasks
                self.api._run_daily_only()
                self.api._driver = browser
                self.api._record_session_stats()
                self.assertEqual(self.today_points(), 30)

    def test_reading_the_balance_restores_the_page_limit(self):
        self.api._read_final_balance()
        self.assertEqual(self.api._last_scraped_balance, 2000)
        self.assertEqual(self.api._driver.page_timeout, 20)

    def test_run_without_a_second_reading_is_not_shown_as_zero(self):
        self.api.stats.update_balance(2000)
        self.assertEqual(self.today_points(), 0)
        self.api.stats.record_session(pc_searches=20)
        self.assertIsNone(self.today_points())

    def test_start_waits_for_a_short_balance_read(self):
        lock = threading.Lock()
        lock.acquire()
        threading.Timer(0.05, lock.release).start()
        self.assertTrue(self.api._wait_for_balance_read(lock))
        self.assertFalse(lock.locked())


class LogTests(TestCase):
    def test_window_messages_are_also_written_and_rotated(self):
        api = AutoRewarderAPI.__new__(AutoRewarderAPI)
        api._webview_window = Mock()
        with TemporaryDirectory() as root:
            path = Path(root) / "background_log.txt"
            with patch.object(utils, "LOG_FILE_PATH", str(path)):
                api.log("Búsqueda 1")
                self.assertIn("Búsqueda 1", path.read_text(encoding="utf-8"))
                api._webview_window.evaluate_js.assert_called_once()
                with patch.object(utils, "LOG_MAX_SIZE", 1):
                    api.log("Búsqueda 2")
            self.assertNotIn("Búsqueda 1", path.read_text(encoding="utf-8"))
            old = Path(str(path) + ".old").read_text(encoding="utf-8")
            self.assertIn("Búsqueda 1", old)


class ClaimPage:
    """A tile that toggles a panel; only the panel's button claims."""

    current_url = DASHBOARD

    def __init__(self, renders=True):
        self.pending, self.open, self.renders = 130, False, renders

    def get(self, _url):
        self.open = False

    def set_page_load_timeout(self, _seconds):
        pass

    def execute_script(self, script, *args):
        if script == new_dashboard._LIVE_PROGRESS_JS:
            shown = {"claim": self.pending} if self.pending else {}
            return {"daily": [2, 3], **shown} if self.renders else {}
        if script == new_dashboard._FIND_CLAIM_CONTROL_JS:
            return "button" if self.open else None
        if script == new_dashboard._FIND_CLAIM_CTA_JS:
            return "tile" if args != (False,) else None
        return None

    def click_element(self, element, **_kwargs):
        if element == "tile":
            self.open = not self.open
        elif self.open:
            self.pending = 0


class ClaimTests(TestCase):
    def claim(self, page):
        handler = new_dashboard.NewDashboardDailySet(logger=Mock())
        handler.live_progress = {"claim": 130}
        handler._wait_ready = Mock()
        handler._find_claim_tile = Mock(return_value=("tile", "130"))
        with patch.object(new_dashboard, "time"), patch.object(
            new_dashboard, "wait_or_stop", return_value=False
        ), patch.object(new_dashboard, "fetch_userinfo", return_value=None):
            handler._run_claim(page, page)
        return handler.live_progress["claim"]

    def test_claim_presses_the_panel_button_not_the_tile_again(self):
        page = ClaimPage()
        self.assertEqual(self.claim(page), 0)
        self.assertEqual(page.pending, 0)

    def test_unreadable_page_is_not_reported_as_claimed(self):
        self.assertEqual(self.claim(ClaimPage(renders=False)), 130)
