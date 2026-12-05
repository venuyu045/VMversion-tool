"""
mcpackup 核心数据模型。

全部使用 dataclass，方便 JSON 序列化与跨模块传递。
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional


# ---------------------------------------------------------------------------
# 枚举
# ---------------------------------------------------------------------------

class SourceType(str, Enum):
    """整合包来源类型。"""

    MODRINTH = "modrinth"
    CURSEFORGE = "curseforge"
    FILE = "file"
    URL = "url"


class FileAction(str, Enum):
    """计划中的单个文件操作类型。"""

    ADD = "add"                    # 目标包新增
    UPDATE = "update"              # 目标包更新
    REMOVE = "remove"              # 目标包移除
    KEEP_USER = "keep_user"        # 玩家自加，保留
    KEEP_MODIFIED = "keep_modified"  # 玩家修改过，保留
    MERGE = "merge"                # 三方合并后写入
    NOOP = "noop"                  # 无需操作


class MergeStatus(str, Enum):
    """三方合并结果。"""

    WRITE_TARGET = "write_target"      # 直接写入目标内容
    MERGED = "merged"                  # 合并后的内容
    KEEP_LOCAL = "keep_local"          # 保留本地
    DELETE = "delete"                  # 删除
    NOOP = "noop"                      # 无操作
    CONFLICT = "conflict"              # 冲突，默认保留本地


class Side(str, Enum):
    """mod 的物理侧。"""

    BOTH = "both"
    CLIENT = "client"
    SERVER = "server"


# ---------------------------------------------------------------------------
# 整合包清单
# ---------------------------------------------------------------------------

@dataclass
class PackFile:
    """整合包清单中的一个待下载文件（通常是 mod、资源包、光影）。"""

    path: str                              # 相对游戏目录的路径，如 mods/xxx.jar
    file_name: str                         # 文件名
    downloads: list[str] = field(default_factory=list)
    hashes: dict[str, str] = field(default_factory=dict)  # sha1/sha512 -> hex
    file_size: int = 0
    side: Side = Side.BOTH
    project_id: Optional[str] = None
    version_id: Optional[str] = None
    source: str = ""                       # modrinth / curseforge / url
    optional: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "file_name": self.file_name,
            "downloads": self.downloads,
            "hashes": self.hashes,
            "file_size": self.file_size,
            "side": self.side.value,
            "project_id": self.project_id,
            "version_id": self.version_id,
            "source": self.source,
            "optional": self.optional,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PackFile":
        return cls(
            path=data["path"],
            file_name=data.get("file_name") or data["path"].rsplit("/", 1)[-1],
            downloads=list(data.get("downloads") or []),
            hashes=dict(data.get("hashes") or {}),
            file_size=int(data.get("file_size") or 0),
            side=Side(data.get("side") or "both"),
            project_id=data.get("project_id"),
            version_id=data.get("version_id"),
            source=data.get("source") or "",
            optional=bool(data.get("optional")),
        )


@dataclass
class PackManifest:
    """一个整合包版本的完整清单。"""

    name: str
    version: str = ""
    mc_version: str = ""
    loader: str = ""
    loader_version: str = ""
    files: list[PackFile] = field(default_factory=list)
    # 覆盖文件：相对路径 -> 原始字节（来自 overrides/ 目录）
    overrides: dict[str, bytes] = field(default_factory=dict)
    # 来源信息
    source_type: str = ""
    project_id: Optional[str] = None
    version_id: Optional[str] = None
    archive_path: Optional[str] = None   # 本地缓存中的整合包文件
    provider: str = ""                    # modrinth / curseforge / local

    def to_dict(self, include_overrides: bool = False) -> dict[str, Any]:
        data = {
            "name": self.name,
            "version": self.version,
            "mc_version": self.mc_version,
            "loader": self.loader,
            "loader_version": self.loader_version,
            "files": [f.to_dict() for f in self.files],
            "source_type": self.source_type,
            "project_id": self.project_id,
            "version_id": self.version_id,
            "archive_path": self.archive_path,
            "provider": self.provider,
            "overrides_count": len(self.overrides),
        }
        if include_overrides:
            import base64
            data["overrides"] = {
                path: base64.b64encode(content).decode("ascii")
                for path, content in self.overrides.items()
            }
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PackManifest":
        overrides: dict[str, bytes] = {}
        if data.get("overrides"):
            import base64
            overrides = {
                path: base64.b64decode(value)
                for path, value in data["overrides"].items()
            }
        return cls(
            name=data.get("name") or "未命名整合包",
            version=data.get("version") or "",
            mc_version=data.get("mc_version") or "",
            loader=data.get("loader") or "",
            loader_version=data.get("loader_version") or "",
            files=[PackFile.from_dict(f) for f in data.get("files") or []],
            overrides=overrides,
            source_type=data.get("source_type") or "",
            project_id=data.get("project_id"),
            version_id=data.get("version_id"),
            archive_path=data.get("archive_path"),
            provider=data.get("provider") or "",
        )

    def all_content_hashes(self) -> dict[str, str]:
        """返回所有包内文件的路径 -> sha1 映射（含 mods 与 overrides）。"""
        result: dict[str, str] = {}
        for f in self.files:
            digest = f.hashes.get("sha1") or f.hashes.get("sha512") or ""
            if digest:
                result[f.path] = digest
        import hashlib
        for path, content in self.overrides.items():
            result[path] = hashlib.sha1(content).hexdigest()
        return result


# ---------------------------------------------------------------------------
# 本地实例
# ---------------------------------------------------------------------------

@dataclass
class LocalFile:
    """本地实例中的一个文件。"""

    path: str              # 相对游戏目录，使用 / 分隔
    abs_path: str
    size: int
    sha1: str
    mtime: float = 0.0
    enabled: bool = True   # .disabled / .old 视为禁用

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "size": self.size,
            "sha1": self.sha1,
            "mtime": self.mtime,
            "enabled": self.enabled,
        }


@dataclass
class InstanceInfo:
    """一个可操作的 Minecraft 实例。"""

    id: str
    name: str
    game_dir: str
    mc_version: str = ""
    loader: str = ""
    loader_version: str = ""
    source_type: str = ""        # modrinth / curseforge / imported / unknown
    project_id: Optional[str] = None
    version_id: Optional[str] = None
    pack_name: str = ""
    pack_version: str = ""
    launcher: str = "axolotl"
    db_path: Optional[str] = None
  
    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "InstanceInfo":
        return cls(**{k: data.get(k) for k in cls.__dataclass_fields__})


# ---------------------------------------------------------------------------
# 计划
# ---------------------------------------------------------------------------

@dataclass
class PlanItem:
    """升级计划中的一条。"""

    action: FileAction
    path: str
    reason: str = ""
    size: int = 0
    local_hash: Optional[str] = None
    baseline_hash: Optional[str] = None
    target_hash: Optional[str] = None
    download_url: Optional[str] = None
    file_name: Optional[str] = None
    merge_kind: Optional[str] = None   # options / properties / json / None
    # 目标内容（overrides 文件）暂存在目标包中，用 path 索引
    from_override: bool = False
    side: Side = Side.BOTH
    project_id: Optional[str] = None
    version_id: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action.value,
            "path": self.path,
            "reason": self.reason,
            "size": self.size,
            "local_hash": self.local_hash,
            "baseline_hash": self.baseline_hash,
            "target_hash": self.target_hash,
            "download_url": self.download_url,
            "file_name": self.file_name,
            "merge_kind": self.merge_kind,
            "from_override": self.from_override,
            "side": self.side.value,
            "project_id": self.project_id,
            "version_id": self.version_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PlanItem":
        return cls(
            action=FileAction(data["action"]),
            path=data["path"],
            reason=data.get("reason") or "",
            size=int(data.get("size") or 0),
            local_hash=data.get("local_hash"),
            baseline_hash=data.get("baseline_hash"),
            target_hash=data.get("target_hash"),
            download_url=data.get("download_url"),
            file_name=data.get("file_name"),
            merge_kind=data.get("merge_kind"),
            from_override=bool(data.get("from_override")),
            side=Side(data.get("side") or "both"),
            project_id=data.get("project_id"),
            version_id=data.get("version_id"),
        )


@dataclass
class Plan:
    """一次完整的升级计划。"""

    id: str
    instance_id: str
    instance_name: str
    instance_dir: str
    created_at: str
    target_pack: PackManifest
    baseline_pack: Optional[PackManifest]
    items: list[PlanItem] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    baseline_mode: str = "exact"   # exact / bootstrap / none
    notes: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for item in self.items:
            counts[item.action.value] = counts.get(item.action.value, 0) + 1
        return counts

    def to_dict(self, include_overrides: bool = False) -> dict[str, Any]:
        return {
            "id": self.id,
            "instance_id": self.instance_id,
            "instance_name": self.instance_name,
            "instance_dir": self.instance_dir,
            "created_at": self.created_at,
            "target_pack": self.target_pack.to_dict(include_overrides=include_overrides),
            "baseline_pack": (
                self.baseline_pack.to_dict(include_overrides=include_overrides)
                if self.baseline_pack
                else None
            ),
            "items": [item.to_dict() for item in self.items],
            "warnings": self.warnings,
            "baseline_mode": self.baseline_mode,
            "notes": self.notes,
            "summary": self.summary(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Plan":
        return cls(
            id=data["id"],
            instance_id=data["instance_id"],
            instance_name=data.get("instance_name") or "",
            instance_dir=data.get("instance_dir") or "",
            created_at=data.get("created_at") or "",
            target_pack=PackManifest.from_dict(data["target_pack"]),
            baseline_pack=(
                PackManifest.from_dict(data["baseline_pack"])
                if data.get("baseline_pack")
                else None
            ),
            items=[PlanItem.from_dict(item) for item in data.get("items") or []],
            warnings=list(data.get("warnings") or []),
            baseline_mode=data.get("baseline_mode") or "exact",
            notes=list(data.get("notes") or []),
        )


# ---------------------------------------------------------------------------
# 备份 / 任务 / GitHub mod / 配置
# ---------------------------------------------------------------------------

@dataclass
class BackupInfo:
    id: str
    instance_id: str
    created_at: str
    path: str
    size: int
    file_count: int
    note: str = ""
    # 备份覆盖的相对路径（用于回滚时删除升级新增、备份中不存在的文件）
    paths: list[str] = field(default_factory=list)
    # 是否同时备份了 Axolotl 数据库 / mcpackup 实例状态
    db_included: bool = False
    state_included: bool = False
    db_source_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


@dataclass
class TaskInfo:
    id: str
    kind: str
    status: str = "pending"     # pending / running / success / failed / cancelled
    progress: float = 0.0
    message: str = ""
    result: Optional[dict[str, Any]] = None
    error: Optional[str] = None
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


@dataclass
class GitHubMod:
    """一个只在 GitHub Releases 发布的 mod。"""

    repo: str
    match: str = ""                 # 本地文件匹配 glob，如 mods/foo-*.jar
    asset_regex: str = r"\.jar$"    # 资产名正则（会排除 sources/api 等）
    mc_version_regex: str = ""      # 从资产名/tag 中提取 MC 版本的正则
    tag_regex: str = ""             # 从 tag 中提取版本号的正则
    prerelease: bool = False        # 是否接受预发布
    current_tag: str = ""           # 当前安装的 tag（自动维护）
    installed_file: str = ""        # 当前安装的相对路径（自动维护）
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GitHubMod":
        return cls(**{k: data.get(k) for k in cls.__dataclass_fields__})


@dataclass
class AppConfig:
    """全局配置。"""

    axolotl_data_dir: str = ""
    curseforge_api_key: str = ""
    github_token: str = ""
    download_concurrency: int = 4
    github_api_cache_minutes: int = 30
    web_port: int = 8765
    auto_backup: bool = True
    keep_backups: int = 10
    options_keep: list[str] = field(default_factory=list)
    options_force: list[str] = field(default_factory=list)
    # 不参与同步的目录（相对实例目录）
    ignored_dirs: list[str] = field(default_factory=lambda: [
        "saves", "screenshots", "logs", "crash-reports", "backups",
        ".mcpackup", "downloads", "versions", "libraries", "assets",
    ])

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppConfig":
        allowed = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in data.items() if k in allowed})
