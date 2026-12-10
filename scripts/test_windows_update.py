"""Regression coverage for package selection and isolated updater rollback."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from src.windows_update import (
    NORMAL_NAME,
    PORTABLE_NAME,
    UPDATER_NAME,
    WindowsUpdate,
    automatic_asset,
    package_directory,
)


class WindowsUpdateTests(TestCase):
    def setUp(self):
        sandbox = TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.package = self.root / "package"
        self.package.mkdir()
        self.install = self.root / "install"
        self.install.mkdir()

    def normal_package(self):
        (self.package / NORMAL_NAME).write_bytes(b"new app")
        (self.package / UPDATER_NAME).write_bytes(b"new helper")
        runtime = self.package / "_internal"
        runtime.mkdir()
        return runtime

    def test_rejects_existing_runtime_folder_without_files(self):
        self.normal_package()
        with self.assertRaisesRegex(ValueError, "required Windows runtime files"):
            package_directory(self.package, self.install / NORMAL_NAME)

    def test_rejects_runtime_with_only_generic_python_dll(self):
        runtime = self.normal_package()
        (runtime / "base_library.zip").write_bytes(b"library")
        (runtime / "python3.dll").write_bytes(b"generic stub")
        with self.assertRaisesRegex(ValueError, "required Windows runtime files"):
            package_directory(self.package, self.install / NORMAL_NAME)

    def test_accepts_complete_normal_runtime(self):
        runtime = self.normal_package()
        (runtime / "base_library.zip").write_bytes(b"library")
        (runtime / "python312.dll").write_bytes(b"interpreter")
        self.assertEqual(
            package_directory(self.package, self.install / NORMAL_NAME),
            (self.package, NORMAL_NAME),
        )

    def test_failed_portable_restart_restores_app_and_keeps_settings(self):
        for name, data in ((PORTABLE_NAME, b"app"), (UPDATER_NAME, b"helper")):
            (self.package / name).write_bytes(b"new " + data)
            (self.install / name).write_bytes(b"old " + data)
        settings = self.install / "settings.json"
        settings.write_bytes(b"keep")
        target = self.install / PORTABLE_NAME
        source, filename = package_directory(self.package, target)
        with self.assertRaisesRegex(OSError, "restart failed"):
            WindowsUpdate(target).apply(
                source, filename, Mock(side_effect=OSError("restart failed"))
            )
        self.assertEqual(target.read_bytes(), b"old app")
        self.assertEqual((self.install / UPDATER_NAME).read_bytes(), b"old helper")
        self.assertEqual(settings.read_bytes(), b"keep")


class AutomaticAssetTests(TestCase):
    def test_selects_only_new_stable_release_for_this_installation(self):
        normal = dict(
            kind="custom",
            tag="v4.5.14",
            digest="sha256:" + "a" * 64,
            asset_name="AutoRewarder.Windows.v4.5.14.zip",
            download_url="url",
        )
        self.assertEqual(
            automatic_asset([normal], "4.5.13", False),
            ("v4.5.14", "url", normal["asset_name"], "a" * 64),
        )
        self.assertIsNone(automatic_asset([normal], "4.5.14", False))
        self.assertIsNone(automatic_asset([normal], "4.5.13", True))
        for change in ({"digest": ""}, {"kind": "original"}, {"tag": "v4.5.14-beta"}):
            self.assertIsNone(automatic_asset([normal | change], "4.5.13", False))
