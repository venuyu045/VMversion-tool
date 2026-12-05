"""GitHub Release 资产选择测试（不联网）。"""

from __future__ import annotations

import unittest

from mcpackup.sources.github import GitHubClient


class GitHubAssetTest(unittest.TestCase):
    def test_excludes_sources_and_dev_jars(self) -> None:
        release = {
            "tag_name": "v1.0",
            "name": "v1.0",
            "assets": [
                {"name": "mod-1.0-sources.jar", "size": 10, "browser_download_url": "a"},
                {"name": "mod-1.0-dev.jar", "size": 10, "browser_download_url": "b"},
                {"name": "mod-1.0.jar", "size": 20, "browser_download_url": "c"},
            ],
        }
        asset = GitHubClient.pick_asset(release, r"mod-.*\.jar$")
        self.assertIsNotNone(asset)
        self.assertEqual(asset["name"], "mod-1.0.jar")

    def test_mc_version_filter(self) -> None:
        release = {
            "tag_name": "v1.0",
            "name": "",
            "assets": [
                {"name": "mod-1.20.1.jar", "size": 10, "browser_download_url": "a"},
            ],
        }
        regex = r"(?P<mc>1\.[0-9.]+)"
        self.assertIsNotNone(GitHubClient.pick_asset(release, r".*\.jar$", target_mc="1.20.1", mc_regex=regex))
        self.assertIsNone(GitHubClient.pick_asset(release, r".*\.jar$", target_mc="1.21.1", mc_regex=regex))


if __name__ == "__main__":
    unittest.main()
