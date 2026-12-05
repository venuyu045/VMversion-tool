"""
整合包文件解析：支持 Modrinth `.mrpack` 与 CurseForge 整合包 `.zip`。

两种格式都是 zip：
- `.mrpack` 内有 `modrinth.index.json`，文件列表带下载地址与哈希；
- CurseForge 包内有 `manifest.json`，文件列表只有 projectID/fileID，需要 CurseForge API 解析。
"""

from __future__ import annotations

import json
import os
import tempfile
import zipfile
from pathlib import Path
from typing import Optional

from .models import PackFile, PackManifest, Side
from .util import DownloadError, ensure_dir, hash_bytes


class PackParseError(Exception):
    """整合包解析失败。"""


LOADER_KEYS = {
    "fabric-loader": "fabric",
    "quilt-loader": "quilt",
    "forge": "forge",
    "neoforge": "neoforge",
    "neoForge": "neoforge",
    "liteloader": "liteloader",
}


def detect_format(path: Path) -> str:
    """判断整合包格式：mrpack / curseforge / unknown。"""
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            if "modrinth.index.json" in names:
                return "mrpack"
            if "manifest.json" in names:
                return "curseforge"
    except zipfile.BadZipFile:
        pass
    return "unknown"


def load_pack(path: Path, curseforge_client=None) -> PackManifest:
    """读取本地整合包文件，返回统一清单。"""
    path = Path(path)
    if not path.is_file():
        raise PackParseError(f"整合包文件不存在: {path}")
    fmt = detect_format(path)
    if fmt == "mrpack":
        return parse_mrpack(path)
    if fmt == "curseforge":
        return parse_curseforge_zip(path, curseforge_client)
    raise PackParseError(
        f"无法识别的整合包格式: {path.name}（既不是 .mrpack，也不是 CurseForge 整合包）"
    )


# ---------------------------------------------------------------------------
# Modrinth .mrpack
# ---------------------------------------------------------------------------

def parse_mrpack(path: Path) -> PackManifest:
    path = Path(path)
    try:
        with zipfile.ZipFile(path) as zf:
            raw_index = zf.read("modrinth.index.json")
            index = json.loads(raw_index.decode("utf-8-sig"))
            if not isinstance(index, dict):
                raise PackParseError("modrinth.index.json 根节点不是对象")

            dependencies = index.get("dependencies") or {}
            mc_version = str(dependencies.get("minecraft") or "")
            loader = ""
            loader_version = ""
            for key, name in LOADER_KEYS.items():
                if key in dependencies:
                    loader = name
                    loader_version = str(dependencies.get(key) or "")
                    break

            files: list[PackFile] = []
            for item in index.get("files") or []:
                if not isinstance(item, dict):
                    continue
                file_path = str(item.get("path") or "").replace("\\", "/")
                if not file_path:
                    continue
                hashes = {
                    str(k).lower(): str(v)
                    for k, v in (item.get("hashes") or {}).items()
                }
                env = item.get("env") or {}
                client_env = str(env.get("client") or "required")
                server_env = str(env.get("server") or "required")
                if client_env == "unsupported" and server_env != "unsupported":
                    side = Side.SERVER
                elif server_env == "unsupported" and client_env != "unsupported":
                    side = Side.CLIENT
                else:
                    side = Side.BOTH
                downloads = [str(u) for u in (item.get("downloads") or []) if u]
                files.append(
                    PackFile(
                        path=file_path,
                        file_name=file_path.rsplit("/", 1)[-1],
                        downloads=downloads,
                        hashes=hashes,
                        file_size=int(item.get("fileSize") or 0),
                        side=side,
                        source="modrinth",
                    )
                )

            overrides: dict[str, bytes] = {}
            # 本工具面向客户端：server-overrides 仅服务端使用，不写入客户端实例
            for prefix in ("overrides/", "client-overrides/"):
                for name in zf.namelist():
                    if not name.startswith(prefix) or name.endswith("/"):
                        continue
                    rel = name[len(prefix):]
                    if not rel:
                        continue
                    # client-overrides 优先于通用 overrides
                    overrides[rel] = zf.read(name)

            return PackManifest(
                name=str(index.get("name") or path.stem),
                version=str(index.get("versionId") or ""),
                mc_version=mc_version,
                loader=loader,
                loader_version=loader_version,
                files=files,
                overrides=overrides,
                source_type="mrpack",
                provider="modrinth",
                archive_path=str(path),
            )
    except (zipfile.BadZipFile, KeyError, json.JSONDecodeError) as exc:
        raise PackParseError(f"解析 .mrpack 失败: {path.name}: {exc}") from exc


# ---------------------------------------------------------------------------
# CurseForge 整合包 zip
# ---------------------------------------------------------------------------

