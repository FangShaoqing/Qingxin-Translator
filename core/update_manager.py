"""
Qingxin Translator - Update Manager
更新下载与安装管理

流程：
1. download_update(): 校验来源域名（GitHub Release 白名单）+ 下载 + SHA-256 校验，
   通过后记录到已验证清单
2. install_update(now=True): 立即安装——启动安装程序（静默）+ 退出应用
3. install_update(now=False): 稍后安装——写待安装标志，退出应用时静默执行

安全约束：只接受 https GitHub Release 资产地址；重定向只允许 GitHub 下载域名；
缺少或错误的 SHA-256 校验值一律拒绝，且只有校验通过的安装包可被执行。
"""

import hashlib
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

from app.constants import DATA_DIR
from core.logger import log

# 更新包目录（用户数据目录下，可写）
UPDATE_DIR = DATA_DIR / "updates"
PENDING_FILE = DATA_DIR / "pending_install.json"
VERIFIED_FILE = DATA_DIR / "verified_updates.json"

# 仓库与下载地址白名单
UPDATE_REPO = "FangShaoqing/Qingxin-Translator"
RELEASE_DOWNLOAD_PREFIX = f"/{UPDATE_REPO}/releases/download/"
ALLOWED_REDIRECT_HOSTS = {
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}
MAX_REDIRECTS = 5

# Inno Setup 静默安装参数（覆盖原程序：安装脚本内置 taskkill 结束旧进程）
SILENT_ARGS = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/NOCANCEL"]

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class UpdateChecksumError(ValueError):
    """下载包 SHA-256 校验失败（不重试）"""


class UpdateCancelledError(Exception):
    """用户取消了更新下载"""


def _emit_progress(on_progress, payload: dict) -> None:
    if on_progress is None:
        return
    try:
        on_progress(payload)
    except Exception as e:
        log.debug(f"Update progress callback failed: {e}")


def _ensure_dirs():
    """确保更新目录存在"""
    try:
        UPDATE_DIR.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        log.warning(f"Create update dir failed: {e}")


def is_allowed_download_url(url: str, initial: bool = True) -> bool:
    """校验下载/重定向地址是否在白名单内。

    - 必须是 https 且默认端口（无端口或 443）
    - initial=True：必须是本仓库 GitHub Release 资产下载地址
      https://github.com/<repo>/releases/download/...
    - initial=False（重定向目标）：只允许 GitHub 及其中转下载域名
    """
    try:
        parsed = urlparse(str(url))
        if parsed.scheme != "https":
            return False
        if parsed.port not in (None, 443):
            return False
        host = (parsed.hostname or "").lower()
        if initial:
            return host == "github.com" and parsed.path.startswith(RELEASE_DOWNLOAD_PREFIX)
        return host in ALLOWED_REDIRECT_HOSTS
    except Exception:
        return False


def normalize_sha256(value: str) -> str:
    """规范化 SHA-256（小写十六进制）；无效则返回空串"""
    v = (value or "").strip().lower()
    return v if _SHA256_RE.match(v) else ""


def parse_checksum_text(text: str, filename: str) -> str:
    """从 SHA256SUMS.txt / *.sha256 文本中解析指定文件的 SHA-256。

    支持：
    - `<hash>  <filename>` / `<hash> *<filename>`（sha256sum 格式，可多行）
    - 仅单个裸 hash（对应 `<filename>.sha256` 文件）
    找不到或存在多个裸 hash 歧义时返回空串。
    """
    bare_hashes = []
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) >= 2:
            h = normalize_sha256(parts[0])
            name = parts[-1].lstrip("*")
            if h and (name == filename or Path(name).name == filename):
                return h
        elif len(parts) == 1:
            h = normalize_sha256(parts[0])
            if h:
                bare_hashes.append(h)
    if len(bare_hashes) == 1:
        return bare_hashes[0]
    return ""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_verified_manifest() -> dict:
    try:
        if VERIFIED_FILE.exists():
            data = json.loads(VERIFIED_FILE.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except Exception:
        pass
    return {}


def _save_verified_manifest(manifest: dict) -> None:
    try:
        _ensure_dirs()
        VERIFIED_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = VERIFIED_FILE.with_name(VERIFIED_FILE.name + ".tmp")
        tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, VERIFIED_FILE)
    except Exception as e:
        log.warning(f"Save verified manifest failed: {e}")


