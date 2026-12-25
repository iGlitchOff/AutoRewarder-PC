"""LAN bridge between AutoRewarder on PC and the phone companion APK.

The phone polls this process. The PC never needs an inbound connection to
the phone. Pairing is a short-lived code; after that the device token in
the account's meta.json is enough.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import threading
import time
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .accounts.meta import AccountMetaManager
from .config import APP_DIR, CURRENT_VERSION, GUI_DIR

BRIDGE_PORT = 38471
BEACON_PORT = 38472
PHONE_ONLINE_SECONDS = 90
HEARTBEAT_SECONDS = 20
MAX_JOBS = 64
JOB_TTL = 300
# Shown by the phone app when a code is refused.
PAIR_ERRORS = {
    "bad_code": {
        "en": "That code does not match the one on the PC.",
        "es": "Ese código no coincide con el del PC.",
        "pt": "Esse código não corresponde ao do PC.",
        "zh": "该代码与电脑上显示的不一致。",
    },
    "code_expired": {
        "en": "The code expired. Press Link a phone on the PC to get a new one.",
        "es": "El código caducó. Pulsa Vincular un celular en el PC para sacar otro.",
        "pt": "O código expirou. Clique em Vincular um celular no PC para gerar outro.",
        "zh": "代码已过期。请在电脑上重新点击关联手机以获取新代码。",
    },
    "rate_limit": {
        "en": "Too many wrong codes. Press Link a phone on the PC to get a new one.",
        "es": "Demasiados códigos incorrectos. Pulsa Vincular un celular en el PC para sacar otro.",
        "pt": "Muitos códigos incorretos. Clique em Vincular um celular no PC para gerar outro.",
        "zh": "错误次数过多。请在电脑上重新点击关联手机以获取新代码。",
    },
}


def _pair_secret():
    path = os.path.join(APP_DIR, "pair_secret.txt")
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                secret = fh.read().strip()
            if secret:
                return secret
        except OSError:
            pass
    secret = uuid.uuid4().hex + uuid.uuid4().hex
    try:
        os.makedirs(APP_DIR, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(secret)
    except OSError:
        pass
    return secret


def _lan_ip():
    ip = "127.0.0.1"
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
    except Exception:
        pass
    finally:
        sock.close()
    return ip


def _proof(token, text):
    """HMAC that only the PC and the phone holding this token can compute."""
    return hmac.new(token.encode("ascii"), text.encode("utf-8"), "sha256").hexdigest()


class PhoneBridge:
    def __init__(self, api):
        self.api = api
        self.port = BRIDGE_PORT
        self._httpd = None
        self._thread = None
        self._beacon_stop = threading.Event()
        self._pair_code = None
        self._pair_until = 0.0
        self._jobs = {}  # job_id -> dict
        # When each phone last talked to this process. meta.json has a similar
        # time, but it is shared: a phone linked to the window's bridge never
        # sees the jobs of a scheduled run, which waited minutes for it.
        self._contacts = {}
        self._lock = threading.RLock()
        self.tunnel = None
        self._pair_secret = _pair_secret()
        self._pair_attempts = 0
        self._pair_wrong = None
        self._pair_meta = None

    # -- lifecycle ----------------------------------------------------------

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        handler = self._make_handler()
        try:
            self._httpd = ThreadingHTTPServer(("0.0.0.0", self.port), handler)
        except OSError:
            self._httpd = ThreadingHTTPServer(("0.0.0.0", 0), handler)
            self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        threading.Thread(target=self._beacon_loop, daemon=True).start()
        threading.Thread(target=self._open_firewall, daemon=True).start()
        try:
            from .tunnel import PhoneTunnel

            if os.environ.get("AR_REMOTE_TUNNEL") == "1":
                self.tunnel = PhoneTunnel(self.port, logger=print)
                self.tunnel.start()
        except Exception as e:
            print(f"[WARNING] Remote tunnel failed to start: {e}")
        try:
            from .apk_update import publish

            threading.Thread(target=publish, daemon=True, name="publish-apk").start()
        except Exception as e:
            print(f"[WARNING] Phone APK publish failed: {e}")
        print(f"Phone bridge listening on http://{_lan_ip()}:{self.port}")

    def stop(self):
        self._beacon_stop.set()
        if self._httpd:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass

    def info(self):
        phones = []
        if self.api.account_meta is not None:
            phones = self.api.account_meta.get_phones()
        now = time.time()
        public = []
        for p in phones:
            seen = p.get("last_seen_ts") or 0
            public.append(
                {
                    "id": p.get("id"),
                    "name": p.get("name") or "Phone",
                    "model": p.get("model") or "",
                    "paired_at": p.get("paired_at"),
                    "last_seen": p.get("last_seen"),
                    "online": (now - float(seen)) < PHONE_ONLINE_SECONDS,
                }
            )
        public_url = None
        tunnel_status = "off"
        tunnel_error = ""
        if self.tunnel is not None:
            public_url = self.tunnel.public_url
            tunnel_status = self.tunnel.status
            tunnel_error = self.tunnel.error or ""
        ip = _lan_ip()
        lan = f"http://{ip}:{self.port}"
        remote = public_url or lan
        pairing = bool(
            self._pair_code
            and self._pair_meta is self.api.account_meta
            and now < self._pair_until
        )
        payload = self._pair_payload(remote) if pairing else ""
        qr = ""
        apk_url = ""
        apk_qr = ""
        try:
            from .apk_update import latest_apk_download_url
            from .qr_png import qr_data_url

            apk_url = latest_apk_download_url()
            if apk_url and pairing:
                apk_qr = qr_data_url(apk_url)
            if payload:
                qr = qr_data_url(payload)
        except Exception:
            qr = ""
        return {
            "ip": ip,
            "port": self.port,
            "url": remote,
            "lan_url": lan,
            "public_url": public_url,
            "tunnel": tunnel_status,
            "tunnel_error": tunnel_error,
            "pairing": pairing,
            "code": self._pair_code if pairing else None,
            "payload": payload,
            "qr": qr,
            "apk_download_url": apk_url,
            "apk_qr": apk_qr,
            "ui_locale": getattr(self.api, "ui_locale", lambda: "en")(),
            "phones": public,
        }

    def begin_pairing(self):
        with self._lock:
            self._pair_meta = self.api.account_meta
            self._pair_attempts = 0
            self._pair_wrong = None
            self._pair_code = f"{secrets.randbelow(1000000):06d}"
            self._pair_until = time.time() + 600
            return self.info()

    def _pair_payload(self, url):
        if not self._pair_code or time.time() > self._pair_until:
            return ""
        url = str(url or "").rstrip("/")
        sig = self._sign(url, self._pair_code, self._pair_until)
        return f"AR2|{url}|{self._pair_code}|{sig}|{int(self._pair_until)}"

    def _sign(self, url, code, until):
        raw = f"{code}|{str(url).rstrip('/')}|{int(until)}"
        return hmac.new(
            self._pair_secret.encode("utf-8"),
            raw.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()[:16]

    def _clear_pairing(self):
        self._pair_code = None
        self._pair_meta = None
        self._pair_until = 0

    def cancel_pairing(self):
        with self._lock:
            self._clear_pairing()
        return self.info()

    def _pair_error(self, status, error):
        lang = str(self.api.ui_locale()).lower().split("-")[0]
        texts = PAIR_ERRORS[error]
        message = texts.get(lang) or texts["en"]
        return status, {"ok": False, "error": error, "message": message}

    def _pair(self, body):
        """Redeem one active code under the same lock as cancellation."""
        meta = self.api.account_meta
        if (
            not self._pair_code
            or self._pair_meta is not meta
            or meta is None
            or time.time() >= self._pair_until
        ):
            return self._pair_error(400, "code_expired")
        code = str(body.get("code") or "").strip()
        sig = str(body.get("sig") or "")
        valid = code.isascii() and hmac.compare_digest(self._pair_code, code)
        # Manual discovery supplies no signature. A QR includes the signed URL.
        if sig not in ("", "reconnect"):
            expected = self._sign(
                body.get("url") or "", self._pair_code, self._pair_until
            )
            valid = valid and sig.isascii() and hmac.compare_digest(expected, sig)
        if not valid:
            # The phone sends one code to every address it knows for this PC.
            # Repeating the same wrong code is still a single guess.
            if code != self._pair_wrong:
                self._pair_wrong = code
                self._pair_attempts += 1
            if self._pair_attempts >= 8:
                self._clear_pairing()
                return self._pair_error(429, "rate_limit")
            return self._pair_error(400, "bad_code")
        self._clear_pairing()
        now = datetime.now().isoformat(timespec="seconds")
        phone = {
            "id": uuid.uuid4().hex[:10],
            "token": secrets.token_hex(32),
            "name": str(body.get("name") or "Phone")[:40],
            "model": str(body.get("model") or "")[:40],
            "paired_at": now,
            "last_seen": now,
            "last_seen_ts": time.time(),
        }
        meta.upsert_phone(phone)
        self._contacts[phone["id"]] = time.monotonic()
        result = self._device_status(phone)
        info = self.info()
        result.update(
            token=phone["token"],
            url=info["url"],
            lan_url=info["lan_url"],
            public_url=info["public_url"],
        )
        threading.Thread(
            target=self._notify_ui, args=("paired", True, phone["name"]), daemon=True
        ).start()
        return 200, result

    def unlink(self, phone_id):
        with self._lock:
            meta = self.api.account_meta
            if meta is None or not meta.remove_phone(phone_id):
                return False
            for job in self._jobs.values():
                if job["meta"] is meta and phone_id in (
                    job.get("phone_id"),
                    job["target"],
                ):
                    self._cancel(job)
            return True

    @staticmethod
    def _cancel(job):
        if not job["event"].is_set():
            job["status"] = "cancelled"
            job["event"].set()

    def _prune_jobs(self):
        now = time.monotonic()
        for key, job in list(self._jobs.items()):
            if (
                now - job["created"] >= JOB_TTL
                or job["meta"] is not self.api.account_meta
            ):
                self._cancel(job)
                del self._jobs[key]

    def enqueue(self, kind, detail="", phone_id=None):
        """A single pending task per kind and recipient, with bounded storage."""
        with self._lock:
            self._prune_jobs()
            online = self._online_phones()
            if not online or (
                phone_id and not any(p["id"] == phone_id for p in online)
            ):
                return None
            for job in self._jobs.values():
                if (
                    not job["event"].is_set()
                    and job["kind"] == kind
                    and job["target"] == phone_id
                ):
                    return job["id"]
            if len(self._jobs) >= MAX_JOBS:
                completed = next(
                    (k for k, v in self._jobs.items() if v["event"].is_set()), None
                )
                if not completed:
                    return None
                del self._jobs[completed]
            job_id = uuid.uuid4().hex[:12]
            self._jobs[job_id] = {
                "id": job_id,
                "kind": kind,
                "detail": detail,
                "meta": self.api.account_meta,
                "status": "queued",
                "target": phone_id,
                "created": time.monotonic(),
                "event": threading.Event(),
            }
            return job_id

    def _claim_job(self, phone_id):
        self._prune_jobs()
        if any(
            j["status"] == "sent" and j["phone_id"] == phone_id
            for j in self._jobs.values()
        ):
            return []
        for job in self._jobs.values():
            if job["status"] == "queued" and job["target"] in (None, phone_id):
                job.update(status="sent", phone_id=phone_id)
                return [{key: job[key] for key in ("id", "kind", "detail")}]
        return []

    def wait_job(self, job_id, timeout=180):
        with self._lock:
            job = self._jobs.get(job_id)
        if not job:
            return {"ok": False, "detail": "no job"}
        deadline = time.monotonic() + timeout
        while not job["event"].is_set():
            remaining = deadline - time.monotonic()
            if (
                remaining <= 0
                or self._beacon_stop.is_set()
                or self.api._stop_event.is_set()
            ):
                with self._lock:
                    self._cancel(job)
                break
            job["event"].wait(min(0.1, remaining))
        return {
            "ok": bool(job.get("ok")),
            "detail": job.get("result") or job["status"],
            "status": job["status"],
        }

    def request_and_wait(self, kind, timeout=180, detail=""):
        if self.api._stop_event.is_set():
            return {"ok": False, "detail": "cancelled"}
        job_id = self.enqueue(kind, detail)
        if not job_id:
            return {"ok": False, "detail": "no phone linked or phone offline"}
        self.api._safe_log(
            f"Phone job '{kind}' queued — waiting up to {int(timeout)}s."
        )
        return self.wait_job(job_id, timeout=timeout)

    def _online_phones(self):
        if self.api.account_meta is None:
            return []
        oldest = time.monotonic() - PHONE_ONLINE_SECONDS
        return [
            p
            for p in self.api.account_meta.get_phones()
            if self._contacts.get(p["id"], oldest) > oldest
        ]

    # -- internals ----------------------------------------------------------

    def _beacon_loop(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(1)
        while not self._beacon_stop.is_set():
            url = ""
            if self.tunnel and self.tunnel.public_url:
                url = self.tunnel.public_url
            else:
                url = f"http://{_lan_ip()}:{self.port}"
            # Broadcast only a reconnect address. The PIN stays on the PC.
            msg = f"AR2|{url}|-|reconnect|0".encode("utf-8")
            try:
                sock.sendto(msg, ("255.255.255.255", BEACON_PORT))
            except Exception:
                pass
            self._beacon_stop.wait(2.0)
        sock.close()

    def _open_firewall(self):
        if os.name != "nt":
            return
        try:
            import subprocess

            subprocess.run(
                [
                    "netsh",
                    "advfirewall",
                    "firewall",
                    "add",
                    "rule",
                    "name=AutoRewarder Phone Bridge",
                    "dir=in",
                    "action=allow",
                    "protocol=TCP",
                    f"localport={self.port}",
                    "profile=private,domain",
                    "remoteip=localsubnet",
                ],
                capture_output=True,
                timeout=8,
                creationflags=0x08000000,
            )
        except Exception:
            pass

    def _account(self):
        return self.api.account_manager.get_current() or {}

    def _profile(self):
        if self.api.account_meta is None:
            return {}
        return self.api.account_meta.get_rewards_profile() or {}

    def _queries(self):
        settings = self.api.global_settings.get_settings()
        return {
            kind: int(settings.get("queries_" + kind, 15)) for kind in ("pc", "mobile")
        }

    def _device_status(self, phone):
        acc = self._account()
        profile = self._profile()
        return {
            "ok": True,
            "account": acc.get("label") or "Account",
            "membership": profile.get("membership") or "Microsoft Rewards",
            "phone": phone.get("name") or "Phone",
            "ready": bool(acc.get("first_setup_done")),
            "market": profile.get("locale") or "es-CO",
            "queries": self._queries(),
            "version": CURRENT_VERSION,
            "ui_locale": self.api.ui_locale(),
        }

    def _linked_phones(self):
        """Every phone linked to this PC, whichever account is open."""
        for account in self.api.account_manager.list():
            yield from AccountMetaManager(account["id"]).get_phones()

    def _refuse(self, token):
        """
        Answer a token the open account does not know.

        The phone deletes its link on "auth", so that answer is only for unlinked
        phones, not for one that belongs to another account of this PC.
        """
        if token and token.isascii():
            for phone in self._linked_phones():
                if hmac.compare_digest(str(phone["token"]), token):
                    return 409, {"ok": False, "error": "other_account"}
        return 401, {"ok": False, "error": "auth"}

    def _prove(self, phone_id, nonce, address):
        """
        Show a linked phone that this is its PC before it sends its token.

        The proof covers the address the phone reached, so another device cannot
        pass off this PC's answer as its own.
        """
        if not re.fullmatch(r"[0-9a-f]{16}", phone_id) or not re.fullmatch(
            r"[0-9a-f]{32}", nonce
        ):
            return 400, {"ok": False, "error": "invalid_body"}
        urls = [f"http://{address}"]
        if self.tunnel is not None and self.tunnel.public_url:
            urls.append(self.tunnel.public_url.rstrip("/"))
        for phone in self._linked_phones():
            token = str(phone["token"])
            if token.isascii() and hmac.compare_digest(
                _proof(token, "id")[:16], phone_id
            ):
                proofs = [_proof(token, f"{nonce}|{url}") for url in urls]
                return 200, {"ok": True, "proofs": proofs}
        return 401, {"ok": False, "error": "auth"}

    def _auth_phone(self, token):
        meta = self.api.account_meta
        if not token or not token.isascii() or meta is None:
            return None
        for phone in meta.get_phones():
            if hmac.compare_digest(str(phone["token"]), token):
                now = time.time()
                age = now - float(phone.get("last_seen_ts") or 0)
                if not 0 <= age < HEARTBEAT_SECONDS:
                    phone.update(
                        last_seen=datetime.now().isoformat(timespec="seconds"),
                        last_seen_ts=now,
                    )
                    if not meta.touch_phone(phone):
                        return None
                self._contacts[phone["id"]] = time.monotonic()
                return phone
        return None

    def _record_phone_completion(self, kind, ok, detail):
        """Only a task-specific counter can advance activity. Aggregate jobs
        report their individual results separately through /phone/event.
        """
        patterns = {
            "checkin": r"check-in",
            "news": r"(?:news|noticias)",
            "daily": r"daily\s*set",
        }
        if kind == "daily_set":
            kind = "daily"
        if not ok or kind not in patterns:
            return False
        fraction = re.search(
            patterns[kind] + r"\s+(\d{1,3})\s*/\s*(\d{1,3})\b", detail, re.I
        )
        if not fraction:
            return False
        done, total = map(int, fraction.groups())
        if not 0 < done <= total or (kind == "checkin" and total != 1):
            return False
        count = done // 3 if kind == "news" and total == 30 else done
        if self.api.stats is not None and count:
            with self.api._stats_lock:
                self.api.stats.record_phone_activity(kind, count=count)
        tasks = self.api.daily_set
        if tasks is not None:
            tasks.save_live_snapshot({kind: [done, total]})
            if done == total:
                if kind == "checkin":
                    tasks.mark_checkin_as_completed()
                elif kind == "news":
                    tasks.mark_news_as_completed()
                else:
                    tasks.mark_as_completed()
        return done == total

    def _make_handler(self):
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            # Seconds without data before a stalled connection is dropped.
            timeout = 30

            timeout = 10

            def log_message(self, fmt, *args):
                return

            def _send_apk(self, expected_digest):
                from .apk_update import apk_bytes

                try:
                    body = apk_bytes(expected_digest)
                except OSError:
                    return self._json(503, {"ok": False, "error": "apk_unavailable"})
                if body is None:
                    error = "apk_changed" if expected_digest else "no_apk"
                    return self._json(
                        409 if expected_digest else 404, {"ok": False, "error": error}
                    )
                self.send_response(200)
                self.send_header(
                    "Content-Type", "application/vnd.android.package-archive"
                )
                self.send_header(
                    "Content-Disposition", "attachment; filename=AutoRewarder.apk"
                )
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def _json(self, code, payload):
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _token(self):
                header = self.headers.get("Authorization", "")
                return (
                    header[7:].strip() if header.lower().startswith("bearer ") else ""
                )

            def do_GET(self):
                try:
                    self._do_GET()
                except Exception:
                    try:
                        self._json(500, {"ok": False, "error": "internal"})
                    except Exception:
                        pass

            def _do_GET(self):
                path = urlparse(self.path).path
                if path == "/ping":
                    return self._json(200, {"ok": True, "version": CURRENT_VERSION})
                if path == "/discover":
                    return self._json(
                        200,
                        {
                            "ok": True,
                            "version": CURRENT_VERSION,
                            "ui_locale": bridge.api.ui_locale(),
                        },
                    )
                if path == "/update":
                    try:
                        from .apk_update import update_payload

                        return self._json(200, update_payload())
                    except Exception:
                        return self._json(
                            503, {"ok": False, "error": "update_unavailable"}
                        )
                if path == "/update/apk":
                    return self._send_apk(
                        parse_qs(urlparse(self.path).query).get("sha256", [""])[0]
                    )
                if path == "/verify":
                    query = parse_qs(urlparse(self.path).query)
                    host, port = self.connection.getsockname()[:2]
                    with bridge._lock:
                        status, payload = bridge._prove(
                            query.get("id", [""])[0],
                            query.get("nonce", [""])[0],
                            f"{host}:{port}",
                        )
                    return self._json(status, payload)
                if path in ("/me", "/jobs", "/overview"):
                    with bridge._lock:
                        status, payload = bridge._read_device(path, self._token())
                    return self._json(status, payload)
                served = bridge._static(path)
                if served is not None:
                    body, ctype = served
                    self.send_response(200)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                return self._json(404, {"ok": False})

            def do_POST(self):
                try:
                    self._do_POST()
                except Exception:
                    try:
                        self._json(500, {"ok": False, "error": "internal"})
                    except Exception:
                        pass

            def _do_POST(self):
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                    if length > 65536:
                        # Closing with unread data resets the connection, and
                        # the phone would never see the reason.
                        self.rfile.read(min(length, 1 << 20))
                        return self._json(413, {"ok": False, "error": "too_large"})
                    if length < 0 or self.headers.get("Transfer-Encoding"):
                        raise ValueError
                    body = (
                        json.loads(self.rfile.read(length).decode("utf-8"))
                        if length
                        else {}
                    )
                    if not isinstance(body, dict):
                        raise ValueError
                except (ValueError, RecursionError):
                    return self._json(400, {"ok": False, "error": "invalid_body"})

                # Never hold the account lock during network I/O.
                with bridge._lock:
                    status, payload = bridge._command(
                        urlparse(self.path).path, self._token(), body
                    )
                return self._json(status, payload)

        return Handler

    def _read_device(self, path, token):
        phone = self._auth_phone(token)
        if not phone:
            return self._refuse(token)
        data = self._device_status(phone)
        if path == "/jobs":
            data["jobs"] = self._claim_job(phone["id"])
        elif path == "/overview":
            data = {**(self.api.get_rewards_overview() or {}), **data}
            data["running"] = bool(self.api.is_running())
            data["stats"] = (self.api.get_stats() or {}).get("derived") or {}
            data["block"] = self.api.start_block_reason()
        return 200, data

    def _command(self, path, token, body):
        if path == "/pair":
            return self._pair(body)
        phone = self._auth_phone(token)
        if not phone:
            return self._refuse(token)
        match = re.fullmatch(r"/jobs/([a-f0-9]+)/done", path)
        if match or path == "/phone/event":
            ok = body.get("ok") is True
            detail = str(body.get("detail") or "")[:2048]
            kind = str(body.get("kind") or "")[:50]
            if match:
                self._prune_jobs()
                job = self._jobs.get(match.group(1))
                if not job or job.get("phone_id") != phone["id"]:
                    return 404, {"ok": False, "error": "job"}
                if job["status"] == "done":
                    return 200, {"ok": True}
                if job["status"] != "sent":
                    return 409, {"ok": False, "error": "cancelled"}
                kind = job["kind"]
                complete = self._record_phone_completion(kind, ok, detail)
                if kind in ("checkin", "daily", "news"):
                    ok = bool(complete)
                job.update(status="done", ok=ok, result=detail)
                job["event"].set()
            else:
                self._record_phone_completion(kind, ok, detail)
            threading.Thread(
                target=self._notify_ui, args=(kind, ok, detail), daemon=True
            ).start()
            return 200, {"ok": True}
        if path == "/pc/run":
            block = self.api.start_block_reason()
            if block:
                return 400, block
            mode = str(body.get("mode") or "tasks")
            threading.Thread(
                target=self._run_pc, args=(mode, self.api.account_meta), daemon=True
            ).start()
            return 200, {"ok": True, "mode": mode}
        if path == "/pc/queries":
            queries = self._queries()
            for key, maximum in (("pc", 130), ("mobile", 99)):
                value = body.get(key, queries[key])
                if type(value) is not int or not 0 <= value <= maximum:
                    return 400, {"ok": False, "error": "invalid_count"}
                queries[key] = value
            with self.api.global_settings.editing() as settings:
                settings.update(
                    queries_pc=queries["pc"], queries_mobile=queries["mobile"]
                )
            threading.Thread(
                target=self._notify_ui, args=("queries", True, ""), daemon=True
            ).start()
            return 200, {"ok": True, **queries}
        if path == "/pc/stop":
            # A person pressed Stop, so a sign-in window must not close itself.
            self.api.stop(True)
            return 200, {"ok": True, "stopped": True}
        if path in ("/phone/unlink", "/phone/forget"):
            removed = self.unlink(phone["id"])
            threading.Thread(
                target=self._notify_ui, args=("unlinked", True, ""), daemon=True
            ).start()
            return 200, {"ok": removed, "removed": removed}
        return 404, {"ok": False}

    def _static(self, path):
        """Serve the phone companion UI over LAN (APK WebView + browser fallback)."""
        mapping = {
            "/": ("phone.html", "text/html; charset=utf-8"),
            "/app": ("phone.html", "text/html; charset=utf-8"),
            "/index.html": ("phone.html", "text/html; charset=utf-8"),
            "/phone.html": ("phone.html", "text/html; charset=utf-8"),
            "/phone.js": ("phone.js", "application/javascript; charset=utf-8"),
            "/i18n.js": ("i18n.js", "application/javascript; charset=utf-8"),
            "/styles.css": ("styles.css", "text/css; charset=utf-8"),
            "/normalize.css": ("normalize.css", "text/css; charset=utf-8"),
        }
        spec = mapping.get(path)
        if not spec:
            return None
        name, ctype = spec
        file_path = os.path.join(GUI_DIR, name)
        if not os.path.isfile(file_path):
            return None
        with open(file_path, "rb") as fh:
            return fh.read(), ctype

    def _notify_ui(self, kind, ok, detail):
        try:
            window = getattr(self.api, "_webview_window", None)
            if window is not None:
                window.evaluate_js(
                    "typeof refresh_phone_ui==='function'&&refresh_phone_ui();"
                )
        except Exception:
            pass
        try:
            if kind in (
                "checkin",
                "claim",
                "news",
                "daily",
                "daily_set",
                "all",
                "returned from bing",
                "paired",
            ):
                self.api._notify_progress()
        except Exception:
            pass

    def _run_pc(self, mode, meta):
        try:
            if self.api.account_meta is not meta:
                return
            block = self.api.start_block_reason()
            if block:
                print("Phone run blocked: " + block.get("message", ""))
                return
            window = getattr(self.api, "_webview_window", None)
            if window is not None:
                try:
                    window.evaluate_js(
                        "typeof set_running_ui==='function'&&set_running_ui(true);"
                    )
                except Exception:
                    pass
            if mode == "start":
                counts = self._queries()
                self.api.main(counts["pc"], counts["mobile"], False)
            elif mode == "edge":
                self.api.run_edge_minutes()
            else:
                self.api.main(0, 0, True)
        except Exception as e:
            print(f"[WARNING] Phone-triggered PC run failed: {e}")


_bridge = None
_bridge_lock = threading.Lock()


def start_bridge(api):
    global _bridge
    with _bridge_lock:
        if _bridge is None:
            bridge = PhoneBridge(api)
            bridge.start()
            _bridge = bridge
        return _bridge


def get_bridge():
    return _bridge
