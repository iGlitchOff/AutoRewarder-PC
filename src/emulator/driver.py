"""Edge WebDriver setup for per-account profiles."""

import os
import platform
import re
import socket
import subprocess
import time

from selenium import webdriver
from selenium.webdriver.edge.options import Options
from selenium.webdriver.edge.service import Service

from ..config import APP_DIR
from ..storage import ProcessLock

_CLOSED_BROWSER_NEEDLES = (
    "no such window",
    "target frame detached",
    "web view not found",
    "chrome not reachable",
    "disconnected",
    "invalid session id",
    "session deleted",
    "not connected to devtools",
    "unable to connect",
    "connection refused",
    "maxretryerror",
    "forcibly closed",
)

_CLOSED_BROWSER_EXC_NAMES = (
    "nosuchwindowexception",
    "invalidsessionidexception",
    "maxretryerror",
    "newconnectionerror",
    "connectionrefusederror",
    "connectionreseterror",
    "protocolerror",
)

# Seconds a page or script may take before Selenium gives up on it.
PAGE_TIMEOUT = 20


def is_browser_closed_error(exc: Exception) -> bool:
    """Return True if *exc* indicates the browser window or WebDriver session was closed."""
    if exc is None:
        return False
    cls_name = exc.__class__.__name__.lower()
    if any(name in cls_name for name in _CLOSED_BROWSER_EXC_NAMES):
        return True
    # Chromium's error for a lost connection also says "disconnected", but the
    # browser is still there and the run can go on when the network returns.
    msg = str(exc).lower().replace("err_internet_disconnected", "")
    return any(needle in msg for needle in _CLOSED_BROWSER_NEEDLES)


def _version_key(name):
    """Sort 152.0.4191.100 after 152.0.4191.66, which plain text does not."""
    return [int(part) if part.isdigit() else -1 for part in name.split(".")]


