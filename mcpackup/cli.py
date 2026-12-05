"""
mcpackup 命令行入口。

用法示例：
    python -m mcpackup instances
    python -m mcpackup scan "我的整合包"
    python -m mcpackup update "我的整合包" --dry-run
    python -m mcpackup update "我的整合包" --yes
    python -m mcpackup web
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import axolotl, planner, resolver
from .executor import ExecutorError, apply_plan, create_backup, restore_backup
from .models import AppConfig, GitHubMod, InstanceInfo, Plan
from .pack import PackParseError
from .sources import github as github_source
from .sources.base import SourceError
from .state import StateStore
from .util import ensure_dir, human_size, print_table


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mcpackup",
        description="Minecraft 整合包客户端更新器（美西螈启动器 / 通用实例）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--data-dir", help="Axolotl 数据目录（默认为自动检测）", default=None)
    parser.add_argument("--mcpackup-home", help="mcpackup 状态目录（默认 %%APPDATA%%\\mcpackup）", default=None)
    sub = parser.add_subparsers(dest="command", help="子命令")

    # instances
    sub.add_parser("instances", help="列出 Axolotl 实例")

    # scan
    scan = sub.add_parser("scan", help="扫描实例内容")
    scan.add_argument("instance", help="实例 id / 名称 / 游戏目录路径")
    scan.add_argument("--json", action="store_true", help="输出 JSON")

    # plan
    plan = sub.add_parser("plan", help="生成升级计划（不执行）")
    _add_source_args(plan)
    plan.add_argument("instance", help="实例 id / 名称 / 游戏目录路径")
    plan.add_argument("--save", action="store_true", help="保存计划并输出计划 id")

    # update
    update = sub.add_parser("update", help="检查并应用整合包更新")
    _add_source_args(update)
    update.add_argument("instance", help="实例 id / 名称 / 游戏目录路径")
    update.add_argument("--yes", "-y", action="store_true", help="跳过确认")
    update.add_argument("--dry-run", action="store_true", help="只生成计划，不执行")
    update.add_argument("--no-update-launcher-version", dest="update_launcher_version", action="store_false", default=True, help="不自动修改 Axolotl 数据库中的实例 MC/loader 版本（默认开启）")
    update.add_argument("--no-baseline", action="store_true", help="不读取基线，强制保守模式")

    # apply
    apply = sub.add_parser("apply", help="执行已保存的计划")
    apply.add_argument("plan_id", help="计划 id")
    apply.add_argument("--yes", "-y", action="store_true", help="跳过确认")
    apply.add_argument("--no-update-launcher-version", dest="update_launcher_version", action="store_false", default=True)

    # github
    gh = sub.add_parser("github", help="管理只在 GitHub 发布的 mod")
    gh_sub = gh.add_subparsers(dest="github_command", help="GitHub 子命令")
    gh_list = gh_sub.add_parser("list", help="列出 GitHub mod")
    gh_list.add_argument("instance")
    gh_add = gh_sub.add_parser("add", help="添加 GitHub mod")
    gh_add.add_argument("instance")
    gh_add.add_argument("repo", help="owner/repo")
    gh_add.add_argument("--match", default="", help="本地文件 glob，如 mods/foo-*.jar")
    gh_add.add_argument("--asset-regex", default=r"\.jar$", help="Release 资产正则")
    gh_add.add_argument("--mc-version-regex", default="", help="从资产名/tag 提取 MC 版本的正则")
    gh_add.add_argument("--prerelease", action="store_true", help="接受预发布版本")
    gh_scan = gh_sub.add_parser("scan", help="扫描本地 jar 中记录的 GitHub 仓库")
    gh_scan.add_argument("instance")
    gh_scan.add_argument("--add", action="store_true", help="把扫描到的仓库加入配置")
    gh_scan.add_argument("--json", action="store_true", help="输出 JSON")
    gh_remove = gh_sub.add_parser("remove", help="删除 GitHub mod")
    gh_remove.add_argument("instance")
    gh_remove.add_argument("repo")
    gh_check = gh_sub.add_parser("check", help="检查 GitHub mod 更新")
    gh_check.add_argument("instance")
    gh_check.add_argument("--refresh", action="store_true")
    gh_update = gh_sub.add_parser("update", help="更新 GitHub mod")
    gh_update.add_argument("instance")
    gh_update.add_argument("--yes", "-y", action="store_true")
    gh_update.add_argument("--refresh", action="store_true")

    # backups
    backups = sub.add_parser("backups", help="列出备份")
    backups.add_argument("instance")

    # rollback
    rollback = sub.add_parser("rollback", help="回滚到指定备份")
    rollback.add_argument("instance")
    rollback.add_argument("backup_id", nargs="?", help="备份 id（默认最近一个）")
    rollback.add_argument("--yes", "-y", action="store_true")

    # backup
    backup = sub.add_parser("backup", help="手动创建备份")
    backup.add_argument("instance")
    backup.add_argument("--note", default="手动备份")

    # web
    web = sub.add_parser("web", help="启动本地网页界面")
    web.add_argument("--port", type=int, default=None, help="端口（0 表示自动选择）")
    web.add_argument("--no-open", action="store_true", help="不自动打开浏览器")

    # config
    config = sub.add_parser("config", help="查看/修改配置")
    config_sub = config.add_subparsers(dest="config_command")
    config_sub.add_parser("show", help="显示配置")
    config_set = config_sub.add_parser("set", help="修改配置")
    config_set.add_argument("key", help="配置键")
    config_set.add_argument("value", help="配置值")

    # search
    search = sub.add_parser("search", help="搜索 Modrinth / CurseForge 整合包")
    search.add_argument("query")
    search.add_argument("--source", choices=["modrinth", "curseforge"], default="modrinth")

    return parser


def _add_source_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--source", choices=["auto", "modrinth", "curseforge", "file", "url"], default="auto", help="更新源类型")
    parser.add_argument("--project", help="Modrinth slug/id 或 CurseForge 数字项目 ID")
    parser.add_argument("--file", help="本地整合包文件路径（.mrpack / .zip）")
    parser.add_argument("--url", help="整合包下载直链")
    parser.add_argument("--version-id", help="Modrinth 版本 ID（可选）")
    parser.add_argument("--file-id", help="CurseForge 文件 ID（可选）")
    parser.add_argument("--mc", dest="target_mc", help="目标 Minecraft 版本（默认沿用实例版本）")
    parser.add_argument("--loader", dest="target_loader", help="目标加载器（fabric/forge/neoforge/quilt）")
    parser.add_argument("--beta", action="store_true", help="允许 beta 版本")
    parser.add_argument("--alpha", action="store_true", help="允许 alpha 版本")


def _store(args) -> StateStore:
    return StateStore(Path(args.mcpackup_home) if getattr(args, "mcpackup_home", None) else None)


def _find_instance(args) -> InstanceInfo:
    data_dir = Path(args.data_dir) if getattr(args, "data_dir", None) else None
    identifier = args.instance
    instance = axolotl.find_instance(identifier, data_dir)
    if instance:
        return instance
    # 检查 Web 界面手动添加的目录
    store = _store(args)
    manual_path = store.root / "manual_instances.json"
    if manual_path.is_file():
        try:
            import json
            for item in json.loads(manual_path.read_text(encoding="utf-8")):
                candidate = InstanceInfo.from_dict(item)
                if candidate.id == identifier or candidate.name.lower() == identifier.lower():
                    return candidate
        except Exception:
            pass
    path = Path(identifier).expanduser()
    if path.is_dir():
        return axolotl.manual_instance(path)
    raise SystemExit(f"找不到实例：{identifier}。可以运行 `python -m mcpackup instances` 查看。")


def _resolve_pair(args, store: StateStore, instance: InstanceInfo):
    target = resolver.resolve_target(
        store,
        instance,
        source=getattr(args, "source", "auto"),
        project=getattr(args, "project", None),
        file_path=getattr(args, "file", None),
        url=getattr(args, "url", None),
        version_id=getattr(args, "version_id", None),
        file_id=getattr(args, "file_id", None),
        target_mc=getattr(args, "target_mc", None),
        target_loader=getattr(args, "target_loader", None),
        allow_beta=getattr(args, "beta", False),
        allow_alpha=getattr(args, "alpha", False),
    )
    baseline = None
    if not getattr(args, "no_baseline", False):
        baseline = resolver.resolve_baseline(store, instance)
    return target.manifest, baseline, target


def cmd_instances(args) -> int:
    data_dir = Path(args.data_dir) if args.data_dir else None
    store = _store(args)
    instances = axolotl.list_instances(data_dir)
    # 合并 Web 界面手动添加的目录
    manual_path = store.root / "manual_instances.json"
    if manual_path.is_file():
        try:
            import json
            manual_data = json.loads(manual_path.read_text(encoding="utf-8"))
            for item in manual_data:
                instance = InstanceInfo.from_dict(item)
                if all(existing.id != instance.id for existing in instances):
                    instances.append(instance)
        except Exception:
            pass
    if not instances:
        print("没有找到 Axolotl 实例。请确认启动器已安装，或使用 --data-dir 指定数据目录。")
        return 1
    rows = []
    for item in instances:
        pack = f"{item.pack_name} {item.pack_version}".strip() or "未知"
        rows.append([
            item.name,
            item.mc_version or "?",
            item.loader or "?",
            item.loader_version or "",
            pack,
            item.game_dir,
        ])
    print_table(["实例", "MC", "加载器", "加载器版本", "整合包", "目录"], rows)
    return 0


def cmd_scan(args) -> int:
    store = _store(args)
    instance = _find_instance(args)
    local_files = planner.scan_instance(instance, store.config.ignored_dirs)
    mods = [path for path in local_files if path.lower().startswith("mods/") and path.lower().endswith(".jar")]
    configs = [path for path in local_files if path.lower().startswith("config/")]
    result = {
        "instance": instance.to_dict(),
        "file_count": len(local_files),
        "mod_count": len(mods),
        "config_count": len(configs),
        "options_txt": "options.txt" in local_files,
        "mods": sorted(mods),
        "configs": sorted(configs)[:200],
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"实例：{instance.name}")
        print(f"目录：{instance.game_dir}")
        print(f"MC {instance.mc_version or '?'} / {instance.loader or '?'} {instance.loader_version or ''}")
        print(f"整合包来源：{instance.source_type or '未知'} {instance.project_id or ''} {instance.version_id or ''}")
        print(f"文件总数：{len(local_files)}，mod：{len(mods)}，config 文件：{len(configs)}")
        print()
        print("前 50 个 mod：")
        for path in sorted(mods)[:50]:
            print(f"  {path}")
    return 0


def cmd_plan(args) -> int:
    store = _store(args)
    instance = _find_instance(args)
    try:
        target, baseline, result = _resolve_pair(args, store, instance)
    except (SourceError, PackParseError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    local_files = planner.scan_instance(instance, store.config.ignored_dirs)
    plan = planner.build_plan(
        instance,
        target,
        baseline,
        local_files,
        options_keep=store.config.options_keep,
        options_force=store.config.options_force,
    )
    print(planner.plan_to_text(plan))
    if args.save:
        store.save_plan(plan)
        print(f"\n计划已保存：{plan.id}")
    return 0


def cmd_update(args) -> int:
    store = _store(args)
    instance = _find_instance(args)
    try:
        target, baseline, result = _resolve_pair(args, store, instance)
    except (SourceError, PackParseError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    local_files = planner.scan_instance(instance, store.config.ignored_dirs)
    plan = planner.build_plan(
        instance,
        target,
        baseline,
        local_files,
        options_keep=store.config.options_keep,
        options_force=store.config.options_force,
    )
    print(planner.plan_to_text(plan))
    store.save_plan(plan)
    print(f"\n计划 ID：{plan.id}")
    if args.dry_run:
        return 0
    if not args.yes:
        try:
            answer = input("\n确认执行以上更新？输入 yes 继续：").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("yes", "y"):
            print("已取消。")
            return 1
    try:
        result = apply_plan(
            plan,
            instance,
            store,
            update_launcher_version=args.update_launcher_version,
        )
    except ExecutorError as exc:
        print(f"执行失败：{exc}", file=sys.stderr)
        return 1
    print("\n更新完成。")
    print(f"备份 ID：{result['backup_id']}")
    if result.get("warnings"):
        print("提示：")
        for warning in result["warnings"]:
            print(f"  ! {warning}")
    return 0


def cmd_apply(args) -> int:
    store = _store(args)
    plan = store.load_plan(args.plan_id)
    if not plan:
        print(f"找不到计划：{args.plan_id}", file=sys.stderr)
        return 1
    instance = axolotl.find_instance(plan.instance_id)
    if not instance:
        instance = axolotl.manual_instance(Path(plan.instance_dir), name=plan.instance_name)
        instance.id = plan.instance_id
    print(planner.plan_to_text(plan))
    if not args.yes:
        try:
            answer = input("\n确认执行以上计划？输入 yes 继续：").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("yes", "y"):
            print("已取消。")
            return 1
    try:
        result = apply_plan(plan, instance, store, update_launcher_version=args.update_launcher_version)
    except ExecutorError as exc:
        print(f"执行失败：{exc}", file=sys.stderr)
        return 1
    print("执行完成。")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_github(args) -> int:
    store = _store(args)
    instance = _find_instance(args)
    mods = store.get_github_mods(instance.id)
    client = _github_client(store)

    if args.github_command == "scan":
        candidates = github_source.scan_local_jars(Path(instance.game_dir))
        # 去重，同一仓库只显示一次
        unique: dict[str, Any] = {}
        for candidate in candidates:
            unique.setdefault(candidate.repo.lower(), candidate)
        candidates = list(unique.values())
        if getattr(args, "json", False):
            print(json.dumps([item.to_dict() for item in candidates], ensure_ascii=False, indent=2))
            return 0
        if not candidates:
            print("没有在本地 jar 的元数据中找到 GitHub 仓库地址。")
            return 0
        rows = [[item.mod_name, item.jar_name, item.repo] for item in candidates]
        print_table(["Mod", "文件", "GitHub 仓库"], rows)
        if getattr(args, "add", False):
            existing = {item.repo.lower() for item in mods}
            added = 0
            for item in candidates:
                if item.repo.lower() in existing:
                    continue
                mods.append(
                    GitHubMod(
                        repo=item.repo,
                        match=f"mods/{item.jar_name}",
                        asset_regex=r"\.jar$",
                    )
                )
                existing.add(item.repo.lower())
                added += 1
            store.save_github_mods(instance.id, mods)
            print(f"已添加 {added} 个 GitHub mod。")
        return 0

    if args.github_command == "list":
        if not mods:
            print("尚未配置 GitHub mod。使用 `github add` 添加。")
            return 0
        rows = [[m.repo, m.current_tag or "(未记录)", m.match or "-", m.asset_regex] for m in mods]
        print_table(["仓库", "当前 tag", "本地匹配", "资产正则"], rows)
        return 0

    if args.github_command == "add":
        for existing in mods:
            if existing.repo.lower() == args.repo.lower():
                print(f"已存在：{args.repo}")
                return 1
        mods.append(
            GitHubMod(
                repo=args.repo,
                match=args.match,
                asset_regex=args.asset_regex,
                mc_version_regex=args.mc_version_regex,
                prerelease=args.prerelease,
            )
        )
        store.save_github_mods(instance.id, mods)
        print(f"已添加 GitHub mod：{args.repo}")
        return 0

    if args.github_command == "remove":
        remaining = [m for m in mods if m.repo.lower() != args.repo.lower()]
        if len(remaining) == len(mods):
            print(f"未找到：{args.repo}")
            return 1
        store.save_github_mods(instance.id, remaining)
        print(f"已删除：{args.repo}")
        return 0

    if args.github_command == "check":
        if not mods:
            print("尚未配置 GitHub mod。")
            return 0
        rows = []
        for mod in mods:
            try:
                info = client.check_mod(mod, target_mc=instance.mc_version, refresh=args.refresh)
                status = "有更新" if info.update_available else "已最新"
                rows.append([mod.repo, info.current_tag or "-", info.latest_tag, info.asset_name, status])
            except SourceError as exc:
                rows.append([mod.repo, mod.current_tag or "-", "错误", str(exc), "检查失败"])
        print_table(["仓库", "当前", "最新", "资产", "状态"], rows)
        return 0

    if args.github_command == "update":
        if not mods:
            print("尚未配置 GitHub mod。")
            return 0
        updates = []
        for mod in mods:
            try:
                info = client.check_mod(mod, target_mc=instance.mc_version, refresh=args.refresh)
                if info.update_available:
                    updates.append((mod, info))
            except SourceError as exc:
                print(f"检查失败 {mod.repo}：{exc}")
        if not updates:
            print("全部 GitHub mod 均为最新。")
            return 0
        rows = [[mod.repo, info.current_tag or "-", info.latest_tag, info.asset_name] for mod, info in updates]
        print_table(["仓库", "当前", "最新", "资产"], rows)
        if not args.yes:
            try:
                answer = input("\n确认更新以上 GitHub mod？输入 yes 继续：").strip().lower()
            except EOFError:
                answer = ""
            if answer not in ("yes", "y"):
                print("已取消。")
                return 1
        backup = create_backup(instance, store, note="GitHub mod 更新前备份")
        game_dir = Path(instance.game_dir)
        updated = 0
        for mod, info in updates:
            # 找到本地匹配文件
            pattern = mod.match or f"mods/*{Path(info.asset_name).stem}*.jar"
            candidates = [p for p in game_dir.glob(pattern) if p.is_file()]
            if not candidates and mod.installed_file:
                candidate = game_dir / mod.installed_file
                if candidate.is_file():
                    candidates = [candidate]
            if not candidates:
                print(f"跳过 {mod.repo}：本地没有匹配 {pattern} 的文件")
                continue
            destination = candidates[0]
            temp = destination.with_name(destination.name + ".download")
            try:
                client.download_asset(info.asset_url, temp, info.asset_size)
                os.replace(temp, destination)
                mod.current_tag = info.latest_tag
                mod.installed_file = destination.relative_to(game_dir).as_posix()
                updated += 1
                print(f"已更新 {mod.repo}：{destination.name} -> {info.asset_name}")
            except Exception as exc:  # noqa: BLE001
                print(f"更新 {mod.repo} 失败：{exc}")
                if temp.exists():
                    temp.unlink(missing_ok=True)
        store.save_github_mods(instance.id, mods)
        print(f"完成，共更新 {updated} 个 mod。备份：{backup.id}")
        return 0

    print("未知 github 子命令")
    return 1


def _github_client(store: StateStore) -> github_source.GitHubClient:
    token = store.config.github_token or os.environ.get("GITHUB_TOKEN", "")
    return github_source.GitHubClient(
        token=token,
        cache_dir=store.cache_dir / "github",
        cache_minutes=store.config.github_api_cache_minutes,
    )


def cmd_backups(args) -> int:
    store = _store(args)
    instance = _find_instance(args)
    backups = store.list_backups(instance.id)
    if not backups:
        print("暂无备份。")
        return 0
    rows = [[b.id, b.created_at, human_size(b.size), str(b.file_count), b.note] for b in backups]
    print_table(["备份 ID", "时间", "大小", "文件数", "备注"], rows)
    return 0


def cmd_backup(args) -> int:
    store = _store(args)
    instance = _find_instance(args)
    backup = create_backup(instance, store, note=args.note)
    print(f"备份完成：{backup.id}（{human_size(backup.size)}，{backup.file_count} 个文件）")
    return 0


def cmd_rollback(args) -> int:
    store = _store(args)
    instance = _find_instance(args)
    backups = store.list_backups(instance.id)
    if not backups:
        print("暂无备份。")
        return 1
    if args.backup_id:
        backup = store.get_backup(instance.id, args.backup_id)
        if not backup:
            print(f"找不到备份：{args.backup_id}")
            return 1
    else:
        backup = backups[0]
    print(f"将回滚到备份：{backup.id}（{backup.created_at}，{human_size(backup.size)}）")
    if not args.yes:
        try:
            answer = input("确认回滚？输入 yes 继续：").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("yes", "y"):
            print("已取消。")
            return 1
    try:
        result = restore_backup(instance, store, backup)
    except ExecutorError as exc:
        print(f"回滚失败：{exc}", file=sys.stderr)
        return 1
    print(f"回滚完成：恢复了 {result['restored']} 个文件（回滚前快照：{result['safety_backup_id']}）")
    return 0


def cmd_config(args) -> int:
    store = _store(args)
    if args.config_command == "show" or not args.config_command:
        print(json.dumps(store.config.to_dict(), ensure_ascii=False, indent=2))
        return 0
    if args.config_command == "set":
        key = args.key
        value = args.value
        config = store.config
        if not hasattr(config, key):
            print(f"未知配置项：{key}", file=sys.stderr)
            return 1
        current = getattr(config, key)
        if isinstance(current, bool):
            parsed = value.lower() in ("1", "true", "yes", "on")
        elif isinstance(current, int):
            parsed = int(value)
        elif isinstance(current, list):
            parsed = [item.strip() for item in value.split(",") if item.strip()]
        else:
            parsed = value
        setattr(config, key, parsed)
        store.save_config(config)
        print(f"已设置 {key} = {parsed!r}")
        return 0
    return 1


def cmd_search(args) -> int:
    store = _store(args)
    try:
        if args.source == "modrinth":
            hits = __import__("mcpackup.sources.modrinth", fromlist=["ModrinthClient"]).ModrinthClient().search_modpacks(args.query)
            rows = [[hit.get("title"), hit.get("slug"), str(hit.get("downloads") or 0), (hit.get("description") or "")[:40]] for hit in hits]
            print_table(["名称", "slug", "下载量", "简介"], rows)
        else:
            from .sources.curseforge import CurseForgeClient
            key = store.config.curseforge_api_key or os.environ.get("CURSEFORGE_API_KEY", "")
            if not key:
                print("需要 CurseForge API Key。", file=sys.stderr)
                return 1
            hits = CurseForgeClient(key).search_modpacks(args.query)
            rows = [[hit.get("name"), str(hit.get("id")), str(hit.get("downloadCount") or 0), (hit.get("summary") or "")[:40]] for hit in hits]
            print_table(["名称", "项目 ID", "下载量", "简介"], rows)
    except SourceError as exc:
        print(f"搜索失败：{exc}", file=sys.stderr)
        return 1
    return 0


def cmd_web(args) -> int:
    from .web import run_web
    return run_web(
        port=args.port,
        open_browser=not args.no_open,
        state_root=Path(args.mcpackup_home) if args.mcpackup_home else None,
        data_dir=Path(args.data_dir) if args.data_dir else None,
    )


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 1
    handlers = {
        "instances": cmd_instances,
        "scan": cmd_scan,
        "plan": cmd_plan,
        "update": cmd_update,
        "apply": cmd_apply,
        "github": cmd_github,
        "backups": cmd_backups,
        "backup": cmd_backup,
        "rollback": cmd_rollback,
        "config": cmd_config,
        "search": cmd_search,
        "web": cmd_web,
    }
    handler = handlers.get(args.command)
    if not handler:
        parser.print_help()
        return 1
    try:
        return handler(args)
    except KeyboardInterrupt:
        print("\n已中断。")
        return 130
    except Exception as exc:  # noqa: BLE001 - CLI 最外层统一错误输出
        print(f"发生错误：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
