"""Daily Set retries, Rewards level, task switches and run order."""

import re
import threading
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

import AutoRewarder_CLI as cli
from src.api import AutoRewarderAPI
from src.dailytasks import new_dashboard
from src.dailytasks.rewards_api import membership_from_lines
from src.dailytasks.runner import DailySet
from src.search.engine import SearchEngine

ROOT = Path(__file__).resolve().parents[1]
CARD = "https://www.bing.com/search?q=card{}&form=daily"


class Dashboard:
    """A daily set where some cards need more than one visit to be credited."""

    current_window_handle = "main"
    current_url = new_dashboard.DASHBOARD_URL

    def __init__(self, visits_needed):
        self.needed = dict(enumerate(visits_needed, 1))
        self.opened = []

    def get(self, url):
        self.current_url = url

    def set_page_load_timeout(self, _seconds):
        pass

    def cards(self):
        return [
            {
                "destination": CARD.format(number),
                "title": f"Card {number}",
                "isCompleted": self.opened.count(number) >= needed,
                "date": None,
            }
            for number, needed in self.needed.items()
        ]


class DailySetTests(TestCase):
    def setUp(self):
        for name, stub in (
            ("time", Mock()),
            ("wait_or_stop", Mock(return_value=False)),
        ):
            patcher = patch.object(new_dashboard, name, stub)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_set(self, page, **overrides):
        self.handler = new_dashboard.NewDashboardDailySet(logger=Mock())
        self.handler._wait_ready = Mock()
        self.handler._expand_section = Mock()
        self.handler._diagnostics = Mock(return_value={})
        self.handler._read_items = lambda _driver: []
        self.handler._read_items_dom = lambda driver: driver.cards()
        self.handler._locate_anchor = lambda _driver, destination: destination

        def click(driver, _human, anchor, *_args):
            driver.opened.append(int(re.search(r"card(\d)", anchor).group(1)))
            return True

        self.handler._click_anchor = click
        for name, value in overrides.items():
            setattr(self.handler, name, value)
        return self.handler._run_daily_set(page, Mock())

    def test_only_uncredited_cards_are_retried_until_all_count(self):
        page = Dashboard([1, 2, 0])
        self.assertTrue(self.run_set(page))
        self.assertEqual(page.opened, [1, 2, 2])
        totals = self.handler.last_totals
        self.assertEqual((totals["final"], totals["newly"]), (3, 2))

    def test_a_card_that_never_counts_stops_after_three_attempts(self):
        page = Dashboard([1, 9, 1])
        self.assertFalse(self.run_set(page))
        self.assertEqual(page.opened.count(2), 3)
        self.assertEqual(self.handler.last_totals["final"], 2)

    def test_readable_cards_run_when_one_is_missing_but_day_stays_open(self):
        page = Dashboard([1, 1])
        self.assertFalse(self.run_set(page))
        self.assertEqual(page.opened, [1, 2])
        totals = self.handler.last_totals
        self.assertEqual((totals["final"], totals["total"]), (2, 3))

    def test_unverified_result_is_not_reported_as_complete(self):
        page = Dashboard([1, 1, 1])
        self.assertFalse(self.run_set(page, _read_card_status=Mock(return_value=None)))
        self.assertEqual(self.handler.last_totals["final"], 0)

    def test_first_earn_card_is_clicked_on_the_earn_page(self):
        page = Dashboard([])
        handler = new_dashboard.NewDashboardDailySet(logger=Mock())
        handler._wait_for = handler._expand_section = Mock()
        handler._locate_anchor = lambda driver, destination, **_kw: driver.current_url
        clicked_on = []
        handler._click_anchor = lambda _d, _h, anchor, *_a, **_kw: (
            clicked_on.append(anchor) or True
        )
        panel = [
            {"title": "Asociado Plata", "destination": CARD.format(8), "points": 0},
            {"title": "Quiz", "destination": "https://www.bing.com/q", "points": 10},
        ]
        cards = [{"title": "A", "destination": CARD.format(1), "points": 5}]
        page.execute_script = lambda script, *_a: (
            cards if script == new_dashboard._MORE_ACTIVITIES_JS else panel
        )
        handler._run_more_activities(page, Mock())
        self.assertEqual(clicked_on, [new_dashboard.EARN_URL] * 2)
        self.assertEqual(handler.membership, "Silver Member")

    def test_quest_page_is_not_the_earn_page(self):
        handler = new_dashboard.NewDashboardDailySet()
        page = Mock(current_url=new_dashboard.EARN_URL + "/quest/december")
        self.assertFalse(handler._already_on(page, new_dashboard.EARN_URL))
        page.current_url = new_dashboard.EARN_URL + "/?form=x"
        self.assertTrue(handler._already_on(page, new_dashboard.EARN_URL))

    def test_expired_session_is_reported_and_keeps_saved_quests(self):
        handler = new_dashboard.NewDashboardDailySet(logger=Mock())
        handler.read_live_progress = Mock(return_value={})
        handler._run_daily_set = Mock()
        page = Mock(current_url="https://login.live.com/login.srf?x=1")
        self.assertFalse(handler.perform(page, Mock()))
        self.assertTrue(handler.signed_out)
        self.assertIsNone(handler.for_you_tasks)
        handler._run_daily_set.assert_not_called()


