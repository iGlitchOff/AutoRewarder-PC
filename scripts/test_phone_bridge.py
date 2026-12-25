"""Loopback-only tests with disposable device records and no browser or tunnel."""

from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from tempfile import TemporaryDirectory
import threading
import time
from unittest import TestCase
from unittest.mock import Mock, patch

from src.accounts.meta import AccountMetaManager
from src.phone_bridge import PhoneBridge, _proof


class BridgeTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for patcher in (
            patch("src.phone_bridge.APP_DIR", tmp.name),
            patch("src.phone_bridge._lan_ip", return_value="127.0.0.1"),
            patch(
                "src.accounts.meta.account_meta_path",
                side_effect=lambda key: f"{tmp.name}/{key}.json",
            ),
            patch("src.qr_png.qr_data_url", return_value="qr"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.api = Mock()
        self.api.account_meta = AccountMetaManager("a")
        self.api.account_manager.get_current.return_value = {"id": "a", "label": "A"}
        self.api.global_settings.get_settings.return_value = {
            "queries_pc": 0,
            "queries_mobile": 0,
        }
        self.api.account_manager.list.return_value = [{"id": "a"}, {"id": "b"}]
        self.api.ui_locale.return_value = "es"
        self.api._stop_event = threading.Event()
        self.api._stats_lock = threading.Lock()
        self.bridge = PhoneBridge(self.api)
        self.bridge._notify_ui = Mock()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self.bridge._make_handler())
        threading.Thread(
            target=self.server.serve_forever, args=(0.01,), daemon=True
        ).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, path, data=None, token=None):
        conn = HTTPConnection(*self.server.server_address, timeout=3)
        headers = {"Authorization": "Bearer " + token} if token else {}
        try:
            conn.request(
                "GET" if data is None else "POST",
                path,
                None if data is None else json.dumps(data),
                headers,
            )
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def pair(self):
        code = self.bridge.begin_pairing()["code"]
        status, result = self.request("/pair", {"code": code})
        self.assertEqual(status, 200)
        return result["token"]

    def test_discovery_does_not_offer_pairing_material(self):
        self.bridge.begin_pairing()
        status, public = self.request("/discover")
        self.assertEqual(status, 200)
        self.assertFalse(set(public) & {"code", "payload", "qr", "phones"})
        self.assertNotEqual(self.request("/pair/begin")[0], 200)

    def test_code_expires_on_cancel_and_can_be_consumed_only_once(self):
        code = self.bridge.begin_pairing()["code"]
        self.bridge.cancel_pairing()
        self.assertFalse(self.request("/pair", {"code": code})[1]["ok"])
        code = self.bridge.begin_pairing()["code"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(lambda _: self.request("/pair", {"code": code})[0], range(2))
            )
        self.assertEqual(results.count(200), 1)

    def test_link_does_not_move_to_another_account_or_revive_after_unlink(self):
        token = self.pair()
        meta = self.api.account_meta
        self.api.account_meta = AccountMetaManager("b")
        # The phone deletes its link on "auth", so another open account differs.
        self.assertEqual(
            self.request("/me", token=token),
            (409, {"ok": False, "error": "other_account"}),
        )
        self.api.account_meta = meta
        self.assertEqual(self.request("/phone/unlink", {}, token)[0], 200)
        self.assertEqual(self.request("/me", token=token)[0], 401)
        self.assertEqual(meta.get_phones(), [])

    def test_refused_codes_say_why_and_repeats_count_once(self):
        status, result = self.request("/pair", {"code": "123456"})
        self.assertEqual((status, result["error"]), (400, "code_expired"))
        good = self.bridge.begin_pairing()["code"]
        wrong = [f"{n:06d}" for n in range(9) if f"{n:06d}" != good]
        for _ in range(10):
            status, result = self.request("/pair", {"code": wrong[0]})
        self.assertEqual((status, result["error"]), (400, "bad_code"))
        self.assertIn("no coincide", result["message"])
        for code in wrong[1:7]:
            self.assertEqual(self.request("/pair", {"code": code})[0], 400)
        self.assertEqual(self.request("/pair", {"code": wrong[7]})[0], 429)
        self.assertEqual(self.request("/pair", {"code": good})[0], 400)

    def test_pc_proves_its_identity_for_the_address_that_was_reached(self):
        token = self.pair()
        nonce, phone_id = "ab" * 16, _proof(token, "id")[:16]
        path = f"/verify?id={phone_id}&nonce={nonce}"
        status, result = self.request(path)
        self.assertEqual(status, 200)
        host, port = self.server.server_address
        self.assertEqual(
            result["proofs"], [_proof(token, f"{nonce}|http://{host}:{port}")]
        )
        self.assertNotIn(token, json.dumps(result))
        self.api.account_meta = AccountMetaManager("b")
        self.assertEqual(self.request(path)[0], 200)
        self.assertEqual(self.request(f"/verify?id={'0' * 16}&nonce={nonce}")[0], 401)
        self.assertEqual(self.request(f"/verify?id={phone_id}&nonce=x")[0], 400)

    def test_active_pairing_is_scoped_to_account(self):
        code = self.bridge.begin_pairing()["code"]
        self.api.account_meta = AccountMetaManager("b")
        self.assertNotEqual(self.request("/pair", {"code": code})[0], 200)

    def test_poll_preserves_zero_and_does_not_rewrite_metadata(self):
        token = self.pair()
        meta = self.api.account_meta
        with patch.object(meta, "save_meta", wraps=meta.save_meta) as save:
            for path in ("/jobs", "/me", "/jobs"):
                result = self.request(path, token=token)[1]
                self.assertEqual(result["queries"], {"pc": 0, "mobile": 0})
            save.assert_not_called()

    def test_each_job_has_one_recipient_and_one_completion(self):
        first = self.pair()
        second = self.pair()
        self.assertNotEqual(first, second)
        job = self.bridge.enqueue("news")
        self.bridge.enqueue("daily")
        self.assertEqual(len(self.request("/jobs", token=first)[1]["jobs"]), 1)
        self.assertEqual(self.request("/jobs", token=first)[1]["jobs"], [])
        url = f"/jobs/{job}/done"
        with patch.object(self.bridge, "_record_phone_completion") as record:
            self.assertNotEqual(self.request(url, {"ok": True}, second)[0], 200)
            for _ in range(2):
                self.assertEqual(self.request(url, {"ok": True}, first)[0], 200)
            record.assert_called_once()

    def test_a_run_does_not_wait_for_a_phone_linked_to_another_process(self):
        token = self.pair()
        # A scheduled run has its own bridge but reads the same phone list.
        scheduled = PhoneBridge(self.api)
        self.assertEqual(len(self.bridge._online_phones()), 1)
        self.assertEqual(scheduled._online_phones(), [])
        self.assertIsNone(scheduled.enqueue("news"))
        self.assertEqual(scheduled._read_device("/me", token)[0], 200)
        self.assertEqual(len(scheduled._online_phones()), 1)

    def test_stop_and_timeout_retire_pending_work(self):
        token = self.pair()
        self.assertFalse(
            self.bridge.wait_job(self.bridge.enqueue("daily"), timeout=0)["ok"]
        )
        self.api._stop_event.set()
        before = time.monotonic()
        self.assertFalse(self.bridge.request_and_wait("news", timeout=1)["ok"])
        self.assertLess(time.monotonic() - before, 0.5)
        self.assertEqual(self.request("/jobs", token=token)[1]["jobs"], [])

    def test_oversized_and_non_object_requests_are_rejected(self):
        self.assertEqual(self.request("/pair", {"code": "0" * 70000})[0], 413)
        self.assertEqual(self.request("/pair", [1])[0], 400)

    def test_free_form_phone_status_cannot_override_balance(self):
        self.bridge._record_phone_completion("paired", True, "linked")
        self.bridge._record_phone_completion("news", False, "news 0/30|bal=123")
        self.api.stats.update_balance.assert_not_called()

    def test_signed_qr_and_targeted_job(self):
        first = self.pair()
        info = self.bridge.begin_pairing()
        _, url, code, sig, _ = info["payload"].split("|")
        status, data = self.request("/pair", {"url": url, "code": code, "sig": sig})
        self.assertEqual(status, 200)
        other = self.api.account_meta.get_phones()[-1]
        self.assertEqual(other["token"], data["token"])
        job = self.bridge.enqueue("daily", phone_id=other["id"])
        self.assertEqual(self.request("/jobs", token=first)[1]["jobs"], [])
        self.assertEqual(
            self.request("/jobs", token=data["token"])[1]["jobs"][0]["id"], job
        )

    def test_late_heartbeat_cannot_recreate_revoked_phone(self):
        self.pair()
        meta = self.api.account_meta
        phone = meta.get_phones()[0]
        meta.remove_phone(phone["id"])
        self.assertFalse(meta.touch_phone(phone))
        self.assertEqual(meta.get_phones(), [])

    def test_news_progress_is_cumulative_not_a_completed_task(self):
        self.bridge._record_phone_completion(
            "news", True, "Noticias 9/30 (+3 pts)|bal=990"
        )
        self.api.stats.record_phone_activity.assert_called_once_with("news", count=3)
        self.api.daily_set.mark_news_as_completed.assert_not_called()
        self.api.stats.update_balance.assert_not_called()
