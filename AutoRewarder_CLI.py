"""
AutoRewarder headless / scheduled runner (multi-account aware).

Launched automatically by the OS autostart entry (written by the Settings
toggle "Start with Windows/Linux"): both on Windows (HKCU Run) and Linux
(~/.config/autostart/AutoRewarder.desktop). Reads each account's schedule
from its meta.json and drives `AutoRewarderAPI.main(pc_count, mobile_count)`
without bringing up the pywebview GUI.
"""

import argparse
import sys
from datetime import date, datetime

from src.api import AutoRewarderAPI
from src.accounts import AccountMetaManager
from src.utils import append_log

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------


def _iso_now():
    """
    Return current time as an ISO string with seconds precision.
    Example: "2024-06-01T14:23:45"
    """
    return datetime.now().isoformat(timespec="seconds")


def console_log(message, account_label=None):
    """
    Print to stdout and append to the rotating background log file.

    Args:
        message (str): The message to log.
        account_label (str): The label of the account to log.
    """
    account_prefix = f"[{account_label}] " if account_label else ""
    print(f"[{_iso_now()}] {account_prefix}{message}")
    append_log(f"{account_prefix}{message}")


def make_account_logger(account_label):
    """
    Create a logger function that binds to a specific account label.

    Args:
        account_label (str): The label of the account to log.
    Returns:
        function: A logging function that automatically includes the account label.
    """

    def account_log(message):
        console_log(message, account_label)

    return account_log


# ---------------------------------------------------------------------------
# API bootstrap
# ---------------------------------------------------------------------------


def _create_headless_api(visible=False):
    """
    Build an AutoRewarderAPI bound to the console logger, headless unless
    `visible`. The choice lasts for this process and never changes Settings.
    """
    api = AutoRewarderAPI()
    api.log = console_log
    api._safe_log = console_log

    api.hide_browser = not visible
    if api.driver_manager is not None:
        api.driver_manager.hide_browser = not visible

    if api.history is not None:
        api.history._logger = console_log
    if api.daily_set is not None:
        api.daily_set.logger = console_log
    if api.search_engine is not None:
        api.search_engine._logger = console_log
    if api.stats is not None:
        api.stats._logger = console_log

    return api


def _resolve_account(api, token):
    """
    Resolve an --account argument (id or label) to an account entry, or None.
    """
    if not token:
        return None
    for acc in api.account_manager.list():
        if acc["id"] == token or acc["label"].strip().lower() == token.strip().lower():
            return acc
    return None


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _run_account(api, acc, pc_override=None, mobile_override=None, force=False):
    """
    Run a single account. Returns True if something executed.
    """
    aid = acc["id"]
    label = acc["label"]

    account_log = make_account_logger(label)

    if not acc["first_setup_done"]:
        account_log(f"Skipping '{label}': First Setup not completed.")
        return False

    meta = AccountMetaManager(aid)
    sched = meta.get_schedule()

    if pc_override is None and mobile_override is None:
        if not sched.get("enabled"):
            account_log(f"Skipping '{label}': schedule disabled.")
            return False
        today = date.today().isoformat()
        if not force and sched.get("last_triggered_date") == today:
            account_log(f"Skipping '{label}': already triggered today.")
            return False

    pc = int(pc_override if pc_override is not None else sched.get("queries_pc", 0))
    mobile = int(
        mobile_override
        if mobile_override is not None
        else sched.get("queries_mobile", 0)
    )

    if pc + mobile <= 0:
        account_log(f"Skipping '{label}': both PC and Mobile counts are 0.")
        return False

    api.account_manager.pin(aid)
    if api.account_meta is None or api.account_meta.account_id != aid:
        account_log(f"Switching to account '{label}'.")
        api._rebuild_account_context()

    api.log = account_log
    api._safe_log = account_log

    if api.history is not None:
        api.history._logger = account_log
    if api.daily_set is not None:
        api.daily_set.logger = account_log
    if api.search_engine is not None:
        api.search_engine._logger = account_log
    if api.stats is not None:
        api.stats._logger = account_log

    # The API owns batching and records the date only after the run finishes.
    # Splitting here too restarted the schedule and the daily tasks per batch.
    try:
        api.main(pc, mobile, run_context="scheduled")
    except Exception as error:
        account_log(f"[ERROR] Run failed: {error}")
        return False
    return True


def main():
    """Run Windows sign-in work, scheduled runs, or targeted accounts."""
    parser = argparse.ArgumentParser(
        description="AutoRewarder headless / scheduled runner (multi-account aware)"
    )
    parser.add_argument(
        "--from-login",
        action="store_true",
        help="At Windows sign-in, run only today's pending work for the selected account.",
    )
    parser.add_argument(
        "--account",
        help="Run only this account (by id or label). Default: all enabled schedules.",
    )
    parser.add_argument("--pc", type=int, help="Override PC queries for this run.")
    parser.add_argument(
        "--mobile", type=int, help="Override Mobile queries for this run."
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Run even if already triggered today.",
    )
    parser.add_argument(
        "--daily-first",
        action="store_true",
        help="Run the daily tasks before the search queries.",
    )
    parser.add_argument(
        "--visible",
        action="store_true",
        help="Show the browser window (non-headless mode).",
    )
    args = parser.parse_args()

    if args.pc is not None and args.pc < 0:
        parser.error("--pc must be >= 0")
    if args.mobile is not None and args.mobile < 0:
        parser.error("--mobile must be >= 0")

    api = _create_headless_api(visible=args.visible)
    if args.daily_first:
        # Runtime only: a scheduled run must not change the saved preference.
        api.daily_first = True

    try:
        if args.from_login:
            api._login_autorun()
        else:
            _run_selected_accounts(api, args)
    finally:
        try:
            api.shutdown()
        except Exception as exc:
            console_log(f"[WARNING] Shutdown error: {exc}")


def _run_selected_accounts(api, args):
    accounts = api.account_manager.list()
    if not accounts:
        console_log("No accounts configured. Nothing to do.")
        return

    if args.account:
        acc = _resolve_account(api, args.account)
        if acc is None:
            console_log(f"[ERROR] No account matches '{args.account}'.")
            return
        _run_account(
            api,
            acc,
            pc_override=args.pc,
            mobile_override=args.mobile,
            force=args.force,
        )
        return

    ran_any = False
    for acc in accounts:
        if _run_account(api, acc, force=args.force):
            ran_any = True
    if not ran_any:
        console_log("No schedules matched today.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        console_log("Interrupted by user; exiting.")
    finally:
        sys.exit(0)
