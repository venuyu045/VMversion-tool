"""
CurseForge API 客户端。

官方 API 需要 API Key（免费申请）：https://docs.curseforge.com/
"""

from __future__ import annotations

import urllib.parse
from pathlib import Path
from typing import Any, Optional

from ..pack import load_pack
from ..util import DownloadError, HttpError, download_file, ensure_dir, hash_file, http_json
from .base import SourceError, SourceResult

API_BASE = "https://api.curseforge.com/v1"
GAME_ID_MINECRAFT = 432
CLASS_ID_MODPACK = 4471

MOD_LOADER_TYPES = {
    "forge": 1,
    "fabric": 4,
    "quilt": 5,
    "neoforge": 6,
}
MOD_LOADER_NAMES = {value: key for key, value in MOD_LOADER_TYPES.items()}


class CurseForgeClient:
    """CurseForge API 客户端。"""

    def __init__(self, api_key: str, timeout: float = 60.0):
        if not api_key:
            raise SourceError(
                "未配置 CurseForge API Key。请在设置中填写，或改用 Modrinth / 本地整合包文件。"
            )
        self.api_key = api_key.strip()
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self.api_key,
            "Accept": "application/json",
        }

    def _get(self, path: str) -> Any:
        try:
            return http_json(API_BASE + path, headers=self._headers(), timeout=self.timeout)
        except HttpError as exc:
            if exc.status in (401, 403):
                raise SourceError("CurseForge API Key 无效或没有权限") from exc
            if exc.status == 404:
                raise SourceError(f"CurseForge 资源不存在: {path}") from exc
            raise SourceError(f"CurseForge API 请求失败: {exc}") from exc
        except DownloadError as exc:
            raise SourceError(f"无法连接 CurseForge API: {exc}") from exc

    def _post(self, path: str, payload: dict[str, Any]) -> Any:
        try:
            return http_json(
                API_BASE + path,
                headers=self._headers(),
                method="POST",
                data=payload,
                timeout=self.timeout,
            )
        except HttpError as exc:
            if exc.status in (401, 403):
                raise SourceError("CurseForge API Key 无效或没有权限") from exc
            raise SourceError(f"CurseForge API 请求失败: {exc}") from exc
        except DownloadError as exc:
            raise SourceError(f"无法连接 CurseForge API: {exc}") from exc

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------

    def search_modpacks(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        params = urllib.parse.urlencode(
            {
                "gameId": GAME_ID_MINECRAFT,
                "classId": CLASS_ID_MODPACK,
                "searchFilter": query,
                "sortOrder": "desc",
                "pageSize": limit,
            }
        )
        data = self._get(f"/mods/search?{params}")
        return list(data.get("data") or [])

    def get_mod(self, mod_id: int) -> dict[str, Any]:
        data = self._get(f"/mods/{int(mod_id)}")
        return dict(data.get("data") or {})

    def get_files(
        self,
        mod_id: int,
        *,
        game_version: Optional[str] = None,
        mod_loader_type: Optional[int] = None,
        page_size: int = 50,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"pageSize": page_size}
        if game_version:
            params["gameVersion"] = game_version
        if mod_loader_type:
            params["modLoaderType"] = mod_loader_type
        query = urllib.parse.urlencode(params)
        data = self._get(f"/mods/{int(mod_id)}/files?{query}")
        return list(data.get("data") or [])

    def get_file(self, mod_id: int, file_id: int) -> dict[str, Any]:
        data = self._get(f"/mods/{int(mod_id)}/files/{int(file_id)}")
        return dict(data.get("data") or {})

    def get_files_batch(self, file_ids: list[int]) -> list[dict[str, Any]]:
        """批量获取文件信息（每次最多 100 个）。"""
        results: list[dict[str, Any]] = []
        for start in range(0, len(file_ids), 100):
            chunk = file_ids[start:start + 100]
            data = self._post("/mods/files", {"fileIds": chunk})
            results.extend(data.get("data") or [])
        return results

    def get_download_url(self, mod_id: int, file_id: int) -> Optional[str]:
        try:
            data = self._get(f"/mods/{int(mod_id)}/files/{int(file_id)}/download-url")
            return str(data.get("data") or "") or None
        except SourceError:
            return None

    # ------------------------------------------------------------------
    # 版本选择
    # ------------------------------------------------------------------

    def get_latest_file(
        self,
        mod_id: int,
        *,
        game_version: str = "",
        loader: str = "",
        allow_beta: bool = False,
        allow_alpha: bool = False,
    ) -> Optional[dict[str, Any]]:
        loader_type = MOD_LOADER_TYPES.get(loader.lower()) if loader else None
        files = self.get_files(
            mod_id,
            game_version=game_version or None,
            mod_loader_type=loader_type,
            page_size=100,
        )
        if not files and loader_type:
            files = self.get_files(mod_id, game_version=game_version or None, page_size=100)
        if not files:
            return None

        def rank(item: dict[str, Any]) -> tuple[int, int]:
            release_type = int(item.get("releaseType") or 1)
            if release_type == 2 and not allow_beta:
                release_type = 10
            if release_type == 3 and not allow_alpha:
                release_type = 20
            return release_type, -int(item.get("fileDate") or 0)

        def channel_allowed(item: dict[str, Any]) -> bool:
            release_type = int(item.get("releaseType") or 1)
            if release_type == 2:
                return allow_beta
            if release_type == 3:
                return allow_alpha
            return True

        files = [f for f in files if f.get("isAvailable", True)]
        files = [f for f in files if channel_allowed(f)]
        files.sort(key=rank)
        return files[0] if files else None

    def download_file(self, mod_id: int, file_info: dict[str, Any], dest_dir: Path) -> Path:
        """下载 CurseForge 文件。"""
        filename = str(file_info.get("fileName") or f"{mod_id}.zip")
        destination = ensure_dir(dest_dir) / filename
        url = file_info.get("downloadUrl")
        if not url:
            url = self.get_download_url(mod_id, int(file_info.get("id") or 0))
        if not url:
            raise SourceError(
                f"CurseForge 文件 {filename} 没有公开下载地址（作者可能禁止第三方下载）"
            )
        if destination.exists() and destination.stat().st_size == int(file_info.get("fileLength") or 0):
            expected_cached = ""
            for item in file_info.get("hashes") or []:
                if int(item.get("algo") or 0) == 1:
                    expected_cached = str(item.get("value") or "")
            if not expected_cached or hash_file(destination, "sha1") == expected_cached.lower():
                return destination
        hashes = {}
        for item in file_info.get("hashes") or []:
            if int(item.get("algo") or 0) == 1:
                hashes["sha1"] = str(item.get("value") or "")
        try:
            download_file(
                url,
                destination,
                expected_hash=hashes.get("sha1"),
                hash_algorithm="sha1",
                timeout=600,
            )
        except DownloadError as exc:
            raise SourceError(f"下载 CurseForge 整合包失败: {exc}") from exc
        return destination

    def resolve(
        self,
        project: str,
        *,
        file_id: Optional[int] = None,
        mc_version: str = "",
        loader: str = "",
        cache_dir: Path,
        allow_beta: bool = False,
        allow_alpha: bool = False,
    ) -> SourceResult:
        """解析 CurseForge 整合包项目为统一清单。"""
        try:
            mod_id = int(str(project).strip())
        except ValueError as exc:
            raise SourceError("CurseForge 项目请填写数字 ID（例如 123456）") from exc
        mod_data = self.get_mod(mod_id)
        project_name = str(mod_data.get("name") or f"CurseForge-{mod_id}")
        if file_id:
            file_info = self.get_file(mod_id, file_id)
        else:
            file_info = self.get_latest_file(
                mod_id,
                game_version=mc_version,
                loader=loader,
                allow_beta=allow_beta,
                allow_alpha=allow_alpha,
            )
            if not file_info:
                raise SourceError(f"CurseForge 项目「{project_name}」没有找到适用的整合包文件")
        archive = self.download_file(mod_id, file_info, cache_dir)
        manifest = load_pack(archive, curseforge_client=self)
        manifest.project_id = str(mod_id)
        manifest.version_id = str(file_info.get("id") or "")
        manifest.name = str(file_info.get("displayName") or project_name)
        manifest.version = str(file_info.get("displayName") or "")
        manifest.source_type = "curseforge"
        manifest.provider = "curseforge"
        return SourceResult(
            manifest=manifest,
            archive_path=str(archive),
            project_id=str(mod_id),
            version_id=str(file_info.get("id") or ""),
            project_name=project_name,
            version_name=str(file_info.get("displayName") or ""),
        )


def resolve(
    project: str,
    *,
    file_id: Optional[int] = None,
    mc_version: str = "",
    loader: str = "",
    cache_dir: Path,
    api_key: str,
    allow_beta: bool = False,
    allow_alpha: bool = False,
) -> SourceResult:
    return CurseForgeClient(api_key).resolve(
        project,
        file_id=file_id,
        mc_version=mc_version,
        loader=loader,
        cache_dir=cache_dir,
        allow_beta=allow_beta,
        allow_alpha=allow_alpha,
    )
