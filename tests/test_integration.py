"""端到端集成测试：保存计划 -> 重新加载 -> 执行（模拟 Web / CLI 跨进程）。"""

from __future__ import annotations

import functools
import http.server
import json
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

from mcpackup import executor, planner, resolver
from mcpackup.axolotl import manual_instance
from mcpackup.state import StateStore
from mcpackup.util import hash_bytes


def write_file(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def make_mrpack(path: Path, version: str, jar_content: bytes, config_content: bytes, download_url: str) -> None:
    index = {
        "formatVersion": 1,
        "game": "minecraft",
        "versionId": version,
        "name": "集成测试包",
        "files": [
            {
                "path": "mods/a.jar",
                "hashes": {"sha1": hash_bytes(jar_content)},
                "env": {"client": "required", "server": "required"},
                "downloads": [download_url],
                "fileSize": len(jar_content),
            }
        ],
        "dependencies": {"minecraft": "1.21.1", "fabric-loader": "0.16.9"},
    }
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("modrinth.index.json", json.dumps(index, ensure_ascii=False))
        zf.writestr("overrides/config/mod.json", config_content)


class IntegrationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.game = self.root / "instance"
        write_file(self.game / "mods" / "a.jar", b"old-jar")
        write_file(self.game / "config" / "mod.json", b'{"keep": 1, "mine": 9}')
        self.serve_dir = self.root / "serve"
        write_file(self.serve_dir / "a.jar", b"new-jar")
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(self.serve_dir))
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.store = StateStore(self.root / "state")
        self.instance = manual_instance(self.game, name="集成实例", mc_version="1.21.1", loader="fabric")

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()

    def test_saved_plan_reload_and_apply(self) -> None:
        baseline_path = self.root / "baseline.mrpack"
        target_path = self.root / "target.mrpack"
        make_mrpack(baseline_path, "1.0", b"old-jar", b'{"keep": 1, "mine": 1}', "http://invalid")
        make_mrpack(
            target_path,
            "2.0",
            b"new-jar",
            b'{"keep": 2, "mine": 1}',
            f"http://127.0.0.1:{self.port}/a.jar",
        )
        # 记录基线（模拟上次更新成功后留下的记录）
        state = self.store.get_instance_state(self.instance.id)
        state["baseline"] = {
            "source_type": "file",
            "project_id": None,
            "version_id": None,
            "archive_path": str(baseline_path),
            "name": "集成测试包",
            "version": "1.0",
        }
        self.store.save_instance_state(self.instance.id, state)

        baseline = resolver.resolve_baseline(self.store, self.instance)
        self.assertIsNotNone(baseline)
        target = resolver.resolve_target(self.store, self.instance, source="file", file_path=str(target_path))
        local = planner.scan_instance(self.instance, self.store.config.ignored_dirs)
        plan = planner.build_plan(self.instance, target.manifest, baseline, local)
        self.store.save_plan(plan)

        loaded = self.store.load_plan(plan.id)
        self.assertIsNotNone(loaded)
        result = executor.apply_plan(loaded, self.instance, self.store)
        self.assertTrue(result["success"])
        self.assertEqual((self.game / "mods" / "a.jar").read_bytes(), b"new-jar")
        merged = json.loads((self.game / "config" / "mod.json").read_text())
        # keep 采用包内新值；mine 保留玩家自己的值
        self.assertEqual(merged["keep"], 2)
        self.assertEqual(merged["mine"], 9)


if __name__ == "__main__":
    unittest.main()
