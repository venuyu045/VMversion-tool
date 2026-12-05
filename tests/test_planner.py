"""计划生成测试。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from mcpackup.models import FileAction, PackFile, PackManifest
from mcpackup.planner import build_plan, scan_instance
from mcpackup.util import hash_bytes


def write_file(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


class PlannerTest(unittest.TestCase):
    def test_plan_actions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "instance"
            write_file(game / "mods" / "a.jar", b"A-baseline")
            write_file(game / "mods" / "old.jar", b"OLD")
            write_file(game / "mods" / "user.jar", b"USER")
            write_file(game / "config" / "foo.json", b'{"x": 1, "y": 5}')
            write_file(game / "options.txt", b"a:2\nb:1\n")
            write_file(game / "resourcepacks" / "rp.zip", b"RP")

            from mcpackup.axolotl import manual_instance
            instance = manual_instance(game, name="测试实例", mc_version="1.21.1", loader="fabric")
            local = scan_instance(instance, [])

            baseline = PackManifest(
                name="测试整合包",
                version="1.0",
                mc_version="1.21.1",
                loader="fabric",
                files=[
                    PackFile(path="mods/a.jar", file_name="a.jar", hashes={"sha1": hash_bytes(b"A-baseline")}),
                    PackFile(path="mods/old.jar", file_name="old.jar", hashes={"sha1": hash_bytes(b"OLD")}),
                ],
                overrides={
                    "config/foo.json": b'{"x": 1, "y": 1}',
                    "options.txt": b"a:1\nb:1\n",
                    "resourcepacks/rp.zip": b"RP",
                },
            )
            target = PackManifest(
                name="测试整合包",
                version="2.0",
                mc_version="1.21.1",
                loader="fabric",
                files=[
                    PackFile(path="mods/a.jar", file_name="a.jar", hashes={"sha1": hash_bytes(b"A-target")}, downloads=["http://example.com/a.jar"]),
                    PackFile(path="mods/new.jar", file_name="new.jar", hashes={"sha1": hash_bytes(b"NEW")}, downloads=["http://example.com/new.jar"]),
                ],
                overrides={
                    "config/foo.json": b'{"x": 2, "y": 1}',
                    "options.txt": b"a:3\nb:2\n",
                    "resourcepacks/rp.zip": b"RP2",
                },
            )
            plan = build_plan(instance, target, baseline, local)
            actions = {item.path: item.action for item in plan.items}
            self.assertEqual(actions["mods/a.jar"], FileAction.UPDATE)
            self.assertEqual(actions["mods/new.jar"], FileAction.ADD)
            self.assertEqual(actions["mods/old.jar"], FileAction.REMOVE)
            self.assertEqual(actions["mods/user.jar"], FileAction.KEEP_USER)
            self.assertEqual(actions["config/foo.json"], FileAction.MERGE)
            self.assertEqual(actions["options.txt"], FileAction.MERGE)
            self.assertEqual(actions["resourcepacks/rp.zip"], FileAction.UPDATE)

    def test_no_baseline_bootstrap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "instance"
            write_file(game / "mods" / "a.jar", b"A")
            write_file(game / "config" / "x.json", b'{"a": 1}')
            from mcpackup.axolotl import manual_instance
            instance = manual_instance(game)
            local = scan_instance(instance, [])
            target = PackManifest(
                name="Pack",
                version="2",
                files=[PackFile(path="mods/a.jar", file_name="a.jar", hashes={"sha1": hash_bytes(b"A2")}, downloads=["http://example.com/a.jar"])],
                overrides={"config/x.json": b'{"a": 2}'},
            )
            plan = build_plan(instance, target, None, local)
            actions = {item.path: item.action for item in plan.items}
            # 没有基线，mod 目标存在 -> 更新；配置文件保守保留
            self.assertEqual(actions["mods/a.jar"], FileAction.UPDATE)
            self.assertEqual(actions["config/x.json"], FileAction.KEEP_MODIFIED)
            self.assertTrue(any("未识别到" in warning for warning in plan.warnings))

    def test_new_override_file_is_add(self) -> None:
        """目标包新增的配置文件（overrides）应标记为 ADD，并可被 executor 写入。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "instance"
            game.mkdir()
            from mcpackup.axolotl import manual_instance
            instance = manual_instance(game)
            local = scan_instance(instance, [])
            target = PackManifest(
                name="Pack",
                version="2",
                overrides={"config/new.json": b'{"new": 1}'},
            )
            plan = build_plan(instance, target, None, local)
            adds = [item for item in plan.items if item.action == FileAction.ADD]
            self.assertEqual(len(adds), 1)
            self.assertTrue(adds[0].from_override)


if __name__ == "__main__":
    unittest.main()
