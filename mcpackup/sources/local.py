"""
本地文件 / 直链更新源。
"""

from __future__ import annotations

import os
import urllib.parse
from pathlib import Path
from typing import Optional

from ..pack import load_pack
from ..util import DownloadError, download_file, ensure_dir
from .base import SourceError, SourceResult


def resolve_file(path: Path, curseforge_client=None) -> SourceResult:
    """从本地整合包文件解析。"""
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise SourceError(f"整合包文件不存在：{path}")
    try:
        manifest = load_pack(path, curseforge_client)
    except Exception as exc:  # noqa: BLE001
        raise SourceError(str(exc)) from exc
    manifest.source_type = "file"
    return SourceResult(
        manifest=manifest,
        archive_path=str(path),
        project_name=manifest.name,
        version_name=manifest.version,
    )


def resolve_url(
    url: str,
    cache_dir: Path,
    curseforge_client=None,
    filename_hint: str = "",
) -> SourceResult:
    """从直链下载并解析整合包。"""
    parsed = urllib.parse.urlparse(url)
    filename = filename_hint or os.path.basename(parsed.path) or "pack.mrpack"
    if not filename.lower().endswith((".mrpack", ".zip")):
        # 常见下载链接没有扩展名，默认按 mrpack 尝试
        filename += ".mrpack"
    ensure_dir(cache_dir)
    destination = cache_dir / filename
    try:
        download_file(url, destination, timeout=600)
    except DownloadError as exc:
        raise SourceError(f"下载整合包失败：{exc}") from exc
    try:
        manifest = load_pack(destination, curseforge_client)
    except Exception as exc:  # noqa: BLE001
        raise SourceError(str(exc)) from exc
    manifest.source_type = "url"
    return SourceResult(
        manifest=manifest,
        archive_path=str(destination),
        project_name=manifest.name,
        version_name=manifest.version,
    )
