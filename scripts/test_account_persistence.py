"""Regression coverage for the account index and legacy profile migration."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import AutoRewarder_CLI as cli
from src.accounts import manager


class AccountPersistenceTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.index = self.root / "accounts.json"
        self.history = self.root / "history.json"
        self.profile = self.root / "EdgeProfile"
        self.status = self.root / "status.json"
        accounts = self.root / "accounts"
        paths = patch.multiple(
            manager,
            APP_DIR=self.root,
            ACCOUNTS_DIR=accounts,
            ACCOUNTS_INDEX_PATH=str(self.index),
            LEGACY_EDGE_PROFILE_PATH=self.profile,
            LEGACY_HISTORY_FILE_PATH=self.history,
            LEGACY_STATUS_FILE_PATH=self.status,
            account_dir=lambda aid: accounts / aid,
            account_meta_path=lambda aid: accounts / aid / "meta.json",
        )
        paths.start()
        self.addCleanup(paths.stop)
        self.settings = Mock()
        self.settings.get_current_account_id.return_value = None
        self.manager = manager.AccountManager(self.settings)

    def test_create_rename_and_list_do_not_discard_the_other_account(self):
        first = self.manager.create("One")
        self.manager.create("Two")
        self.manager.rename(first["id"], "Renamed")
        self.assertEqual([a["label"] for a in self.manager.list()], ["Renamed", "Two"])

    def test_a_scheduled_run_keeps_the_account_chosen_in_the_window(self):
        chosen, scheduled = self.manager.create("One"), self.manager.create("Two")
        self.settings.reset_mock()
        self.settings.get_current_account_id.return_value = chosen["id"]
        api = Mock(account_manager=manager.AccountManager(self.settings))
        api.account_meta.account_id = chosen["id"]
        account = {**scheduled, "first_setup_done": True}
        with patch.object(cli, "AccountMetaManager"), patch.object(
            cli, "make_account_logger"
        ):
            self.assertTrue(
                cli._run_account(api, account, pc_override=1, mobile_override=0)
            )
        self.assertEqual(api.account_manager.current_id(), scheduled["id"])
        api._rebuild_account_context.assert_called_once_with()
        self.settings.set_current_account_id.assert_not_called()
        self.assertEqual(self.manager.current_id(), chosen["id"])

    def test_unreadable_index_is_never_overwritten(self):
        for raw in (b"{", b'{"id":"old"}', b"[null]", b'"\xff"'):
            with self.subTest(raw=raw):
                self.index.write_bytes(raw)
                with self.assertRaisesRegex(OSError, "existing accounts index"):
                    self.manager.create("New")
                self.assertEqual(self.index.read_bytes(), raw)

    def seed_legacy(self):
        self.profile.mkdir()
        (self.profile / "sentinel").write_bytes(b"profile")
        self.history.write_bytes(b"history")
        self.status.write_bytes(b"status")

    def test_migration_restores_original_files_if_index_cannot_be_written(self):
        self.seed_legacy()
        with patch.object(
            self.manager, "_write_index", side_effect=PermissionError("locked")
        ):
            self.assertIsNone(self.manager.migrate_legacy())
        self.assertEqual((self.profile / "sentinel").read_bytes(), b"profile")
        self.assertEqual(self.history.read_bytes(), b"history")
        self.assertEqual(self.status.read_bytes(), b"status")
        self.assertFalse(self.index.exists())

    def test_migration_keeps_index_and_profile_if_selection_fails(self):
        self.seed_legacy()
        self.settings.set_current_account_id.side_effect = PermissionError("locked")
        aid = self.manager.migrate_legacy()
        self.assertEqual(json.loads(self.index.read_text())[0]["id"], aid)
        target = manager.account_dir(aid)
        self.assertEqual((target / "EdgeProfile" / "sentinel").read_bytes(), b"profile")
        self.assertEqual((target / "history.json").read_bytes(), b"history")
        self.assertEqual((target / "status.json").read_bytes(), b"status")