def _record_verified(path: Path, sha256: str, version: str = "") -> None:
    manifest = _load_verified_manifest()
    manifest[Path(path).name] = {
        "sha256": sha256,
        "version": version,
        "verified_at": int(time.time()),
    }
    _save_verified_manifest(manifest)


def verify_installer(installer_path: str) -> bool:
    """校验安装包：必须位于 UPDATE_DIR、命名合法、在已验证清单中且 SHA-256 匹配。"""
    try:
        p = Path(installer_path).resolve()
        upd = UPDATE_DIR.resolve()
        if p.parent != upd:
            return False
        if not p.is_file():
            return False
        if not p.name.startswith("QingxinTranslator-Setup-") or p.suffix.lower() != ".exe":
            return False
        rec = _load_verified_manifest().get(p.name)
        if not isinstance(rec, dict):
            return False
        expected = normalize_sha256(rec.get("sha256", ""))
        if len(expected) != 64:
            return False
        return _sha256_file(p) == expected
    except Exception:
        return False


_UPDATE_CLIENT = None
_UPDATE_CLIENT_KEY = None
_UPDATE_CLIENT_LOCK = threading.Lock()


def _get_update_client(proxy=None, timeout: float = 10.0):
    """复用更新检查 HTTP 客户端（按 proxy/timeout 缓存，减少重复 TLS 连接）。"""
    global _UPDATE_CLIENT, _UPDATE_CLIENT_KEY
    import httpx

    key = (proxy, float(timeout))
    with _UPDATE_CLIENT_LOCK:
        if (_UPDATE_CLIENT is None or _UPDATE_CLIENT.is_closed
                or _UPDATE_CLIENT_KEY != key):
            if _UPDATE_CLIENT is not None and not _UPDATE_CLIENT.is_closed:
                try:
                    _UPDATE_CLIENT.close()
                except Exception:
                    pass
            _UPDATE_CLIENT = httpx.Client(timeout=timeout, proxy=proxy)
            _UPDATE_CLIENT_KEY = key
        return _UPDATE_CLIENT


def close_update_http_client() -> None:
    """关闭复用的更新检查 HTTP 客户端（退出应用时调用）。"""
    global _UPDATE_CLIENT, _UPDATE_CLIENT_KEY
    with _UPDATE_CLIENT_LOCK:
        if _UPDATE_CLIENT is not None and not _UPDATE_CLIENT.is_closed:
            try:
                _UPDATE_CLIENT.close()
            except Exception:
                pass
        _UPDATE_CLIENT = None
        _UPDATE_CLIENT_KEY = None


def fetch_latest_release(repo: str = UPDATE_REPO, proxy=None, timeout: float = 10.0) -> dict:
    """从 GitHub Releases API 获取最新 release 信息（适配器方法，供 UpdateService 调用）。"""
    client = _get_update_client(proxy=proxy, timeout=timeout)
    resp = client.get(
        f"https://api.github.com/repos/{repo}/releases/latest",
        headers={"Accept": "application/vnd.github.v3+json"},
    )
    resp.raise_for_status()
    data = resp.json()
    return data if isinstance(data, dict) else {}


def fetch_checksum_text(url: str, proxy=None, timeout: float = 10.0) -> str:
    """下载并校验来源后的校验文件文本（仅允许 GitHub 域名，大小上限 1MB）"""
    if not is_allowed_download_url(url, initial=True):
        raise ValueError("校验文件地址不在 GitHub Release 白名单内")

    current = url
    client = _get_update_client(proxy=proxy, timeout=timeout)
    for _ in range(MAX_REDIRECTS + 1):
        resp = client.get(current, follow_redirects=False)
        if resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("location", "")
            if not location:
                raise IOError("checksum redirect without location")
            current = urljoin(current, location)
            if not is_allowed_download_url(current, initial=False):
                raise ValueError("校验文件重定向目标不在白名单内")
            continue
        resp.raise_for_status()
        if len(resp.content) > 1024 * 1024:
            raise ValueError("校验文件过大")
        return resp.text
    raise IOError("too many redirects while fetching checksum")


