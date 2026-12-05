"""
本地 Web 服务：提供浏览器界面与 JSON API。

安全：只监听 127.0.0.1，所有 /api 请求需要启动时生成的随机 token。
"""

from __future__ import annotations

import json
import mimetypes
import os
import threading
import time
import traceback
import urllib.parse
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Optional

from . import axolotl, executor, planner, resolver
from .models import AppConfig, GitHubMod, InstanceInfo, Plan, TaskInfo
from .sources import github as github_source
from .sources.base import SourceError
from .state import StateStore
from .util import ProgressReporter, ensure_dir, human_size, now_iso
from .web_assets import render_index

MAX_BODY = 512 * 1024 * 1024  # 512MB（整合包文件上传）


class TaskManager:
    """后台任务管理器。"""

    def __init__(self):
        self.tasks: dict[str, TaskInfo] = {}
        self.lock = threading.Lock()

    def create(self, kind: str, func: Callable[[TaskInfo], Any]) -> TaskInfo:
        task = TaskInfo(
            id=uuid.uuid4().hex,
            kind=kind,
            status="pending",
            created_at=now_iso(),
            updated_at=now_iso(),
        )
        with self.lock:
            self.tasks[task.id] = task

        def runner():
            task.status = "running"
            task.updated_at = now_iso()
            try:
                result = func(task)
                task.status = "success"
                task.result = result if isinstance(result, dict) else {"result": result}
                task.progress = 1.0
            except Exception as exc:  # noqa: BLE001
                task.status = "failed"
                task.error = str(exc)
                task.message = "失败：" + str(exc)
            finally:
                task.updated_at = now_iso()

        threading.Thread(target=runner, daemon=True).start()
        return task

    def get(self, task_id: str) -> Optional[TaskInfo]:
        with self.lock:
            return self.tasks.get(task_id)


