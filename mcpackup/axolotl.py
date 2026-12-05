"""
Axolotl Launcher（美西螈启动器）实例发现与数据库读取。

Axolotl 基于 Modrinth App（Theseus）架构：
- 设置目录：`THESEUS_CONFIG_DIR` 环境变量，或 `%APPDATA%\\red.ghs.axolotl`
- 实例目录：`<config_dir>/profiles/<instances.path>`
- 数据库记录实例的 MC 版本、loader 版本以及整合包来源（Modrinth/CurseForge project/version）。

本模块只做只读读取；版本切换函数会先备份数据库再写入。
"""

from __future__ import annotations

import glob
import json
import os
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

from .models import InstanceInfo
from .util import ensure_dir, is_windows


def candidate_data_dirs() -> list[Path]:
    """返回可能的 Axolotl 设置目录。"""
    candidates: list[Path] = []
    for env_name in ("AXOLOTL_CONFIG_DIR", "THESEUS_CONFIG_DIR"):
        value = os.environ.get(env_name)
        if value:
            candidates.append(Path(value).expanduser())
    if is_windows():
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        candidates.append(Path(base) / "red.ghs.axolotl")
    elif os.sys.platform == "darwin":  # type: ignore[attr-defined]
        candidates.append(Path.home() / "Library" / "Application Support" / "red.ghs.axolotl")
    else:
        data_home = os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))
        candidates.append(Path(data_home) / "red.ghs.axolotl")
    # 兼容带后缀的开发版 / 测试版
    result: list[Path] = []
    for path in candidates:
        if path.exists():
            result.append(path)
    for path in candidates:
        parent = path.parent
        if parent.exists():
            for extra in parent.glob(path.name + "*"):
                if extra.is_dir() and extra not in result:
                    result.append(extra)
    return result


def find_databases(data_dir: Path) -> list[Path]:
    """在一个 Axolotl 数据目录中查找包含 instances 表的 SQLite 数据库。"""
    found: list[Path] = []
    if not data_dir.exists():
        return found
    candidates: list[Path] = []
    for pattern in ("app.db", "release/app.db", "beta/app.db", "*.db", "**/*.db"):
        candidates.extend(data_dir.glob(pattern))
    seen: set[Path] = set()
    for path in candidates:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved in seen or not path.is_file():
            continue
        seen.add(resolved)
        if _has_instances_table(path):
            found.append(path)
    # 优先选择 app.db
    found.sort(key=lambda p: (p.name != "app.db", len(str(p))))
    return found


def _has_instances_table(db_path: Path) -> bool:
    try:
        with _open_readonly(db_path) as conn:
            row = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='instances'"
            ).fetchone()
            return row is not None
    except Exception:
        return False


def _snapshot_database(db_path: Path) -> Path:
    """把数据库（含 WAL）复制到临时目录，避免锁定和读到不一致状态。"""
    temp_dir = Path(tempfile.mkdtemp(prefix="mcpackup-axolotl-"))
    target = temp_dir / db_path.name
    shutil.copy2(db_path, target)
    for suffix in ("-wal", "-shm"):
        sibling = Path(str(db_path) + suffix)
        if sibling.exists():
            shutil.copy2(sibling, Path(str(target) + suffix))
    return target


class _open_readonly:
    """只读打开 SQLite（先做快照）。"""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.snapshot: Optional[Path] = None
        self.conn: Optional[sqlite3.Connection] = None

    def __enter__(self) -> sqlite3.Connection:
        self.snapshot = _snapshot_database(self.db_path)
        self.conn = sqlite3.connect(str(self.snapshot))
        self.conn.row_factory = sqlite3.Row
        return self.conn

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.conn:
            self.conn.close()
        if self.snapshot:
            temp_dir = self.snapshot.parent
            shutil.rmtree(temp_dir, ignore_errors=True)