def _stream_download_once(httpx_mod, url: str, proxy, use_env: bool,
                          timeout_s: float, tmp: Path, min_speed: int,
                          on_progress=None, cancel_event=None) -> int:
    """带重定向白名单校验的单次流式下载；返回字节数。"""
    current = url
    total = 0
    downloaded = 0
    for redirect_count in range(MAX_REDIRECTS + 1):
        if cancel_event is not None and cancel_event.is_set():
            raise UpdateCancelledError("已取消下载更新")
        if not is_allowed_download_url(current, initial=(redirect_count == 0)):
            raise ValueError("更新下载地址不在白名单内")
        with httpx_mod.stream(
                "GET", current, timeout=timeout_s,
                proxy=proxy, trust_env=use_env,
                follow_redirects=False) as resp:
            if resp.status_code in (301, 302, 303, 307, 308):
                location = resp.headers.get("location", "")
                if not location:
                    raise IOError("redirect without location")
                current = urljoin(current, location)
                if not is_allowed_download_url(current, initial=False):
                    raise ValueError("更新重定向目标不在白名单内")
                continue
            resp.raise_for_status()
            total = int(resp.headers.get("content-length", 0))
            downloaded = 0
            win_bytes = 0
            win_t0 = time.time()
            attempt_t0 = win_t0
            last_emit = 0.0

            def _report(force: bool = False):
                nonlocal last_emit
                if on_progress is None:
                    return
                now = time.time()
                if not force and now - last_emit < 0.12:
                    return
                last_emit = now
                elapsed = max(now - attempt_t0, 0.001)
                percent = None
                if total > 0:
                    percent = max(0, min(100, int(downloaded * 100 / total)))
                _emit_progress(on_progress, {
                    "phase": "downloading",
                    "downloaded": int(downloaded),
                    "total": int(total),
                    "percent": percent,
                    "speed": int(downloaded / elapsed) if downloaded else 0,
                })

            _report(force=True)
            with open(tmp, "wb") as f:
                for chunk in resp.iter_bytes(chunk_size=64 * 1024):
                    if cancel_event is not None and cancel_event.is_set():
                        raise UpdateCancelledError("已取消下载更新")
                    f.write(chunk)
                    downloaded += len(chunk)
                    win_bytes += len(chunk)
                    _report()
                    # 每 5 秒评估一次平均速率，过低则中断本次尝试
                    now = time.time()
                    if now - win_t0 >= 5.0:
                        speed = win_bytes / (now - win_t0)
                        log.info(
                            f"Update download speed: "
                            f"{speed / 1024:.0f}KB/s "
                            f"({downloaded / 1048576:.1f}/{total / 1048576:.0f}MB)")
                        if speed < min_speed:
                            raise IOError(
                                f"download too slow: {speed / 1024:.0f}KB/s "
                                f"(<{min_speed // 1024}KB/s), switch method")
                        win_bytes = 0
                        win_t0 = now
            if cancel_event is not None and cancel_event.is_set():
                raise UpdateCancelledError("已取消下载更新")
            if total and downloaded != total:
                raise IOError(f"size mismatch: got {downloaded}, expected {total}")
            _report(force=True)
            return downloaded
    raise IOError("too many redirects")


