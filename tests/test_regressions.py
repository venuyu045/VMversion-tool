"""针对代码审查发现的 P0/P1 缺陷的回归测试。"""

from __future__ import annotations

import functools
import http.server
import json
import sqlite3
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

from mcpackup import executor, planner
from mcpackup.axolotl import manual_instance
from mcpackup.models import FileAction, PackFile, PackManifest, Plan, PlanItem
from mcpackup.state import StateStore
from mcpackup.util import ProgressReporter, hash_bytes, hash_file
from mcpackup.merger import merge_options_text, merge_properties_text
from mcpackup.sources.modrinth import ModrinthClient


def write_file(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


class BackupConsistencyTest(unittest.TestCase):
    def test_backup_restores_database_and_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "instance"
            write_file(game / "mods" / "a.jar", b"old")
            db = root / "app.db"
            conn = sqlite3.connect(str(db))
            conn.execute("CREATE TABLE instances (id TEXT PRIMARY KEY, game_version TEXT)")
            conn.execute("INSERT INTO instances VALUES ('i1', '1.21.1')")
            conn.commit()
            conn.close()
            store = StateStore(root / "state")
            state = store.get_instance_state("i1")
            state["baseline"] = {"name": "old-pack", "version_id": "v1"}
            store.save_instance_state("i1", state)
            instance = manual_instance(game, name="测试")
            instance.id = "i1"
            instance.db_path = str(db)

            backup = executor.create_backup(instance, store)
            self.assertTrue(backup.db_included)
            self.assertTrue(backup.state_included)

            # 修改文件和数据库/状态，模拟更新后
            write_file(game / "mods" / "a.jar", b"new")
            conn = sqlite3.connect(str(db))
            conn.execute("UPDATE instances SET game_version='1.21.4' WHERE id='i1'")
            conn.commit(); conn.close()
            state = store.get_instance_state("i1")
            state["baseline"] = {"name": "new-pack", "version_id": "v2"}
            store.save_instance_state("i1", state)

            executor.restore_backup(instance, store, backup)
            self.assertEqual((game / "mods" / "a.jar").read_bytes(), b"old")
            conn = sqlite3.connect(str(db))
            self.assertEqual(conn.execute("SELECT game_version FROM instances WHERE id='i1'").fetchone()[0], "1.21.1")
            conn.close()
            self.assertEqual(store.get_instance_state("i1")["baseline"]["name"], "old-pack")

    def test_restore_does_not_prune_target_backup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "instance"
            write_file(game / "mods" / "a.jar", b"v1")
            store = StateStore(root / "state")
            instance = manual_instance(game, name="测试")
            b1 = executor.create_backup(instance, store)
            b2 = executor.create_backup(instance, store)
            b3 = executor.create_backup(instance, store)
            store.config.keep_backups = 1
            # 直接恢复最老的备份；安全快照不得把 b1 删掉
            executor.restore_backup(instance, store, b1)
            self.assertTrue(Path(b1.path).is_file())
            # b2/b3 可被 prune，b1 是当前目标必须保留
            self.assertTrue(Path(b1.path).exists())


class LauncherSafetyTest(unittest.TestCase):
    def test_restore_rejected_when_launcher_running(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "instance"
            write_file(game / "mods" / "a.jar", b"x")
            store = StateStore(root / "state")
            instance = manual_instance(game)
            cfg = store.config
            backup = executor.create_backup(instance, store)
            old = executor.axolotl_running
            executor.axolotl_running = lambda: True  # type: ignore[assignment]
            try:
                with self.assertRaises(executor.ExecutorError):
                    executor.restore_backup(instance, store, backup)
            finally:
                executor.axolotl_running = old  # type: ignore[assignment]

    def test_version_change_without_switch_is_aborted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "instance"
            write_file(game / "mods" / "a.jar", b"old")
            db = root / "app.db"
            conn = sqlite3.connect(str(db))
            # 没有版本字段的旧 schema：版本切换会 skipped
            conn.execute("CREATE TABLE instances (id TEXT PRIMARY KEY)")
            conn.execute("INSERT INTO instances VALUES ('i1')")
            conn.commit(); conn.close()
            store = StateStore(root / "state")
            instance = manual_instance(game, mc_version="1.21.1")
            instance.id = "i1"
            instance.db_path = str(db)
            target = PackManifest(name="pack", version="2", mc_version="1.21.4", loader="fabric", loader_version="0.16.10")
            plan = planner.build_plan(instance, target, None, planner.scan_instance(instance, []))
            with self.assertRaises(executor.ExecutorError):
                executor.apply_plan(plan, instance, store, update_launcher_version=True)
            self.assertEqual((game / "mods" / "a.jar").read_bytes(), b"old")


class ConcurrentDownloadTest(unittest.TestCase):
    def test_same_filename_two_items_do_not_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            serve = root / "serve"
            write_file(serve / "a" / "same.jar", b"AAAA")
            write_file(serve / "b" / "same.jar", b"BBBB")
            handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(serve))
            httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
            port = httpd.server_address[1]
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            try:
                store = StateStore(root / "state")
                target = PackManifest(
                    name="pack",
                    version="1",
                    files=[
                        PackFile(path="mods/a.jar", file_name="same.jar", hashes={"sha1": hash_bytes(b"AAAA")}, downloads=[f"http://127.0.0.1:{port}/a/same.jar"]),
                        PackFile(path="mods/b.jar", file_name="same.jar", hashes={"sha1": hash_bytes(b"BBBB")}, downloads=[f"http://127.0.0.1:{port}/b/same.jar"]),
                    ],
                )
                plan = Plan(
                    id="p1", instance_id="i", instance_name="i", instance_dir=str(root),
                    created_at="", target_pack=target, baseline_pack=None,
                    items=[
                        PlanItem(action=FileAction.ADD, path="mods/a.jar", file_name="same.jar", download_url=f"http://127.0.0.1:{port}/a/same.jar", target_hash=hash_bytes(b"AAAA")),
                        PlanItem(action=FileAction.ADD, path="mods/b.jar", file_name="same.jar", download_url=f"http://127.0.0.1:{port}/b/same.jar", target_hash=hash_bytes(b"BBBB")),
                    ],
                )
                downloaded = executor._download_plan_items(plan, store, ProgressReporter(), 2)  # noqa: SLF001
                self.assertEqual(len(downloaded), 2)
                self.assertEqual(downloaded["mods/a.jar"].read_bytes(), b"AAAA")
                self.assertEqual(downloaded["mods/b.jar"].read_bytes(), b"BBBB")
            finally:
                httpd.shutdown(); httpd.server_close()


class ModrinthOrderTest(unittest.TestCase):
    def test_latest_release_uses_newest_date(self) -> None:
        client = ModrinthClient()
        fake_versions = [
            {"id": "old", "version_type": "release", "date_published": "2023-01-01T00:00:00Z", "files": [{"primary": True}]},
            {"id": "new", "version_type": "release", "date_published": "2025-01-01T00:00:00Z", "files": [{"primary": True}]},
            {"id": "mid", "version_type": "release", "date_published": "2024-01-01T00:00:00Z", "files": [{"primary": True}]},
        ]
        client.list_versions = lambda *args, **kwargs: fake_versions  # type: ignore[assignment]
        latest = client.get_latest_version("proj")
        self.assertIsNotNone(latest)
        self.assertEqual(latest["id"], "new")


class HashVariantTest(unittest.TestCase):
    def test_sha512_only_planner(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp) / "instance"
            write_file(game / "mods" / "a.jar", b"same")
            instance = manual_instance(game)
            local = planner.scan_instance(instance, [])
            target = PackManifest(
                name="pack", version="1",
                files=[PackFile(path="mods/a.jar", file_name="a.jar", hashes={"sha512": hash_file(game / "mods" / "a.jar", "sha512")})],
            )
            plan = planner.build_plan(instance, target, None, local)
            item = [item for item in plan.items if item.path == "mods/a.jar"][0]
            self.assertEqual(item.action, FileAction.NOOP)

    def test_sha512_only_baseline_removal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp) / "instance"
            write_file(game / "mods" / "old.jar", b"old")
            instance = manual_instance(game)
            local = planner.scan_instance(instance, [])
            baseline = PackManifest(
                name="pack", version="1",
                files=[PackFile(path="mods/old.jar", file_name="old.jar", hashes={"sha512": hash_file(game / "mods" / "old.jar", "sha512")})],
            )
            target = PackManifest(name="pack", version="2")
            plan = planner.build_plan(instance, target, baseline, local)
            item = [item for item in plan.items if item.path == "mods/old.jar"][0]
            self.assertEqual(item.action, FileAction.REMOVE)


