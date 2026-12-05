"""
更新源公共类型与错误定义。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from ..models import PackManifest


class SourceError(Exception):
    """更新源操作失败。"""


@dataclass
class SourceResult:
    """解析更新源后的结果。"""

    manifest: PackManifest
    archive_path: str
    project_id: Optional[str] = None
    version_id: Optional[str] = None
    project_name: str = ""
    version_name: str = ""
    notes: list[str] = field(default_factory=list)
