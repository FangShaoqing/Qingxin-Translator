"""
Qingxin Translator - Update Service (services layer)

检查更新（版本比较、校验值解析、限流/网络错误转可读提示）、下载与安装编排。
HTTP / 下载 / 安装细节通过 core.update_manager 适配器或注入函数完成。
"""


import json
import os
import threading
import time
from pathlib import Path

from app.constants import APP_VERSION
from app.version import is_newer_version
from core.logger import log

UPDATE_REPO = "FangShaoqing/Qingxin-Translator"


def _valid_sha256(value: str) -> bool:
    v = str(value or "").strip().lower()
    return len(v) == 64 and all(c in "0123456789abcdef" for c in v)


def _extract_asset_digest(asset: dict) -> str:
    """GitHub Release 资产自带 digest（sha256:<hex>）作为校验值兜底。"""
    raw = str((asset or {}).get("digest") or "").strip().lower()
    if raw.startswith("sha256:"):
        candidate = raw.split(":", 1)[1]
        if _valid_sha256(candidate):
            return candidate
    return ""


class UpdateService:
    def __init__(self, repo: str = UPDATE_REPO, version: str = None,
                 release_fetcher=None, checksum_fetcher=None,
                 allowed_url_checker=None, checksum_parser=None,
                 downloader=None, installer=None, pending_saver=None,
                 installer_path_getter=None, proxy_getter=None, on_quit=None,
                 cache_path=None, cache_ttl_seconds: float = 86400,
                 clock=None):
        self._repo = repo
        self._version = version or APP_VERSION
        self._release_fetcher = release_fetcher
        self._checksum_fetcher = checksum_fetcher
        self._allowed_url_checker = allowed_url_checker
        self._checksum_parser = checksum_parser
        self._downloader = downloader
        self._installer = installer
        self._pending_saver = pending_saver
        self._installer_path_getter = installer_path_getter
        self._proxy_getter = proxy_getter
        self._on_quit = on_quit
        self._cache_path = str(cache_path) if cache_path else None
        self._cache_ttl_seconds = float(cache_ttl_seconds)
        self._clock = clock or time.time
        self._state = {}
        self._remote_version = ""
        self._download_cancel_event = None

    @staticmethod
    def _cacheable_result(result: dict) -> bool:
        if not isinstance(result, dict):
            return False
        if result.get("has_update"):
            return True
        return not result.get("error") and not result.get("message")

    def _load_cached_result(self):
        if not self._cache_path:
            return None
        try:
            path = Path(self._cache_path)
            if not path.is_file():
                return None
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return None
            if data.get("app_version") != self._version:
                return None
            checked_at = float(data.get("checked_at", 0))
            now = float(self._clock())
            if checked_at <= 0 or now < checked_at:
                return None
            if now - checked_at >= self._cache_ttl_seconds:
                return None
            result = data.get("result")
            if not self._cacheable_result(result):
                return None
            if result.get("has_update") and result.get("can_auto_update"):
                self._state = {
                    "download_url": result.get("download_url", ""),
                    "version": result.get("version", ""),
                    "sha256": result.get("sha256", ""),
                }
                self._remote_version = result.get("version", "")
            return result
        except Exception as e:
            log.debug(f"Update cache read failed: {e}")
            return None

    def _save_cached_result(self, result: dict) -> None:
        if not self._cache_path or not self._cacheable_result(result):
            return
        try:
            path = Path(self._cache_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "app_version": self._version,
                "checked_at": float(self._clock()),
                "result": result,
            }
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, path)
        except Exception as e:
            log.debug(f"Update cache write failed: {e}")

    def _adapters(self):
        from core import update_manager as um
        if self._release_fetcher is None:
            self._release_fetcher = um.fetch_latest_release
        if self._checksum_fetcher is None:
            self._checksum_fetcher = um.fetch_checksum_text
        if self._allowed_url_checker is None:
            self._allowed_url_checker = um.is_allowed_download_url
        if self._checksum_parser is None:
            self._checksum_parser = um.parse_checksum_text
        if self._downloader is None:
            self._downloader = um.download_update
        if self._installer is None:
            self._installer = um.run_installer
        if self._pending_saver is None:
            self._pending_saver = um.save_pending_install
        if self._installer_path_getter is None:
            self._installer_path_getter = um.get_installer_path
        if self._proxy_getter is None:
            from core.proxy_manager import get_proxy_url
            self._proxy_getter = get_proxy_url

    def check_update(self, force: bool = False) -> dict:
        """检查 GitHub 最新版本并解析安装包 + SHA-256 校验值。

        force=False 时若存在当前版本、TTL 内的成功缓存则直接返回；
        手动检查传 force=True 强制联网刷新。
        """
        if not force:
            cached = self._load_cached_result()
            if cached is not None:
                log.info(f"Update check served from cache (v{cached.get('latest_version') or cached.get('version') or ''})")
                return cached
        result = self._check_update_remote()
        self._save_cached_result(result)
        return result

    def _check_update_remote(self) -> dict:
        try:
            self._adapters()
            proxy = self._proxy_getter() if self._proxy_getter else None
            try:
                release = self._release_fetcher(self._repo, proxy=proxy) or {}
            except Exception as e:
                status = getattr(getattr(e, "response", None), "status_code", None)
                if status == 404:
                    return {"has_update": False, "error": "no_releases",
                            "current_version": self._version}
                if status == 403:
                    return {"has_update": False, "error": "github_rate_limited",
                            "message": "GitHub API 访问受限（可能触发限流，60 次/小时），请稍后重试",
                            "current_version": self._version}
                if status is not None and status >= 500:
                    return {"has_update": False, "error": "github_server_error",
                            "message": "GitHub 服务暂时不可用，请稍后重试",
                            "current_version": self._version}
                low = str(e).lower()
                if "timeout" in low or "timed out" in low:
                    return {"has_update": False, "error": "github_timeout",
                            "message": "检查更新超时，请检查网络或代理后重试",
                            "current_version": self._version}
                return {"has_update": False, "error": str(e),
                        "message": "检查更新失败，请检查网络后重试",
                        "current_version": self._version}

            remote_version = str(release.get("tag_name", "")).lstrip("v")
            if not remote_version:
                return {"has_update": False, "error": "no_version",
                        "current_version": self._version}

            if not is_newer_version(remote_version, self._version):
                return {"has_update": False, "current_version": self._version,
                        "latest_version": remote_version}

            assets = release.get("assets", []) or []
            manual_url = release.get("html_url", "")
            notes = (release.get("body", "") or "")[:500]

            setup_asset = None
            checksum_assets = []
            for asset in assets:
                name = asset.get("name", "")
                lname = name.lower()
                if setup_asset is None and name.endswith(".exe") and "Setup" in name:
                    setup_asset = asset
                if lname in ("sha256sums.txt", "checksums.txt", "sha256sum.txt") or lname.endswith(".sha256"):
                    checksum_assets.append(asset)

            def _not_auto(error):
                self._state = {}
                self._remote_version = remote_version
                return {
                    "has_update": True, "version": remote_version,
                    "current_version": self._version,
                    "download_url": "", "sha256": "", "can_auto_update": False,
                    "manual_url": manual_url, "notes": notes, "error": error,
                }

            if not setup_asset:
                return _not_auto("未找到安装包，请前往 GitHub 手动下载")

            setup_name = setup_asset.get("name", "")
            download_url = setup_asset.get("browser_download_url", "")
            if not download_url or not self._allowed_url_checker(download_url, initial=True):
                return _not_auto("更新包地址不在白名单内，请前往 GitHub 手动下载")

            def _checksum_priority(asset):
                lname = asset.get("name", "").lower()
                return 0 if lname in ("sha256sums.txt", "checksums.txt", "sha256sum.txt") else 1

            expected_sha256 = ""
            for asset in sorted(checksum_assets, key=_checksum_priority):
                c_url = asset.get("browser_download_url", "")
                try:
                    if not self._allowed_url_checker(c_url, initial=True):
                        continue
                    text = self._checksum_fetcher(c_url, proxy=proxy)
                    parsed = self._checksum_parser(text, setup_name)
                    expected_sha256 = parsed if _valid_sha256(parsed) else ""
                    if expected_sha256:
                        break
                except Exception as e:
                    log.warning(f"Fetch checksum failed: {e}")

            if not expected_sha256:
                expected_sha256 = _extract_asset_digest(setup_asset)
                if expected_sha256:
                    log.info("Using GitHub release asset digest for update checksum")

            if not expected_sha256:
                return _not_auto("未找到更新包 SHA-256 校验值，已禁用自动更新，请前往 GitHub 手动下载")

            self._state = {
                "download_url": download_url,
                "version": remote_version,
                "sha256": expected_sha256,
            }
            self._remote_version = remote_version
            log.info(f"Update available: v{self._version} -> v{remote_version} "
                     f"(sha256={expected_sha256[:12]}...)")
            return {
                "has_update": True,
                "version": remote_version,
                "current_version": self._version,
                "download_url": download_url,
                "sha256": expected_sha256,
                "can_auto_update": True,
                "manual_url": manual_url,
                "notes": notes,
            }
        except Exception as e:
            log.error(f"check_update failed: {e}")
            return {"has_update": False, "error": str(e),
                    "message": "检查更新失败，请检查网络后重试",
                    "current_version": self._version}

    def download_update(self, on_done, on_error, on_progress=None, on_cancelled=None) -> dict:
        """使用 check_update 保存的可信地址与 SHA-256 下载安装包。"""
        try:
            self._adapters()
            active = self._download_cancel_event
            if active is not None and not active.is_set():
                return {"success": False, "error": "更新正在下载中"}
            state = self._state or {}
            url = state.get("download_url", "")
            expected = state.get("sha256", "")
            version = state.get("version", "") or self._remote_version
            if not url or not expected:
                return {"success": False, "error": "请先检查更新"}
            if not self._allowed_url_checker(url, initial=True):
                return {"success": False, "error": "更新下载地址不在白名单内"}

            cancel_event = threading.Event()
            self._download_cancel_event = cancel_event

            def _clear():
                if self._download_cancel_event is cancel_event:
                    self._download_cancel_event = None

            def _done(path):
                _clear()
                if not cancel_event.is_set() and on_done is not None:
                    on_done(path)

            def _error(message):
                _clear()
                if not cancel_event.is_set() and on_error is not None:
                    on_error(message)

            def _cancelled():
                _clear()
                if on_cancelled is not None:
                    on_cancelled()

            try:
                self._downloader(
                    url, version,
                    on_done=_done, on_error=_error, expected_sha256=expected,
                    on_progress=on_progress, cancel_event=cancel_event,
                    on_cancelled=_cancelled)
            except Exception:
                _clear()
                raise
            return {"success": True}
        except Exception as e:
            log.error(f"download_update error: {e}")
            return {"success": False, "error": str(e)}

    def cancel_download(self) -> dict:
        """取消正在进行的更新下载（后台线程退出时通过 on_cancelled 清理状态）。"""
        event = self._download_cancel_event
        if event is None:
            return {"success": False, "error": "当前没有正在进行的下载"}
        event.set()
        return {"success": True}

    def install_update(self, now: bool) -> dict:
        try:
            self._adapters()
            installer = self._installer_path_getter()
            if not installer:
                return {"success": False, "error": "未找到已下载的安装包"}
            if now:
                if self._installer(installer, relaunch=True):
                    log.info("Installer launched, quitting app for update")
                    if self._on_quit is not None:
                        try:
                            self._on_quit()
                        except Exception as e:
                            log.warning(f"Quit callback failed: {e}")
                    return {"success": True, "installing": True}
                return {"success": False, "error": "启动安装程序失败"}
            self._pending_saver(installer)
            return {"success": True, "pending": True}
        except Exception as e:
            log.error(f"install_update error: {e}")
            return {"success": False, "error": str(e)}
