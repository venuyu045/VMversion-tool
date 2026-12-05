"""Axolotl 实例数据库读取测试。"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from mcpackup import axolotl


SCHEMA = """
CREATE TABLE instances (
    id TEXT PRIMARY KEY,
    path TEXT NOT NULL,
    applied_content_set_id TEXT NULL,
    install_stage TEXT NOT NULL DEFAULT 'installed',
    launcher_feature_version TEXT NOT NULL DEFAULT '1',
    update_channel TEXT NOT NULL DEFAULT 'release',
    name TEXT NOT NULL,
    icon_path TEXT NULL,
    created INTEGER NOT NULL DEFAULT 0,
    modified INTEGER NOT NULL DEFAULT 0,
    last_played INTEGER NULL,
    submitted_time_played INTEGER NOT NULL DEFAULT 0,
    recent_time_played INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE instance_content_sets (
    id TEXT PRIMARY KEY,
    instance_id TEXT NOT NULL,
    name TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    status TEXT NOT NULL,
    game_version TEXT NOT NULL,
    protocol_version INTEGER NULL,
    loader TEXT NOT NULL,
    loader_version TEXT NULL,
    created INTEGER NOT NULL DEFAULT 0,
    modified INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE instance_links (
    instance_id TEXT PRIMARY KEY,
    link_kind TEXT NOT NULL,
    modrinth_project_id TEXT NULL,
    modrinth_version_id TEXT NULL,
    server_project_id TEXT NULL,
    content_project_id TEXT NULL,
    content_version_id TEXT NULL,
    hosting_server_id TEXT NULL,
    hosting_instance_ids TEXT NULL,
    hosting_active_instance_id TEXT NULL,
    shared_instance_id TEXT NULL,
    imported_name TEXT NULL,
    imported_version_number TEXT NULL,
    imported_filename TEXT NULL
);
"""


class AxolotlTest(unittest.TestCase):
    def test_list_instances_from_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            profiles = data_dir / "profiles" / "MyPack"
            profiles.mkdir(parents=True)
            db = data_dir / "app.db"
            conn = sqlite3.connect(str(db))
            conn.executescript(SCHEMA)
            conn.execute(
                "INSERT INTO instances (id, path, applied_content_set_id, name) VALUES (?, ?, ?, ?)",
                ("inst1", "MyPack", "cs1", "我的整合包"),
            )
            conn.execute(
                "INSERT INTO instance_content_sets (id, instance_id, name, source_kind, status, game_version, loader, loader_version) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ("cs1", "inst1", "默认", "modrinth_modpack", "available", "1.21.1", "fabric", "0.16.9"),
            )
            conn.execute(
                "INSERT INTO instance_links (instance_id, link_kind, modrinth_project_id, modrinth_version_id) VALUES (?, ?, ?, ?)",
                ("inst1", "modrinth_modpack", "ABC123", "VER456"),
            )
            conn.commit()
            conn.close()

            instances = axolotl.list_instances(data_dir)
            self.assertEqual(len(instances), 1)
            item = instances[0]
            self.assertEqual(item.id, "inst1")
            self.assertEqual(item.name, "我的整合包")
            self.assertEqual(item.mc_version, "1.21.1")
            self.assertEqual(item.loader, "fabric")
            self.assertEqual(item.loader_version, "0.16.9")
            self.assertEqual(item.source_type, "modrinth")
            self.assertEqual(item.project_id, "ABC123")
            self.assertEqual(item.version_id, "VER456")
            self.assertEqual(Path(item.game_dir), profiles.resolve())

    def test_legacy_schema_direct_version_columns(self) -> None:
        """没有 instance_content_sets 的旧 schema 应能从 instances 直接读版本。"""
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            (data_dir / "profiles" / "Old").mkdir(parents=True)
            db = data_dir / "app.db"
            conn = sqlite3.connect(str(db))
            conn.execute(
                "CREATE TABLE instances (id TEXT PRIMARY KEY, path TEXT, name TEXT, game_version TEXT, mod_loader TEXT, mod_loader_version TEXT)"
            )
            conn.execute(
                "INSERT INTO instances VALUES ('old1', 'Old', '旧实例', '1.20.1', 'forge', '47.2.0')"
            )
            conn.commit(); conn.close()
            instances = axolotl.list_instances(data_dir)
            self.assertEqual(len(instances), 1)
            self.assertEqual(instances[0].mc_version, "1.20.1")
            self.assertEqual(instances[0].loader, "forge")
            self.assertEqual(instances[0].loader_version, "47.2.0")
            result = axolotl.update_instance_version(db, "old1", "1.21.1", "fabric", "0.16.9")
            self.assertTrue(result["updated"])
            conn = sqlite3.connect(str(db))
            self.assertEqual(conn.execute("SELECT game_version, mod_loader, mod_loader_version FROM instances WHERE id='old1'").fetchone(), ("1.21.1", "fabric", "0.16.9"))
            conn.close()

    def test_update_instance_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            (data_dir / "profiles" / "X").mkdir(parents=True)
            db = data_dir / "app.db"
            conn = sqlite3.connect(str(db))
            conn.executescript(SCHEMA)
            conn.execute(
                "CREATE TABLE instance_loader_components (instance_id TEXT, kind TEXT, version TEXT, role TEXT, provider_metadata TEXT, PRIMARY KEY(instance_id, kind))"
            )
            conn.execute(
                "INSERT INTO instances (id, path, applied_content_set_id, name) VALUES (?, ?, ?, ?)",
                ("i3", "X", "cs3", "版本切换测试"),
            )
            conn.execute(
                "INSERT INTO instance_content_sets (id, instance_id, name, source_kind, status, game_version, loader, loader_version) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ("cs3", "i3", "默认", "modrinth_modpack", "available", "1.21.1", "fabric", "0.16.9"),
            )
            conn.execute(
                "INSERT INTO instance_loader_components (instance_id, kind, version, role) VALUES (?, ?, ?, ?)",
                ("i3", "fabric", "0.16.9", "primary"),
            )
            conn.commit()
            conn.close()
            result = axolotl.update_instance_version(db, "i3", "1.21.4", "fabric", "0.16.10")
            self.assertTrue(result["updated"])
            self.assertTrue(Path(result["backup"]).is_file())
            conn = sqlite3.connect(str(db))
            row = conn.execute("SELECT game_version, loader, loader_version FROM instance_content_sets WHERE id='cs3'").fetchone()
            self.assertEqual(row, ("1.21.4", "fabric", "0.16.10"))
            loader = conn.execute("SELECT version FROM instance_loader_components WHERE instance_id='i3' AND role='primary'").fetchone()
            self.assertEqual(loader[0], "0.16.10")
            conn.close()

    def test_find_instance_by_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            (data_dir / "profiles" / "X").mkdir(parents=True)
            db = data_dir / "app.db"
            conn = sqlite3.connect(str(db))
            conn.executescript(SCHEMA)
            conn.execute(
                "INSERT INTO instances (id, path, applied_content_set_id, name) VALUES (?, ?, ?, ?)",
                ("i2", "X", None, "目标实例"),
            )
            conn.commit()
            conn.close()
            item = axolotl.find_instance("目标实例", data_dir)
            self.assertIsNotNone(item)
            self.assertEqual(item.id, "i2")


if __name__ == "__main__":
    unittest.main()
