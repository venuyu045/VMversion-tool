"""三方合并测试。"""

from __future__ import annotations

import unittest

from mcpackup.merger import (
    MergeStatus,
    merge_file,
    merge_json_bytes,
    merge_options_text,
    merge_properties_text,
)


class OptionsMergeTest(unittest.TestCase):
    def test_options_three_way(self) -> None:
        baseline = b"renderDistance:8\nguiScale:2\nfov:70\n"
        target = b"renderDistance:10\nguiScale:3\nfov:80\nnewKey:1\n"
        local = b"renderDistance:12\nguiScale:2\nfov:70\nlocalKey:9\n"
        merged, note = merge_options_text(baseline, target, local, [], [])
        text = merged.decode("utf-8")
        self.assertIn("renderDistance:12", text)  # 玩家改过，保留
        self.assertIn("guiScale:3", text)         # 包更新，采纳
        self.assertIn("fov:80", text)             # 包更新，采纳
        self.assertIn("newKey:1", text)           # 包新增
        self.assertIn("localKey:9", text)         # 玩家新增
        self.assertIn("已按 key 合并", note)

    def test_options_force_and_keep(self) -> None:
        baseline = b"a:1\nb:1\n"
        target = b"a:2\nb:2\n"
        local = b"a:9\nb:9\n"
        merged, _ = merge_options_text(baseline, target, local, ["b"], ["a"])
        text = merged.decode()
        self.assertIn("a:2", text)  # force
        self.assertIn("b:9", text)  # keep local

    def test_options_remove_key(self) -> None:
        baseline = b"a:1\nb:1\n"
        target = b"a:2\n"
        local = b"a:1\nb:1\n"
        merged, _ = merge_options_text(baseline, target, local, [], [])
        self.assertNotIn("b:", merged.decode())

    def test_file_level_merge(self) -> None:
        baseline = b"old"
        target = b"new"
        local = b"mine"
        outcome = merge_file("config/test.toml", baseline, target, local)
        self.assertEqual(outcome.status, MergeStatus.KEEP_LOCAL)
        self.assertEqual(outcome.content, b"mine")

    def test_no_baseline_conservative(self) -> None:
        outcome = merge_file("config/test.toml", None, b"new", b"mine")
        self.assertEqual(outcome.status, MergeStatus.KEEP_LOCAL)

    def test_local_equals_baseline_uses_target(self) -> None:
        outcome = merge_file("config/test.toml", b"old", b"new", b"old")
        self.assertEqual(outcome.status, MergeStatus.WRITE_TARGET)
        self.assertEqual(outcome.content, b"new")


class PropertiesMergeTest(unittest.TestCase):
    def test_properties_three_way(self) -> None:
        baseline = b"a=1\nb=1\n"
        target = b"a=2\nb=2\n"
        local = b"a=9\nb=1\n"
        merged, _ = merge_properties_text(baseline, target, local)
        text = merged.decode()
        self.assertIn("a=9", text)  # 玩家改过
        self.assertIn("b=2", text)  # 包更新


class JsonMergeTest(unittest.TestCase):
    def test_json_recursive_merge(self) -> None:
        import json

        baseline = json.dumps({"a": 1, "b": {"x": 1, "y": 2}, "c": [1]}).encode()
        target = json.dumps({"a": 2, "b": {"x": 10, "y": 2, "z": 3}, "c": [2]}).encode()
        local = json.dumps({"a": 1, "b": {"x": 1, "y": 5}, "c": [1], "d": 4}).encode()
        merged, _ = merge_json_bytes(baseline, target, local)
        self.assertIsNotNone(merged)
        data = json.loads(merged)
        self.assertEqual(data["a"], 2)
        self.assertEqual(data["b"]["x"], 10)
        self.assertEqual(data["b"]["y"], 5)
        self.assertEqual(data["b"]["z"], 3)
        self.assertEqual(data["c"], [2])
        self.assertEqual(data["d"], 4)


if __name__ == "__main__":
    unittest.main()