def parse_curseforge_zip(path: Path, curseforge_client=None) -> PackManifest:
    path = Path(path)
    try:
        with zipfile.ZipFile(path) as zf:
            raw_manifest = zf.read("manifest.json")
            manifest = json.loads(raw_manifest.decode("utf-8-sig"))
            minecraft = manifest.get("minecraft") or {}
            mc_version = str(minecraft.get("version") or "")
            loader = ""
            loader_version = ""
            for loader_entry in minecraft.get("modLoaders") or []:
                loader_id = str(loader_entry.get("id") or "")
                if not loader_id:
                    continue
                if "-" in loader_id:
                    prefix, _, version = loader_id.partition("-")
                    if prefix.lower() in ("fabric", "quilt", "forge", "neoforge", "liteloader"):
                        loader = prefix.lower()
                        loader_version = version
                        break
                elif loader_id.lower().startswith("forge"):
                    loader = "forge"
                    loader_version = loader_id[5:]

            entries = manifest.get("files") or []
            # 优先使用 minecraftinstance.json（CurseForge App 导出）中的完整文件信息
            mc_instance = None
            try:
                mc_instance = json.loads(zf.read("minecraftinstance.json").decode("utf-8-sig"))
            except (KeyError, json.JSONDecodeError, UnicodeDecodeError):
                mc_instance = None
            addon_info: dict[tuple[int, int], dict] = {}
            if isinstance(mc_instance, dict):
                for addon in mc_instance.get("installedAddons") or []:
                    addon_id = addon.get("addonID") or addon.get("projectID")
                    file_info = addon.get("installedFile") or {}
                    file_id = file_info.get("id") or addon.get("fileID")
                    if addon_id and file_id:
                        addon_info[(int(addon_id), int(file_id))] = file_info

            files: list[PackFile] = []
            unresolved: list[tuple[int, int]] = []
            for entry in entries:
                try:
                    project_id = int(entry.get("projectID"))
                    file_id = int(entry.get("fileID"))
                except (TypeError, ValueError):
                    continue
                required = bool(entry.get("required", True))
                info = addon_info.get((project_id, file_id))
                if info:
                    files.append(_cf_file_from_info(info, project_id, required))
                else:
                    unresolved.append((project_id, file_id))
                    files.append(
                        PackFile(
                            path="",
                            file_name="",
                            source="curseforge",
                            project_id=str(project_id),
                            version_id=str(file_id),
                            optional=not required,
                        )
                    )

            if unresolved:
                if curseforge_client is None:
                    raise PackParseError(
                        "该 CurseForge 整合包需要 CurseForge API Key 来解析文件下载地址。"
                        "请在设置中填写 Key，或使用带 minecraftinstance.json 的导出包。"
                    )
                resolved = curseforge_client.get_files_batch(
                    [file_id for _, file_id in unresolved]
                )
                resolved_map = {int(item["id"]): item for item in resolved if item.get("id")}
                for index, pack_file in enumerate(files):
                    if pack_file.path:
                        continue
                    file_info = resolved_map.get(int(pack_file.version_id or 0))
                    if not file_info:
                        continue
                    files[index] = _cf_file_from_api(file_info, pack_file.project_id, not pack_file.optional)

            files = [f for f in files if f.path]
            # CurseForge 的 overrides 目录名可配置
            overrides_dir = str(manifest.get("overrides") or "overrides").strip("/")
            overrides: dict[str, bytes] = {}
            prefix = overrides_dir + "/" if overrides_dir else ""
            for name in zf.namelist():
                if prefix and not name.startswith(prefix):
                    continue
                if name.endswith("/"):
                    continue
                rel = name[len(prefix):] if prefix else name
                if not rel:
                    continue
                overrides[rel] = zf.read(name)

            return PackManifest(
                name=str(manifest.get("name") or path.stem),
                version=str(manifest.get("version") or ""),
                mc_version=mc_version,
                loader=loader,
                loader_version=loader_version,
                files=files,
                overrides=overrides,
                source_type="curseforge",
                provider="curseforge",
                archive_path=str(path),
            )
    except (zipfile.BadZipFile, KeyError, json.JSONDecodeError) as exc:
        raise PackParseError(f"解析 CurseForge 整合包失败: {path.name}: {exc}") from exc


def _cf_file_from_info(info: dict, project_id: int, required: bool) -> PackFile:
    file_name = str(info.get("fileName") or "")
    download_url = str(info.get("downloadUrl") or "")
    hashes = {}
    for key, map_key in (("sha1", "sha1"), ("Sha1", "sha1"), ("sha512", "sha512")):
        if info.get(key):
            hashes[map_key] = str(info[key])
    # CurseForge App 的 minecraftinstance.json 使用 hashes 数组：[{"algo": 1, "value": "..."}]
    for entry in info.get("hashes") or []:
        if not isinstance(entry, dict):
            continue
        algo = int(entry.get("algo") or 0)
        value = str(entry.get("value") or "")
        if not value:
            continue
        if algo == 1:
            hashes["sha1"] = value
        elif algo == 2:
            hashes["md5"] = value
    return PackFile(
        path=f"mods/{file_name}",
        file_name=file_name,
        downloads=[download_url] if download_url else [],
        hashes=hashes,
        file_size=int(info.get("fileLength") or 0),
        source="curseforge",
        project_id=str(project_id),
        version_id=str(info.get("id") or ""),
        optional=not required,
    )


def _cf_file_from_api(item: dict, project_id: Optional[str], required: bool) -> PackFile:
    file_name = str(item.get("fileName") or "")
    download_url = str(item.get("downloadUrl") or "")
    hashes = {}
    for entry in item.get("hashes") or []:
        algo = int(entry.get("algo") or 0)
        value = str(entry.get("value") or "")
        if not value:
            continue
        if algo == 1:
            hashes["sha1"] = value
        elif algo == 2:
            hashes["md5"] = value
    return PackFile(
        path=f"mods/{file_name}",
        file_name=file_name,
        downloads=[download_url] if download_url else [],
        hashes=hashes,
        file_size=int(item.get("fileLength") or 0),
        source="curseforge",
        project_id=str(project_id) if project_id else None,
        version_id=str(item.get("id") or ""),
        optional=not required,
    )


# ---------------------------------------------------------------------------
# 从 URL / 临时文件加载
# ---------------------------------------------------------------------------

def load_pack_from_bytes(data: bytes, filename: str, curseforge_client=None) -> PackManifest:
    """从内存中的 zip 数据解析整合包。"""
    suffix = ".mrpack" if filename.lower().endswith(".mrpack") else ".zip"
    fd, tmp_name = tempfile.mkstemp(suffix=suffix, prefix="mcpackup-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        return load_pack(Path(tmp_name), curseforge_client)
    finally:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
