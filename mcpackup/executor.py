"""
执行引擎：备份、下载、应用升级计划、回滚。

所有写操作都是「先备份，再临时文件，最后原子替换」。
"""

from __future__ import annotations

import os
import shutil
import tempfile
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Optional

from . import axolotl
from .merger import MergeStatus, merge_file
from .models import (
    BackupInfo,
    FileAction,
    InstanceInfo,
    PackManifest,
    Plan,
    PlanItem,
)
from .pack import load_pack
from .state import StateStore
from .util import (
    ProgressReporter,
    axolotl_running,
    download_file,
    ensure_dir,
    hash_bytes,
    hash_file,
    human_size,
    now_iso,
    read_json,
    safe_join,
    write_json,
    timestamp_slug,
    write_bytes_atomic,
)

# 备份与还原的受管路径（相对实例目录）
MANAGED_DIRS = [
    "mods",
    "config",
    "defaultconfigs",
    "kubejs",
    "scripts",
    "resourcepacks",
    "shaderpacks",
    "datapacks",
]
MANAGED_ROOT_FILES = [
    "options.txt",
    "optionsof.txt",
    "servers.dat",
]


class ExecutorError(Exception):
    """执行失败。"""


# ---------------------------------------------------------------------------
# 备份
# ---------------------------------------------------------------------------

def _collect_backup_files(instance: InstanceInfo, extra_paths: Optional[list[str]] = None) -> list[Path]:
    """收集需要备份的文件：标准受管目录 + 计划涉及的额外路径。"""
    game_dir = Path(instance.game_dir)
    files: list[Path] = []
    seen: set[Path] = set()

    def add(path: Path) -> None:
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        if resolved in seen or not path.is_file() or path.is_symlink():
            return
        seen.add(resolved)
        files.append(path)

    for dir_name in MANAGED_DIRS:
        directory = game_dir / dir_name
        if not directory.is_dir():
            continue
        for path in directory.rglob("*"):
            if path.is_file() and not path.is_symlink():
                add(path)
    for name in MANAGED_ROOT_FILES:
        path = game_dir / name
        if path.is_file():
            add(path)
    for relative in extra_paths or []:
        try:
            path = safe_join(game_dir, relative)
        except ValueError:
            continue
        if path.is_file():
            add(path)
    return files


def create_backup(
    instance: InstanceInfo,
    store: StateStore,
    *,
    note: str = "",
    progress: Optional[ProgressReporter] = None,
    extra_paths: Optional[list[str]] = None,
    prune: bool = True,
) -> BackupInfo:
    """备份实例文件、Axolotl 数据库与 mcpackup 状态。"""
    if instance.db_path and axolotl_running():
        raise ExecutorError("检测到美西螈启动器正在运行，请先关闭启动器再备份/操作数据库")
    backup_id, backup_dir = store.new_backup_dir(instance.id)
    files = _collect_backup_files(instance, extra_paths)
    game_dir = Path(instance.game_dir)
    zip_path = backup_dir / "files.zip"
    expected_paths: set[str] = set()
    for relative in extra_paths or []:
        if relative and not relative.startswith("/") and ".." not in Path(relative).parts:
            expected_paths.add(relative.replace("\\", "/"))
    total = len(files)
    if progress:
        progress.update(0.05, f"正在备份 {total} 个文件...")
    written = 0
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for index, path in enumerate(files, start=1):
            try:
                rel = path.relative_to(game_dir).as_posix()
                zf.write(path, rel)
                expected_paths.add(rel)
                written += 1
            except (OSError, ValueError):
                continue
            if progress and total:
                progress.update(0.05 + 0.22 * index / total, f"备份中 {index}/{total}")

    db_included = False
    db_source_path = ""
    if instance.db_path:
        source_db = Path(instance.db_path)
        if source_db.is_file():
            db_dir = ensure_dir(backup_dir / "db")
            try:
                shutil.copy2(source_db, db_dir / source_db.name)
                for suffix in ("-wal", "-shm"):
                    sibling = Path(str(source_db) + suffix)
                    if sibling.is_file():
                        shutil.copy2(sibling, db_dir / (source_db.name + suffix))
                db_included = True
                db_source_path = str(source_db)
            except OSError:
                db_included = False

    state_included = False
    try:
        state_data = store.get_instance_state(instance.id)
        if state_data:
            write_json(backup_dir / "state.json", state_data)
            state_included = True
    except Exception:
        state_included = False

    size = zip_path.stat().st_size if zip_path.exists() else 0
    backup = BackupInfo(
        id=backup_id,
        instance_id=instance.id,
        created_at=now_iso(),
        path=str(zip_path),
        size=size,
        file_count=written,
        note=note,
        paths=sorted(expected_paths),
        db_included=db_included,
        state_included=state_included,
        db_source_path=db_source_path,
    )
    store.save_backup_meta(backup)
    if prune:
        try:
            store.prune_backups(instance.id, store.config.keep_backups, exclude_id=backup.id)
        except Exception:
            pass
    if progress:
        progress.update(0.3, f"备份完成：{len(files)} 个文件，{human_size(size)}")
    return backup


