"""Tests for F4 UpdateService (version compare, rate limit/timeout UX)."""


from app.version import compare_versions, is_newer_version, parse_version
from services.update import UpdateService


class TestVersionCompare:
    def test_parse_and_compare(self):
        assert parse_version("v0.3.15") == (0, 3, 15)
        assert parse_version("0.3.15-beta") == (0, 3, 15)
        assert compare_versions("0.4.0", "0.3.15") > 0
        assert compare_versions("0.3.15", "0.3.15") == 0
        assert compare_versions("0.3.9", "0.3.15") < 0
        assert is_newer_version("v0.3.16", "0.3.15") is True
        assert is_newer_version("0.3.15", "0.3.15") is False

    def test_weird_versions_do_not_crash(self):
        assert parse_version("") == (0,)
        assert is_newer_version("garbage", "0.3.15") is False


def _service(version="0.3.15", fetcher=None, **kwargs):
    return UpdateService(version=version, release_fetcher=fetcher,
                         allowed_url_checker=lambda url, initial=True: True,
                         checksum_fetcher=lambda url, proxy=None: "a" * 64 + "  Setup.exe",
                         checksum_parser=lambda text, name: "a" * 64,
                         proxy_getter=lambda: None, **kwargs)


class TestUpdateServiceCheck:
    def test_new_version_with_checksum(self):
        release = {
            "tag_name": "v0.3.16",
            "html_url": "https://github.com/FangShaoqing/Qingxin-Translator/releases/tag/v0.3.16",
            "body": "notes",
            "assets": [
                {"name": "QingxinTranslator-Setup-0.3.16.exe",
                 "browser_download_url": "https://github.com/x/Setup.exe"},
                {"name": "SHA256SUMS.txt",
                 "browser_download_url": "https://github.com/x/SHA256SUMS.txt"},
            ],
        }
        svc = _service(fetcher=lambda repo, proxy=None: release)
        result = svc.check_update()
        assert result["has_update"] is True
        assert result["version"] == "0.3.16"
        assert result["current_version"] == "0.3.15"
        assert result["can_auto_update"] is True
        assert result["sha256"] == "a" * 64

    def test_same_version_no_update(self):
        svc = _service(fetcher=lambda repo, proxy=None: {"tag_name": "v0.3.15"})
        result = svc.check_update()
        assert result["has_update"] is False
        assert result["current_version"] == "0.3.15"

    def test_rate_limit_message(self):
        class FakeResp:
            status_code = 403

        class Err(Exception):
            response = FakeResp()

        def boom(repo, proxy=None):
            raise Err("rate limited")

        result = _service(fetcher=boom).check_update()
        assert result["has_update"] is False
        assert result["error"] == "github_rate_limited"
        assert "限流" in result["message"]

    def test_timeout_message(self):
        def boom(repo, proxy=None):
            raise TimeoutError("timed out")

        result = _service(fetcher=boom).check_update()
        assert result["has_update"] is False
        assert "超时" in result["message"]

    def test_missing_setup_asset_disables_auto_update(self):
        release = {"tag_name": "v0.3.16", "assets": []}
        result = _service(fetcher=lambda repo, proxy=None: release).check_update()
        assert result["has_update"] is True
        assert result["can_auto_update"] is False
        assert "安装包" in result["error"]

    def test_asset_digest_used_when_checksum_file_missing(self):
        release = {
            "tag_name": "v0.3.16",
            "assets": [
                {"name": "QingxinTranslator-Setup-0.3.16.exe",
                 "browser_download_url": "https://github.com/x/Setup.exe",
                 "digest": "sha256:" + "b" * 64},
            ],
        }
        svc = _service(fetcher=lambda repo, proxy=None: release)
        result = svc.check_update()
        assert result["has_update"] is True
        assert result["can_auto_update"] is True
        assert result["sha256"] == "b" * 64

    def test_missing_checksum_and_digest_disables_auto_update(self):
        release = {
            "tag_name": "v0.3.16",
            "assets": [
                {"name": "QingxinTranslator-Setup-0.3.16.exe",
                 "browser_download_url": "https://github.com/x/Setup.exe"},
            ],
        }
        svc = _service(fetcher=lambda repo, proxy=None: release)
        result = svc.check_update()
        assert result["has_update"] is True
        assert result["can_auto_update"] is False
        assert "SHA-256" in result["error"]


class TestUpdateServiceInstall:
    def test_download_requires_check_first(self):
        svc = _service()
        result = svc.download_update(lambda p: None, lambda e: None)
        assert result["success"] is False
        assert "请先检查更新" in result["error"]

    def test_download_passes_progress_and_supports_cancel(self):
        seen = {}

        def fake_downloader(url, version, on_done, on_error, expected_sha256,
                            on_progress=None, cancel_event=None, on_cancelled=None):
            seen.update({
                "url": url, "version": version, "expected": expected_sha256,
                "progress": on_progress, "cancel_event": cancel_event,
                "on_cancelled": on_cancelled,
            })

        release = {
            "tag_name": "v0.3.16",
            "assets": [
                {"name": "QingxinTranslator-Setup-0.3.16.exe",
                 "browser_download_url": "https://github.com/x/Setup.exe",
                 "digest": "sha256:" + "c" * 64},
            ],
        }
        cancelled = []
        svc = UpdateService(
            version="0.3.15",
            release_fetcher=lambda repo, proxy=None: release,
            allowed_url_checker=lambda url, initial=True: True,
            checksum_fetcher=lambda url, proxy=None: "",
            checksum_parser=lambda text, name: "",
            downloader=fake_downloader,
            proxy_getter=lambda: None,
        )
        assert svc.check_update()["can_auto_update"] is True
        result = svc.download_update(lambda p: None, lambda e: None,
                                     on_progress=lambda p: None,
                                     on_cancelled=lambda: cancelled.append(True))
        assert result["success"] is True
        assert seen["version"] == "0.3.16"
        assert seen["expected"] == "c" * 64
        assert seen["cancel_event"] is not None
        assert svc.cancel_download()["success"] is True
        assert seen["cancel_event"].is_set()
        seen["on_cancelled"]()
        assert cancelled == [True]
        assert svc.cancel_download()["success"] is False

    def test_install_now_calls_installer_and_quit(self):
        calls = []
        svc = UpdateService(
            installer_path_getter=lambda: "setup.exe",
            installer=lambda path, relaunch=False: calls.append(("install", path, relaunch)) or True,
            pending_saver=lambda path: calls.append(("pending", path)),
            on_quit=lambda: calls.append(("quit",)),
        )
        result = svc.install_update(now=True)
        assert result["success"] is True and result["installing"] is True
        assert calls == [("install", "setup.exe", True), ("quit",)]

    def test_install_later_saves_pending(self):
        calls = []
        svc = UpdateService(
            installer_path_getter=lambda: "setup.exe",
            installer=lambda path, relaunch=False: True,
            pending_saver=lambda path: calls.append(("pending", path)),
        )
        result = svc.install_update(now=False)
        assert result["success"] is True and result["pending"] is True
        assert calls == [("pending", "setup.exe")]
