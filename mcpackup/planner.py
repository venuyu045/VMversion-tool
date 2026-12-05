"""
升级计划生成：对比基线包、目标包与本地实例，输出可审阅的文件级操作。
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Optional

from .merger import (
    MergeStatus,
    detect_merge_kind,
    is_syncable_path,
    merge_file,
    should_ignore_file,
)
from .models import (
    FileAction,
    InstanceInfo,
    LocalFile,
    PackFile,
    PackManifest,
    Plan,
    PlanItem,
    Side,
)
from .util import hash_bytes, hash_file, iter_files, now_iso, relative_path


class PlannerError(Exception):
    """计划生成失败。"""


def scan_instance(instance: InstanceInfo, ignored_dirs: list[str]) -> dict[str, LocalFile]:
    """扫描实例目录，返回相对路径 -> LocalFile。"""
    game_dir = Path(instance.game_dir)
    if not game_dir.is_dir():
        raise PlannerError(f"实例目录不存在：{game_dir}")
    result: dict[str, LocalFile] = {}
    for path in iter_files(game_dir, ignored_dirs):
        try:
            rel = relative_path(game_dir, path)
        except ValueError:
            continue
        if should_ignore_file(rel):
            continue
        try:
            stat = path.stat()
            digest = hash_file(path, "sha1")
        except OSError:
            continue
        result[rel] = LocalFile(
            path=rel,
            abs_path=str(path),
            size=stat.st_size,
            sha1=digest,
            mtime=stat.st_mtime,
            enabled=not rel.lower().endswith((".disabled", ".old")),
        )
    return result


def _content_map(manifest: PackManifest, *, include_server: bool = False) -> dict[str, tuple[Optional[str], Optional[bytes], Optional[PackFile]]]:
    """
    把清单展开为 路径 -> (sha1, 内容或None, PackFile或None)。

    - PackFile：内容为 None，靠下载；
    - overrides：内容为 bytes，sha1 现算。
    """
    result: dict[str, tuple[Optional[str], Optional[bytes], Optional[PackFile]]] = {}
    for file in manifest.files:
        if file.side == Side.SERVER and not include_server:
            continue
        digest = (
            file.hashes.get("sha1")
            or file.hashes.get("sha512")
            or file.hashes.get("sha256")
            or ""
        )
        result[file.path] = (digest or None, None, file)
    for path, content in manifest.overrides.items():
        result[path] = (hash_bytes(content), content, None)
    return result


def _hash_algorithm(expected: str) -> str:
    return {40: "sha1", 64: "sha256", 128: "sha512"}.get(len(expected), "sha1")


def _local_matches_hash(local: LocalFile, expected: Optional[str]) -> bool:
    """比较本地文件与目标哈希，支持 sha1/sha256/sha512。"""
    if not expected:
        return False
    algorithm = _hash_algorithm(expected)
    if algorithm == "sha1":
        actual = local.sha1
    else:
        try:
            actual = hash_file(Path(local.abs_path), algorithm)
        except OSError:
            return False
    return actual.lower() == expected.lower()


def build_plan(
    instance: InstanceInfo,
    target: PackManifest,
    baseline: Optional[PackManifest],
    local_files: dict[str, LocalFile],
    *,
    options_keep: Optional[list[str]] = None,
    options_force: Optional[list[str]] = None,
) -> Plan:
    """生成升级计划。"""
    plan_id = __import__("time").strftime("%Y%m%d-%H%M%S-") + __import__("uuid").uuid4().hex[:6]
    target_map = _content_map(target)
    baseline_map = _content_map(baseline) if baseline else {}

    warnings: list[str] = []
    notes: list[str] = []

    if not baseline:
        warnings.append(
            "未识别到当前实例的整合包基线（旧版本）。配置文件的自动合并将退化为保守模式："
            "本地已存在的 config/options 默认保留，不会被新包覆盖。"
        )
    if target.mc_version and instance.mc_version and target.mc_version != instance.mc_version:
        warnings.append(
            f"目标整合包要求 Minecraft {target.mc_version}，实例当前为 {instance.mc_version}。"
            "执行更新时将尝试自动切换启动器实例版本（可用 --no-update-launcher-version 关闭）。"
        )
    if target.loader and instance.loader and target.loader.lower() != instance.loader.lower():
        warnings.append(
            f"目标整合包使用 {target.loader}，实例当前使用 {instance.loader}。加载器不同通常无法直接替换。"
        )

    items: list[PlanItem] = []
    handled: set[str] = set()

    # 1) 目标包中的文件
    for path, (target_hash, target_content, pack_file) in target_map.items():
        handled.add(path)
        local = local_files.get(path)
        base = baseline_map.get(path)
        base_hash = base[0] if base else None

        if pack_file is not None:
            # 只允许写入受管路径（mods/config/...），拒绝任意目录写入
            if not is_syncable_path(path):
                warnings.append(f"目标包中的 {path} 不在受管路径范围，已跳过")
                continue
            # mod / 资源包 / 光影
            if local is None:
                items.append(
                    PlanItem(
                        action=FileAction.ADD,
                        path=path,
                        reason=f"新增 {pack_file.file_name}",
                        size=pack_file.file_size,
                        target_hash=target_hash,
                        download_url=(pack_file.downloads[0] if pack_file.downloads else None),
                        file_name=pack_file.file_name,
                        side=pack_file.side,
                        project_id=pack_file.project_id,
                        version_id=pack_file.version_id,
                    )
                )
            elif target_hash and _local_matches_hash(local, target_hash):
                items.append(PlanItem(action=FileAction.NOOP, path=path, reason="已是最新", local_hash=local.sha1, target_hash=target_hash, side=pack_file.side))
            else:
                items.append(
                    PlanItem(
                        action=FileAction.UPDATE,
                        path=path,
                        reason=f"更新 {pack_file.file_name}",
                        size=pack_file.file_size,
                        local_hash=local.sha1,
                        baseline_hash=base_hash,
                        target_hash=target_hash,
                        download_url=(pack_file.downloads[0] if pack_file.downloads else None),
                        file_name=pack_file.file_name,
                        side=pack_file.side,
                        project_id=pack_file.project_id,
                        version_id=pack_file.version_id,
                    )
                )
            continue

        # overrides 中的普通文件 / 配置文件：只允许受管路径
        if not is_syncable_path(path):
            warnings.append(f"目标包中的覆盖文件 {path} 不在受管路径范围，已跳过")
            continue

        local_bytes = None
        if local is not None:
            try:
                local_bytes = Path(local.abs_path).read_bytes()
            except OSError:
                local_bytes = None
        base_bytes = base[1] if base and base[1] is not None else None
        if base and base[1] is None and base[2] is not None:
            # 基线是 PackFile 没有内容 -> 无法按内容合并，按文件级处理
            base_bytes = None
        outcome = merge_file(
            path,
            base_bytes,
            target_content,
            local_bytes,
            options_keep=options_keep,
            options_force=options_force,
        )
        if outcome.status == MergeStatus.NOOP:
            items.append(PlanItem(action=FileAction.NOOP, path=path, reason="无变化", local_hash=local.sha1 if local else None, target_hash=target_hash, from_override=True))
        elif outcome.status in (MergeStatus.WRITE_TARGET,):
            action = FileAction.ADD if local is None else FileAction.UPDATE
            items.append(
                PlanItem(
                    action=action,
                    path=path,
                    reason=outcome.note or "写入目标版本",
                    size=len(target_content or b""),
                    local_hash=local.sha1 if local else None,
                    baseline_hash=base_hash,
                    target_hash=target_hash,
                    merge_kind=detect_merge_kind(path),
                    from_override=True,
                )
            )
        elif outcome.status == MergeStatus.MERGED:
            items.append(
                PlanItem(
                    action=FileAction.MERGE,
                    path=path,
                    reason=outcome.note or "三方合并",
                    size=len(outcome.content or b""),
                    local_hash=local.sha1 if local else None,
                    baseline_hash=base_hash,
                    target_hash=target_hash,
                    merge_kind=detect_merge_kind(path),
                    from_override=True,
                )
            )
        elif outcome.status == MergeStatus.DELETE:
            items.append(PlanItem(action=FileAction.REMOVE, path=path, reason="目标包中已删除", local_hash=local.sha1 if local else None, baseline_hash=base_hash, from_override=True))
        else:  # KEEP_LOCAL / CONFLICT
            items.append(
                PlanItem(
                    action=FileAction.KEEP_MODIFIED,
                    path=path,
                    reason=outcome.note or "保留本地修改",
                    local_hash=local.sha1 if local else None,
                    baseline_hash=base_hash,
                    target_hash=target_hash,
                    merge_kind=detect_merge_kind(path),
                    from_override=True,
                )
            )

    # 2) 基线包中有、目标包中没有的文件 -> 删除或保留
    for path, (base_hash, base_content, pack_file) in baseline_map.items():
        if path in handled:
            continue
        handled.add(path)
        local = local_files.get(path)
        if local is None:
            continue
        if pack_file is not None:
            if not is_syncable_path(path):
                continue
            if base_hash and _local_matches_hash(local, base_hash):
                items.append(PlanItem(action=FileAction.REMOVE, path=path, reason="新版本已移除该 mod", local_hash=local.sha1, baseline_hash=base_hash))
            else:
                items.append(
                    PlanItem(
                        action=FileAction.KEEP_MODIFIED,
                        path=path,
                        reason="包内已移除该 mod，但本地文件与基线不一致，保守保留",
                        local_hash=local.sha1,
                        baseline_hash=base_hash,
                    )
                )
        else:
            # 配置类文件
            if not is_syncable_path(path):
                continue
            if base_hash and _local_matches_hash(local, base_hash):
                items.append(PlanItem(action=FileAction.REMOVE, path=path, reason="新版本已移除该配置文件", local_hash=local.sha1, baseline_hash=base_hash, from_override=True))
            else:
                items.append(PlanItem(action=FileAction.KEEP_MODIFIED, path=path, reason="包内已移除，但本地修改过，保留", local_hash=local.sha1, baseline_hash=base_hash, from_override=True))

    # 3) 本地独有文件 -> 玩家自加，保留
    for path, local in local_files.items():
        if path in handled:
            continue
        if not is_syncable_path(path):
            continue
        if should_ignore_file(path):
            continue
        items.append(
            PlanItem(
                action=FileAction.KEEP_USER,
                path=path,
                reason="玩家自加文件，保留",
                local_hash=local.sha1,
                size=local.size,
            )
        )

    # 4) 重复 mod 检测（同一 mod id 同时出现在本地自加和目标包中）
    warnings.extend(_detect_duplicate_mods(instance, target, baseline_map, local_files, items))

    # 5) 目标包中的服务端专属文件提示
    server_only = [f for f in target.files if f.side == Side.SERVER]
    if server_only:
        notes.append(f"目标包包含 {len(server_only)} 个仅服务端 mod，已跳过安装到客户端")

    # 排序，便于阅读
    order = {
        FileAction.UPDATE: 0,
        FileAction.ADD: 1,
        FileAction.MERGE: 2,
        FileAction.REMOVE: 3,
        FileAction.KEEP_MODIFIED: 4,
        FileAction.KEEP_USER: 5,
        FileAction.NOOP: 6,
    }
    items.sort(key=lambda item: (order.get(item.action, 99), item.path))

    baseline_mode = "exact" if baseline else "none"
    return Plan(
        id=plan_id,
        instance_id=instance.id,
        instance_name=instance.name,
        instance_dir=instance.game_dir,
        created_at=now_iso(),
        target_pack=target,
        baseline_pack=baseline,
        items=items,
        warnings=warnings,
        baseline_mode=baseline_mode,
        notes=notes,
    )


def _read_mod_id(jar_path: Path) -> Optional[str]:
    """从 jar 内读取 mod id（Fabric / Forge / NeoForge）。"""
    try:
        with zipfile.ZipFile(jar_path) as zf:
            names = set(zf.namelist())
            if "fabric.mod.json" in names:
                data = json.loads(zf.read("fabric.mod.json").decode("utf-8-sig"))
                if isinstance(data, dict) and data.get("id"):
                    return str(data["id"])
            for meta_name in ("META-INF/neoforge.mods.toml", "META-INF/mods.toml"):
                if meta_name in names:
                    text = zf.read(meta_name).decode("utf-8-sig", errors="replace")
                    for line in text.splitlines():
                        line = line.strip()
                        if line.startswith("modId") and "=" in line:
                            value = line.split("=", 1)[1].strip().strip('"').strip("'")
                            if value:
                                return value
            if "META-INF/MANIFEST.MF" in names:
                text = zf.read("META-INF/MANIFEST.MF").decode("utf-8-sig", errors="replace")
                for line in text.splitlines():
                    if line.lower().startswith("mod-id:"):
                        return line.split(":", 1)[1].strip()
    except (zipfile.BadZipFile, OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    return None


def _detect_duplicate_mods(
    instance: InstanceInfo,
    target: PackManifest,
    baseline_map: dict,
    local_files: dict[str, LocalFile],
    items: list[PlanItem],
) -> list[str]:
    """检测本地自加 mod 与目标包 mod 的 mod id 冲突。"""
    warnings: list[str] = []
    target_ids: dict[str, str] = {}
    for file in target.files:
        if not file.path.lower().endswith(".jar"):
            continue
        # 目标包文件尚未下载，无法读取 mod id；用文件名前缀做粗略判断
        stem = file.file_name.rsplit(".", 1)[0].lower()
        target_ids[stem] = file.path

    keep_paths = {
        item.path for item in items
        if item.action in (FileAction.KEEP_USER, FileAction.KEEP_MODIFIED)
    }
    for path, local in local_files.items():
        if not path.lower().endswith(".jar") or path not in keep_paths:
            continue
        local_id = _read_mod_id(Path(local.abs_path))
        if not local_id:
            continue
        local_id = local_id.lower()
        for stem, target_path in target_ids.items():
            if local_id in stem or stem.startswith(local_id) or local_id == stem:
                warnings.append(
                    f"本地自加 mod {path}（mod id: {local_id}）可能与目标包中的 {target_path} 重复，"
                    "同时安装可能导致游戏崩溃，请手动确认是否删除本地版本。"
                )
                break
    return warnings


def plan_to_text(plan: Plan) -> str:
    """把计划格式化为便于终端阅读的文本。"""
    lines = [
        f"升级计划 {plan.id}",
        f"实例：{plan.instance_name} ({plan.instance_dir})",
        f"目标：{plan.target_pack.name} {plan.target_pack.version} "
        f"(MC {plan.target_pack.mc_version or '?'} / {plan.target_pack.loader or '?'} {plan.target_pack.loader_version or ''})",
        "",
    ]
    summary = plan.summary()
    lines.append(
        "统计："
        + "，".join(
            f"{_action_label(action)} {count}" for action, count in summary.items()
        )
    )
    if plan.warnings:
        lines.append("")
        lines.append("注意：")
        for warning in plan.warnings:
            lines.append(f"  ! {warning}")
    lines.append("")
    for item in plan.items:
        if item.action == FileAction.NOOP:
            continue
        lines.append(f"  [{_action_label(item.action)}] {item.path}  {item.reason}")
    return "\n".join(lines)


def _action_label(action: FileAction | str) -> str:
    if isinstance(action, FileAction):
        action = action.value
    return {
        "add": "新增",
        "update": "更新",
        "remove": "删除",
        "keep_user": "保留(自加)",
        "keep_modified": "保留(已改)",
        "merge": "合并",
        "noop": "无变化",
    }.get(action, str(action))
