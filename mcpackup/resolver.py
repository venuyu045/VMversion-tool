"""
更新源统一解析：根据实例信息或用户指定的来源，解析目标整合包与基线整合包。
"""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path
from typing import Any, Optional

from .models import InstanceInfo, PackManifest
from .pack import load_pack
from .sources import curseforge, local, modrinth
from .sources.base import SourceError, SourceResult
from .state import StateStore


def _get_curseforge_client(store: StateStore):
    api_key = store.config.curseforge_api_key or os.environ.get("CURSEFORGE_API_KEY", "")
    if not api_key:
        return None
    return curseforge.CurseForgeClient(api_key)


def _source_dict(
    source: Optional[str],
    project: Optional[str],
    file_path: Optional[str],
    url: Optional[str],
    version_id: Optional[str],
    file_id: Optional[str],
) -> dict[str, Any]:
    return {
        "type": source or "auto",
        "project": project or "",
        "path": file_path or "",
        "url": url or "",
        "version_id": version_id or "",
        "file_id": file_id or "",
    }


def resolve_target(
    store: StateStore,
    instance: InstanceInfo,
    *,
    source: Optional[str] = None,
    project: Optional[str] = None,
    file_path: Optional[str] = None,
    url: Optional[str] = None,
    version_id: Optional[str] = None,
    file_id: Optional[str] = None,
    target_mc: Optional[str] = None,
    target_loader: Optional[str] = None,
    allow_beta: bool = False,
    allow_alpha: bool = False,
) -> SourceResult:
    """解析目标整合包。source=auto 时使用实例记录的整合包来源。"""
    spec = _source_dict(source, project, file_path, url, version_id, file_id)
    source_type = spec["type"]
    mc = target_mc if target_mc is not None else instance.mc_version
    loader = target_loader if target_loader is not None else instance.loader

    if source_type == "auto":
        if project:
            # 用户明确提供了项目：默认按 Modrinth 处理（CurseForge 请显式 --source curseforge）
            source_type = "modrinth"
        elif instance.source_type == "modrinth" and instance.project_id:
            project = project or instance.project_id
            source_type = "modrinth"
            if not version_id:
                # auto 模式默认检查最新版本，而不是当前版本
                version_id = None
        elif instance.source_type == "curseforge" and instance.project_id:
            project = project or instance.project_id
            source_type = "curseforge"
        else:
            raise SourceError(
                "无法自动识别这个实例的整合包来源。请手动指定 --source modrinth/curseforge/file/url。"
            )

    if source_type == "modrinth":
        if not project:
            raise SourceError("请提供 Modrinth 项目 slug 或 ID（--project）")
        return modrinth.resolve(
            project,
            version_id=version_id or None,
            mc_version=mc,
            loader=loader,
            cache_dir=store.packs_cache_dir,
            allow_beta=allow_beta,
            allow_alpha=allow_alpha,
        )

    if source_type == "curseforge":
        if not project:
            raise SourceError("请提供 CurseForge 项目数字 ID（--project）")
        client = _get_curseforge_client(store)
        if client is None:
            raise SourceError(
                "未配置 CurseForge API Key。请在设置中填写（免费申请：https://console.curseforge.com/），"
                "或改用 Modrinth / 本地整合包文件。"
            )
        try:
            numeric_file_id = int(file_id) if file_id else None
        except ValueError as exc:
            raise SourceError("--file-id 必须是数字") from exc
        return client.resolve(
            project,
            file_id=numeric_file_id,
            mc_version=mc,
            loader=loader,
            cache_dir=store.packs_cache_dir,
            allow_beta=allow_beta,
            allow_alpha=allow_alpha,
        )

    if source_type == "file":
        if not file_path:
            raise SourceError("请提供整合包文件路径（--file）")
        result = local.resolve_file(Path(file_path), _get_curseforge_client(store))
        # 把用户选择的整合包复制到工具缓存，保证后续更新仍能拿到基线
        try:
            source_path = Path(result.archive_path)
            path_digest = hashlib.sha1(str(source_path.resolve()).encode("utf-8")).hexdigest()[:12]
            cached_name = f"local-{path_digest}-{source_path.name}"
            cached_path = store.cache_pack_path(cached_name)
            if not cached_path.exists() or cached_path.stat().st_size != source_path.stat().st_size:
                shutil.copy2(source_path, cached_path)
            result.archive_path = str(cached_path)
            result.manifest.archive_path = str(cached_path)
        except OSError:
            pass
        return result

    if source_type == "url":
        if not url:
            raise SourceError("请提供整合包下载链接（--url）")
        return local.resolve_url(url, store.packs_cache_dir, _get_curseforge_client(store))

    raise SourceError(f"未知的更新源类型：{source_type}")


def resolve_baseline(store: StateStore, instance: InstanceInfo) -> Optional[PackManifest]:
    """
    获取实例当前版本的基线整合包清单。

    优先级：
    1. 本地状态中记录的上一次应用的包（archive_path 存在）；
    2. 通过 Axolotl 记录的 Modrinth project/version 下载对应版本；
    3. CurseForge 记录 + API Key 下载；
    4. 无法识别 -> None（保守模式）。
    """
    state = store.get_instance_state(instance.id)
    baseline = state.get("baseline") or {}
    archive_path = baseline.get("archive_path")
    if archive_path and Path(archive_path).is_file():
        try:
            manifest = load_pack(Path(archive_path), _get_curseforge_client(store))
            if not manifest.project_id:
                manifest.project_id = baseline.get("project_id")
            if not manifest.version_id:
                manifest.version_id = baseline.get("version_id")
            return manifest
        except Exception:
            pass

    if instance.source_type == "modrinth" and instance.project_id and instance.version_id:
        try:
            client = modrinth.ModrinthClient()
            version = client.get_version(instance.version_id)
            archive = client.download_version(version, store.packs_cache_dir)
            manifest = load_pack(archive)
            manifest.project_id = instance.project_id
            manifest.version_id = instance.version_id
            return manifest
        except Exception:
            return None

    if instance.source_type == "curseforge" and instance.project_id and instance.version_id:
        client = _get_curseforge_client(store)
        if client:
            try:
                project_id = int(instance.project_id)
                file_info = client.get_file(project_id, int(instance.version_id))
                archive = client.download_file(project_id, file_info, store.packs_cache_dir)
                manifest = load_pack(archive, client)
                manifest.project_id = instance.project_id
                manifest.version_id = instance.version_id
                return manifest
            except Exception:
                return None
    return None