def _restore_database(instance: InstanceInfo, backup: BackupInfo, backup_dir: Path) -> None:
    """从备份目录恢复 Axolotl 数据库（含 WAL/SHM）。"""
    if not backup.db_included:
        return
    db_dir = backup_dir / "db"
    if not db_dir.is_dir():
        return
    target_path = Path(instance.db_path or backup.db_source_path or "")
    if not str(target_path):
        return
    source_name = Path(backup.db_source_path).name if backup.db_source_path else target_path.name
    main_backup = db_dir / source_name
    if main_backup.is_file():
        ensure_dir(target_path.parent)
        shutil.copy2(main_backup, target_path)
    for suffix in ("-wal", "-shm"):
        source = db_dir / (source_name + suffix)
        target = Path(str(target_path) + suffix)
        if source.is_file():
            shutil.copy2(source, target)
        elif target.exists():
            try:
                target.unlink()
            except OSError:
                pass


def restore_backup(
    instance: InstanceInfo,
    store: StateStore,
    backup: BackupInfo,
    *,
    progress: Optional[ProgressReporter] = None,
) -> dict[str, Any]:
    """从备份恢复实例（文件 + 数据库 + 本地状态）。会先对当前状态再做一次备份。"""
    if axolotl_running():
        raise ExecutorError("检测到美西螈启动器正在运行，请先关闭启动器再回滚")
    game_dir = Path(instance.game_dir)
    zip_path = Path(backup.path)
    backup_dir = zip_path.parent
    if not zip_path.is_file():
        raise ExecutorError(f"备份文件不存在：{zip_path}")
    if progress:
        progress.update(0.02, "正在创建回滚前快照...")
    # 安全快照不得触发 prune，否则可能把用户正在回滚的旧备份删掉
    safety = create_backup(
        instance,
        store,
        note=f"回滚前自动备份（目标：{backup.id}）",
        progress=None,
        prune=False,
    )
    if progress:
        progress.update(0.2, "正在清理受管目录...")
    with zipfile.ZipFile(zip_path) as zf:
        names = [name for name in zf.namelist() if not name.endswith("/") and name]
        name_set = set(names)
        # 只清理“备份中实际出现”的受管目录；额外路径只按文件精确删除
        managed_top_dirs = {
            dir_name for dir_name in MANAGED_DIRS
            if any(name == dir_name or name.startswith(dir_name + "/") for name in names)
        }
        for dir_name in managed_top_dirs:
            directory = game_dir / dir_name
            if directory.is_dir():
                shutil.rmtree(directory, ignore_errors=True)
        for name in names:
            if "/" in name:
                continue
            if name in MANAGED_ROOT_FILES:
                path = game_dir / name
                if path.is_file():
                    try:
                        path.unlink()
                    except OSError:
                        pass
        # 升级过程中新增、但备份中不存在的文件要删掉（防止残留）
        for relative in (backup.paths or []):
            if relative in name_set:
                continue
            try:
                target = safe_join(game_dir, relative)
            except ValueError:
                continue
            if target.is_file():
                try:
                    target.unlink()
                except OSError:
                    pass
        if progress:
            progress.update(0.4, "正在恢复文件...")
        for index, name in enumerate(names, start=1):
            try:
                target = safe_join(game_dir, name)
            except ValueError:
                continue
            ensure_dir(target.parent)
            with zf.open(name) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            if progress and names:
                progress.update(0.4 + 0.5 * index / len(names), f"恢复 {index}/{len(names)}")

    _restore_database(instance, backup, backup_dir)
    # 恢复本地 baseline / applied 状态
    state_file = backup_dir / "state.json"
    if state_file.is_file():
        try:
            state_data = read_json(state_file, default=None)
            if isinstance(state_data, dict):
                store.save_instance_state(instance.id, state_data)
        except Exception:
            pass
    if progress:
        progress.update(1.0, "回滚完成")
    return {
        "restored": len(names),
        "backup_id": backup.id,
        "safety_backup_id": safety.id,
        "db_restored": backup.db_included,
        "state_restored": backup.state_included,
    }