class DriverManager:
    """
    Manages the Selenium WebDriver for MS Edge.

    Each DriverManager instance is bound to a specific Edge --user-data-dir
    (i.e. one account). Switching account = rebuilding this manager with a
    different profile_path.
    """

    is_browser_closed_error = staticmethod(is_browser_closed_error)

    def __init__(self, profile_path=None, hide_browser=False):
        """
        Args:
            profile_path (str | None): Absolute path to the Selenium --user-data-dir
                directory. None when no account is selected (empty state). In that
                case setup_driver will raise, since there is nothing to launch.
            hide_browser (bool): Whether to run the browser in headless mode.
        """
        self.profile_path = profile_path
        self.hide_browser = hide_browser
        self._active_driver = None
        self._driver_processes = []
        self._native_processes = []
        self._killing = False
        self._claim = None

    def claim(self, timeout=0.0, cancelled=None):
        """
        Reserve this account's Edge for this process until `release`.

        The window, a scheduled run, and a sign-in run are separate processes,
        and opening Edge on a profile first closes the Edge already using it.
        Without this, opening the window during a scheduled run cut it short.

        Args:
            timeout (float): Seconds to wait for another AutoRewarder.
            cancelled (callable, optional): Returns True to stop waiting.

        Returns:
            bool: False if another AutoRewarder is still using the account.
        """
        profile = self._managed_profile()
        if not profile:
            return True  # Nothing to reserve: setup_driver refuses to open it.
        lock = ProcessLock(profile + ".lock")
        try:
            if not lock.acquire(timeout, cancelled):
                return False
        except OSError:
            return True  # Without a lock file, work as if nobody else were here.
        self._claim = lock
        return True

    def release(self):
        """Let other AutoRewarder processes open this account's Edge again."""
        lock, self._claim = self._claim, None
        if lock is not None:
            lock.release()

    @property
    def user_data_dir(self):
        return self.profile_path

    @user_data_dir.setter
    def user_data_dir(self, value):
        self.profile_path = value

    def _register_driver(self, driver):
        """Record the active WebDriver instance and its owned service process handle."""
        self._active_driver = driver
        if driver is None:
            return
        try:
            service = getattr(driver, "service", None)
            process = getattr(service, "process", None)
            pid = getattr(process, "pid", None)
            if pid:
                self._driver_processes.append(process)
        except Exception:
            pass

    @staticmethod
    def _edge_version():
        """Installed Edge version folder, e.g. 152.0.4191.66."""
        binary = DriverManager.edge_binary()
        parent = os.path.dirname(binary) if binary else ""
        if not parent or not os.path.isdir(parent):
            return ""
        versions = []
        try:
            for name in os.listdir(parent):
                if (
                    name
                    and name[0].isdigit()
                    and os.path.isdir(os.path.join(parent, name))
                ):
                    versions.append(name)
        except OSError:
            return ""
        return max(versions, key=_version_key, default="")

    def _msedgedriver_path(self):
        """Prefer the cached msedgedriver that matches this Edge build."""
        cache = os.path.join(
            os.path.expanduser("~"), ".cache", "selenium", "msedgedriver", "win64"
        )
        ver = self._edge_version()
        if ver:
            exact = os.path.join(cache, ver, "msedgedriver.exe")
            if os.path.isfile(exact):
                return exact
            prefix = ".".join(ver.split(".")[:3])
            try:
                names = sorted(
                    (n for n in os.listdir(cache) if n.startswith(prefix)),
                    key=_version_key,
                )
            except OSError:
                names = []
            for name in reversed(names):
                path = os.path.join(cache, name, "msedgedriver.exe")
                if os.path.isfile(path):
                    return path
        return None

    def _edge_service(self, verbose=False):
        kwargs = {}
        path = self._msedgedriver_path()
        if path:
            kwargs["executable_path"] = path
        if verbose:
            try:
                kwargs["log_output"] = os.path.join(APP_DIR, "msedgedriver.log")
                kwargs["service_args"] = ["--verbose"]
            except Exception:
                pass
        service = Service(**kwargs)
        if platform.system() == "Windows":
            no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            try:
                service.creation_flags = no_window
            except Exception:
                pass
        return service

    @staticmethod
    def _session_died(err):
        msg = str(err).lower()
        return any(
            needle in msg
            for needle in (
                "chrome instance exited",
                "devtoolsactiveport",
                "user data directory is already in use",
                "microsoft edge failed to start",
                "msedge failed to start",
                "exited normally",
                "chrome not reachable",
            )
        )

    @staticmethod
    def _wait_debug_port(port, timeout=10, stop_event=None):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if stop_event is not None and stop_event.is_set():
                return False
            sock = socket.socket()
            sock.settimeout(0.3)
            try:
                sock.connect(("127.0.0.1", int(port)))
                return True
            except OSError:
                time.sleep(0.2)
            finally:
                try:
                    sock.close()
                except OSError:
                    pass
        return False

    @staticmethod
    def _foreground_window():
        """Return the current foreground HWND on Windows, if available."""
        if platform.system() != "Windows":
            return 0
        try:
            import ctypes

            return int(ctypes.windll.user32.GetForegroundWindow())
        except Exception:
            return 0

    @staticmethod
    def _restore_foreground_if_edge(previous_hwnd):
        """Return focus when a newly-created Edge window activated itself."""
        if platform.system() != "Windows" or not previous_hwnd:
            return
        try:
            import ctypes

            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            current_hwnd = int(user32.GetForegroundWindow())
            if not current_hwnd or current_hwnd == int(previous_hwnd):
                return

            owner_pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(
                ctypes.c_void_p(current_hwnd), ctypes.byref(owner_pid)
            )
            process = kernel32.OpenProcess(0x1000, False, owner_pid.value)
            if not process:
                return
            try:
                size = ctypes.c_ulong(1024)
                buffer = ctypes.create_unicode_buffer(size.value)
                if not kernel32.QueryFullProcessImageNameW(
                    process, 0, buffer, ctypes.byref(size)
                ):
                    return
                if os.path.basename(buffer.value).lower() != "msedge.exe":
                    return
            finally:
                kernel32.CloseHandle(process)

            # The app launched Edge, so Windows permits returning to the exact
            # window that was active before the automation started. Attach the
            # caller briefly to the foreground thread because Windows may
            # otherwise reject SetForegroundWindow after Edge activates.
            current_thread = int(kernel32.GetCurrentThreadId())
            foreground_thread = int(
                user32.GetWindowThreadProcessId(ctypes.c_void_p(current_hwnd), None)
            )
            attached = bool(
                foreground_thread
                and foreground_thread != current_thread
                and user32.AttachThreadInput(foreground_thread, current_thread, True)
            )
            try:
                user32.SetForegroundWindow(ctypes.c_void_p(int(previous_hwnd)))
                user32.BringWindowToTop(ctypes.c_void_p(int(previous_hwnd)))
                # SetForegroundWindow can report success while Edge keeps the
                # foreground lock. SwitchToThisWindow is the reliable fallback
                # for returning focus after a child browser process starts.
                try:
                    user32.SwitchToThisWindow(ctypes.c_void_p(int(previous_hwnd)), True)
                except Exception:
                    pass
            finally:
                if attached:
                    user32.AttachThreadInput(foreground_thread, current_thread, False)
        except Exception:
            pass

    def _attach_fallback(
        self, hide=False, stop_event=None, initial_url="https://www.bing.com"
    ):
        """Launch a real Edge with a debug port and attach Selenium to it."""
        if stop_event is not None and stop_event.is_set():
            raise RuntimeError("Run stopped before browser launch")
        port = self.debug_port()
        _proc, port = self.start_native_edge(
            initial_url, port=port, stop_event=stop_event, hide=hide
        )
        if not self._wait_debug_port(port, timeout=12, stop_event=stop_event):
            if stop_event is not None and stop_event.is_set():
                raise RuntimeError("Run stopped before browser launch")
            raise RuntimeError(
                f"Edge opened but debug port {port} never accepted connections"
            )
        return self.attach_to_edge(port)

    # Realistic iPhone UA so Microsoft Rewards credits the searches as mobile.
    MOBILE_USER_AGENT = (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2_1 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 "
        "Mobile/15E148 Safari/604.1"
    )
    # Bing iOS app UA. Check-in and read-to-earn news only credit when the
    # request looks like the BingSapphire client, not Safari.
    BING_APP_USER_AGENT = (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2_1 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 "
        "BingSapphire/1.0.410309301"
    )
    MOBILE_WINDOW_SIZE = "412,915"
    DESKTOP_WINDOW_SIZE = "1920,1080"

    def setup_driver(
        self,
        headless=None,
        disable_identity=False,
        mobile=False,
        bing_app=False,
        stop_event=None,
        is_mobile=False,
        background=False,
    ):
        """
        Set up the Selenium WebDriver for MS Edge using this manager's profile.

        Args:
            headless: Headless override. Falls back to self.hide_browser.
            disable_identity: When True, add Edge/Chromium flags that disable
                the Windows-account-based auto sign-in. Used during First
                Setup so a second MSA can actually log in.
            mobile: When True, launch Edge with an iPhone user agent and a
                mobile-sized viewport so Rewards credits the searches as
                mobile. When False, use the desktop viewport.
            bing_app: When True, use the Bing iOS app (BingSapphire) user
                agent instead of Safari. Required for mobile check-in and
                read-to-earn news. Implies mobile=True.
            stop_event: Optional threading.Event to abort browser launch
                immediately when a run is stopped.
            is_mobile: Alias for mobile.
            background: When True, use true Chromium headless mode (--headless=new)
                for silent background scrapes so no window or taskbar icon appears.

        Returns:
            webdriver.Edge: The configured WebDriver instance.

        Raises:
            RuntimeError: If profile_path is None (no account selected) or if
                stop_event is set before/during launch.
        """
        if stop_event is not None and stop_event.is_set():
            raise RuntimeError("Run stopped before browser launch")

        if not self._managed_profile():
            raise RuntimeError("Select an AutoRewarder account before opening Edge.")

        if headless is None:
            headless = self.hide_browser
        if background:
            headless = True
        mobile = bool(mobile or is_mobile)

        os.makedirs(self.profile_path, exist_ok=True)
        # A forced app close can leave msedge.exe alive with this account's
        # profile. Chromium rejects a second process using the same profile,
        # then Selenium reports the misleading DevToolsActivePort error.
        # Edge 133+ also relaunches itself (compat layer): the first process
        # exits, a second window stays open, and Selenium reports
        # "session not created: Chrome instance exited".
        self.close_running_edge(recover_orphan=True)
        if stop_event is not None and stop_event.is_set():
            raise RuntimeError("Run stopped before browser launch")
        time.sleep(0.4)

        def build_options(recovery_mode=False):
            options = Options()
            binary = self.edge_binary()
            if binary and os.path.isfile(binary):
                options.binary_location = binary
            options.add_argument(f"--user-data-dir={self.profile_path}")
            options.add_argument("--profile-directory=Default")
            options.add_argument("--disable-blink-features=AutomationControlled")
            options.add_argument("--no-default-browser-check")
            options.add_argument("--no-first-run")
            options.add_argument("--disable-extensions")
            options.add_argument("--remote-allow-origins=*")
            options.add_argument("--no-sandbox")
            options.add_argument("--disable-dev-shm-usage")
            # Stop Edge from spawning a second process and exiting the first.
            options.add_argument("--edge-skip-compat-layer-relaunch")
            options.add_argument("--autorewarder-session")
            options.add_argument(
                "--disable-features=msEdgeStartupBoost,msEdgeSleepingTabs"
            )
            options.add_experimental_option("excludeSwitches", ["enable-automation"])

            use_mobile = bool(mobile or bing_app)
            mobile_ua = self.BING_APP_USER_AGENT if bing_app else self.MOBILE_USER_AGENT
            if use_mobile:
                options.add_argument(f"--user-agent={mobile_ua}")
                window_size = self.MOBILE_WINDOW_SIZE
            else:
                window_size = self.DESKTOP_WINDOW_SIZE
            options.add_argument(f"--window-size={window_size}")

            if disable_identity:
                options.add_argument(
                    "--disable-features=msImplicitSignin,AadSsoUrlInterceptionEnabled,"
                    "WebOtpBackendAuto,IdentityConsistency,msIdentityWebSignIn,"
                    "msEdgeIdentitySyncInterception"
                )
                options.add_argument("--disable-sync")

            if headless:
                options.add_argument("--headless=new")
                if background:
                    options.add_argument("--disable-gpu")

            if recovery_mode:
                options.add_argument("--disable-gpu")
                options.add_argument("--disable-software-rasterizer")
            return options

        last_err = None
        _driver = None
        max_attempts = 1 if background else 3
        for attempt in range(max_attempts):
            if stop_event is not None and stop_event.is_set():
                raise RuntimeError("Run stopped before browser launch")
            service = None
            try:
                service = self._edge_service(verbose=attempt == 2)
                _driver = webdriver.Edge(
                    service=service,
                    options=build_options(recovery_mode=attempt > 0),
                )
                self._register_driver(_driver)
                last_err = None
                break
            except Exception as err:
                last_err = err
                try:
                    proc = getattr(service, "process", None)
                    if proc and getattr(proc, "pid", None):
                        self._driver_processes.append(proc)
                except Exception:
                    pass
                if stop_event is not None and stop_event.is_set():
                    self.kill_now(wait=True)
                    raise
                self.close_running_edge(settle=False)
                self._clear_profile_locks()
                if not headless and self._session_died(err):
                    if stop_event is not None and stop_event.is_set():
                        self.kill_now(wait=True)
                        raise
                    try:
                        fallback_url = (
                            "https://login.live.com/login.srf?wa=wsignin1.0&wp=MBI_SSL"
                            "&wreply=https%3A%2F%2Frewards.bing.com%2F&prompt=select_account"
                            if disable_identity
                            else "https://www.bing.com"
                        )
                        _driver = self._attach_fallback(
                            hide=headless,
                            stop_event=stop_event,
                            initial_url=fallback_url,
                        )
                        self._register_driver(_driver)
                        last_err = None
                        break
                    except Exception as attach_err:
                        last_err = attach_err
                        if stop_event is not None and stop_event.is_set():
                            self.kill_now(wait=True)
                            raise
                        self.close_running_edge(settle=False)
                        self._clear_profile_locks()
                if attempt + 1 >= max_attempts:
                    break
                delay = 1.2 + attempt
                if stop_event is not None:
                    if stop_event.wait(delay):
                        self.kill_now(wait=True)
                        raise RuntimeError("Run stopped before browser launch")
                else:
                    time.sleep(delay)
        if _driver is None:
            raise last_err

        use_mobile = bool(mobile or bing_app)
        mobile_ua = self.BING_APP_USER_AGENT if bing_app else self.MOBILE_USER_AGENT
        if use_mobile:
            # Turn the session into a genuine mobile one at the engine level.
            # Beyond the UA string, this makes `navigator.maxTouchPoints > 0`,
            # `window.matchMedia("(pointer: coarse)")` true, the viewport match
            # iPhone metrics, and touch events fire for real — so sites that
            # fingerprint using the DOM/CSS touch surface see a real mobile.
            try:
                _driver.execute_cdp_cmd(
                    "Emulation.setTouchEmulationEnabled",
                    {"enabled": True, "maxTouchPoints": 5},
                )
                _driver.execute_cdp_cmd(
                    "Emulation.setEmitTouchEventsForMouse",
                    {"enabled": True, "configuration": "mobile"},
                )
                _driver.execute_cdp_cmd(
                    "Emulation.setDeviceMetricsOverride",
                    {
                        "width": 412,
                        "height": 915,
                        "deviceScaleFactor": 3,
                        "mobile": True,
                    },
                )
                _driver.execute_cdp_cmd(
                    "Emulation.setUserAgentOverride",
                    {
                        "userAgent": mobile_ua,
                        "platform": "iPhone",
                        "userAgentMetadata": {
                            "platform": "iOS",
                            "platformVersion": "17.2.1",
                            "architecture": "",
                            "model": "iPhone",
                            "mobile": True,
                        },
                    },
                )
            except Exception:
                # CDP is best-effort; fall back to the UA+window-size flags.
                pass
            if bing_app:
                # Phone Bing app in Colombia: news / check-in / read-to-earn
                # are served for es-CO, not the US desktop dashboard.
                try:
                    _driver.execute_cdp_cmd(
                        "Emulation.setLocaleOverride", {"locale": "es-CO"}
                    )
                    _driver.execute_cdp_cmd(
                        "Emulation.setTimezoneOverride",
                        {"timezoneId": "America/Bogota"},
                    )
                    _driver.execute_cdp_cmd(
                        "Emulation.setGeolocationOverride",
                        {
                            "latitude": 4.711,
                            "longitude": -74.0721,
                            "accuracy": 100,
                        },
                    )
                except Exception:
                    pass

        try:
            _driver.set_page_load_timeout(PAGE_TIMEOUT)
            _driver.set_script_timeout(PAGE_TIMEOUT)
        except Exception:
            pass
        return _driver

    def _managed_profile(self):
        """Accept only a dedicated Edge profile within the app's account store."""
        if not self.profile_path:
            return None
        path = os.path.realpath(self.profile_path)
        account = os.path.dirname(path)
        accounts = os.path.realpath(os.path.join(APP_DIR, "accounts"))
        if os.path.normcase(os.path.basename(path)) != os.path.normcase(
            "EdgeProfile"
        ) or os.path.normcase(os.path.dirname(account)) != os.path.normcase(accounts):
            return None
        return path

    def _clear_profile_locks(self):
        profile = self._managed_profile()
        if not profile:
            return
        for name in (
            "SingletonLock",
            "SingletonSocket",
            "SingletonCookie",
            "DevToolsActivePort",
        ):
            try:
                os.remove(os.path.join(profile, name))
            except OSError:
                pass

    @staticmethod
    def _edge_command_patterns(profile):
        path = re.escape(profile)
        flag = "--user-data-dir="
        return (
            rf'(?:^|\s)(?:"{flag}{path}"|{flag}"{path}"|{flag}{path})(?=\s|$)',
            r'(?:^|\s)(?:"--autorewarder-session"|--autorewarder-session)(?=\s|$)',
        )

    def _close_marked_profile(self, profile):
        """Retire remnants only when both complete arguments identify this profile."""
        path, marker = (
            p.replace("'", "''") for p in self._edge_command_patterns(profile)
        )
        script = (
            "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" "
            "-ErrorAction SilentlyContinue | Where-Object { "
            f"$_.CommandLine -match '{path}' -and $_.CommandLine -match '{marker}' "
            "} | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
        )
        try:
            completed = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=6,
                creationflags=0x08000000,
            )
            return completed.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def kill_now(self, wait=True):
        """Stop only browser/driver handles created by this manager."""
        self._killing = True
        try:
            self.close_running_edge(settle=False, wait=wait)
        finally:
            self._killing = False

    def close_running_edge(self, settle=True, *, recover_orphan=False, wait=True):
        """Close the owned session, optionally removing an exact marked orphan."""
        active = self._active_driver
        self._active_driver = None
        processes = self._driver_processes + self._native_processes
        self._driver_processes = []
        self._native_processes = []
        service = getattr(active, "service", None)
        native_process = getattr(service, "process", None)
        if native_process is not None:
            processes.append(native_process)
        processed = set()
        for process in processes:
            if id(process) in processed:
                continue
            processed.add(id(process))
            try:
                if process.poll() is None:
                    process.kill()
                    if wait:
                        process.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                pass
        profile = self._managed_profile()
        if profile and platform.system() == "Windows" and (processes or recover_orphan):
            if self._close_marked_profile(profile):
                self._clear_profile_locks()
        if settle and (processes or recover_orphan):
            time.sleep(0.35)
        return 0

    @staticmethod
    def edge_binary():
        for path in (
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe"),
        ):
            if os.path.isfile(path):
                return path
        return "msedge"

    def debug_port(self):
        seed = os.path.abspath(self.profile_path or "edge")
        return 19222 + (abs(hash(seed)) % 700)

    def start_native_edge(self, url, port=None, stop_event=None, hide=False):
        """
        Launch a visible native Edge on the dedicated account profile.
        A caller requesting hidden mode must not create a desktop window.
        """
        from ..utils import wait_or_stop

        if hide:
            raise RuntimeError("This activity needs a visible Edge window.")
        if not self._managed_profile():
            raise RuntimeError("Select an AutoRewarder account before opening Edge.")
        previous_foreground = self._foreground_window()
        port = int(port or self.debug_port())
        self.close_running_edge(recover_orphan=True)
        if wait_or_stop(0.4, stop_event):
            raise RuntimeError("stopped")
        os.makedirs(self.profile_path, exist_ok=True)
        args = [
            self.edge_binary(),
            f"--user-data-dir={self.profile_path}",
            "--profile-directory=Default",
            "--no-first-run",
            "--no-default-browser-check",
            "--edge-skip-compat-layer-relaunch",
            "--autorewarder-session",
            "--disable-features=msEdgeStartupBoost,msEdgeSleepingTabs",
            "--disable-background-mode",
            f"--remote-debugging-port={port}",
            "--remote-allow-origins=*",
        ]
        args.append("--start-maximized")
        args.append(url or "https://www.bing.com/?form=EDGNTC")
        creationflags = 0
        startupinfo = None
        if platform.system() == "Windows":
            # CREATE_NEW_PROCESS_GROUP keeps the browser independent from the
            # GUI process. SW_SHOWNOACTIVATE prevents Windows from activating
            # the new Edge window while it is being created.
            creationflags = 0x00000200
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = 4
        proc = subprocess.Popen(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
            startupinfo=startupinfo,
        )
        try:
            self._native_processes.append(proc)
        except Exception:
            pass
        if wait_or_stop(1.5, stop_event):
            try:
                proc.kill()
            except Exception:
                pass
            raise RuntimeError("stopped")
        # Edge may create its real top-level window slightly after the debug
        # port becomes available. Retry briefly so a late activation cannot
        # leave the user's desktop focused on the automation window.
        for _ in range(8):
            self._restore_foreground_if_edge(previous_foreground)
            if self._foreground_window() == previous_foreground:
                break
            time.sleep(0.25)
        return proc, port

    def attach_to_edge(self, port):
        """Attach Selenium to an already-running native Edge debug port."""
        options = Options()
        binary = self.edge_binary()
        if binary and os.path.isfile(binary):
            options.binary_location = binary
        options.add_experimental_option("debuggerAddress", f"127.0.0.1:{int(port)}")
        options.add_argument("--edge-skip-compat-layer-relaunch")
        driver = webdriver.Edge(service=self._edge_service(), options=options)
        self._register_driver(driver)
        return driver
