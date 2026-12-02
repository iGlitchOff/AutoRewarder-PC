"""
AutoRewarder headless / scheduled runner (multi-account aware).

Launched automatically by the OS autostart entry (written by the Settings
toggle "Start with Windows/Linux"): both on Windows (HKCU Run) and Linux
(~/.config/autostart/AutoRewarder.desktop). Reads each account's schedule
from its meta.json and drives `AutoRewarderAPI.main(pc_count, mobile_count)`
without bringing up the pywebview GUI.
"""

import argparse
import math
import os
import random
import sys
import time
from datetime import date, datetime

from src.api import AutoRewarderAPI
from src.accounts import AccountMetaManager
from src.config import LOG_FILE_PATH, LOG_MAX_SIZE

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
    line = f"[{_iso_now()}] {account_prefix}{message}"

    print(line)

    try:
        if (
            os.path.exists(LOG_FILE_PATH)
            and os.path.getsize(LOG_FILE_PATH) >= LOG_MAX_SIZE
        ):
            try:
                os.remove(LOG_FILE_PATH)
            except OSError:
                pass
        with open(LOG_FILE_PATH, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception as e:
        print(f"[ERROR] Can't write log file: {e}")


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
# Run helpers
# ---------------------------------------------------------------------------


def _run_once(api, pc, mobile, account_log):
    """
    Single burst: PC then Mobile, all in one go.

    Args:
        api: AutoRewarderAPI instance (must already be headless-configured)
        pc: number of PC queries to run
        mobile: number of Mobile queries to run
        account_log: logger function for the current account
    """
    account_log(f"Single run: PC={pc}, Mobile={mobile}")
    try:
        api.main(int(pc), int(mobile), run_context="scheduled")
    except Exception as e:
        account_log(f"[ERROR] Run failed: {e}")


def _run_scheduled(api, pc, mobile, duration_hours, queries_per_hour, account_log):
    """
    Drip-feed `pc + mobile` queries across `duration_hours` at ~queries_per_hour.
    """
    pc = int(pc)
    mobile = int(mobile)
    total = pc + mobile
    duration_hours = float(duration_hours)
    qph = int(queries_per_hour) if queries_per_hour else 0

    account_log(
        f"Scheduled run: PC={pc}, Mobile={mobile} over {duration_hours}h (qph={qph})"
    )

    if total <= 0:
        account_log("Nothing scheduled (PC + Mobile = 0).")
        return

    if qph > 0:
        raw_batch = qph // 6  # ~10-minute batches
    else:
        raw_batch = total // max(1, int(duration_hours * 2))
    per_batch = max(1, min(10, raw_batch))

    num_batches = math.ceil(total / per_batch)
    total_seconds = duration_hours * 3600
    interval = total_seconds / max(num_batches, 1)

    account_log(
        f"Planning {num_batches} batches of ~{per_batch} queries, interval ~{interval:.1f}s"
    )

    pc_left = pc
    mobile_left = mobile

    for i in range(num_batches):
        if pc_left > 0:
            batch_pc = min(per_batch, pc_left)
            batch_mobile = 0
        else:
            batch_pc = 0
            batch_mobile = min(per_batch, mobile_left)

        if batch_pc == 0 and batch_mobile == 0:
            break

        account_log(
            f"Batch {i+1}/{num_batches}: PC={batch_pc}, Mobile={batch_mobile} "
            f"(PC left {pc_left}, Mobile left {mobile_left})"
        )
        try:
            api.main(batch_pc, batch_mobile, run_context="scheduled")
        except Exception as e:
            account_log(f"[ERROR] Batch {i+1} failed: {e}")

        pc_left -= batch_pc
        mobile_left -= batch_mobile

        if pc_left <= 0 and mobile_left <= 0:
            break

        sleep_time = max(5.0, interval * random.uniform(0.75, 1.25))
        account_log(f"Sleeping {sleep_time:.1f}s until next batch")
        time.sleep(sleep_time)

    account_log("Scheduled run complete.")


# ---------------------------------------------------------------------------
# API bootstrap
# ---------------------------------------------------------------------------


def _create_headless_api():
    """
    Build an AutoRewarderAPI bound to the console logger and force hide_browser.
    """
    api = AutoRewarderAPI()
    api.log = console_log
    api._safe_log = console_log

    api.hide_browser = True
    if api.driver_manager is not None:
        api.driver_manager.hide_browser = True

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


def _mark_triggered_today(account_id):
    """
    Set `last_triggered_date` on the account's schedule to today.
    """
    meta = AccountMetaManager(account_id)
    sched = meta.get_schedule()
    sched["last_triggered_date"] = date.today().isoformat()
    meta.set_schedule(sched)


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

    if api.account_manager.current_id() != aid:
        account_log(f"Switching to account '{label}'.")
        api.account_manager.select(aid)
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

    if pc_override is None and mobile_override is None:
        _mark_triggered_today(aid)

    if sched.get("advancedScheduling") and (
        pc_override is None and mobile_override is None
    ):
        _run_scheduled(
            api,
            pc,
            mobile,
            sched.get("runDuration", 3),
            sched.get("queriesPerHour", 10),
            account_log,
        )
    else:
        _run_once(api, pc, mobile, account_log)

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
    args = parser.parse_args()

    if args.pc is not None and args.pc < 0:
        parser.error("--pc must be >= 0")
    if args.mobile is not None and args.mobile < 0:
        parser.error("--mobile must be >= 0")

    api = _create_headless_api()

    if args.from_login:
        try:
            api._login_autorun()
        finally:
            try:
                api.shutdown()
            except Exception as exc:
                console_log(f"[WARNING] Shutdown error: {exc}")
        return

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

    try:
        api.shutdown()
    except Exception as e:
        console_log(f"[WARNING] Shutdown error: {e}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        console_log("Interrupted by user; exiting.")
    finally:
        try:
            from src.emulator.driver import DriverManager

            DriverManager.kill_all_autorewarder_edge(wait=True)
        except Exception:
            pass
        sys.exit(0)