class EncodingAndMergeTest(unittest.TestCase):
    def test_latin1_properties_not_corrupted(self) -> None:
        baseline = "motd=Bienvenue à tous\n".encode("latin-1")
        target = "motd=Bienvenue à tous\nnew=1\n".encode("latin-1")
        local = "motd=Bienvenue à tous\n".encode("latin-1")
        merged, _ = merge_properties_text(baseline, target, local)
        # 原文件是 latin-1，合并后应保持 latin-1，不出现替换字符
        text = merged.decode("latin-1")
        self.assertIn("Bienvenue à tous", text)
        self.assertNotIn("?", text)

    def test_options_deleted_key_stays_deleted(self) -> None:
        baseline = b"a:1\nb:1\n"
        target = b"a:2\nb:2\n"
        local = b"a:1\n"  # 玩家删除 b
        merged, _ = merge_options_text(baseline, target, local, [], [])
        text = merged.decode("utf-8")
        self.assertIn("a:2", text)
        self.assertNotIn("b:", text)


class PathSafetyTest(unittest.TestCase):
    def test_outside_path_not_planned(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp) / "instance"
            game.mkdir()
            instance = manual_instance(game)
            target = PackManifest(name="pack", version="1", overrides={"journeymap/waypoints.json": b"{}"})
            plan = planner.build_plan(instance, target, None, planner.scan_instance(instance, []))
            self.assertEqual(plan.items, [])
            self.assertTrue(any("不在受管路径" in warning for warning in plan.warnings))

    def test_plan_id_traversal_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp))
            self.assertIsNone(store.load_plan("../../etc/passwd"))
            with self.assertRaises(ValueError):
                store.save_plan(Plan(
                    id="../evil", instance_id="i", instance_name="i", instance_dir="/tmp",
                    created_at="", target_pack=PackManifest(name="p", version="1"), baseline_pack=None,
                ))


if __name__ == "__main__":
    unittest.main()
