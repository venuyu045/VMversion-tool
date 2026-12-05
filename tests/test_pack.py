"""整合包解析测试。"""

from __future__ import annotations

import json
import unittest
import zipfile
from pathlib import Path
import tempfile

from mcpackup.pack import detect_format, parse_curseforge_zip, parse_mrpack
from mcpackup.util import hash_bytes


def make_mrpack(path: Path) -> None:
    index = {
        "formatVersion": 1,
        "game": "minecraft",
        "versionId": "1.2.0",
        "name": "测试整合包",
        "files": [
            {
                "path": "mods/a.jar",
                "hashes": {"sha1": hash_bytes(b"A"), "sha512": hash_bytes(b"A", "sha512")},
                "env": {"client": "required", "server": "required"},
                "downloads": ["https://example.com/a.jar"],
                "fileSize": 1,
            }
        ],
        "dependencies": {"minecraft": "1.21.1", "fabric-loader": "0.16.9"},
    }
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("modrinth.index.json", json.dumps(index))
        zf.writestr("overrides/config/test.json", '{"a": 1}')
        zf.writestr("overrides/options.txt", "renderDistance:8\n")


def make_curseforge_zip(path: Path) -> None:
    manifest = {
        "minecraft": {
            "version": "1.20.1",
            "modLoaders": [{"id": "forge-47.2.0", "primary": True}],
        },
        "manifestType": "minecraftModpack",
        "manifestVersion": 1,
        "name": "CF 测试包",
        "version": "2.0",
        "files": [{"projectID": 123, "fileID": 456, "required": True}],
        "overrides": "overrides",
    }
    minecraftinstance = {
        "installedAddons": [
            {
                "addonID": 123,
                "installedFile": {
                    "id": 456,
                    "fileName": "b.jar",
                    "downloadUrl": "https://example.com/b.jar",
                    "hashes": [{"algo": 1, "value": hash_bytes(b"B")}],
                    "fileLength": 1,
                },
            }
        ]
    }
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.writestr("minecraftinstance.json", json.dumps(minecraftinstance))
        zf.writestr("overrides/config/cf.json", '{"b": 2}')


class PackTest(unittest.TestCase):
    def test_detect_and_parse_mrpack(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pack.mrpack"
            make_mrpack(path)
            self.assertEqual(detect_format(path), "mrpack")
            manifest = parse_mrpack(path)
            self.assertEqual(manifest.name, "测试整合包")
            self.assertEqual(manifest.version, "1.2.0")
            self.assertEqual(manifest.mc_version, "1.21.1")
            self.assertEqual(manifest.loader, "fabric")
            self.assertEqual(manifest.loader_version, "0.16.9")
            self.assertEqual(manifest.files[0].path, "mods/a.jar")
            self.assertEqual(manifest.files[0].hashes["sha1"], hash_bytes(b"A"))
            self.assertIn("config/test.json", manifest.overrides)
            self.assertEqual(manifest.overrides["config/test.json"], b'{"a": 1}')

    def test_parse_curseforge_with_minecraftinstance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pack.zip"
            make_curseforge_zip(path)
            self.assertEqual(detect_format(path), "curseforge")
            manifest = parse_curseforge_zip(path)
            self.assertEqual(manifest.name, "CF 测试包")
            self.assertEqual(manifest.version, "2.0")
            self.assertEqual(manifest.mc_version, "1.20.1")
            self.assertEqual(manifest.loader, "forge")
            self.assertEqual(manifest.loader_version, "47.2.0")
            self.assertEqual(len(manifest.files), 1)
            self.assertEqual(manifest.files[0].path, "mods/b.jar")
            self.assertEqual(manifest.files[0].downloads[0], "https://example.com/b.jar")
            self.assertEqual(manifest.files[0].hashes["sha1"], hash_bytes(b"B"))
            self.assertIn("config/cf.json", manifest.overrides)


if __name__ == "__main__":
    unittest.main()