class WebApp:
    def __init__(self, store: StateStore, axolotl_data_dir: Optional[Path] = None):
        self.store = store
        self.tasks = TaskManager()
        self.token = uuid.uuid4().hex
        self.manual_instances_path = store.root / "manual_instances.json"
        self.axolotl_data_dir = axolotl_data_dir
        self._instance_locks: dict[str, threading.Lock] = {}
        self._instance_locks_guard = threading.Lock()

    def instance_lock(self, instance_id: str) -> threading.Lock:
        with self._instance_locks_guard:
            lock = self._instance_locks.get(instance_id)
            if lock is None:
                lock = threading.Lock()
                self._instance_locks[instance_id] = lock
            return lock

    # ------------------------------------------------------------------
    # 实例
    # ------------------------------------------------------------------

    def all_instances(self) -> list[InstanceInfo]:
        data_dir = self.axolotl_data_dir
        if data_dir is None and self.store.config.axolotl_data_dir:
            data_dir = Path(self.store.config.axolotl_data_dir)
        instances = axolotl.list_instances(data_dir)
        for item in self.load_manual_instances():
            if all(existing.id != item.id for existing in instances):
                instances.append(item)
        return instances

    def load_manual_instances(self) -> list[InstanceInfo]:
        data = self.store.root / "manual_instances.json"
        try:
            raw = json.loads(data.read_text(encoding="utf-8"))
            return [InstanceInfo.from_dict(item) for item in raw]
        except Exception:
            return []

    def save_manual_instances(self, instances: list[InstanceInfo]) -> None:
        self.manual_instances_path.write_text(
            json.dumps([item.to_dict() for item in instances], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def get_instance(self, instance_id: str) -> Optional[InstanceInfo]:
        for item in self.all_instances():
            if item.id == instance_id:
                return item
        return None

    # ------------------------------------------------------------------
    # 业务
    # ------------------------------------------------------------------

    def build_plan(self, payload: dict[str, Any]) -> Plan:
        instance = self.get_instance(str(payload.get("instance_id") or ""))
        if not instance:
            raise ValueError("找不到实例")
        source = payload.get("source") or {}
        source_type = str(source.get("type") or "auto")
        target = resolver.resolve_target(
            self.store,
            instance,
            source=source_type,
            project=source.get("project"),
            file_path=source.get("path"),
            url=source.get("url"),
            version_id=source.get("version_id"),
            file_id=source.get("file_id"),
            target_mc=payload.get("target_mc") or None,
            target_loader=payload.get("target_loader") or None,
            allow_beta=bool(payload.get("allow_beta")),
            allow_alpha=bool(payload.get("allow_alpha")),
        )
        baseline = None
        if not payload.get("no_baseline"):
            baseline = resolver.resolve_baseline(self.store, instance)
        local_files = planner.scan_instance(instance, self.store.config.ignored_dirs)
        plan = planner.build_plan(
            instance,
            target.manifest,
            baseline,
            local_files,
            options_keep=self.store.config.options_keep,
            options_force=self.store.config.options_force,
        )
        self.store.save_plan(plan)
        return plan

    def github_check(self, instance_id: str) -> list[dict[str, Any]]:
        instance = self.get_instance(instance_id)
        if not instance:
            raise ValueError("找不到实例")
        mods = self.store.get_github_mods(instance.id)
        client = self.github_client()
        results: list[dict[str, Any]] = []
        for mod in mods:
            try:
                info = client.check_mod(mod, target_mc=instance.mc_version)
                results.append(info.to_dict())
            except SourceError as exc:
                results.append({"repo": mod.repo, "error": str(exc), "update_available": False})
        return results

    def github_update(self, instance_id: str, progress: ProgressReporter) -> dict[str, Any]:
        instance = self.get_instance(instance_id)
        if not instance:
            raise ValueError("找不到实例")
        mods = self.store.get_github_mods(instance.id)
        client = self.github_client()
        updates = []
        for mod in mods:
            try:
                info = client.check_mod(mod, target_mc=instance.mc_version)
                if info.update_available:
                    updates.append((mod, info))
            except SourceError:
                continue
        if not updates:
            return {"updated": 0, "message": "全部已最新"}
        if axolotl.axolotl_running():
            raise RuntimeError("检测到美西螈启动器正在运行，请先关闭启动器")
        backup = executor.create_backup(instance, self.store, note="GitHub mod 更新前备份")
        game_dir = Path(instance.game_dir)
        updated = 0
        details = []
        for index, (mod, info) in enumerate(updates, start=1):
            progress.update(index / max(1, len(updates)), f"更新 {mod.repo}")
            pattern = mod.match or f"mods/*{Path(info.asset_name).stem}*.jar"
            candidates = [p for p in game_dir.glob(pattern) if p.is_file()]
            if not candidates and mod.installed_file:
                candidate = game_dir / mod.installed_file
                if candidate.is_file():
                    candidates = [candidate]
            if not candidates:
                details.append(f"{mod.repo}: 本地没有匹配文件，跳过")
                continue
            destination = candidates[0]
            temp = destination.with_name(destination.name + ".download")
            try:
                client.download_asset(info.asset_url, temp, info.asset_size)
                os.replace(temp, destination)
                mod.current_tag = info.latest_tag
                mod.installed_file = destination.relative_to(game_dir).as_posix()
                updated += 1
                details.append(f"{mod.repo}: {destination.name} -> {info.asset_name}")
            except Exception as exc:  # noqa: BLE001
                details.append(f"{mod.repo}: 失败 {exc}")
                if temp.exists():
                    temp.unlink(missing_ok=True)
        self.store.save_github_mods(instance.id, mods)
        return {"updated": updated, "backup_id": backup.id, "details": details}

    def github_client(self) -> github_source.GitHubClient:
        token = self.store.config.github_token or os.environ.get("GITHUB_TOKEN", "")
        return github_source.GitHubClient(
            token=token,
            cache_dir=self.store.cache_dir / "github",
            cache_minutes=self.store.config.github_api_cache_minutes,
        )


class ApiHandler(BaseHTTPRequestHandler):
    server_version = "mcpackup/1.0"

    @property
    def app(self) -> WebApp:
        return self.server.app  # type: ignore[attr-defined]

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # 简单记录到文件，避免刷屏
        try:
            self.app.store.append_log("web", f"{self.address_string()} {format % args}")
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 基础
    # ------------------------------------------------------------------

    def _send_json(self, data: Any, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, message: str, status: int = 400) -> None:
        self._send_json({"error": message}, status)

    def _check_host(self) -> bool:
        host = (self.headers.get("Host") or "").split(":", 1)[0].strip().lower()
        if host not in ("127.0.0.1", "localhost", "::1"):
            self._send_error_json("只允许本机访问", 403)
            return False
        return True

    def _check_token(self) -> bool:
        # 只接受请求头，避免 token 出现在 URL/日志中
        token = self.headers.get("X-MCPACKUP-TOKEN") or ""
        if token != self.app.token:
            self._send_error_json("无效的访问令牌", 403)
            return False
        return True

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return b""
        if length > MAX_BODY:
            raise ValueError("请求体过大")
        return self.rfile.read(length)

    def _read_json(self) -> dict[str, Any]:
        raw = self._read_body()
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"请求 JSON 无效: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data

    # ------------------------------------------------------------------
    # 路由
    # ------------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        try:
            if not self._check_host():
                return
            if path == "/":
                html = render_index(self.app.token).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return
            if path == "/api/health":
                self._send_json({"ok": True, "name": "mcpackup", "version": "1.0"})
                return
            if not self._check_token():
                return
            if path == "/api/instances":
                instances = []
                for item in self.app.all_instances():
                    data = item.to_dict()
                    state = self.app.store.get_instance_state(item.id)
                    data["has_baseline"] = bool(state.get("baseline"))
                    data["applied"] = state.get("applied")
                    instances.append(data)
                self._send_json({"instances": instances})
                return
            if path == "/api/backups":
                instance_id = query.get("instance_id", [""])[0]
                backups = [item.to_dict() for item in self.app.store.list_backups(instance_id)]
                self._send_json({"backups": backups})
                return
            if path == "/api/github":
                instance_id = query.get("instance_id", [""])[0]
                mods = [item.to_dict() for item in self.app.store.get_github_mods(instance_id)]
                self._send_json({"mods": mods})
                return
            if path == "/api/github/scan":
                instance_id = query.get("instance_id", [""])[0]
                instance = self.app.get_instance(instance_id)
                if not instance:
                    self._send_error_json("实例不存在", 404)
                    return
                candidates = github_source.scan_local_jars(Path(instance.game_dir))
                seen: set[str] = set()
                results = []
                for item in candidates:
                    if item.repo.lower() in seen:
                        continue
                    seen.add(item.repo.lower())
                    results.append(item.to_dict())
                self._send_json({"candidates": results})
                return
            if path == "/api/settings":
                cfg = self.app.store.config
                data = cfg.to_dict()
                data["curseforge_api_key_masked"] = _mask(cfg.curseforge_api_key)
                data["github_token_masked"] = _mask(cfg.github_token)
                data.pop("curseforge_api_key", None)
                data.pop("github_token", None)
                self._send_json(data)
                return
            if path.startswith("/api/tasks/"):
                task_id = path.rsplit("/", 1)[-1]
                task = self.app.tasks.get(task_id)
                if not task:
                    self._send_error_json("任务不存在", 404)
                    return
                self._send_json(task.to_dict())
                return
            if path.startswith("/api/plans/"):
                plan_id = path.rsplit("/", 1)[-1]
                plan = self.app.store.load_plan(plan_id)
                if not plan:
                    self._send_error_json("计划不存在", 404)
                    return
                self._send_json(plan.to_dict())
                return
            if path == "/api/plans":
                instance_id = query.get("instance_id", [None])[0]
                self._send_json({"plans": self.app.store.list_plans(instance_id)})
                return
            if path == "/api/search":
                keyword = query.get("query", [""])[0]
                source = query.get("source", ["modrinth"])[0]
                if source == "curseforge":
                    from .sources.curseforge import CurseForgeClient
                    key = self.app.store.config.curseforge_api_key
                    if not key:
                        self._send_error_json("未配置 CurseForge API Key", 400)
                        return
                    hits = CurseForgeClient(key).search_modpacks(keyword)
                    results = [{"name": h.get("name"), "id": str(h.get("id")), "downloads": h.get("downloadCount"), "description": h.get("summary")} for h in hits]
                else:
                    from .sources.modrinth import ModrinthClient
                    hits = ModrinthClient().search_modpacks(keyword)
                    results = [{"name": h.get("title"), "id": h.get("slug"), "downloads": h.get("downloads"), "description": h.get("description")} for h in hits]
                self._send_json({"results": results})
                return
            self._send_error_json("未知接口", 404)
        except Exception as exc:  # noqa: BLE001
            self._send_error_json(str(exc), 500)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        try:
            if not self._check_host():
                return
            if not self._check_token():
                return
            if path == "/api/instances/add":
                payload = self._read_json()
                game_dir = Path(str(payload.get("path") or "")).expanduser()
                if not game_dir.is_dir():
                    self._send_error_json("目录不存在", 400)
                    return
                instance = axolotl.manual_instance(game_dir)
                manual = self.app.load_manual_instances()
                for existing in manual:
                    try:
                        if Path(existing.game_dir).resolve() == game_dir.resolve():
                            self._send_json({"instance": existing.to_dict(), "deduplicated": True})
                            return
                    except OSError:
                        continue
                manual.append(instance)
                self.app.save_manual_instances(manual)
                self._send_json({"instance": instance.to_dict()})
                return
            if path == "/api/plan":
                payload = self._read_json()
                plan = self.app.build_plan(payload)
                self._send_json(plan.to_dict())
                return
            if path == "/api/apply":
                payload = self._read_json()
                plan = self.app.store.load_plan(str(payload.get("plan_id") or ""))
                if not plan:
                    self._send_error_json("计划不存在", 404)
                    return
                instance = self.app.get_instance(plan.instance_id)
                if not instance:
                    self._send_error_json("计划不属于当前可操作的实例", 403)
                    return
                try:
                    if Path(instance.game_dir).resolve() != Path(plan.instance_dir).resolve():
                        self._send_error_json("计划目录与实例目录不一致", 403)
                        return
                except OSError:
                    self._send_error_json("无法校验计划目录", 400)
                    return
                update_launcher = bool(payload.get("update_launcher_version", True))
                lock = self.app.instance_lock(instance.id)
                if not lock.acquire(blocking=False):
                    self._send_error_json("该实例已有任务正在执行，请稍候", 409)
                    return

                def run(task: TaskInfo) -> dict[str, Any]:
                    try:
                        progress = ProgressReporter(lambda value, message: _update_task(task, value, message))
                        return executor.apply_plan(
                            plan,
                            instance,
                            self.app.store,
                            progress=progress,
                            update_launcher_version=update_launcher,
                        )
                    finally:
                        lock.release()

                task = self.app.tasks.create("apply", run)
                self._send_json({"task_id": task.id})
                return
            if path == "/api/backup":
                payload = self._read_json()
                instance = self.app.get_instance(str(payload.get("instance_id") or ""))
                if not instance:
                    self._send_error_json("实例不存在", 404)
                    return
                try:
                    backup = executor.create_backup(instance, self.app.store, note=str(payload.get("note") or "手动备份"))
                except executor.ExecutorError as exc:
                    self._send_error_json(str(exc), 409)
                    return
                self._send_json({"backup": backup.to_dict()})
                return
            if path == "/api/rollback":
                payload = self._read_json()
                instance = self.app.get_instance(str(payload.get("instance_id") or ""))
                if not instance:
                    self._send_error_json("实例不存在", 404)
                    return
                backup = self.app.store.get_backup(instance.id, str(payload.get("backup_id") or ""))
                if not backup:
                    self._send_error_json("备份不存在", 404)
                    return

                lock = self.app.instance_lock(instance.id)
                if not lock.acquire(blocking=False):
                    self._send_error_json("该实例已有任务正在执行，请稍候", 409)
                    return

                def run(task: TaskInfo) -> dict[str, Any]:
                    try:
                        progress = ProgressReporter(lambda value, message: _update_task(task, value, message))
                        return executor.restore_backup(instance, self.app.store, backup, progress=progress)
                    finally:
                        lock.release()

                task = self.app.tasks.create("rollback", run)
                self._send_json({"task_id": task.id})
                return
            if path == "/api/github/add":
                payload = self._read_json()
                instance = self.app.get_instance(str(payload.get("instance_id") or ""))
                if not instance:
                    self._send_error_json("实例不存在", 404)
                    return
                mods = self.app.store.get_github_mods(instance.id)
                repo = str(payload.get("repo") or "").strip()
                if not repo:
                    self._send_error_json("仓库不能为空", 400)
                    return
                if any(item.repo.lower() == repo.lower() for item in mods):
                    self._send_error_json("该仓库已存在", 400)
                    return
                mods.append(
                    GitHubMod(
                        repo=repo,
                        match=str(payload.get("match") or ""),
                        asset_regex=str(payload.get("asset_regex") or r"\.jar$"),
                        mc_version_regex=str(payload.get("mc_version_regex") or ""),
                        prerelease=bool(payload.get("prerelease")),
                    )
                )
                self.app.store.save_github_mods(instance.id, mods)
                self._send_json({"ok": True})
                return
            if path == "/api/github/remove":
                payload = self._read_json()
                instance = self.app.get_instance(str(payload.get("instance_id") or ""))
                if not instance:
                    self._send_error_json("实例不存在", 404)
                    return
                repo = str(payload.get("repo") or "")
                mods = [item for item in self.app.store.get_github_mods(instance.id) if item.repo.lower() != repo.lower()]
                self.app.store.save_github_mods(instance.id, mods)
                self._send_json({"ok": True})
                return
            if path == "/api/github/check":
                payload = self._read_json()
                results = self.app.github_check(str(payload.get("instance_id") or ""))
                self._send_json({"results": results})
                return
            if path == "/api/github/update":
                payload = self._read_json()
                instance_id = str(payload.get("instance_id") or "")

                instance_obj = self.app.get_instance(instance_id)
                if not instance_obj:
                    self._send_error_json("实例不存在", 404)
                    return
                lock = self.app.instance_lock(instance_id)
                if not lock.acquire(blocking=False):
                    self._send_error_json("该实例已有任务正在执行，请稍候", 409)
                    return

                def run(task: TaskInfo) -> dict[str, Any]:
                    try:
                        progress = ProgressReporter(lambda value, message: _update_task(task, value, message))
                        return self.app.github_update(instance_id, progress)
                    finally:
                        lock.release()

                task = self.app.tasks.create("github", run)
                self._send_json({"task_id": task.id})
                return
            if path == "/api/settings":
                payload = self._read_json()
                cfg = self.app.store.config
                if "curseforge_api_key" in payload:
                    value = str(payload["curseforge_api_key"])
                    if value and not value.startswith("****"):
                        cfg.curseforge_api_key = value
                if "github_token" in payload:
                    value = str(payload["github_token"])
                    if value and not value.startswith("****"):
                        cfg.github_token = value
                for key in ("options_keep", "options_force"):
                    if key in payload and isinstance(payload[key], list):
                        setattr(cfg, key, [str(item) for item in payload[key]])
                if "download_concurrency" in payload:
                    cfg.download_concurrency = max(1, min(16, int(payload["download_concurrency"])))
                if "keep_backups" in payload:
                    cfg.keep_backups = max(1, min(100, int(payload["keep_backups"])))
                self.app.store.save_config(cfg)
                self._send_json({"ok": True})
                return
            if path == "/api/upload":
                filename = query.get("filename", ["pack.mrpack"])[0]
                safe_name = os.path.basename(filename)
                target = self.app.store.cache_pack_path(safe_name)
                raw = self._read_body()
                if not raw:
                    self._send_error_json("空文件", 400)
                    return
                ensure_dir(target.parent)
                target.write_bytes(raw)
                self._send_json({"path": str(target), "size": len(raw)})
                return
            self._send_error_json("未知接口", 404)
        except Exception as exc:  # noqa: BLE001
            self._send_error_json(str(exc), 500)


def _update_task(task: TaskInfo, progress: float, message: str) -> None:
    task.progress = progress
    task.message = message
    task.updated_at = now_iso()


def _mask(secret: str) -> str:
    if not secret:
        return ""
    if len(secret) <= 8:
        return "****"
    return "****" + secret[-4:]


def run_web(port: Optional[int] = None, open_browser: bool = True, state_root: Optional[Path] = None, data_dir: Optional[Path] = None) -> int:
    store = StateStore(state_root)
    app = WebApp(store, axolotl_data_dir=data_dir)
    port = port if port is not None else (store.config.web_port or 8765)
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), ApiHandler)
    except OSError:
        # 指定端口被占用时回退到系统分配的随机端口（0）
        server = ThreadingHTTPServer(("127.0.0.1", 0), ApiHandler)
    server.app = app  # type: ignore[attr-defined]
    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/"
    print("=" * 60)
    print("  mcpackup 整合包更新器已启动")
    print(f"  请在浏览器打开：{url}")
    print("  按 Ctrl+C 停止服务")
    print("=" * 60)
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止。")
    finally:
        server.server_close()
    return 0