class MembershipTests(TestCase):
    def test_badge_in_every_language(self):
        for text, level in (
            ("Asociado Oro", "Gold Member"),
            ("  asociado   plata ", "Silver Member"),
            ("Gold Member", "Gold Member"),
            ("Miembro Gold", "Gold Member"),
            ("Membro Prata", "Silver Member"),
            ("黄金会员", "Gold Member"),
        ):
            with self.subTest(text=text):
                self.assertEqual(membership_from_lines(["Hola", text, "2,938"]), level)

    def test_promotions_and_level_tables_are_not_this_accounts_level(self):
        self.assertIsNone(membership_from_lines(["Conviértete en Asociado Oro"]))
        self.assertIsNone(membership_from_lines(["Asociado Oro", "Asociado Plata"]))
        self.assertIsNone(membership_from_lines([None, "", "oro"]))

    def profile_after_refresh(self, saved, badge):
        api = AutoRewarderAPI.__new__(AutoRewarderAPI)
        store = {"profile": dict(saved)}
        api.account_meta = Mock()
        api.account_meta.get_rewards_profile.side_effect = lambda: dict(
            store["profile"]
        )
        api.account_meta.set_rewards_profile.side_effect = lambda value: store.update(
            profile=value
        )
        api.account_manager = Mock()
        api.account_manager.current_id.return_value = "a"
        api._capture_rewards_profile = Mock()
        api.daily_set = Mock()
        api.daily_set.read_membership.return_value = badge
        api._refresh_membership(Mock(), "a")
        return store["profile"], api.daily_set.read_membership.call_count

    def test_missing_level_is_read_from_the_bing_panel_once(self):
        saved = {"country": "Colombia"}
        self.assertEqual(
            self.profile_after_refresh(saved, "Silver Member"),
            ({"country": "Colombia", "membership": "Silver Member"}, 1),
        )
        known = {"membership": "Gold Member"}
        self.assertEqual(self.profile_after_refresh(known, None), (known, 0))


