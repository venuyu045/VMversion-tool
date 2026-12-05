"""
通用工具：哈希、HTTP、路径、文件操作、日志。

只使用 Python 标准库，确保零第三方依赖。
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

APP_NAME = "mcpackup"
USER_AGENT = "mcpackup/1.0 (+https://github.com/local/mcpackup)"


# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------

def is_windows() -> bool:
    return os.name == "nt"


def app_state_dir() -> Path:
    """获取工具自身的状态目录。"""
    override = os.environ.get("MCPACKUP_HOME")
    if override:
        return Path(override).expanduser().resolve()
    if is_windows():
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / APP_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    return Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / APP_NAME


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def safe_join(base: Path, relative: str) -> Path:
    """安全拼接相对路径，拒绝绝对路径和目录穿越。"""
    if not relative:
        raise ValueError("路径不能为空")
    normalized = relative.replace("\\", "/")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        raise ValueError(f"不允许绝对路径: {relative}")
    parts = [p for p in normalized.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise ValueError(f"不允许目录穿越: {relative}")
    target = base.joinpath(*parts)
    # 再次校验，防止符号链接逃逸
    resolved_base = base.resolve()
    resolved_target = target.resolve() if target.exists() else target.parent.resolve() / target.name
    if resolved_base != resolved_target and resolved_base not in resolved_target.parents:
        raise ValueError(f"路径越界: {relative}")
    return target


def relative_path(base: Path, path: Path) -> str:
    """返回相对路径（统一使用 / 分隔）。"""
    return path.relative_to(base).as_posix()


def iter_files(root: Path, ignore_dirs: Iterable[str] = ()) -> Iterable[Path]:
    """遍历目录中的文件，跳过忽略目录和符号链接。"""
    ignored = {x.lower().strip("/\\") for x in ignore_dirs}
    for dirpath, dirnames, filenames in os.walk(root):
        # 原地过滤目录，避免进入
        dirnames[:] = [
            d for d in dirnames
            if d.lower() not in ignored
            and not d.startswith(".mcpackup")
            and not os.path.islink(os.path.join(dirpath, d))
        ]
        for filename in filenames:
            full = Path(dirpath) / filename
            if full.is_symlink():
                continue
            yield full


# ---------------------------------------------------------------------------
# 哈希
# ---------------------------------------------------------------------------

def hash_bytes(data: bytes, algorithm: str = "sha1") -> str:
    h = hashlib.new(algorithm)
    h.update(data)
    return h.hexdigest()


def hash_file(path: Path, algorithm: str = "sha1", chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.new(algorithm)
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def hash_file_multi(path: Path, algorithms: Iterable[str] = ("sha1", "sha256", "sha512")) -> dict[str, str]:
    """一次读取同时计算多个哈希。"""
    hashers = {name: hashlib.new(name) for name in algorithms}
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            for h in hashers.values():
                h.update(chunk)
    return {name: h.hexdigest() for name, h in hashers.items()}


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

class HttpError(Exception):
    def __init__(self, status: int, url: str, message: str = ""):
        self.status = status
        self.url = url
        super().__init__(f"HTTP {status} ({url}) {message}".strip())


class DownloadError(Exception):
    pass


def http_request(
    url: str,
    *,
    method: str = "GET",
    headers: Optional[dict[str, str]] = None,
    data: Optional[bytes] = None,
    timeout: float = 60.0,
    retries: int = 3,
    retry_delay: float = 1.5,
) -> bytes:
    """发起 HTTP 请求，带重试与指数退避。"""
    last_error: Optional[Exception] = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("User-Agent", USER_AGENT)
        if headers:
            for key, value in headers.items():
                req.add_header(key, value)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="replace")[:500]
            except Exception:
                pass
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(retry_delay * (2 ** attempt))
                last_error = exc
                continue
            raise HttpError(exc.code, url, body) from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(retry_delay * (2 ** attempt))
                continue
            raise DownloadError(f"网络请求失败: {url} -> {exc}") from exc
    raise DownloadError(f"网络请求失败: {url} -> {last_error}")


def http_json(
    url: str,
    *,
    headers: Optional[dict[str, str]] = None,
    method: str = "GET",
    data: Optional[Any] = None,
    timeout: float = 60.0,
    retries: int = 3,
) -> Any:
    """请求 JSON 接口。"""
    body = None
    all_headers = {"Accept": "application/json"}
    if headers:
        all_headers.update(headers)
    if data is not None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        all_headers["Content-Type"] = "application/json"
    raw = http_request(url, method=method, headers=all_headers, data=body, timeout=timeout, retries=retries)
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DownloadError(f"接口返回的不是合法 JSON: {url}") from exc


def download_file(
    url: str,
    destination: Path,
    *,
    expected_hash: Optional[str] = None,
    hash_algorithm: str = "sha1",
    timeout: float = 300.0,
    retries: int = 3,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> Path:
    """下载文件到指定路径，支持进度回调与哈希校验。"""
    destination = Path(destination)
    ensure_dir(destination.parent)
    last_error: Optional[Exception] = None
    for attempt in range(retries + 1):
        tmp = destination.with_name(
            destination.name + f".part{os.getpid()}-{uuid.uuid4().hex[:8]}"
        )
        try:
            req = urllib.request.Request(url)
            req.add_header("User-Agent", USER_AGENT)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                total = int(resp.headers.get("Content-Length") or 0)
                received = 0
                with tmp.open("wb") as fh:
                    while True:
                        chunk = resp.read(1024 * 256)
                        if not chunk:
                            break
                        fh.write(chunk)
                        received += len(chunk)
                        if progress_callback:
                            progress_callback(received, total)
            if expected_hash:
                actual = hash_file(tmp, hash_algorithm)
                if actual.lower() != expected_hash.lower():
                    raise DownloadError(
                        f"哈希校验失败: {destination.name} 期望 {expected_hash}，实际 {actual}"
                    )
            os.replace(tmp, destination)
            return destination
        except Exception as exc:  # noqa: BLE001 - 需要把各种网络错误统一重试
            last_error = exc
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
            if attempt < retries:
                time.sleep(1.5 * (2 ** attempt))
                continue
    raise DownloadError(f"下载失败: {url} -> {last_error}")


# ---------------------------------------------------------------------------
# 文件 / JSON / 临时目录
# ---------------------------------------------------------------------------

def read_json(path: Path, default: Any = None) -> Any:
    try:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON 文件损坏: {path}: {exc}") from exc


def write_json(path: Path, data: Any, *, atomic: bool = True) -> None:
    ensure_dir(path.parent)
    if atomic:
        fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
                fh.write("\n")
            os.replace(tmp_name, path)
        finally:
            if os.path.exists(tmp_name):
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
    else:
        with path.open("w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")


def write_bytes_atomic(path: Path, content: bytes) -> None:
    """原子写入字节内容。"""
    ensure_dir(path.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(content)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def read_zip_text(zf: zipfile.ZipFile, name: str) -> Optional[str]:
    try:
        return zf.read(name).decode("utf-8-sig")
    except KeyError:
        return None


def copy_tree(src: Path, dst: Path) -> None:
    ensure_dir(dst)
    for item in src.iterdir():
        target = dst / item.name
        if item.is_dir():
            shutil.copytree(item, target, dirs_exist_ok=True)
        else:
            shutil.copy2(item, target)


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{size} B"


# ---------------------------------------------------------------------------
# 进程 / 平台
# ---------------------------------------------------------------------------

def is_process_running(names: Iterable[str]) -> bool:
    """粗略判断指定进程是否在运行（跨平台，尽力而为）。"""
    lowered = [n.lower() for n in names]
    try:
        if is_windows():
            import subprocess
            output = subprocess.check_output(
                ["tasklist", "/FO", "CSV", "/NH"],
                stderr=subprocess.DEVNULL,
                timeout=10,
                text=True,
                encoding="gbk",
                errors="ignore",
            )
            for line in output.splitlines():
                first = line.split(",", 1)[0].strip('"').lower()
                if any(name in first for name in lowered):
                    return True
        else:
            import subprocess
            output = subprocess.check_output(["ps", "-eo", "comm"], stderr=subprocess.DEVNULL, timeout=10, text=True)
            for line in output.splitlines():
                command = line.strip().lower()
                if any(name in command for name in lowered):
                    return True
    except Exception:
        return False
    return False


def axolotl_running() -> bool:
    return is_process_running(["axolotl"])


class ProgressReporter:
    """简单的进度记录器，供 CLI / Web 共用。"""

    def __init__(self, callback: Optional[Callable[[float, str], None]] = None):
        self.callback = callback
        self._lock = threading.Lock()
        self.value = 0.0
        self.message = ""

    def update(self, progress: float, message: str = "") -> None:
        with self._lock:
            self.value = max(0.0, min(1.0, progress))
            if message:
                self.message = message
        if self.callback:
            try:
                self.callback(self.value, self.message)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# 文本表格（CLI 输出）
# ---------------------------------------------------------------------------

def print_table(headers: list[str], rows: list[list[str]], max_widths: Optional[list[int]] = None) -> None:
    """打印简单的等宽表格，兼容中文宽度。"""
    def display_width(text: str) -> int:
        width = 0
        for char in str(text):
            width += 2 if _is_wide(char) else 1
        return width

    def pad(text: str, width: int) -> str:
        text = str(text)
        return text + " " * max(0, width - display_width(text))

    widths = []
    for index, header in enumerate(headers):
        values = [header] + [str(row[index]) if index < len(row) else "" for row in rows]
        width = max(display_width(v) for v in values)
        if max_widths and index < len(max_widths):
            width = min(width, max_widths[index])
        widths.append(width)

    line = "+" + "+".join("-" * (w + 2) for w in widths) + "+"
    print(line)
    print("| " + " | ".join(pad(h, widths[i]) for i, h in enumerate(headers)) + " |")
    print(line)
    for row in rows:
        cells = []
        for i, value in enumerate(row):
            text = str(value)
            if display_width(text) > widths[i]:
                # 简单截断
                truncated = ""
                current = 0
                for char in text:
                    char_width = 2 if _is_wide(char) else 1
                    if current + char_width > widths[i] - 3:
                        break
                    truncated += char
                    current += char_width
                text = truncated + "..."
            cells.append(pad(text, widths[i]))
        print("| " + " | ".join(cells) + " |")
    print(line)


def _is_wide(char: str) -> bool:
    code = ord(char)
    return (
        0x1100 <= code <= 0x115F
        or 0x2E80 <= code <= 0xA4CF
        or 0xAC00 <= code <= 0xD7A3
        or 0xF900 <= code <= 0xFAFF
        or 0xFE30 <= code <= 0xFE4F
        or 0xFF00 <= code <= 0xFF60
        or 0xFFE0 <= code <= 0xFFE6
        or 0x1F300 <= code <= 0x1FAFF
    )


def timestamp_slug() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def platform_label() -> str:
    return {
        "Windows": "Windows",
        "Darwin": "macOS",
        "Linux": "Linux",
    }.get(platform.system(), platform.system())