def download_update(url: str, version: str, on_done, on_error, expected_sha256: str,
                    on_progress=None, cancel_event=None, on_cancelled=None) -> bool:
    """
    后台下载安装包（线程内调用），带自动重试与完整性校验。

    实测（v0.3.7 自动更新）：GitHub 安装包经代理下载易被远端重置连接
    （WinError 10054 / SSL handshake timed out）。策略：代理 → 直连 →
    代理 → 直连 最多 4 次尝试，指数退避，最后一次失败才回调 on_error。

    Args:
        url: 安装包下载地址（必须为白名单内 GitHub Release 资产 URL）
        version: 目标版本号（用于文件名）
        on_done: 下载成功且校验通过回调 (installer_path: str)
        on_error: 下载/校验失败回调 (error_msg: str)
        expected_sha256: 预期的安装包 SHA-256（十六进制）
        on_progress: 进度回调，接收 dict（phase/downloaded/total/percent/speed 等）
        cancel_event: threading.Event；置位后中止下载并回调 on_cancelled
        on_cancelled: 取消完成回调（仅取消时触发，不触发 on_done/on_error）
    """
    def _cleanup(path):
        try:
            if path and Path(path).exists():
                Path(path).unlink()
        except Exception:
            pass

    def _is_cancelled() -> bool:
        return cancel_event is not None and cancel_event.is_set()

    def _notify_cancelled():
        if on_cancelled is None:
            return
        try:
            on_cancelled()
        except Exception as e:
            log.warning(f"Update cancel callback failed: {e}")

    def _run():
        tmp = None
        try:
            if _is_cancelled():
                _notify_cancelled()
                return
            _ensure_dirs()
            if not is_allowed_download_url(url, initial=True):
                raise ValueError("更新下载地址不在 GitHub Release 白名单内，已拒绝下载")
            expected = normalize_sha256(expected_sha256)
            if len(expected) != 64:
                raise ValueError("缺少有效的 SHA-256 校验值，已拒绝下载")

            # 文件名：QingxinTranslator-Setup-{version}.exe
            safe_version = "".join(c for c in str(version) if c.isalnum() or c in ".-_")
            target = UPDATE_DIR / f"QingxinTranslator-Setup-{safe_version}.exe"

            # 已存在且校验匹配则复用；不匹配/未验证的旧文件直接丢弃重下
            if target.exists():
                if target.stat().st_size > 1024 * 1024 and _sha256_file(target) == expected:
                    if _is_cancelled():
                        _notify_cancelled()
                        return
                    log.info(f"Update package already verified: {target}")
                    _record_verified(target, expected, version)
                    on_done(str(target))
                    return
                _cleanup(target)

            import httpx
            from core.proxy_manager import get_proxy_url
            proxy = get_proxy_url()

            tmp = target.with_suffix(".part")
            # 尝试序列：(代理, 用环境变量, 超时秒), (直连, 禁环境变量, 更长超时) 交替
            # 直连较慢（实测 ~65KB/s），超时需放宽；代理快但易被重置/节点慢
            attempts = [(proxy, True, 60), (None, False, 120),
                        (proxy, True, 60), (None, False, 180)]
            # 限速阈值：持续平均速率低于 40KB/s 视为节点慢速（实测代理节点
            # 慢时仅 ~19KB/s），主动中断换下一种方式，避免蜗牛式下载 30+ 分钟
            MIN_SPEED = 40 * 1024
            last_err = None
            for i, (p, use_env, timeout_s) in enumerate(attempts):
                if _is_cancelled():
                    _cleanup(tmp)
                    log.info("Update download cancelled")
                    _notify_cancelled()
                    return
                try:
                    log.info(f"Downloading update (attempt {i + 1}/{len(attempts)}, "
                             f"proxy={p or 'direct'}) {url}")
                    _emit_progress(on_progress, {
                        "phase": "connecting",
                        "attempt": i + 1,
                        "max_attempts": len(attempts),
                    })
                    downloaded = _stream_download_once(
                        httpx, url, p, use_env, timeout_s, tmp, MIN_SPEED,
                        on_progress=on_progress, cancel_event=cancel_event)
                    if _is_cancelled():
                        raise UpdateCancelledError("已取消下载更新")
                    _emit_progress(on_progress, {
                        "phase": "verifying",
                        "downloaded": int(downloaded),
                        "total": int(downloaded),
                        "percent": 100,
                        "speed": 0,
                    })
                    actual = _sha256_file(tmp)
                    if _is_cancelled():
                        raise UpdateCancelledError("已取消下载更新")
                    if actual != expected:
                        raise UpdateChecksumError(
                            f"更新包 SHA-256 校验失败（期望 {expected[:12]}…，实际 {actual[:12]}…），已拒绝安装")
                    os.replace(tmp, target)
                    _record_verified(target, expected, version)
                    log.info(f"Update downloaded & verified: {target} ({downloaded} bytes)")
                    on_done(str(target))
                    return
                except UpdateCancelledError:
                    log.info("Update download cancelled")
                    _cleanup(tmp)
                    _notify_cancelled()
                    return
                except UpdateChecksumError as e:
                    log.error(f"Update checksum mismatch: {e}")
                    _cleanup(tmp)
                    on_error(str(e))
                    return
                except Exception as e:
                    if _is_cancelled():
                        log.info("Update download cancelled")
                        _cleanup(tmp)
                        _notify_cancelled()
                        return
                    last_err = e
                    log.warning(f"Update download attempt {i + 1} failed: {e}")
                    _cleanup(tmp)
                    delay = 2 * (i + 1)  # 指数退避 2s/4s/6s
                    if cancel_event is not None:
                        if cancel_event.wait(delay):
                            log.info("Update download cancelled")
                            _notify_cancelled()
                            return
                    else:
                        time.sleep(delay)
            on_error(str(last_err))
        except UpdateCancelledError:
            log.info("Update download cancelled")
            _cleanup(tmp)
            _notify_cancelled()
        except Exception as e:
            log.error(f"Update download failed: {e}")
            _cleanup(tmp)
            if _is_cancelled():
                _notify_cancelled()
            else:
                on_error(str(e))

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return True


