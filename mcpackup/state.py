"""
本地状态管理：全局配置、实例状态、计划、备份索引、缓存。

所有数据保存在 `%APPDATA%\\mcpackup`（Windows）或 `~/.config/mcpackup`。
"""

from __future__ import annotations

import os
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from .models import AppConfig, BackupInfo, GitHubMod, Plan
from .util import app_state_dir, ensure_dir, now_iso, read_json, timestamp_slug, write_json


class StateStore:
    """负责所有本地持久化。"""

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else app_state_dir()
        ensure_dir(self.root)
        self.config_path = self.root / "config.json"
        self.instances_dir = ensure_dir(self.root / "instances")
        self.plans_dir = ensure_dir(self.root / "plans")
        self.backups_dir = ensure_dir(self.root / "backups")
        self.cache_dir = ensure_dir(self.root / "cache")
        self.packs_cache_dir = ensure_dir(self.cache_dir / "packs")
        self.logs_dir = ensure_dir(self.root / "logs")
        self._config: Optional[AppConfig] = None

    # ------------------------------------------------------------------
    # 全局配置
    # ------------------------------------------------------------------

    @property
    def config(self) -> AppConfig:
        if self._config is None:
            data = read_json(self.config_path, default={}) or {}
            self._config = AppConfig.from_dict(data)
        return self._config

    def save_config(self, config: AppConfig) -> None:
        self._config = config
        write_json(self.config_path, config.to_dict())

    def update_config(self, **kwargs: Any) -> AppConfig:
        config = self.config
        for key, value in kwargs.items():
            if hasattr(config, key):
                setattr(config, key, value)
        self.save_config(config)
        return config

    # ------------------------------------------------------------------
    # 实例状态
    # ------------------------------------------------------------------

    def _instance_state_path(self, instance_id: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", instance_id)[:120]
        return self.instances_dir / f"{safe}.json"

    def get_instance_state(self, instance_id: str) -> dict[str, Any]:
        data = read_json(self._instance_state_path(instance_id), default=None)
        if not isinstance(data, dict):
            data = {}
        data.setdefault("instance_id", instance_id)
        data.setdefault("baseline", None)
        data.setdefault("applied", None)
        data.setdefault("github_mods", [])
        return data

    def save_instance_state(self, instance_id: str, state: dict[str, Any]) -> None:
        state["instance_id"] = instance_id
        write_json(self._instance_state_path(instance_id), state)

    def get_github_mods(self, instance_id: str) -> list[GitHubMod]:
        state = self.get_instance_state(instance_id)
        return [GitHubMod.from_dict(item) for item in state.get("github_mods") or []]

    def save_github_mods(self, instance_id: str, mods: list[GitHubMod]) -> None:
        state = self.get_instance_state(instance_id)
        state["github_mods"] = [item.to_dict() for item in mods]
        self.save_instance_state(instance_id, state)

    # ------------------------------------------------------------------
    # 计划
    # ------------------------------------------------------------------

    def new_plan_id(self) -> str:
        return time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]

    @staticmethod
    def _valid_plan_id(plan_id: str) -> bool:
        import re
        return bool(re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", plan_id or ""))

    def save_plan(self, plan: Plan) -> Path:
        if not self._valid_plan_id(plan.id):
            raise ValueError("非法的计划 ID")
        path = self.plans_dir / f"{plan.id}.json"
        # 把 overrides 内容一并保存，保证跨进程/换机器执行时仍能精确合并配置
        write_json(path, plan.to_dict(include_overrides=True))
        return path

    def load_plan(self, plan_id: str) -> Optional[Plan]:
        if not self._valid_plan_id(plan_id):
            return None
        path = self.plans_dir / f"{plan_id}.json"
        data = read_json(path, default=None)
        if not isinstance(data, dict):
            return None
        return Plan.from_dict(data)

    def list_plans(self, instance_id: Optional[str] = None) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for path in sorted(self.plans_dir.glob("*.json"), reverse=True):
            data = read_json(path, default=None)
            if not isinstance(data, dict):
                continue
            if instance_id and data.get("instance_id") != instance_id:
                continue
            results.append(
                {
                    "id": data.get("id"),
                    "instance_id": data.get("instance_id"),
                    "instance_name": data.get("instance_name"),
                    "created_at": data.get("created_at"),
                    "target": (data.get("target_pack") or {}).get("name"),
                    "target_version": (data.get("target_pack") or {}).get("version"),
                    "summary": data.get("summary") or {},
                }
            )
        return results

    # ------------------------------------------------------------------
    # 备份
    # ------------------------------------------------------------------

    def backup_root(self, instance_id: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", instance_id)[:80]
        return ensure_dir(self.backups_dir / safe)

    def new_backup_dir(self, instance_id: str) -> tuple[str, Path]:
        backup_id = timestamp_slug() + "-" + uuid.uuid4().hex[:4]
        path = ensure_dir(self.backup_root(instance_id) / backup_id)
        return backup_id, path

    def save_backup_meta(self, backup: BackupInfo) -> None:
        path = self.backup_root(backup.instance_id) / backup.id / "backup.json"
        write_json(path, backup.to_dict())

    def list_backups(self, instance_id: str) -> list[BackupInfo]:
        result: list[BackupInfo] = []
        root = self.backup_root(instance_id)
        for path in sorted(root.glob("*/backup.json"), reverse=True):
            data = read_json(path, default=None)
            if isinstance(data, dict):
                try:
                    result.append(BackupInfo(**data))
                except TypeError:
                    continue
        return result

    def get_backup(self, instance_id: str, backup_id: str) -> Optional[BackupInfo]:
        for item in self.list_backups(instance_id):
            if item.id == backup_id:
                return item
        return None

    def prune_backups(self, instance_id: str, keep: int, exclude_id: str = "") -> None:
        if keep <= 0:
            return
        backups = self.list_backups(instance_id)
        for item in backups[keep:]:
            if exclude_id and item.id == exclude_id:
                continue
            shutil.rmtree(self.backup_root(instance_id) / item.id, ignore_errors=True)

    # ------------------------------------------------------------------
    # 缓存 / 工具
    # ------------------------------------------------------------------

    def cache_pack_path(self, filename: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", filename)[:180]
        return self.packs_cache_dir / safe

    def log_path(self, name: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", name)
        return self.logs_dir / f"{safe}-{time.strftime('%Y%m%d')}.log"

    def append_log(self, name: str, message: str) -> None:
        path = self.log_path(name)
        line = f"[{now_iso()}] {message}\n"
        with path.open("a", encoding="utf-8") as fh:
            fh.write(line)
