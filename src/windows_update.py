"""Stage and replace only the files owned by the Windows distribution."""

import ctypes
import hashlib
import os
import re
import shutil
from ctypes import wintypes
from contextlib import contextmanager
from pathlib import Path

UPDATER_NAME = "AutoRewarder-Updater.exe"
PORTABLE_NAME = "AutoRewarder-Portable.exe"
NORMAL_NAME = "AutoRewarder.exe"


def automatic_asset(releases, version, portable):
    """Only a newer, exact-edition production package with a published digest."""
    current = tuple(map(int, version.split(".")))
    edition = ".Portable" if portable else ""
    for release in releases:
        if release.get("kind") != "custom":
            continue
        tag = release.get("tag", "")
        match = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", tag)
        if not match or tuple(map(int, match.groups())) <= current:
            continue
        expected = f"AutoRewarder.Windows{edition}.{tag}.zip"
        digest = re.fullmatch(r"sha256:([a-f0-9]{64})", release.get("digest", ""))
        if (
            release.get("asset_name") == expected
            and digest
            and release.get("download_url")
        ):
            return tag, release["download_url"], expected, digest[1]
    return None


def installed_helper_matches(helper, assets):
    """Use the installed helper only if it matches this build's bundled hash."""
    try:
        expected = (
            (Path(assets) / helper.with_suffix(".sha256").name)
            .read_text(encoding="ascii")
            .strip()
        )
        with helper.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest() == expected
    except (OSError, UnicodeError):
        return False


def package_directory(root, target):
    """Locate this edition in a flat ZIP or a ZIP containing both editions."""
    filename = (
        PORTABLE_NAME
        if target.name.casefold() == PORTABLE_NAME.casefold()
        else NORMAL_NAME
    )
    candidates = [Path(root) / filename, Path(root) / Path(filename).stem / filename]
    payloads = [candidate.parent for candidate in candidates if candidate.is_file()]
    if len(payloads) != 1:
        raise ValueError(f"The update must contain one {filename}.")
    source = payloads[0]
    if not (source / UPDATER_NAME).is_file():
        raise ValueError(f"The update is missing {UPDATER_NAME}.")
    if filename == NORMAL_NAME:
        runtime = source / "_internal"
        if not runtime.is_dir():
            raise ValueError("The update is missing the Windows runtime folder.")
        library = runtime / "base_library.zip"
        interpreter = any(
            dll.is_file() and dll.stat().st_size > 0
            for dll in runtime.glob("python*.dll")
            if dll.stem.removeprefix("python").isdigit()
            and len(dll.stem.removeprefix("python")) >= 2
        )
        if not library.is_file() or library.stat().st_size == 0 or not interpreter:
            raise ValueError("The update is missing required Windows runtime files.")
    return source, filename


@contextmanager
def update_lock(installation):
    import msvcrt

    with (installation / ".autorewarder-update.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise OSError(
                "Another updater is already using this installation."
            ) from exc
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


class WindowsUpdate:
    def __init__(self, target):
        self.target = Path(target).absolute()
        self.installation = self.target.parent
        self.names = [self.target.name, UPDATER_NAME]
        if self.target.name.casefold() != PORTABLE_NAME.casefold():
            self.names.append("_internal")
        self.root = self.installation / ".autorewarder-update"
        self.cleanup = self.installation / ".autorewarder-update-cleanup"
        self.staged = self.root / "staged"
        self.backup = self.root / "backup"
        self.ready = self.root / "ready"
        self.committed = self.root / "committed"

    def recover(self):
        if self.cleanup.exists():
            shutil.rmtree(self.cleanup)
        if not self.root.exists():
            return
        if self.ready.is_file() and not self.committed.is_file():
            # Reverse the moves. The staged and backup paths also record which
            # steps completed if the previous updater was interrupted.
            for name in reversed(self.names):
                current = self.installation / name
                staged = self.staged / name
                backup = self.backup / name
                if current.exists() and not staged.exists():
                    current.replace(staged)
                if backup.exists():
                    backup.replace(current)
        self.root.replace(self.cleanup)
        shutil.rmtree(self.cleanup)

    def apply(self, source, filename, restart):
        self.recover()
        if not self.target.is_file():
            raise FileNotFoundError(f"AutoRewarder was not found at {self.target}.")
        self.staged.mkdir(parents=True)
        self.backup.mkdir()
        try:
            for name in self.names:
                incoming = source / (filename if name == self.target.name else name)
                if incoming.is_dir():
                    shutil.copytree(incoming, self.staged / name)
                else:
                    shutil.copy2(incoming, self.staged / name)
            self.ready.touch()
            for name in self.names:
                current = self.installation / name
                if current.is_symlink() or current.is_junction():
                    raise OSError(
                        f"Cannot replace a linked installation path: {current}"
                    )
                if current.exists():
                    current.replace(self.backup / name)
                (self.staged / name).replace(current)
            self.committed.touch()
            try:
                restart()
            except OSError:
                self.committed.unlink()
                raise
        except Exception:
            try:
                self.recover()
            except OSError as recovery:
                raise OSError(
                    f"Could not restore the previous version: {recovery}. "
                    f"Close processes using the app and retry, or recover the files from {self.backup}."
                ) from recovery
            raise
        try:
            self.recover()
        except OSError:
            # The update is committed. The next updater can discard the backup.
            pass


class _ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("usage", wintypes.DWORD),
        ("pid", wintypes.DWORD),
        ("heap", ctypes.c_size_t),
        ("module", wintypes.DWORD),
        ("threads", wintypes.DWORD),
        ("parent", wintypes.DWORD),
        ("priority", wintypes.LONG),
        ("flags", wintypes.DWORD),
        ("name", wintypes.WCHAR * 260),
    ]


def close_legacy_updater():
    """Retire the v4.5.1 helper only when it launched this application."""
    local = os.environ.get("LOCALAPPDATA")
    if os.name != "nt" or not local:
        return
    legacy = Path(local) / "AutoRewarder" / "Updater" / UPDATER_NAME
    if not legacy.is_file():
        return

    kernel = ctypes.windll.kernel32
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
    kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]

    snapshot = kernel.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if snapshot == ctypes.c_void_p(-1).value:
        return
    entry = _ProcessEntry()
    entry.size = ctypes.sizeof(entry)
    processes = {}
    try:
        has_entry = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while has_entry:
            processes[entry.pid] = (entry.parent, entry.name.casefold())
            has_entry = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)

    app = processes.get(os.getpid())
    if app is None:
        return
    pid, app_name = app
    parent = processes.get(pid)
    # The one-file Windows build has a bootloader process with the same name.
    if parent and parent[1] == app_name:
        pid = parent[0]
        parent = processes.get(pid)
    if not parent or parent[1] != UPDATER_NAME.casefold():
        return

    access = (
        0x100000 | 0x1000 | 0x1
    )  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION | TERMINATE
    handle = kernel.OpenProcess(access, False, pid)
    if not handle:
        return
    try:
        image = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(image))
        if not kernel.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(size)):
            return
        if (
            Path(image.value) == legacy
            and kernel.WaitForSingleObject(handle, 1500) == 258
        ):
            kernel.TerminateProcess(
                handle, 0
            )  # WAIT_TIMEOUT: the old window stayed open
    finally:
        kernel.CloseHandle(handle)