class OptionTests(TestCase):
    def setUp(self):
        self.api = AutoRewarderAPI.__new__(AutoRewarderAPI)
        self.api.log = Mock()
        self.api._report = Mock()
        self.api._stop_event = threading.Event()
        self.api.global_settings = Mock()
        self.settings = self.api.global_settings
        self.settings.get_enable_daily_tasks.return_value = True
        self.settings.get_enable_visual_search.return_value = True
        self.settings.get_daily_first.return_value = False
        self.settings.get_force_tasks.return_value = {
            "force_daily_tasks": False,
            "force_visual_search": False,
        }

    def order_of_a_full_run(self):
        api, steps = self.api, []
        api.account_manager = Mock()
        api.account_meta = Mock()
        api.account_meta.get_schedule.return_value = {}
        api._webview_window = None
        api._run_lock = threading.Lock()
        api._run_seq = 0
        api._phone_bridge = Mock(return_value=None)
        api._record_session_stats = Mock()
        api.driver_manager = Mock()
        api.daily_set = Mock()
        balance_reads = []

        def run_phase(mobile, read_balance, **_kw):
            steps.append("mobile" if mobile else "pc")
            balance_reads.append(read_balance)

        api._run_phase = run_phase
        api._run_daily_only = lambda: steps.append("tasks")
        api._run_bing_app_tasks = lambda: steps.append("app")
        api._run_edge_browse_if_needed = lambda: steps.append("edge")
        api.main(1, 1)
        # Searches that end the run must read the balance themselves.
        self.assertEqual(balance_reads, [steps[0] == "tasks"] * 2)
        return steps

    def test_tasks_run_once_after_or_before_the_searches(self):
        self.assertEqual(
            self.order_of_a_full_run(), ["pc", "mobile", "tasks", "app", "edge"]
        )
        self.settings.get_daily_first.return_value = True
        self.assertEqual(
            self.order_of_a_full_run(), ["tasks", "pc", "mobile", "app", "edge"]
        )
        self.api.daily_first = False
        self.assertEqual(self.order_of_a_full_run()[0], "pc")

    def order_of_a_paced_batch(self):
        api, steps = self.api, []
        api._build_queries = Mock(return_value=["a"])
        api.driver_manager = Mock()
        api._session_counts = dict.fromkeys(("pc", "cards", "earn", "quests"), 0)
        api._daily_set_attempted = False
        api._quit_driver = Mock()
        api._capture_initial_balance = Mock()
        api._check_driver_alive = Mock(return_value=True)
        api._notify_progress = Mock()
        api._try_scrape_balance = Mock()
        api._run_visual_search_if_needed = lambda: steps.append("visual")
        api._read_final_balance = lambda: steps.append("balance")
        api.search_engine = Mock()
        api.search_engine.perform_searches.side_effect = lambda *_a, **_k: (
            steps.append("searches") or 1
        )
        api.daily_set = Mock(last_totals={"newly": 1}, live_progress={})
        api.daily_set.perform_daily_set.side_effect = lambda *_a, **_k: (
            steps.append("tasks") or True
        )
        api._run_phase(mobile=False, count=1, do_daily_set=True)
        self.assertEqual(api._session_counts["cards"], 1)
        api.daily_set.mark_as_completed.assert_called_once()
        return steps

    def test_paced_batches_follow_the_same_order(self):
        with patch("src.api.HumanBehavior"):
            self.assertEqual(
                self.order_of_a_paced_batch(), ["searches", "tasks", "visual"]
            )
            self.settings.get_daily_first.return_value = True
            self.assertEqual(
                self.order_of_a_paced_batch(),
                ["tasks", "searches", "visual"],
            )

    def test_daily_tasks_off_still_runs_visual_search_and_reads_balance(self):
        api = self.api
        self.settings.get_enable_daily_tasks.return_value = False
        api.is_driver_loading = False
        api.driver_manager = Mock()
        api.history = api.account_meta = None
        api.daily_set = Mock(spec=DailySet, for_you_tasks=None)
        api._driver = None
        api._quit_driver = Mock()
        api._capture_initial_balance = Mock()
        api._run_visual_search_if_needed = Mock()
        api._read_final_balance = Mock()
        api._run_daily_only()
        api.daily_set.perform_daily_set.assert_not_called()
        api.daily_set.prepare_visual_search.assert_called_once()
        api._run_visual_search_if_needed.assert_called_once()
        api._read_final_balance.assert_called_once()

    def test_visual_search_off_is_skipped(self):
        self.settings.get_enable_visual_search.return_value = False
        self.api.daily_set = Mock()
        self.api.search_engine = Mock()
        self.assertFalse(self.api._run_visual_search_if_needed())
        self.api.search_engine.perform_visual_search.assert_not_called()

    def test_one_generated_request_feeds_several_batches(self):
        api = self.api
        api._query_pool, api._query_pool_key = [], None
        api.account_manager = Mock()
        api.history = Mock()
        api.history.get_history.return_value = [{"query": "Clima hoy"}]
        answer = ["clima hoy", "Receta", "receta "] + [f"q{n}" for n in range(17)]
        cfg = {"llm_model": "m", "llm_api_key": "k"}
        with patch("src.api.llm.generate_queries", return_value=answer) as ask:
            first = api._take_llm_queries(1, cfg, "openai", "", "es-CO")
            second = api._take_llm_queries(2, cfg, "openai", "", "es-CO")
        ask.assert_called_once()
        self.assertEqual(ask.call_args.args[0], 20)
        self.assertEqual((first, second), (["Receta"], ["q0", "q1"]))

    def test_fast_searches_skip_breaks_and_keep_the_chosen_delay(self):
        def waits(fast):
            engine = SearchEngine(logger=Mock())
            engine._find_search_box = Mock()
            driver = Mock(window_handles=["main"])
            pauses = []
            with patch("src.search.engine.HumanBehavior") as human, patch(
                "src.search.engine.human_typing"
            ), patch(
                "src.search.engine.wait_or_stop",
                side_effect=lambda seconds, _stop: pauses.append(seconds),
            ), patch(
                "src.search.engine.random.choices",
                side_effect=lambda tabs, **_kw: [tabs[0]],
            ), patch.object(
                engine, "get_coffee_break_count", return_value=2
            ):
                done = engine.perform_searches(
                    driver, ["a"] * 6, search_delay_range=(6, 6), fast=fast
                )
            self.assertEqual(done, 6)
            return pauses, human.return_value.reading_pause

        normal, _ = waits(False)
        quick, reading = waits(True)
        self.assertEqual((normal.count(6), quick.count(6)), (6, 6))
        self.assertGreaterEqual(max(normal), 15)
        self.assertEqual((max(quick), reading), (6, (2, 4)))

    def test_command_line_flags_do_not_touch_saved_settings(self):
        api = Mock()
        with patch.object(cli, "AutoRewarderAPI", return_value=api):
            cli._create_headless_api(visible=True)
            self.assertFalse(api.driver_manager.hide_browser)
            cli._create_headless_api()
            self.assertTrue(api.driver_manager.hide_browser)
        api.set_hide_browser.assert_not_called()

    def test_settings_screen_is_wired_and_shows_no_fixed_version(self):
        page = (ROOT / "gui/index.html").read_text(encoding="utf-8")
        script = (ROOT / "gui/script.js").read_text(encoding="utf-8")
        for name in (
            "enableDailyTasksToggle",
            "enableVisualSearchToggle",
            "dailyFirstToggle",
            "fastSearchesToggle",
        ):
            self.assertEqual(page.count(f'id="{name}"'), 1)
            self.assertEqual(script.count(f"'{name}'"), 2)
        label = re.search(r'id="app_version">([^<]*)<', page)
        assert label is not None
        self.assertNotRegex(label.group(1), r"\d")
