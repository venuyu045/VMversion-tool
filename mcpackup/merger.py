"""
配置/游戏设置的三方合并引擎。

核心思想：
- baseline：原始整合包中的文件（玩家未修改时应该等于它）
- target：新版整合包中的文件
- local：玩家实例当前文件

规则见 docs/02-设计方案.md。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from .models import MergeStatus
from .util import hash_bytes


@dataclass
class MergeOutcome:
    """合并结果。"""

    status: MergeStatus
    content: Optional[bytes] = None
    note: str = ""
    kind: str = "file"


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def merge_file(
    path: str,
    baseline: Optional[bytes],
    target: Optional[bytes],
    local: Optional[bytes],
    *,
    options_keep: Optional[list[str]] = None,
    options_force: Optional[list[str]] = None,
) -> MergeOutcome:
    """对单个文件执行三方合并。"""
    kind = detect_merge_kind(path)
    if target is None:
        # 目标包没有这个文件
        if baseline is None:
            if local is None:
                return MergeOutcome(MergeStatus.NOOP, kind=kind)
            return MergeOutcome(MergeStatus.KEEP_LOCAL, local, "玩家自加文件", kind)
        if local is None:
            return MergeOutcome(MergeStatus.NOOP, kind=kind)
        if hash_bytes(local) == hash_bytes(baseline):
            return MergeOutcome(MergeStatus.DELETE, kind=kind)
        return MergeOutcome(
            MergeStatus.KEEP_LOCAL, local, "包已移除该文件，但本地内容被修改过，保留", kind
        )

    if baseline is None:
        # 没有基线：保守处理
        if local is None:
            return MergeOutcome(MergeStatus.WRITE_TARGET, target, "新增文件", kind)
        if hash_bytes(local) == hash_bytes(target):
            return MergeOutcome(MergeStatus.NOOP, kind=kind)
        return MergeOutcome(
            MergeStatus.KEEP_LOCAL,
            local,
            "无法判断本地文件是否被修改（缺少基线），保守保留本地",
            kind,
        )

    local_hash = hash_bytes(local) if local is not None else None
    baseline_hash = hash_bytes(baseline)
    target_hash = hash_bytes(target)

    if local is None:
        if target_hash == baseline_hash:
            # 包内没变，但本地缺失 -> 补回
            return MergeOutcome(MergeStatus.WRITE_TARGET, target, "本地缺失，补回包内文件", kind)
        return MergeOutcome(MergeStatus.WRITE_TARGET, target, "本地缺失，写入目标版本", kind)

    if local_hash == target_hash:
        return MergeOutcome(MergeStatus.NOOP, kind=kind)

    if local_hash == baseline_hash:
        # 玩家没改过，直接采用目标
        return MergeOutcome(MergeStatus.WRITE_TARGET, target, "采用新版本", kind)

    # 玩家改过
    if target_hash == baseline_hash:
        return MergeOutcome(MergeStatus.KEEP_LOCAL, local, "包内文件未变，保留玩家修改", kind)

    # 双方都改了 -> 尝试键级合并
    if kind == "options":
        merged, note = merge_options_text(baseline, target, local, options_keep or [], options_force or [])
        return MergeOutcome(MergeStatus.MERGED, merged, note, kind)
    if kind == "properties":
        merged, note = merge_properties_text(baseline, target, local)
        return MergeOutcome(MergeStatus.MERGED, merged, note, kind)
    if kind == "json":
        merged, note = merge_json_bytes(baseline, target, local)
        if merged is not None:
            return MergeOutcome(MergeStatus.MERGED, merged, note, kind)
        return MergeOutcome(MergeStatus.KEEP_LOCAL, local, "JSON 解析失败，保留本地", kind)

    return MergeOutcome(
        MergeStatus.KEEP_LOCAL,
        local,
        "双方都修改过且无法自动合并，保留本地",
        kind,
    )


def detect_merge_kind(path: str) -> str:
    """根据文件名判断可合并类型。"""
    lower = path.replace("\\", "/").lower()
    name = lower.rsplit("/", 1)[-1]
    if name == "options.txt" or name == "optionsof.txt":
        return "options"
    if name.endswith(".properties"):
        return "properties"
    if name.endswith(".json") or name.endswith(".json5"):
        return "json"
    return "file"


# ---------------------------------------------------------------------------
# options.txt
# ---------------------------------------------------------------------------

def _decode_text(data: bytes) -> tuple[str, str]:
    """解码文本，返回 (文本, 编码)。优先 UTF-8 BOM，其次 UTF-8、GBK，最后 Latin-1。"""
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig"), "utf-8-sig"
    for encoding in ("utf-8", "gbk", "latin-1"):
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace"), "utf-8"


def _encode_text(text: str, encoding: str) -> bytes:
    """按原编码写回；编码无法表示新字符时退回 UTF-8，绝不使用替换字符破坏内容。"""
    if encoding == "utf-8-sig":
        return text.encode("utf-8-sig")
    try:
        return text.encode(encoding)
    except UnicodeEncodeError:
        return text.encode("utf-8")


def parse_options_text(data: bytes) -> tuple[list[tuple[str, str]], str]:
    """解析 options.txt，返回 [(key, value)] 和编码。"""
    text, encoding = _decode_text(data)
    pairs: list[tuple[str, str]] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        if ":" not in line:
            pairs.append((line, ""))
            continue
        key, _, value = line.partition(":")
        pairs.append((key, value))
    return pairs, encoding


def merge_options_text(
    baseline: bytes,
    target: bytes,
    local: bytes,
    keep_keys: list[str],
    force_keys: list[str],
) -> tuple[bytes, str]:
    """options.txt 的键级三方合并。"""
    base_pairs, _ = parse_options_text(baseline)
    target_pairs, target_encoding = parse_options_text(target)
    local_pairs, local_encoding = parse_options_text(local)
    base = _pairs_to_dict(base_pairs)
    target_map = _pairs_to_dict(target_pairs)
    local_map = _pairs_to_dict(local_pairs)
    keep = set(keep_keys)
    force = set(force_keys)

    merged: dict[str, str] = {}
    order: list[str] = []
    # 以目标顺序为基准
    for key, _ in target_pairs:
        if key not in order:
            order.append(key)
    for key, _ in local_pairs:
        if key not in order:
            order.append(key)

    changed_keys: list[str] = []
    for key in order:
        local_value = local_map.get(key)
        base_value = base.get(key)
        target_value = target_map.get(key)

        if key in force:
            if target_value is not None:
                merged[key] = target_value
                changed_keys.append(key)
            continue
        if key in keep:
            if local_value is not None:
                merged[key] = local_value
            elif target_value is not None:
                merged[key] = target_value
            continue

        if local_value is None:
            # 基线存在、本地缺失 = 玩家主动删除该 key，尊重删除，不再从目标加回
            if base_value is not None:
                continue
            if target_value is not None:
                merged[key] = target_value
                if base_value != target_value:
                    changed_keys.append(key)
            continue

        if base_value is None:
            # 本地有、基线没有：玩家新增的键，保留
            merged[key] = local_value
            continue

        if local_value != base_value:
            # 玩家改过，保留
            merged[key] = local_value
            continue

        # 玩家没改：采用目标；目标没有则删除
        if target_value is not None:
            merged[key] = target_value
            if target_value != base_value:
                changed_keys.append(key)
        # else: 删除

    lines = [f"{key}:{merged[key]}" for key in order if key in merged]
    result_text = "\n".join(lines) + ("\n" if lines else "")
    note = "已按 key 合并 options.txt"
    if changed_keys:
        note += f"（采纳包内变更 {len(changed_keys)} 项）"
    encoding = local_encoding or target_encoding
    return _encode_text(result_text, encoding), note


def _pairs_to_dict(pairs: list[tuple[str, str]]) -> dict[str, str]:
    result: dict[str, str] = {}
    for key, value in pairs:
        result[key] = value
    return result


# ---------------------------------------------------------------------------
# .properties
# ---------------------------------------------------------------------------

def parse_properties_text(data: bytes) -> tuple[list[tuple[str, str]], str]:
    text, encoding = _decode_text(data)
    pairs: list[tuple[str, str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("!"):
            continue
        if "=" in line:
            key, _, value = line.partition("=")
        elif ":" in line:
            key, _, value = line.partition(":")
        else:
            continue
        pairs.append((key.strip(), value.strip()))
    return pairs, encoding


def merge_properties_text(baseline: bytes, target: bytes, local: bytes) -> tuple[bytes, str]:
    """properties 的键级三方合并。"""
    base_pairs, _ = parse_properties_text(baseline)
    target_pairs, target_encoding = parse_properties_text(target)
    local_pairs, local_encoding = parse_properties_text(local)
    base = _pairs_to_dict(base_pairs)
    target_map = _pairs_to_dict(target_pairs)
    local_map = _pairs_to_dict(local_pairs)

    order: list[str] = []
    for key, _ in target_pairs:
        if key not in order:
            order.append(key)
    for key, _ in local_pairs:
        if key not in order:
            order.append(key)

    merged: dict[str, str] = {}
    for key in order:
        local_value = local_map.get(key)
        base_value = base.get(key)
        target_value = target_map.get(key)
        if local_value is None:
            if base_value is not None:
                continue
            if target_value is not None:
                merged[key] = target_value
            continue
        if base_value is None or local_value != base_value:
            merged[key] = local_value
            continue
        if target_value is not None:
            merged[key] = target_value

    lines = [f"{key}={merged[key]}" for key in order if key in merged]
    result_text = "\n".join(lines) + ("\n" if lines else "")
    return _encode_text(result_text, local_encoding or target_encoding), "已按 key 合并 properties"


# ---------------------------------------------------------------------------
# JSON
# ---------------------------------------------------------------------------

def _json_equal(a: Any, b: Any) -> bool:
    return json.dumps(a, ensure_ascii=False, sort_keys=True) == json.dumps(
        b, ensure_ascii=False, sort_keys=True
    )


def merge_json_value(baseline: Any, target: Any, local: Any, path: str = "") -> tuple[Any, list[str]]:
    """递归三方合并 JSON 值，返回 (合并结果, 变更说明列表)。"""
    changes: list[str] = []

    if isinstance(baseline, dict) and isinstance(target, dict) and isinstance(local, dict):
        result: dict[str, Any] = {}
        keys: list[str] = []
        for key in list(target.keys()) + list(local.keys()) + list(baseline.keys()):
            if key not in keys:
                keys.append(key)
        for key in keys:
            has_base = key in baseline
            has_target = key in target
            has_local = key in local
            base_v = baseline.get(key)
            target_v = target.get(key)
            local_v = local.get(key)
            child_path = f"{path}.{key}" if path else key

            if not has_local:
                if has_target:
                    result[key] = target_v
                    if not has_base or not _json_equal(base_v, target_v):
                        changes.append(f"新增 {child_path}")
                continue
            if not has_base:
                # 本地独有，保留
                result[key] = local_v
                continue
            if (
                isinstance(base_v, dict)
                and isinstance(target_v, dict)
                and isinstance(local_v, dict)
            ):
                # 三层都是对象：递归合并，逐 key 判断
                merged_value, sub_changes = merge_json_value(base_v, target_v, local_v, child_path)
                result[key] = merged_value
                changes.extend(sub_changes)
                continue
            if not _json_equal(local_v, base_v):
                # 玩家改过
                result[key] = local_v
                continue
            if has_target:
                merged_value, sub_changes = merge_json_value(base_v, target_v, local_v, child_path)
                result[key] = merged_value
                changes.extend(sub_changes)
                if not _json_equal(target_v, base_v):
                    changes.append(f"更新 {child_path}")
            # 目标删除且本地未改 -> 丢弃
        return result, changes

    if _json_equal(local, baseline):
        return target, changes
    if _json_equal(target, baseline):
        return local, changes
    # 双方都改且不是 dict：保留本地
    return local, changes


def merge_json_bytes(
    baseline: bytes, target: bytes, local: bytes
) -> tuple[Optional[bytes], str]:
    try:
        base_obj = json.loads(_decode_text(baseline)[0])
        target_obj = json.loads(_decode_text(target)[0])
        local_obj = json.loads(_decode_text(local)[0])
    except (json.JSONDecodeError, ValueError):
        return None, "JSON 解析失败"
    merged, changes = merge_json_value(base_obj, target_obj, local_obj)
    text = json.dumps(merged, ensure_ascii=False, indent=2) + "\n"
    note = "已递归合并 JSON"
    if changes:
        note += f"（{len(changes)} 项变更）"
    return text.encode("utf-8"), note


# ---------------------------------------------------------------------------
# 文件类型判断（用于同步范围）
# ---------------------------------------------------------------------------

CONFIG_DIR_NAMES = {
    "config",
    "defaultconfigs",
    "kubejs",
    "scripts",
    "datapacks",
    "resourcepacks",
    "shaderpacks",
    "mods",
}

CONFIG_ROOT_FILES = {
    "options.txt",
    "optionsof.txt",
    "servers.dat",
    "usercache.json",
    "usernamecache.json",
    "realms_persistence.json",
}


def is_syncable_path(path: str) -> bool:
    """判断一个相对路径是否属于整合包同步范围。"""
    normalized = path.replace("\\", "/").lstrip("/")
    if not normalized:
        return False
    if any(part == ".." for part in normalized.split("/")):
        return False
    first = normalized.split("/", 1)[0].lower()
    if first in CONFIG_DIR_NAMES:
        return True
    if "/" not in normalized and normalized.lower() in {x.lower() for x in CONFIG_ROOT_FILES}:
        return True
    return False


def should_ignore_file(path: str) -> bool:
    """快速排除明显不应同步的文件。"""
    lower = path.replace("\\", "/").lower()
    parts = lower.split("/")
    if any(part in {"saves", "screenshots", "logs", "crash-reports", ".git", ".mcpackup"} for part in parts):
        return True
    name = parts[-1]
    if name.endswith((".disabled", ".old", ".bak", ".tmp")):
        return True
    if name in {".ds_store", "thumbs.db", "desktop.ini"}:
        return True
    return False