def _config_dir_from_settings(settings_dir: Path) -> Path:
    """读取 Axolotl 设置中的自定义实例目录（settings.custom_dir）。"""
    candidates = [settings_dir / "settings.json", settings_dir / "config.json"]
    # Axolotl 新版把设置文档放在 data/settings/*.json
    try:
        candidates.extend(sorted(settings_dir.glob("**/settings/*.json"))[:50])
        candidates.extend(sorted(settings_dir.glob("**/bootstrap*.json"))[:20])
    except OSError:
        pass
    seen: set[Path] = set()
    for path in candidates:
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        for key in ("custom_dir", "config_dir", "configDir", "launcher_config_dir"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return Path(value).expanduser()
    return settings_dir


def list_instances(data_dir: Optional[Path] = None) -> list[InstanceInfo]:
    """列出 Axolotl 中的所有实例。"""
    dirs = [Path(data_dir)] if data_dir else candidate_data_dirs()
    results: list[InstanceInfo] = []
    for directory in dirs:
        for db_path in find_databases(directory):
            try:
                results.extend(_read_instances_from_db(db_path, directory))
            except Exception:
                continue
    # 去重（以实例 id 为准）
    deduped: dict[str, InstanceInfo] = {}
    for item in results:
        deduped.setdefault(item.id, item)
    return list(deduped.values())


def _table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    try:
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
        return [row["name"] for row in rows]
    except sqlite3.DatabaseError:
        return []


def _read_instances_from_db(db_path: Path, settings_dir: Path) -> list[InstanceInfo]:
    config_dir = _config_dir_from_settings(settings_dir)
    instances: list[InstanceInfo] = []
    with _open_readonly(db_path) as conn:
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if "instances" not in tables:
            return []
        instance_columns = set(_table_columns(conn, "instances"))
        has_content_sets = (
            "instance_content_sets" in tables
            and "applied_content_set_id" in instance_columns
        )
        has_links = "instance_links" in tables

        select_parts = ["i.id AS id"]
        select_parts.append("i.path AS path" if "path" in instance_columns else "'' AS path")
        select_parts.append("i.name AS name" if "name" in instance_columns else "i.id AS name")
        joins = []
        if has_content_sets:
            select_parts += [
                "cs.game_version AS game_version",
                "cs.loader AS loader",
                "cs.loader_version AS loader_version",
            ]
            joins.append(
                "LEFT JOIN instance_content_sets cs ON cs.id = i.applied_content_set_id"
            )
        else:
            # 兼容旧 schema：版本字段可能直接存放在 instances 表
            game_column = "game_version" if "game_version" in instance_columns else None
            loader_column = "mod_loader" if "mod_loader" in instance_columns else (
                "loader" if "loader" in instance_columns else None
            )
            loader_version_column = "mod_loader_version" if "mod_loader_version" in instance_columns else (
                "loader_version" if "loader_version" in instance_columns else None
            )
            select_parts += [
                f"i.{game_column} AS game_version" if game_column else "'' AS game_version",
                f"i.{loader_column} AS loader" if loader_column else "'' AS loader",
                f"i.{loader_version_column} AS loader_version" if loader_version_column else "'' AS loader_version",
            ]
        if has_links:
            link_columns = set(_table_columns(conn, "instance_links"))
            for column in (
                "link_kind",
                "modrinth_project_id",
                "modrinth_version_id",
                "content_project_id",
                "content_version_id",
                "imported_name",
                "imported_version_number",
            ):
                if column in link_columns:
                    select_parts.append(f"il.{column} AS {column}")
                else:
                    select_parts.append(f"NULL AS {column}")
            joins.append("LEFT JOIN instance_links il ON il.instance_id = i.id")
        else:
            for column in (
                "link_kind",
                "modrinth_project_id",
                "modrinth_version_id",
                "content_project_id",
                "content_version_id",
                "imported_name",
                "imported_version_number",
            ):
                select_parts.append(f"NULL AS {column}")
        if "game_dir_override" in instance_columns:
            select_parts.append("i.game_dir_override AS game_dir_override")
        else:
            select_parts.append("NULL AS game_dir_override")

        sql = f"SELECT {', '.join(select_parts)} FROM instances i {' '.join(joins)}"
        rows = conn.execute(sql).fetchall()
        for row in rows:
            path_value = str(row["path"] or "")
            if row["game_dir_override"]:
                game_dir = Path(str(row["game_dir_override"])).expanduser()
            else:
                game_dir = config_dir / "profiles" / path_value
            link_kind = str(row["link_kind"] or "")
            source_type = ""
            if link_kind == "modrinth_modpack":
                source_type = "modrinth"
            elif link_kind == "curseforge_modpack":
                source_type = "curseforge"
            elif link_kind == "imported_modpack":
                source_type = "imported"
            elif link_kind:
                source_type = link_kind
            instances.append(
                InstanceInfo(
                    id=str(row["id"]),
                    name=str(row["name"] or path_value),
                    game_dir=str(game_dir),
                    mc_version=str(row["game_version"] or ""),
                    loader=str(row["loader"] or ""),
                    loader_version=str(row["loader_version"] or ""),
                    source_type=source_type,
                    project_id=(
                        str(row["modrinth_project_id"] or row["content_project_id"])
                        if (row["modrinth_project_id"] or row["content_project_id"])
                        else None
                    ),
                    version_id=(
                        str(row["modrinth_version_id"] or row["content_version_id"])
                        if (row["modrinth_version_id"] or row["content_version_id"])
                        else None
                    ),
                    pack_name=str(row["imported_name"] or row["name"] or ""),
                    pack_version=str(row["imported_version_number"] or ""),
                    launcher="axolotl",
                    db_path=str(db_path),
                )
            )
    return instances


def find_instance(identifier: str, data_dir: Optional[Path] = None) -> Optional[InstanceInfo]:
    """按 id / 名称 / 目录路径查找实例。"""
    instances = list_instances(data_dir)
    for item in instances:
        if item.id == identifier:
            return item
    lowered = identifier.lower()
    for item in instances:
        if item.name.lower() == lowered:
            return item
    for item in instances:
        if Path(item.game_dir).resolve() == Path(identifier).expanduser().resolve():
            return item
    return None


# ---------------------------------------------------------------------------
# 版本切换（实验性）
# ---------------------------------------------------------------------------

def backup_database(db_path: Path) -> Path:
    """备份数据库文件（含 WAL/SHM），返回主备份路径。"""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = db_path.with_name(db_path.name + f".mcpackup-{stamp}.bak")
    shutil.copy2(db_path, backup)
    for suffix in ("-wal", "-shm"):
        sibling = Path(str(db_path) + suffix)
        if sibling.exists():
            shutil.copy2(sibling, Path(str(backup) + suffix))
    return backup


def update_instance_version(
    db_path: Path,
    instance_id: str,
    mc_version: str,
    loader: str,
    loader_version: str,
    *,
    modrinth_version_id: Optional[str] = None,
) -> dict[str, Any]:
    """更新 Axolotl 数据库中实例的 MC / loader 版本（实验性，先备份）。"""
    result: dict[str, Any] = {"updated": False, "skipped": False, "backup": "", "warnings": []}
    if not mc_version or not loader:
        result["warnings"].append("目标整合包没有声明完整的 MC/加载器版本，跳过实例版本切换")
        result["skipped"] = True
        return result
    if not db_path or not Path(db_path).is_file():
        result["warnings"].append("找不到 Axolotl 数据库，跳过版本更新")
        return result
    backup = backup_database(Path(db_path))
    result["backup"] = str(backup)
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        conn.row_factory = sqlite3.Row
        tables = {
            item[0]
            for item in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        instance_columns = {
            item[1] for item in conn.execute("PRAGMA table_info(instances)").fetchall()
        }
        updated_content = False
        content_set_id = None
        if "applied_content_set_id" in instance_columns:
            row = conn.execute(
                "SELECT applied_content_set_id FROM instances WHERE id = ?", (instance_id,)
            ).fetchone()
            if row and row["applied_content_set_id"]:
                content_set_id = row["applied_content_set_id"]
        if content_set_id and "instance_content_sets" in tables:
            conn.execute(
                """
                UPDATE instance_content_sets
                SET game_version = ?, loader = ?, loader_version = ?, modified = ?
                WHERE id = ?
                """,
                (mc_version, loader, loader_version, int(time.time()), content_set_id),
            )
            updated_content = True
        elif "game_version" in instance_columns:
            # 旧 schema：直接更新 instances 表字段
            loader_column = "mod_loader" if "mod_loader" in instance_columns else (
                "loader" if "loader" in instance_columns else None
            )
            loader_version_column = "mod_loader_version" if "mod_loader_version" in instance_columns else (
                "loader_version" if "loader_version" in instance_columns else None
            )
            if loader_column:
                assignments = ["game_version = ?", f"{loader_column} = ?"]
                params: list[Any] = [mc_version, loader]
                if loader_version_column:
                    assignments.append(f"{loader_version_column} = ?")
                    params.append(loader_version)
                params.append(instance_id)
                conn.execute(
                    f"UPDATE instances SET {', '.join(assignments)} WHERE id = ?",
                    params,
                )
                updated_content = True
        if not updated_content:
            result["warnings"].append("数据库没有可更新的实例版本字段，跳过版本切换")
            result["skipped"] = True
            return result
        if "instance_loader_components" in tables:
            existing = conn.execute(
                "SELECT kind FROM instance_loader_components WHERE instance_id = ? AND role = 'primary'",
                (instance_id,),
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE instance_loader_components SET kind = ?, version = ? WHERE instance_id = ? AND role = 'primary'",
                    (loader, loader_version, instance_id),
                )
            else:
                conn.execute(
                    "INSERT INTO instance_loader_components (instance_id, kind, version, role, provider_metadata) VALUES (?, ?, ?, 'primary', NULL)",
                    (instance_id, loader, loader_version),
                )
        if modrinth_version_id and "instance_links" in tables:
            columns = [item[1] for item in conn.execute("PRAGMA table_info(instance_links)").fetchall()]
            if "modrinth_version_id" in columns:
                conn.execute(
                    "UPDATE instance_links SET modrinth_version_id = ? WHERE instance_id = ?",
                    (modrinth_version_id, instance_id),
                )
        conn.commit()
        result["updated"] = True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        result["warnings"].append(f"更新数据库失败：{exc}")
    finally:
        conn.close()
    return result


def read_instance_metadata(game_dir: Path) -> dict[str, str]:
    """从常见启动器实例文件推断 MC 版本与加载器。"""
    game_dir = Path(game_dir)
    result: dict[str, str] = {}
    # 1) Modrinth App / Axolotl 旧版 profile.json
    profile_path = game_dir / "profile.json"
    if profile_path.is_file():
        try:
            data = json.loads(profile_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                result["mc_version"] = str(data.get("game_version") or data.get("gameVersion") or "")
                result["loader"] = str(data.get("mod_loader") or data.get("modLoader") or "")
                result["loader_version"] = str(data.get("mod_loader_version") or data.get("modLoaderVersion") or "")
                result["name"] = str(data.get("name") or "")
        except Exception:
            pass
    # 2) MultiMC / Prism / HMCL 的 mmc-pack.json
    mmc_path = game_dir / "mmc-pack.json"
    if mmc_path.is_file():
        try:
            data = json.loads(mmc_path.read_text(encoding="utf-8"))
            components = data.get("components") if isinstance(data, dict) else None
            mapping = {
                "net.minecraft": "mc_version",
                "net.fabricmc.fabric-loader": "loader_version",
                "org.quiltmc.quilt-loader": "loader_version",
                "net.minecraftforge": "loader_version",
                "net.neoforged": "loader_version",
            }
            loader_names = {
                "net.fabricmc.fabric-loader": "fabric",
                "org.quiltmc.quilt-loader": "quilt",
                "net.minecraftforge": "forge",
                "net.neoforged": "neoforge",
            }
            for component in components or []:
                uid = str(component.get("uid") or "")
                version = str(component.get("version") or "")
                if uid == "net.minecraft" and version:
                    result["mc_version"] = version
                if uid in loader_names and version:
                    result["loader"] = loader_names[uid]
                    result["loader_version"] = version
        except Exception:
            pass
    # 3) HMCL / PCL 常见的 version.json 或 instance.cfg 不包含 MC 版本，跳过
    return {key: value for key, value in result.items() if value}


def manual_instance(game_dir: Path, name: Optional[str] = None, mc_version: str = "", loader: str = "", loader_version: str = "") -> InstanceInfo:
    """把一个普通游戏目录包装为实例（用于非 Axolotl 目录或手动指定）。"""
    game_dir = Path(game_dir).expanduser().resolve()
    metadata = read_instance_metadata(game_dir)
    import hashlib
    path_digest = hashlib.sha1(str(game_dir).encode("utf-8")).hexdigest()[:8]
    return InstanceInfo(
        id="manual:" + game_dir.name + "-" + path_digest,
        name=name or metadata.get("name") or game_dir.name,
        game_dir=str(game_dir),
        mc_version=mc_version or metadata.get("mc_version", ""),
        loader=loader or metadata.get("loader", ""),
        loader_version=loader_version or metadata.get("loader_version", ""),
        source_type="unknown",
        launcher="manual",
    )
