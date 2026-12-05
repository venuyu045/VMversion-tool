"""执行与回滚集成测试（使用本地 HTTP 服务器提供 mod 文件）。"""

from __future__ import annotations

import functools
import http.server
import json
import tempfile
import threading
import unittest
from pathlib import Path

from mcpackup import executor, planner
from mcpackup.axolotl import manual_instance
from mcpackup.models import PackFile, PackManifest
from mcpackup.state import StateStore
from mcpackup.util import hash_bytes


def write_file(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


class ExecutorTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.game = self.root / "instance"
        write_file(self.game / "mods" / "a.jar", b"A-baseline")
        write_file(self.game / "config" / "keep.toml", b"keep")
        write_file(self.game / "options.txt", b"a:2\nb:1\n")
        self.serve_dir = self.root / "serve"
        write_file(self.serve_dir / "a.jar", b"A-target")

        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(self.serve_dir))
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

        self.store = StateStore(self.root / "state")
        self.instance = manual_instance(self.game, name="测试实例", mc_version="1.21.1", loader="fabric")

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()

    def test_apply_and_rollback(self) -> None:
        baseline = PackManifest(
            name="Pack",
            version="1.0",
            mc_version="1.21.1",
            loader="fabric",
            files=[PackFile(path="mods/a.jar", file_name="a.jar", hashes={"sha1": hash_bytes(b"A-baseline")})],
            overrides={"options.txt": b"a:1\nb:1\n"},
        )
        target = PackManifest(
            name="Pack",
            version="2.0",
            mc_version="1.21.1",
            loader="fabric",
            files=[
                PackFile(
                    path="mods/a.jar",
                    file_name="a.jar",
                    hashes={"sha1": hash_bytes(b"A-target")},
                    downloads=[f"http://127.0.0.1:{self.port}/a.jar"],
                    file_size=len(b"A-target"),
                )
            ],
            overrides={"options.txt": b"a:3\nb:2\n"},
        )
        local = planner.scan_instance(self.instance, [])
        plan = planner.build_plan(self.instance, target, baseline, local)
        result = executor.apply_plan(plan, self.instance, self.store)
        self.assertTrue(result["success"])
        self.assertEqual((self.game / "mods" / "a.jar").read_bytes(), b"A-target")
        options = (self.game / "options.txt").read_text()
        self.assertIn("a:2", options)  # 玩家改过，保留
        self.assertIn("b:2", options)  # 包更新
        self.assertTrue(list((self.root / "state" / "backups").rglob("files.zip")))
        backup_id = result["backup_id"]

        backup = self.store.get_backup(self.instance.id, backup_id)
        self.assertIsNotNone(backup)
        executor.restore_backup(self.instance, self.store, backup)
        self.assertEqual((self.game / "mods" / "a.jar").read_bytes(), b"A-baseline")
        self.assertEqual((self.game / "options.txt").read_text(), "a:2\nb:1\n")

    def test_apply_download_hash_mismatch_rolls_back(self) -> None:
        target = PackManifest(
            name="Pack",
            version="2.0",
            files=[
                PackFile(
                    path="mods/a.jar",
                    file_name="a.jar",
                    hashes={"sha1": hash_bytes(b"WRONG")},
                    downloads=[f"http://127.0.0.1:{self.port}/a.jar"],
                )
            ],
        )
        plan = planner.build_plan(self.instance, target, None, planner.scan_instance(self.instance, []))
        with self.assertRaises(executor.ExecutorError):
            executor.apply_plan(plan, self.instance, self.store)
        # 自动回滚后原文件应保持
        self.assertEqual((self.game / "mods" / "a.jar").read_bytes(), b"A-baseline")

    def test_apply_new_override_file(self) -> None:
        """目标包新增配置文件（overrides）时无需下载，应直接写入本地。"""
        target = PackManifest(
            name="Pack",
            version="2.0",
            overrides={"config/brand-new.json": b'{"new": true}'},
        )
        plan = planner.build_plan(self.instance, target, None, planner.scan_instance(self.instance, []))
        result = executor.apply_plan(plan, self.instance, self.store)
        self.assertTrue(result["success"])
        self.assertEqual(
            (self.game / "config" / "brand-new.json").read_bytes(),
            b'{"new": true}',
        )


if __name__ == "__main__":
    unittest.main()
