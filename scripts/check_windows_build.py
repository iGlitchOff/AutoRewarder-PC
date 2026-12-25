"""Try the Windows packages on Windows before anyone installs them.

Each edition has to start the two ways Windows starts it and close by itself,
and the published version has to be able to update itself to the new package.
"""

import argparse
import hashlib
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from zipfile import ZipFile

UPDATER = "AutoRewarder-Updater.exe"
EDITIONS = (
    ("AutoRewarder.Windows.v*.zip", "AutoRewarder/AutoRewarder.exe"),
    ("AutoRewarder.Windows.Portable.v*.zip", "AutoRewarder-Portable.exe"),
)


def unpack(package, folder):
    with ZipFile(package) as archive:
        archive.extractall(folder)
    return folder


def program_files(folder):
    """Hash every file of an installation, except the updater's lock."""
    return {
        path.relative_to(folder)
        .as_posix(): hashlib.sha256(path.read_bytes())
        .hexdigest()
        for path in folder.rglob("*")
        if path.is_file() and path.name != ".autorewarder-update.lock"
    }


def logs(home):
    """Everything the app and its updater wrote for this user."""
    folder = home / "AppData" / "Local" / "AutoRewarder"
    return "\n".join(
        f"--- {path.name}\n{path.read_text(encoding='utf-8')}"
        for path in sorted([*folder.glob("*.log"), *folder.glob("*_log.txt")])
    )


def run(home, program, *arguments):
    """Run a program to its end as a user who has only this folder."""
    local = home / "AppData" / "Local"
    local.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "USERPROFILE": str(home), "LOCALAPPDATA": str(local)}
    try:
        subprocess.run([str(program), *arguments], env=env, timeout=120, check=True)
    except subprocess.SubprocessError as exc:
        raise SystemExit(f"{exc}\n{logs(home)}") from exc


def stop_programs(folder):
    """Stop what was started from this folder. Returns how many were running."""
    script = (
        '$running = @(Get-Process | Where-Object Path -like "$env:CHECK_FOLDER\\*");'
        "$running | Stop-Process -Force; $running.Count"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        env={**os.environ, "CHECK_FOLDER": str(folder)},
        capture_output=True,
        text=True,
        check=True,
    )
    return int(result.stdout)


def check_start(home, app):
    """Without an account there is nothing to do, so it has to close at once."""
    run(home, app, "--from-login")
    run(home, app, "--headless")
    log = logs(home)
    for expected in ("Sign-in run: no ready account. Closing.", "Nothing to do."):
        if expected not in log or "crash" in log:
            raise SystemExit(f"{app.name} did not finish as expected.\n{log}")
    print(f"{app.name}: starts at sign-in and on schedule, and closes by itself")


def update(home, target, package, *options):
    """Hand the package to the installed updater, as the app does by itself."""
    download = Path(tempfile.mkdtemp(prefix="AutoRewarder-update-")) / package.name
    shutil.copy2(package, download)
    helper = download.parent.with_suffix(".exe")
    shutil.copy2(target.parent / UPDATER, helper)
    arguments = {
        "--url": "already downloaded",
        "--asset": package.name,
        "--package": str(download),
        "--target": str(target),
        "--parent-pid": "0",
    }
    pairs = [part for pair in arguments.items() for part in pair]
    run(home, helper, *pairs, "--automatic", *options)


def check_update(home, target, package, expected):
    """The published version installs this package and opens the app again."""
    update(home, target, package)
    time.sleep(10)
    reopened = stop_programs(target.parent)
    if program_files(target.parent) != expected or not reopened:
        raise SystemExit(f"{target.name} did not update itself.\n{logs(home)}")
    update(home, target, package, "--no-restart")
    time.sleep(3)
    if program_files(target.parent) != expected or stop_programs(target.parent):
        raise SystemExit(f"{target.name} did not stay closed.\n{logs(home)}")
    if "crash" in logs(home):
        raise SystemExit(f"{target.name} failed after the update.\n{logs(home)}")
    print(f"{target.name}: the published version updates itself to {package.name}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("packages", type=Path, help="folder with the new ZIPs")
    parser.add_argument("published", type=Path, help="folder with the released ZIPs")
    args = parser.parse_args()

    for pattern, app in EDITIONS:
        (package,) = args.packages.glob(pattern)
        (released,) = args.published.glob(pattern)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            work = Path(folder).resolve()  # Windows reports long process paths.
            new = unpack(package, work / "new") / app
            installed = unpack(released, work / "installed") / app
            expected = program_files(new.parent)
            check_start(work / "start", new)
            check_update(work / "update", installed, package, expected)


if __name__ == "__main__":
    main()
