"""
GitHub Releases 更新源。

仅支持通过 GitHub Release 资产发布的 mod；无 Release（只有 tag / Actions Artifacts）的仓库无法自动更新。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from ..models import GitHubMod
from ..util import DownloadError, HttpError, download_file, ensure_dir, read_json, write_json
from .base import SourceError

API_BASE = "https://api.github.com"

# 默认排除的资产（源码包、开发包、API 包）
DEFAULT_EXCLUDE_SUFFIXES = (
    "-sources.jar",
    "-javadoc.jar",
    "-dev.jar",
    "-api.jar",
    "-dev-preshadow.jar",
    ".pom",
    "-slim.jar",
)


@dataclass
class GitHubUpdateInfo:
    """一个 GitHub mod 的更新检查结果。"""

    repo: str
    current_tag: str
    latest_tag: str
    asset_name: str
    asset_url: str
    asset_size: int
    release_name: str
    update_available: bool
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "repo": self.repo,
            "current_tag": self.current_tag,
            "latest_tag": self.latest_tag,
            "asset_name": self.asset_name,
            "asset_url": self.asset_url,
            "asset_size": self.asset_size,
            "release_name": self.release_name,
            "update_available": self.update_available,
            "note": self.note,
        }


class GitHubClient:
    """GitHub API 客户端，带磁盘缓存。"""

    def __init__(
        self,
        token: str = "",
        cache_dir: Optional[Path] = None,
        cache_minutes: int = 30,
        timeout: float = 60.0,
    ):
        self.token = token.strip()
        self.cache_dir = ensure_dir(Path(cache_dir)) if cache_dir else None
        self.cache_minutes = cache_minutes
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _cache_path(self, repo: str) -> Optional[Path]:
        if not self.cache_dir:
            return None
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", repo.replace("/", "__"))
        return self.cache_dir / f"github-{safe}.json"

    def get_releases(self, repo: str, *, refresh: bool = False) -> list[dict[str, Any]]:
        """获取仓库的 Releases 列表（带缓存）。"""
        cache_path = self._cache_path(repo)
        if cache_path and not refresh:
            cached = read_json(cache_path, default=None)
            if isinstance(cached, dict):
                fetched = float(cached.get("fetched_at") or 0)
                if time.time() - fetched < self.cache_minutes * 60:
                    return list(cached.get("releases") or [])
        url = f"{API_BASE}/repos/{repo}/releases?per_page=30"
        try:
            import urllib.request
            import urllib.error
            req = urllib.request.Request(url)
            req.add_header("User-Agent", "mcpackup/1.0")
            for key, value in self._headers().items():
                req.add_header(key, value)
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                import json
                releases = json.loads(resp.read().decode("utf-8"))
                remaining = resp.headers.get("X-RateLimit-Remaining")
                if remaining is not None and int(remaining) <= 1:
                    # 通过自定义属性留个提示
                    self.last_rate_limit_warning = (
                        "GitHub API 剩余次数不足，请配置 GITHUB_TOKEN 以避免限流"
                    )
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise SourceError(f"GitHub 仓库不存在或没有 Release：{repo}") from exc
            if exc.code in (403, 429):
                raise SourceError(
                    f"GitHub API 限流或无权访问（{repo}）。请配置 GitHub Token 后重试。"
                ) from exc
            raise SourceError(f"GitHub API 请求失败：{repo} -> HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise SourceError(f"无法连接 GitHub API：{exc}") from exc
        if not isinstance(releases, list):
            raise SourceError(f"GitHub 返回格式异常：{repo}")
        if cache_path:
            write_json(
                cache_path,
                {"fetched_at": time.time(), "repo": repo, "releases": releases},
            )
        return releases

    @staticmethod
    def select_release(
        releases: list[dict[str, Any]], *, include_prerelease: bool = False
    ) -> Optional[dict[str, Any]]:
        """选择最新的非草稿 Release。"""
        candidates = []
        for release in releases:
            if release.get("draft"):
                continue
            if release.get("prerelease") and not include_prerelease:
                continue
            candidates.append(release)
        if not candidates:
            return None
        candidates.sort(key=lambda r: str(r.get("published_at") or r.get("created_at") or ""), reverse=True)
        return candidates[0]

    @staticmethod
    def _normalize_mc(value: str) -> str:
        return value.strip().lower().replace("mc", "").replace(" ", "")

    @staticmethod
    def pick_asset(
        release: dict[str, Any],
        asset_regex: str,
        *,
        target_mc: str = "",
        mc_regex: str = "",
    ) -> Optional[dict[str, Any]]:
        """从 Release 资产中选出唯一匹配的 jar。"""
        try:
            pattern = re.compile(asset_regex or r"\.jar$", re.IGNORECASE)
        except re.error as exc:
            raise SourceError(f"asset_regex 不是合法正则：{asset_regex} -> {exc}") from exc
        try:
            mc_pattern = re.compile(mc_regex, re.IGNORECASE) if mc_regex else None
        except re.error as exc:
            raise SourceError(f"mc_version_regex 不是合法正则：{mc_regex} -> {exc}") from exc

        tag = str(release.get("tag_name") or "")
        release_name = str(release.get("name") or "")
        matches: list[tuple[dict[str, Any], bool]] = []
        for asset in release.get("assets") or []:
            name = str(asset.get("name") or "")
            if not name or int(asset.get("size") or 0) == 0:
                continue
            if any(name.lower().endswith(suffix) for suffix in DEFAULT_EXCLUDE_SUFFIXES):
                continue
            if not pattern.search(name):
                continue
            exact_mc = False
            if mc_pattern and target_mc:
                found = ""
                for source_text in (name, tag, release_name):
                    match = mc_pattern.search(source_text)
                    if match:
                        found = match.group("mc") if "mc" in match.groupdict() else match.group(0)
                        break
                if found:
                    exact_mc = (
                        ModMCCompare.normalize(found) == ModMCCompare.normalize(target_mc)
                    )
                    if not exact_mc:
                        # 明确写了其他 MC 版本 -> 跳过
                        continue
                else:
                    # 资产没有写 MC 版本，交给用户确认；这里仍然纳入候选
                    exact_mc = False
            matches.append((asset, exact_mc))
        if not matches:
            return None
        # 优先精确匹配目标 MC 的资产
        exact = [asset for asset, is_exact in matches if is_exact]
        if exact:
            return exact[0]
        if len(matches) == 1:
            return matches[0][0]
        # 多个候选且无法区分时拒绝选择，避免装错 loader / 架构的 jar
        return None

    def check_mod(self, mod: GitHubMod, *, target_mc: str = "", refresh: bool = False) -> GitHubUpdateInfo:
        """检查一个 GitHub mod 是否有更新。"""
        releases = self.get_releases(mod.repo, refresh=refresh)
        release = self.select_release(releases, include_prerelease=mod.prerelease)
        if not release:
            raise SourceError(
                f"{mod.repo} 没有可用的 Release（可能只有 tag 或 Actions Artifacts，无法自动更新）"
            )
        asset = self.pick_asset(
            release,
            mod.asset_regex,
            target_mc=target_mc,
            mc_regex=mod.mc_version_regex,
        )
        if not asset:
            raise SourceError(
                f"{mod.repo} 的最新 Release {release.get('tag_name')} 中没有匹配的 jar（检查 asset_regex）"
            )
        latest_tag = str(release.get("tag_name") or "")
        current = mod.current_tag or ""
        return GitHubUpdateInfo(
            repo=mod.repo,
            current_tag=current,
            latest_tag=latest_tag,
            asset_name=str(asset.get("name") or ""),
            asset_url=str(asset.get("browser_download_url") or ""),
            asset_size=int(asset.get("size") or 0),
            release_name=str(release.get("name") or ""),
            update_available=(latest_tag != current),
            note="" if current else "尚未记录当前版本，首次更新将直接安装最新版",
        )

    def download_asset(self, asset_url: str, destination: Path, expected_size: int = 0) -> Path:
        """下载一个 Release 资产。"""
        try:
            download_file(asset_url, destination, timeout=300)
        except DownloadError as exc:
            raise SourceError(f"下载 GitHub Release 资产失败：{exc}") from exc
        if expected_size and destination.stat().st_size != expected_size:
            raise SourceError(
                f"下载大小不一致：{destination.name} 期望 {expected_size} 字节，实际 {destination.stat().st_size}"
            )
        return destination


class ModMCCompare:
    """MC 版本比较工具（容忍 1.21 与 1.21.1 的写法）。"""

    @staticmethod
    def normalize(value: str) -> str:
        return (
            value.strip()
            .lower()
            .replace("mc", "")
            .replace("v", "")
            .replace(" ", "")
            .strip(". _-")
        )

    @staticmethod
    def compatible(candidate: str, target: str) -> bool:
        a = ModMCCompare.normalize(candidate)
        b = ModMCCompare.normalize(target)
        if a == b:
            return True
        return a.startswith(b + ".") or b.startswith(a + ".")


# ---------------------------------------------------------------------------
# 从本地 jar 自动发现 GitHub 仓库
# ---------------------------------------------------------------------------

@dataclass
class GitHubCandidate:
    """从本地 mod jar 中发现的 GitHub 候选。"""

    repo: str
    mod_id: str
    mod_name: str
    mod_version: str
    jar_path: str
    jar_name: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "repo": self.repo,
            "mod_id": self.mod_id,
            "mod_name": self.mod_name,
            "mod_version": self.mod_version,
            "jar_path": self.jar_path,
            "jar_name": self.jar_name,
        }


GITHUB_URL_RE = re.compile(
    r"https?://(?:www\.)?github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)",
    re.IGNORECASE,
)


def _extract_repo_from_text(text: str) -> Optional[str]:
    match = GITHUB_URL_RE.search(text or "")
    if not match:
        return None
    repo = match.group(1).rstrip(".,);\"'")
    if repo.lower().endswith(".git"):
        repo = repo[:-4]
    return repo


def inspect_jar_for_github(jar_path: Path) -> Optional[GitHubCandidate]:
    """读取 jar 内 mod 元数据，寻找 GitHub 仓库地址。"""
    import json
    import zipfile

    jar_path = Path(jar_path)
    try:
        with zipfile.ZipFile(jar_path) as zf:
            names = set(zf.namelist())
            mod_id = ""
            mod_name = ""
            mod_version = ""
            texts: list[str] = []
            if "fabric.mod.json" in names:
                try:
                    data = json.loads(zf.read("fabric.mod.json").decode("utf-8-sig"))
                except Exception:
                    data = {}
                if isinstance(data, dict):
                    mod_id = str(data.get("id") or "")
                    mod_name = str(data.get("name") or "")
                    mod_version = str(data.get("version") or "")
                    for value in (data.get("contact") or {}).values():
                        if isinstance(value, str):
                            texts.append(value)
                    texts.append(str(data.get("description") or ""))
            for meta_name in ("META-INF/neoforge.mods.toml", "META-INF/mods.toml"):
                if meta_name in names:
                    try:
                        text = zf.read(meta_name).decode("utf-8-sig", errors="replace")
                        texts.append(text)
                    except Exception:
                        pass
            for name in ("META-INF/MANIFEST.MF",):
                if name in names:
                    try:
                        texts.append(zf.read(name).decode("utf-8-sig", errors="replace"))
                    except Exception:
                        pass
            repo = None
            for text in texts:
                repo = _extract_repo_from_text(text)
                if repo:
                    break
            if not repo:
                return None
            return GitHubCandidate(
                repo=repo,
                mod_id=mod_id,
                mod_name=mod_name or jar_path.stem,
                mod_version=mod_version,
                jar_path=jar_path.name,
                jar_name=jar_path.name,
            )
    except (zipfile.BadZipFile, OSError):
        return None


def scan_local_jars(game_dir: Path) -> list[GitHubCandidate]:
    """扫描实例 mods 目录，返回所有能从元数据找到 GitHub 仓库的 mod。"""
    mods_dir = Path(game_dir) / "mods"
    candidates: list[GitHubCandidate] = []
    if not mods_dir.is_dir():
        return candidates
    for jar in sorted(mods_dir.glob("*.jar")):
        candidate = inspect_jar_for_github(jar)
        if candidate:
            candidates.append(candidate)
    return candidates