def save_pending_install(installer_path: str):
    """记录"稍后安装"：退出应用后自动执行（仅允许已校验的安装包）"""
    _ensure_dirs()
    if not verify_installer(installer_path):
        raise ValueError("安装包未通过完整性校验，拒绝设置为待安装")
    try:
        PENDING_FILE.parent.mkdir(parents=True, exist_ok=True)
        PENDING_FILE.write_text(
            json.dumps({"installer": str(installer_path), "version": ""}),
            encoding="utf-8"
        )
        log.info(f"Pending install saved: {installer_path}")
    except Exception as e:
        log.error(f"Save pending install failed: {e}")
        raise


def _get_install_dir() -> str:
    """获取当前应用安装目录（打包版：exe 所在目录；开发版：空 = 用安装程序默认目录）"""
    try:
        import sys
        if getattr(sys, 'frozen', False):
            return str(Path(sys.executable).parent)
    except Exception:
        pass
    return ""


def run_installer(installer_path: str, relaunch: bool = False):
    """
    启动安装程序（静默模式，分离进程，不阻塞调用方）。

    关键：用 /DIR= 指定安装到【当前应用所在目录】，覆盖原程序，
    而不是 Inno Setup 的默认安装位置（{autopf}）。
    relaunch=True 时附加 /RELAUNCH=1，安装完成后由安装脚本自动重新启动应用。

    注意：/DIR 值【不要手动加引号】——路径含空格时 subprocess.Popen
    会自动按 Windows 命令行规则引用整个参数；手动加引号会被
    list2cmdline 转义成嵌套引号（"/DIR=\\"...\\""），Inno Setup 解析
    失败导致安装程序静默退出、什么都不装（v0.3.0 实测翻车）。
    """
    try:
        if not verify_installer(installer_path):
            log.error(f"Refusing to run unverified installer: {installer_path}")
            return False
        p = str(installer_path)
        args = SILENT_ARGS + [f'/DIR={_get_install_dir()}']
        if relaunch:
            args.append('/RELAUNCH=1')
        log.info(f"Launching installer: {p} {' '.join(args)}")
        subprocess.Popen(
            [p] + args,
            shell=False,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS
        )
        return True
    except Exception as e:
        log.error(f"Launch installer failed: {e}")
        return False


def run_pending_install():
    """检查并执行待安装更新（应用退出时调用）；安装前重新校验完整性"""
    try:
        if not PENDING_FILE.exists():
            return
        data = json.loads(PENDING_FILE.read_text(encoding="utf-8"))
        installer = data.get("installer", "")
        if installer and Path(installer).exists() and verify_installer(installer):
            log.info("Running pending install on exit...")
            run_installer(installer)
        else:
            log.warning(f"Pending installer missing or unverified: {installer}")
        PENDING_FILE.unlink(missing_ok=True)
    except Exception as e:
        log.error(f"Run pending install failed: {e}")


def get_installer_path(version: str = "") -> str:
    """获取已下载且通过完整性校验的安装包路径（用于"立即安装"）"""
    try:
        if UPDATE_DIR.exists():
            exes = sorted(UPDATE_DIR.glob("QingxinTranslator-Setup-*.exe"),
                          key=lambda p: p.stat().st_mtime, reverse=True)
            for exe in exes:
                if verify_installer(str(exe)):
                    return str(exe)
                log.warning(f"Skipping unverified installer in update dir: {exe}")
    except Exception as e:
        log.warning(f"Find installer failed: {e}")
    return ""