# ---------------------------------------------------------------------------
# 应用计划
# ---------------------------------------------------------------------------

def _ensure_manifest_overrides(manifest: PackManifest, store: StateStore) -> PackManifest:
    """如果清单没有 overrides 内容（来自保存的计划），从归档重新加载。"""
    if manifest.overrides:
        return manifest
    if manifest.archive_path and Path(manifest.archive_path).is_file():
        try:
            client = None
            if manifest.provider == "curseforge":
                from .sources.curseforge import CurseForgeClient
                api_key = store.config.curseforge_api_key or os.environ.get("CURSEFORGE_API_KEY", "")
                if api_key:
                    client = CurseForgeClient(api_key)
            loaded = load_pack(Path(manifest.archive_path), client)
            manifest.overrides = loaded.overrides
            if not manifest.files:
                manifest.files = loaded.files
        except Exception:
            pass
    return manifest


def _download_plan_items(
    plan: Plan,
    store: StateStore,
    progress: ProgressReporter,
    concurrency: int,
) -> dict[str, Path]:
    """下载所有 ADD/UPDATE 项到临时目录，返回 path -> 临时文件。"""
    items = [
        item for item in plan.items
        if item.action in (FileAction.ADD, FileAction.UPDATE) and not item.from_override
    ]
    results: dict[str, Path] = {}
    if not items:
        return results
    staging = Path(tempfile.mkdtemp(prefix="mcpackup-download-"))

    def download_one(item: PlanItem) -> tuple[str, Path]:
        if not item.download_url:
            raise ExecutorError(f"{item.path} 没有可用的下载地址")
        filename = Path(item.file_name or item.path.rsplit("/", 1)[-1]).name
        # 每个计划项使用独立子目录，彻底避免同名文件并发覆盖
        item_dir = ensure_dir(staging / uuid.uuid4().hex)
        target = item_dir / filename
        expected = item.target_hash
        if expected:
            if len(expected) == 128:
                algorithm = "sha512"
            elif len(expected) == 64:
                algorithm = "sha256"
            else:
                algorithm = "sha1"
        else:
            algorithm = "sha1"
        download_file(
            item.download_url,
            target,
            expected_hash=expected,
            hash_algorithm=algorithm,
            timeout=600,
        )
        return item.path, target

    done = 0
    errors: list[str] = []
    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        futures = {pool.submit(download_one, item): item for item in items}
        for future in as_completed(futures):
            item = futures[future]
            try:
                path, temp_path = future.result()
                results[path] = temp_path
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{item.path}: {exc}")
            done += 1
            progress.update(0.3 + 0.45 * done / max(1, len(items)), f"下载 {done}/{len(items)}")
    if errors:
        shutil.rmtree(staging, ignore_errors=True)
        raise ExecutorError("部分文件下载失败：\n" + "\n".join(errors))
    return results


def _apply_item(
    item: PlanItem,
    plan: Plan,
    target_manifest: PackManifest,
    baseline_manifest: Optional[PackManifest],
    game_dir: Path,
    downloaded: dict[str, Path],
    options_keep: list[str],
    options_force: list[str],
) -> Optional[str]:
    """应用单个计划项，返回最终文件的 sha1（删除返回 None）。"""
    destination = safe_join(game_dir, item.path)
    if item.action in (FileAction.ADD, FileAction.UPDATE):
        if item.from_override:
            content = target_manifest.overrides.get(item.path)
            if content is None:
                raise ExecutorError(f"目标包缺少覆盖文件内容：{item.path}")
            ensure_dir(destination.parent)
            write_bytes_atomic(destination, content)
            return hash_bytes(content)
        temp_path = downloaded.get(item.path)
        if not temp_path or not temp_path.is_file():
            raise ExecutorError(f"缺少已下载文件：{item.path}")
        ensure_dir(destination.parent)
        os.replace(temp_path, destination)
        return hash_file(destination, "sha1")

    if item.action == FileAction.MERGE:
        target_content = target_manifest.overrides.get(item.path)
        if target_content is None:
            raise ExecutorError(f"目标包缺少需要合并的文件内容：{item.path}")
        baseline_content = None
        if baseline_manifest:
            baseline_content = baseline_manifest.overrides.get(item.path)
        local_content = destination.read_bytes() if destination.is_file() else None
        outcome = merge_file(
            item.path,
            baseline_content,
            target_content,
            local_content,
            options_keep=options_keep,
            options_force=options_force,
        )
        if outcome.status in (MergeStatus.MERGED, MergeStatus.WRITE_TARGET) and outcome.content is not None:
            ensure_dir(destination.parent)
            write_bytes_atomic(destination, outcome.content)
            return hash_bytes(outcome.content)
        return hash_file(destination, "sha1") if destination.is_file() else None

    if item.action == FileAction.REMOVE:
        if destination.is_file():
            destination.unlink()
        return None

    # KEEP_* / NOOP
    return hash_file(destination, "sha1") if destination.is_file() else None


