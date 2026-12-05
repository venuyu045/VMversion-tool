"""
Modrinth API 客户端。

文档：https://docs.modrinth.com/api/
无需 API Key，但要求设置 User-Agent。
"""

from __future__ import annotations

import json
import os
import urllib.parse
from pathlib import Path
from typing import Any, Optional

from ..models import PackManifest
from ..pack import load_pack
from ..util import DownloadError, HttpError, download_file, ensure_dir, hash_file, http_json
from .base import SourceError, SourceResult

API_BASE = "https://api.modrinth.com/v2"
USER_AGENT = "mcpackup/1.0 (Minecraft modpack updater; local use)"

LOADER_ALIASES = {
    "fabric": ["fabric"],
    "quilt": ["quilt", "fabric"],
    "forge": ["forge"],
    "neoforge": ["neoforge", "forge"],
}


class ModrinthClient:
    """极简 Modrinth API 客户端。"""

    def __init__(self, timeout: float = 60.0):
        self.timeout = timeout

    def _get(self, path: str) -> Any:
        url = API_BASE + path
        try:
            return http_json(url, headers={"User-Agent": USER_AGENT}, timeout=self.timeout)
        except HttpError as exc:
            if exc.status == 404:
                raise SourceError(f"Modrinth 项目不存在: {path}") from exc
            if exc.status == 429:
                raise SourceError("Modrinth API 请求过于频繁，请稍后再试") from exc
            raise SourceError(f"Modrinth API 请求失败: {exc}") from exc
        except DownloadError as exc:
            raise SourceError(f"无法连接 Modrinth API: {exc}") from exc

    def get_project(self, identifier: str) -> dict[str, Any]:
        """按 slug 或 project id 获取项目。"""
        identifier = identifier.strip().strip("/")
        return self._get(f"/project/{urllib.parse.quote(identifier)}")

    def search_modpacks(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        """搜索整合包项目。"""
        facets = json.dumps([["project_type:modpack"]], separators=(",", ":"))
        params = urllib.parse.urlencode(
            {"query": query, "limit": limit, "facets": facets}
        )
        data = self._get(f"/search?{params}")
        return list(data.get("hits") or [])

    def list_versions(
        self,
        project_id: str,
        *,
        game_versions: Optional[list[str]] = None,
        loaders: Optional[list[str]] = None,
    ) -> list[dict[str, Any]]:
        """列出项目的所有版本，可按 MC 版本和 loader 过滤。"""
        params: dict[str, str] = {}
        if game_versions:
            params["game_versions"] = json.dumps(game_versions)
        if loaders:
            params["loaders"] = json.dumps(loaders)
        query = f"?{urllib.parse.urlencode(params)}" if params else ""
        return list(self._get(f"/project/{urllib.parse.quote(project_id)}/version{query}") or [])

    def get_version(self, version_id: str) -> dict[str, Any]:
        return self._get(f"/version/{urllib.parse.quote(version_id)}")

    def get_latest_version(
        self,
        project_id: str,
        *,
        mc_version: str = "",
        loader: str = "",
        allow_beta: bool = False,
        allow_alpha: bool = False,
    ) -> Optional[dict[str, Any]]:
        """选择目标 MC 版本 + loader 下最新的版本。"""
        game_versions = [mc_version] if mc_version else None
        loaders = LOADER_ALIASES.get(loader.lower()) if loader else None
        try:
            versions = self.list_versions(project_id, game_versions=game_versions, loaders=loaders)
        except SourceError:
            raise
        if not versions and loader:
            # 有些整合包只声明 fabric，quilt 等可兼容；再退化一次
            versions = self.list_versions(project_id, game_versions=game_versions)
        if not versions:
            return None

        def rank(version: dict[str, Any]) -> tuple[int, str]:
            channel = str(version.get("version_type") or "release")
            channel_rank = {"release": 0, "beta": 1, "alpha": 2}.get(channel, 3)
            if channel == "beta" and not allow_beta:
                channel_rank = 10
            if channel == "alpha" and not allow_alpha:
                channel_rank = 20
            return channel_rank, str(version.get("date_published") or "")

        candidates = [v for v in versions if v.get("files")]

        def channel_allowed(version: dict[str, Any]) -> bool:
            channel = str(version.get("version_type") or "release")
            if channel == "beta":
                return allow_beta
            if channel == "alpha":
                return allow_alpha
            return True

        candidates = [v for v in candidates if channel_allowed(v)]
        # 先按发布时间倒序，再按渠道优先级稳定排序：
        # release 优先，同渠道内最新发布的优先。
        candidates.sort(key=lambda v: str(v.get("date_published") or ""), reverse=True)
        candidates.sort(key=lambda v: rank(v)[0])
        if not candidates:
            return None
        return candidates[0]

    def primary_file(self, version: dict[str, Any]) -> Optional[dict[str, Any]]:
        files = version.get("files") or []
        if not files:
            return None
        for item in files:
            if item.get("primary"):
                return item
        return files[0]

    def download_version(self, version: dict[str, Any], dest_dir: Path) -> Path:
        """下载一个版本的整合包文件（.mrpack）。"""
        file_info = self.primary_file(version)
        if not file_info:
            raise SourceError("该 Modrinth 版本没有可下载文件")
        url = file_info.get("url")
        if not url:
            raise SourceError("该 Modrinth 版本的文件缺少下载地址")
        filename = str(file_info.get("filename") or "pack.mrpack")
        ensure_dir(dest_dir)
        destination = dest_dir / filename
        hashes = file_info.get("hashes") or {}
        expected = hashes.get("sha512") or hashes.get("sha1")
        algorithm = "sha512" if hashes.get("sha512") else "sha1"
        if destination.exists() and destination.stat().st_size == int(file_info.get("size") or 0):
            if not expected or hash_file(destination, algorithm) == expected.lower():
                return destination
        try:
            download_file(
                url,
                destination,
                expected_hash=expected,
                hash_algorithm=algorithm,
                timeout=300,
            )
        except DownloadError as exc:
            raise SourceError(f"下载 Modrinth 整合包失败: {exc}") from exc
        return destination

    def resolve(
        self,
        project: str,
        *,
        version_id: Optional[str] = None,
        mc_version: str = "",
        loader: str = "",
        cache_dir: Path,
        allow_beta: bool = False,
        allow_alpha: bool = False,
    ) -> SourceResult:
        """解析一个 Modrinth 整合包为统一清单。"""
        project_data = self.get_project(project)
        project_id = str(project_data.get("id") or project)
        project_name = str(project_data.get("title") or project_data.get("slug") or project)
        if project_data.get("project_type") not in (None, "modpack"):
            raise SourceError(f"项目 {project_name} 不是整合包（类型：{project_data.get('project_type')}）")

        if version_id:
            version = self.get_version(version_id)
        else:
            version = self.get_latest_version(
                project_id,
                mc_version=mc_version,
                loader=loader,
                allow_beta=allow_beta,
                allow_alpha=allow_alpha,
            )
            if not version:
                target = []
                if mc_version:
                    target.append(f"MC {mc_version}")
                if loader:
                    target.append(loader)
                raise SourceError(
                    f"Modrinth 项目「{project_name}」没有找到适用于 {' / '.join(target) or '当前环境'} 的版本"
                )
        version_id_value = str(version.get("id") or "")
        version_name = str(version.get("name") or version.get("version_number") or "")
        archive = self.download_version(version, cache_dir)
        manifest = load_pack(archive)
        manifest.project_id = project_id
        manifest.version_id = version_id_value
        manifest.name = str(version.get("name") or project_name)
        manifest.version = str(version.get("version_number") or version_name)
        manifest.source_type = "modrinth"
        manifest.provider = "modrinth"
        return SourceResult(
            manifest=manifest,
            archive_path=str(archive),
            project_id=project_id,
            version_id=version_id_value,
            project_name=project_name,
            version_name=version_name,
        )


def resolve(
    project: str,
    *,
    version_id: Optional[str] = None,
    mc_version: str = "",
    loader: str = "",
    cache_dir: Path,
    allow_beta: bool = False,
    allow_alpha: bool = False,
) -> SourceResult:
    """模块级快捷函数。"""
    return ModrinthClient().resolve(
        project,
        version_id=version_id,
        mc_version=mc_version,
        loader=loader,
        cache_dir=cache_dir,
        allow_beta=allow_beta,
        allow_alpha=allow_alpha,
    )
