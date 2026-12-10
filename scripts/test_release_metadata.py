"""Tests for the link shown by the PC updater."""

from unittest import TestCase
from unittest.mock import Mock, patch

from src.config import REPO
from src.utils import github_latest_release


class LatestReleaseTests(TestCase):
    def test_prefers_exact_package_for_each_edition(self):
        tag = "v4.5.17"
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
