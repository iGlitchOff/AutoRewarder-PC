"""
Account management for AutoRewarder.

Each account has its own isolated Edge profile, search history, daily-set
status, and metadata. The account index lives at APP_DIR/accounts.json and the
currently-selected account is tracked in global settings.
"""

import json
import os
import shutil
import tempfile
import uuid
from datetime import datetime

from ..config import (
    ACCOUNTS_DIR,
    ACCOUNTS_INDEX_PATH,
    APP_DIR,
    LEGACY_EDGE_PROFILE_PATH,
    LEGACY_HISTORY_FILE_PATH,
    LEGACY_STATUS_FILE_PATH,
    account_dir,
    account_meta_path,
)


def _new_account_id():
    """Return a random short account id."""
    return uuid.uuid4().hex[:12]


class AccountManager:
    """
    CRUD + current-account tracking for accounts.

    Account index schema (accounts.json):
        [{"id": "<hex12>", "label": "Default", "created_at": "<ISO>"}]

    Per-account first_setup_done lives in meta.json (via AccountMetaManager).
    """

    def __init__(self, global_settings, logger=None):
        """
        Args:
            global_settings: an instance of GlobalSettingsManager for current account tracking.
            logger: optional callable for logging messages.
        """
        self._global = global_settings
        self._logger = logger
        self._pinned_id = None
        os.makedirs(ACCOUNTS_DIR, exist_ok=True)

    def _log(self, msg):
        """Send a log message if a logger is configured."""
        if self._logger:
            self._logger(msg)

    # ---- Index I/O ----------------------------------------------------

    def _read_index(self, *, for_update=False):
        """Never treat unreadable records as an empty index during a write."""
        try:
            with open(ACCOUNTS_INDEX_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, list) or any(
                not isinstance(entry, dict) or not entry.get("id") for entry in data
            ):
                raise ValueError("Invalid accounts index")
            return data
        except FileNotFoundError:
            return []
        except (ValueError, OSError) as exc:
            if for_update:
                raise OSError("Could not read the existing accounts index") from exc
            self._log(f"[WARNING] Could not read the accounts index: {exc}")
            return []

    def _write_index(self, accounts):
        """Persist the accounts index list to disk atomically."""
        os.makedirs(APP_DIR, exist_ok=True)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=APP_DIR,
                prefix=".accounts-",
                suffix=".tmp",
                delete=False,
            ) as f:
                tmp = f.name
                json.dump(accounts, f, indent=4)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, ACCOUNTS_INDEX_PATH)
        finally:
            if tmp:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    # ---- Queries ------------------------------------------------------

    def list(self):
        """Return account entries with UI-ready metadata."""
        current = self.current_id()
        accounts = self._read_index()
        result = []
        for acc in accounts:
            aid = acc.get("id")
            if not aid:
                continue
            result.append(
                {
                    "id": aid,
                    "label": acc.get("label") or "Account",
                    "first_setup_done": self._is_first_setup_done(aid),
                    "is_current": aid == current,
                    "created_at": acc.get("created_at"),
                }
            )
        return result

    def get(self, account_id):
        """Return metadata for a specific account id, or None."""
        for acc in self._read_index():
            if acc.get("id") == account_id:
                return {
                    "id": account_id,
                    "label": acc.get("label") or "Account",
                    "first_setup_done": self._is_first_setup_done(account_id),
                    "is_current": account_id == self.current_id(),
                    "created_at": acc.get("created_at"),
                }
        return None

    def current_id(self):
        """Return the currently selected account id, or None."""
        return self._pinned_id or self._global.get_current_account_id()

    def pin(self, account_id):
        """
        Use one account in this process, whatever the window has selected.

        A scheduled run works on its own account. Saving that choice changed
        the account of an open window, which still showed the previous one.
        """
        self._pinned_id = account_id

    def get_current(self):
        """Return the currently selected account entry, or None."""
        aid = self.current_id()
        return self.get(aid) if aid else None

    def exists(self, account_id):
        """Return True if the account id exists in the index."""
        return any(acc.get("id") == account_id for acc in self._read_index())

    def _is_first_setup_done(self, account_id):
        """
        Check whether the account meta marks first setup done.
        """
        meta_path = account_meta_path(account_id)
        if not os.path.exists(meta_path):
            return False
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return bool(isinstance(data, dict) and data.get("first_setup_done"))
        except (json.JSONDecodeError, UnicodeDecodeError, OSError):
            return False

    # ---- Mutations ----------------------------------------------------

    def create(self, label):
        """
        Create a new account directory and index entry. Does NOT select it.

        Args:
            label (str): The label for the new account.

        Returns:
            dict: A dictionary containing the new account's ID and label.
        """
        label = (label or "").strip() or "Account"
        accounts = self._read_index(for_update=True)
        existing = {entry["id"] for entry in accounts}
        aid = _new_account_id()
        while aid in existing:
            aid = _new_account_id()

        os.makedirs(account_dir(aid), exist_ok=True)

        accounts.append(
            {
                "id": aid,
                "label": label,
                "created_at": datetime.now().isoformat(timespec="seconds"),
            }
        )
        self._write_index(accounts)
        self._log(f"Created account '{label}' ({aid})")
        return {"id": aid, "label": label, "first_setup_done": False}

    def select(self, account_id):
        """
        Set the current account id in global settings.

        Raises:
            ValueError: If the account_id is not found in the index.
        """
        if account_id is not None and not self.exists(account_id):
            raise ValueError(f"Account not found: {account_id}")
        self._global.set_current_account_id(account_id)

    def rename(self, account_id, new_label):
        """
        Rename an account label in the index.

        Args:
            account_id (str): The ID of the account to rename.
            new_label (str): The new label for the account.
        Raises:
            ValueError: If the account is not found or the new label is empty.
        """
        new_label = (new_label or "").strip()
        if not new_label:
            raise ValueError("Label must not be empty")
        accounts = self._read_index(for_update=True)
        found = False
        for acc in accounts:
            if acc.get("id") == account_id:
                acc["label"] = new_label
                found = True
                break
        if not found:
            raise ValueError(f"Account not found: {account_id}")
        self._write_index(accounts)
        self._log(f"Renamed account {account_id} to '{new_label}'")

    def delete(self, account_id):
        """
        Remove the account directory and index entry.

        Returns the next account_id that should become current (first remaining) or None.
        """
        previous = self._read_index(for_update=True)
        accounts = [acc for acc in previous if acc["id"] != account_id]
        if len(accounts) == len(previous):
            raise ValueError(f"Account not found: {account_id}")

        self._write_index(accounts)

        target_dir = account_dir(account_id)
        if os.path.exists(target_dir):
            try:
                shutil.rmtree(target_dir)
            except OSError as e:
                self._log(f"[WARNING] Could not fully remove {target_dir}: {e}")

        self._log(f"Deleted account {account_id}")

        if self.current_id() == account_id:
            next_id = accounts[0]["id"] if accounts else None
            self._global.set_current_account_id(next_id)
            return next_id
        return self.current_id()

    # ---- Migration ----------------------------------------------------

    def migrate_legacy(self):
        """
        One-shot migration: if no accounts.json exists and the old single-profile
        files are present at APP_DIR root, move them into a new 'Default' account.

        Returns the new account id (if migration occurred), or None.
        """
        if os.path.exists(ACCOUNTS_INDEX_PATH):
            return None

        has_legacy = any(
            os.path.exists(p)
            for p in (
                LEGACY_EDGE_PROFILE_PATH,
                LEGACY_HISTORY_FILE_PATH,
                LEGACY_STATUS_FILE_PATH,
            )
        )

        if not has_legacy:
            # Fresh install: create an empty index and stop.
            self._write_index([])
            return None

        aid = _new_account_id()
        target = account_dir(aid)

        moved = []
        try:
            os.makedirs(target, exist_ok=False)
            for source, name in (
                (LEGACY_EDGE_PROFILE_PATH, "EdgeProfile"),
                (LEGACY_HISTORY_FILE_PATH, "history.json"),
                (LEGACY_STATUS_FILE_PATH, "status.json"),
            ):
                if os.path.exists(source):
                    destination = os.path.join(target, name)
                    os.rename(source, destination)
                    moved.append((source, destination))

            # Lift legacy "first_setup_done" into the new per-account meta.json.
            legacy_settings_path = os.path.join(APP_DIR, "settings.json")
            legacy_first_setup_done = False
            legacy_settings = None
            if os.path.exists(legacy_settings_path):
                try:
                    with open(legacy_settings_path, "r", encoding="utf-8") as f:
                        legacy_settings = json.load(f)
                    if isinstance(legacy_settings, dict):
                        legacy_first_setup_done = bool(
                            legacy_settings.get("first_setup_done")
                        )
                except (json.JSONDecodeError, UnicodeDecodeError, OSError):
                    legacy_settings = None

            # Write per-account meta.json.
            meta_path = account_meta_path(aid)
            with open(meta_path, "w", encoding="utf-8") as f:
                json.dump({"first_setup_done": legacy_first_setup_done}, f, indent=4)

            self._write_index(
                [
                    {
                        "id": aid,
                        "label": "Default",
                        "created_at": datetime.now().isoformat(timespec="seconds"),
                    }
                ]
            )
        except OSError as exc:
            self._log(f"[ERROR] Legacy migration failed: {exc}")
            for source, destination in reversed(moved):
                try:
                    # A new copy may have appeared. Never overwrite either copy.
                    if os.path.exists(source):
                        raise FileExistsError(source)
                    os.rename(destination, source)
                except OSError as restore_error:
                    self._log(
                        f"[ERROR] Legacy data preserved at {destination}: {restore_error}"
                    )
            return None

        # The index is authoritative now. A settings failure must not roll back
        # an account that has already been recorded.
        try:
            self._global.set_current_account_id(aid)
            if isinstance(legacy_settings, dict):
                with self._global.editing() as settings:
                    settings.pop("first_setup_done", None)
        except OSError as exc:
            self._log(
                f"[WARNING] Migrated account, but could not update settings: {exc}"
            )

        self._log("Migrated legacy single-account files into 'Default' account.")
        return aid
