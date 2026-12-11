"""Tests for the link shown by the PC updater."""

from unittest import TestCase
from unittest.mock import Mock, patch

from scripts.package_windows import validate_version
from src.config import CURRENT_VERSION, REPO
from src.utils import github_latest_release


class LatestReleaseTests(TestCase):
    def test_package_must_match_installer_and_upstream(self):
        validate_version(CURRENT_VERSION)
        with self.assertRaises(ValueError):
            validate_version("4.6.0")

    def test_no_updates_to_retired_pc_tags_even_with_cached_metadata(self):
        response = Mock(status_code=200)
        with patch("src.utils.requests.get", return_value=response):
            for tag in ("v4.5.0", "v4.5.1", "v4.5.19", "v4.6.0"):
                response.json.return_value = {"tag_name": tag}
                self.assertIsNone(github_latest_release(REPO))
            for tag in ("v4.4.11", "v4.5.20", "v4.6.1"):
                response.json.return_value = {"tag_name": tag}
                self.assertEqual(github_latest_release(REPO)["tag"], tag)
            response.json.return_value = {"tag_name": "v4.6.0"}
            self.assertIsNotNone(github_latest_release("safarsin/AutoRewarder"))

    def test_prefers_exact_package_for_each_edition(self):
        tag = "v4.4.11"
        for portable in (False, True):
            with self.subTest(portable=portable):
                edition = ".Portable" if portable else ""
                wanted = f"AutoRewarder.Windows{edition}.{tag}.zip"
                decoys = [
                    f"AutoRewarder.Windows{edition}.Legacy.{tag}.zip",
                    f"AutoRewarder.Windows{edition}.v4.5.16.zip",
                    wanted,
                ]
                assets = [
                    {"name": name, "browser_download_url": f"https://example.test/{i}"}
                    for i, name in enumerate(decoys)
                ]
                response = Mock(status_code=200)
                response.json.return_value = {"tag_name": tag, "assets": assets}
                with patch("src.utils.requests.get", return_value=response), patch(
                    "src.utils.is_portable_install", return_value=portable
                ):
                    release = github_latest_release(REPO)
                    self.assertEqual(release["asset_name"], wanted)
                    self.assertEqual(release["download_url"], "https://example.test/2")
                    assets.pop()
                    self.assertEqual(github_latest_release(REPO)["download_url"], "")
