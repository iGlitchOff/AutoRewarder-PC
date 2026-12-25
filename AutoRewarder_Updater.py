"""External updater process for AutoRewarder.

This executable is intentionally separate from the main application. It keeps
the update screen alive while the old process exits, replaces files in the
existing installation, and starts the same executable again when finished.
"""

import argparse
import ctypes
import json
import logging
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

from src.config import APP_DIR, ASSETS_DIR
from src.update_window import create_update_window, normalize_updater_theme
from src.utils import (
    download_release_asset,
    extract_release_package,
)
from src.windows_update import WindowsUpdate, package_directory, update_lock


def _process_is_running(pid):
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    try:
        exit_code = ctypes.c_ulong()
        if not ctypes.windll.kernel32.GetExitCodeProcess(
            handle, ctypes.byref(exit_code)
        ):
            return False
        return exit_code.value == 259  # STILL_ACTIVE
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


class UpdaterAPI:
    def __init__(self, args):
        self.args = args
        self.window = None
        self.can_close = False
        self.icon = None
        self._worker = None
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._installing = False
        self._local_package = args.package
        self.transaction = WindowsUpdate(args.target)

    def _restart(self):
        target = self.transaction.target
        if _process_is_running(self.args.parent_pid):
            raise OSError("AutoRewarder is still running.")
        if self.args.no_restart:
            return
        subprocess.Popen([str(target)], cwd=target.parent, close_fds=True)

    def _close(self):
        self.can_close = True
        if self.icon:
            self.icon.stop()
        if self.window:
            self.window.destroy()

    def abort(self):
        with self._lock:
            if self._worker:
                if not self._installing:
                    self._cancel.set()
                return
            self._worker = threading.Thread(target=self._resume_previous, daemon=True)
            self._worker.start()

    def _resume_previous(self):
        try:
            with update_lock(self.transaction.installation):
                self.transaction.recover()
                self._restart()
            self._close()
        except OSError as exc:
            with self._lock:
                self._worker = None
            self._progress("error", 0, str(exc))

    def get_settings(self):
        return {
            "ui_locale": self.args.language or "en",
            "updater_theme": normalize_updater_theme(self.args.theme),
        }

    def start_update(self):
        with self._lock:
            if self._worker:
                return {"ok": True}
            self._cancel.clear()
            self._installing = False
            self._worker = threading.Thread(
                target=self._run, daemon=True, name="update-worker"
            )
            self._worker.start()
        return {"ok": True}

    def retry(self):
        return self.start_update()

    def _check_cancelled(self):
        if self._cancel.is_set():
            raise InterruptedError("The update was cancelled.")

    def _on_download_progress(self, downloaded, total):
        self._check_cancelled()
        if total and total > 0:
            fraction = downloaded / total
            detail = f"{downloaded / 1048576:.1f} MB / {total / 1048576:.1f} MB ({int(fraction * 100)}%)"
            self._progress("downloading", fraction, detail)
        else:
            self._progress("downloading", None)

    def _progress(self, stage, value=None, detail=None):
        if not self.window:
            if detail and stage == "error":
                logging.error("%s", detail)
            return
        try:
            self.window.evaluate_js(
                "update_progress(%s, %s, %s)"
                % tuple(json.dumps(x) for x in (stage, value, detail))
            )
        except Exception:
            logging.exception("Could not display updater progress")

    def _run(self):
        package = self._local_package
        self._local_package = ""
        root = ""
        error = None
        try:
            self._progress("closing", 0.02)
            deadline = time.monotonic() + 30
            while _process_is_running(self.args.parent_pid):
                if time.monotonic() >= deadline:
                    raise TimeoutError("AutoRewarder is still running.")
                time.sleep(0.15)

            with update_lock(self.transaction.installation):
                self.transaction.recover()
                self._check_cancelled()
                if not package:
                    self._progress("downloading", 0.0)
                    package = download_release_asset(
                        self.args.url,
                        self.args.asset,
                        progress=self._on_download_progress,
                    )

                self._progress("installing", 0.0)
                root = extract_release_package(package)
                source, filename = package_directory(root, self.transaction.target)
                with self._lock:
                    self._check_cancelled()
                    self._installing = True
                self._progress("replacing", 0.0)
                self.transaction.apply(source, filename, self._restart)
        except Exception as exc:
            error = exc
        finally:
            if root:
                shutil.rmtree(root, ignore_errors=True)
            if package:
                package_path = Path(package)
                if package_path.parent.name.startswith("AutoRewarder-update-"):
                    try:
                        package_path.unlink(missing_ok=True)
                        package_path.parent.rmdir()
                    except OSError:
                        pass

        if isinstance(error, InterruptedError):
            self._resume_previous()
        elif error is not None and self.args.automatic:
            logging.error("Automatic update failed: %s", error)
            self._resume_previous()
        elif error is not None:
            with self._lock:
                self._worker = None
            self._progress("error", 0, str(error))
        else:
            self._progress("finished", 1.0)
            self._close()


def _install_updater_tray(api):
    try:
        import pystray  # type: ignore[import-untyped]
        from PIL import Image

        def on_exit(icon, item):
            api.abort()

        try:
            with Image.open(os.path.join(ASSETS_DIR, "icon.ico")) as img:
                image = img.copy()
        except Exception:
            image = Image.new("RGB", (64, 64), (0, 0, 0))

        menu = pystray.Menu(pystray.MenuItem("Exit Updater", on_exit))
        icon = pystray.Icon("AutoRewarderUpdater", image, "AutoRewarder Updater", menu)
        api.icon = icon
        icon.run_detached()
    except Exception as e:
        print(f"[WARNING] Updater tray disabled: {e}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--asset", required=True)
    parser.add_argument("--parent-pid", type=int, required=True)
    parser.add_argument("--language", default="en")
    parser.add_argument("--target", required=True)
    parser.add_argument("--package", default="")
    parser.add_argument("--theme", default="gray")
    parser.add_argument("--automatic", action="store_true")
    # The sign-in run had finished and closed the app, so leave it closed.
    parser.add_argument("--no-restart", action="store_true")
    args = parser.parse_args()
    api = UpdaterAPI(args)
    if args.automatic:
        # A verified package is already staged. No WebView, JS bridge,
        # native drag hooks or tray are needed for an unattended update.
        logging.basicConfig(
            filename=Path(APP_DIR) / "desktop-updater.log",
            level=logging.INFO,
            encoding="utf-8",
            format="%(asctime)s %(levelname)s %(message)s",
        )
        if not args.package or not Path(args.package).is_file():
            logging.error("Staged update package is missing.")
            api._resume_previous()
            return
        logging.info("Applying background update: %s", args.asset)
        api._run()
        if api.can_close:
            logging.info(
                "Background update finished; AutoRewarder %s.",
                "stays closed" if args.no_restart else "relaunched",
            )
        return

    import webview

    window = create_update_window(webview, api, args.theme)
    api.window = window
    _install_updater_tray(api)
    window.events.closing += lambda *_args: api.can_close
    webview.start()


if __name__ == "__main__":
    main()