def apply_plan(
    plan: Plan,
    instance: InstanceInfo,
    store: StateStore,
    *,
    progress: Optional[ProgressReporter] = None,
    update_launcher_version: bool = False,
    auto_rollback: bool = True,
) -> dict[str, Any]:
    """执行升级计划。"""
    progress = progress or ProgressReporter()
    game_dir = Path(instance.game_dir)
    if not game_dir.is_dir():
        raise ExecutorError(f"实例目录不存在：{game_dir}")
    if axolotl_running():
        raise ExecutorError("检测到美西螈启动器正在运行，请先关闭启动器再执行更新")

    target_manifest = _ensure_manifest_overrides(plan.target_pack, store)
    baseline_manifest = plan.baseline_pack
    if baseline_manifest:
        baseline_manifest = _ensure_manifest_overrides(baseline_manifest, store)

    config = store.config
    progress.update(0.01, "准备执行升级...")
    plan_paths = [
        item.path for item in plan.items
        if item.action in (FileAction.ADD, FileAction.UPDATE, FileAction.MERGE, FileAction.REMOVE)
    ]
    backup = create_backup(
        instance,
        store,
        note=f"应用升级计划 {plan.id}",
        progress=progress,
        extra_paths=plan_paths,
    )
    version_result: dict[str, Any] = {"updated": False, "warnings": []}
    db_backup_path: Optional[str] = None
    downloaded: dict[str, Path] = {}

    try:
        # 先切换启动器记录的 MC/loader 版本（如果要求），失败则直接中止，避免文件已换但版本没换
        can_switch_version = bool(
            target_manifest.mc_version
            and (target_manifest.loader or instance.loader)
        )
        version_changed = bool(
            (target_manifest.mc_version and target_manifest.mc_version != instance.mc_version)
            or (target_manifest.loader and target_manifest.loader != instance.loader)
            or (
                target_manifest.loader_version
                and target_manifest.loader_version != instance.loader_version
            )
        )
        if update_launcher_version and instance.db_path and can_switch_version:
            version_result = axolotl.update_instance_version(
                Path(instance.db_path),
                instance.id,
                target_manifest.mc_version or instance.mc_version,
                target_manifest.loader or instance.loader,
                target_manifest.loader_version or instance.loader_version,
                modrinth_version_id=target_manifest.version_id
                if target_manifest.provider == "modrinth"
                else None,
            )
            db_backup_path = version_result.get("backup") or None
            if not version_result.get("updated"):
                if version_result.get("skipped"):
                    if version_changed:
                        raise ExecutorError(
                            "目标整合包要求切换 MC/加载器版本，但无法自动更新启动器数据库："
                            + "；".join(version_result.get("warnings") or ["未知原因"])
                            + "。请手动在启动器中切换实例版本，或使用 --no-update-launcher-version 仅更新文件。"
                        )
                    version_result["warnings"].append("已跳过启动器实例版本切换")
                else:
                    raise ExecutorError(
                        "切换实例 MC/loader 版本失败："
                        + "；".join(version_result.get("warnings") or ["未知原因"])
                    )
        elif update_launcher_version and instance.db_path and not can_switch_version:
            if version_changed:
                raise ExecutorError(
                    "目标整合包与当前实例的 MC/加载器版本不同，但目标包未声明完整版本信息，"
                    "无法自动切换启动器实例版本。请手动切换，或使用 --no-update-launcher-version 仅更新文件。"
                )
            version_result["warnings"].append(
                "目标整合包没有声明完整的 MC/加载器版本，已跳过启动器实例版本切换"
            )

        downloaded = _download_plan_items(plan, store, progress, config.download_concurrency)
        progress.update(0.78, "正在写入文件...")

        applied_files: dict[str, Optional[str]] = {}
        actionable = [
            item for item in plan.items
            if item.action in (FileAction.ADD, FileAction.UPDATE, FileAction.MERGE, FileAction.REMOVE)
        ]
        for index, item in enumerate(actionable, start=1):
            applied_files[item.path] = _apply_item(
                item,
                plan,
                target_manifest,
                baseline_manifest,
                game_dir,
                downloaded,
                list(config.options_keep),
                list(config.options_force),
            )
            progress.update(0.78 + 0.17 * index / max(1, len(actionable)), f"写入 {index}/{len(actionable)}")

        # 保留项也记录当前 hash，作为新的基线文件清单
        for item in plan.items:
            if item.action in (FileAction.KEEP_USER, FileAction.KEEP_MODIFIED, FileAction.NOOP):
                destination = safe_join(game_dir, item.path)
                if destination.is_file():
                    applied_files[item.path] = hash_file(destination, "sha1")

        # 更新本地状态：目标包成为新的基线
        state = store.get_instance_state(instance.id)
        state["game_dir"] = str(game_dir)
        state["baseline"] = {
            "source_type": target_manifest.source_type,
            "project_id": target_manifest.project_id,
            "version_id": target_manifest.version_id,
            "archive_path": target_manifest.archive_path,
            "name": target_manifest.name,
            "version": target_manifest.version,
            "mc_version": target_manifest.mc_version,
            "loader": target_manifest.loader,
            "loader_version": target_manifest.loader_version,
        }
        state["applied"] = {
            "pack_name": target_manifest.name,
            "pack_version": target_manifest.version,
            "mc_version": target_manifest.mc_version,
            "loader": target_manifest.loader,
            "loader_version": target_manifest.loader_version,
            "applied_at": now_iso(),
            "files": {path: digest for path, digest in applied_files.items() if digest},
        }
        store.save_instance_state(instance.id, state)

        # 清理下载临时目录
        try:
            if downloaded:
                staging_dir = next(iter(downloaded.values())).parent
                shutil.rmtree(staging_dir, ignore_errors=True)
        except Exception:
            pass
        progress.update(1.0, "升级完成")
        summary = plan.summary()
        return {
            "success": True,
            "plan_id": plan.id,
            "instance_id": instance.id,
            "backup_id": backup.id,
            "summary": summary,
            "warnings": plan.warnings + list(version_result.get("warnings") or []),
            "launcher_version_updated": bool(version_result.get("updated")),
            "applied_at": now_iso(),
        }
    except Exception as exc:
        if downloaded:
            try:
                shutil.rmtree(next(iter(downloaded.values())).parent, ignore_errors=True)
            except Exception:
                pass
        if auto_rollback:
            progress.update(0.9, "执行失败，正在自动回滚...")
            try:
                restore_backup(instance, store, backup, progress=None)
                if db_backup_path and Path(db_backup_path).is_file() and instance.db_path:
                    shutil.copy2(db_backup_path, instance.db_path)
                    for suffix in ("-wal", "-shm"):
                        source_extra = Path(str(db_backup_path) + suffix)
                        target_extra = Path(str(instance.db_path) + suffix)
                        if source_extra.is_file():
                            shutil.copy2(source_extra, target_extra)
                        elif target_extra.exists():
                            try:
                                target_extra.unlink()
                            except OSError:
                                pass
            except Exception as rollback_exc:  # noqa: BLE001
                raise ExecutorError(
                    f"执行失败且自动回滚也失败：{exc}；回滚错误：{rollback_exc}。"
                    f"请手动使用备份 {backup.id} 恢复。"
                ) from exc
        raise ExecutorError(f"执行升级失败：{exc}") from exc


# ---------------------------------------------------------------------------
# 本地包应用辅助
# ---------------------------------------------------------------------------

def apply_local_pack(
    instance: InstanceInfo,
    target_manifest: PackManifest,
    baseline_manifest: Optional[PackManifest],
    store: StateStore,
    *,
    progress: Optional[ProgressReporter] = None,
    update_launcher_version: bool = False,
) -> dict[str, Any]:
    """一次性完成「生成计划 + 执行」的便捷入口。"""
    from .planner import build_plan, scan_instance

    config = store.config
    local_files = scan_instance(instance, config.ignored_dirs)
    plan = build_plan(
        instance,
        target_manifest,
        baseline_manifest,
        local_files,
        options_keep=config.options_keep,
        options_force=config.options_force,
    )
    store.save_plan(plan)
    return apply_plan(
        plan,
        instance,
        store,
        progress=progress,
        update_launcher_version=update_launcher_version,
    )
