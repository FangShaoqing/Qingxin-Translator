"""Tests for core.update_manager update security (URL whitelist + SHA-256 verification)."""

import hashlib
import threading
from contextlib import contextmanager
from pathlib import Path

import pytest

from core import update_manager as um
from release_checksums import generate_checksums


VALID_URL = (
    "https://github.com/FangShaoqing/Qingxin-Translator/releases/download/"
    "v0.3.16/QingxinTranslator-Setup-0.3.16.exe"
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class TestUrlWhitelist:
    def test_valid_release_url_allowed(self):
        assert um.is_allowed_download_url(VALID_URL, initial=True) is True

    def test_non_whitelisted_domains_rejected(self):
        assert um.is_allowed_download_url("https://evil.example.com/Setup.exe") is False
        assert um.is_allowed_download_url("https://github.com.evil.com/FangShaoqing/Qingxin-Translator/releases/download/v1/Setup.exe") is False
        assert um.is_allowed_download_url("https://github.com/other/repo/releases/download/v1/Setup.exe") is False

    def test_non_https_rejected(self):
        assert um.is_allowed_download_url("http://github.com/FangShaoqing/Qingxin-Translator/releases/download/v1/Setup.exe") is False

    def test_redirect_hosts(self):
        assert um.is_allowed_download_url("https://objects.githubusercontent.com/abc", initial=False) is True
        assert um.is_allowed_download_url("https://release-assets.githubusercontent.com/abc", initial=False) is True
        assert um.is_allowed_download_url("https://evil.example.com/abc", initial=False) is False


class TestChecksumParsing:
    def test_parses_sha256sums_line(self):
        text = (
            f"{'a' * 64}  Other.exe\n"
            f"{'b' * 64}  QingxinTranslator-Setup-0.3.16.exe\n"
        )
        assert um.parse_checksum_text(text, "QingxinTranslator-Setup-0.3.16.exe") == "b" * 64

    def test_parses_binary_star_prefix(self):
        text = f"{'c' * 64} *QingxinTranslator-Setup-0.3.16.exe\n"
        assert um.parse_checksum_text(text, "QingxinTranslator-Setup-0.3.16.exe") == "c" * 64

    def test_single_bare_hash(self):
        assert um.parse_checksum_text(f"{'d' * 64}\n", "x.exe") == "d" * 64

    def test_missing_or_ambiguous_returns_empty(self):
        assert um.parse_checksum_text(f"{'a' * 64}  other.exe\n", "x.exe") == ""
        text = f"{'a' * 64}\n{'b' * 64}\n"
        assert um.parse_checksum_text(text, "x.exe") == ""


class TestInstallerVerification:
    def _setup_paths(self, tmp_path, monkeypatch):
        updates = tmp_path / "updates"
        updates.mkdir()
        monkeypatch.setattr(um, "UPDATE_DIR", updates)
        monkeypatch.setattr(um, "VERIFIED_FILE", tmp_path / "verified_updates.json")
        monkeypatch.setattr(um, "PENDING_FILE", tmp_path / "pending_install.json")
        return updates

    def test_verify_requires_manifest_and_matching_hash(self, tmp_path, monkeypatch):
        updates = self._setup_paths(tmp_path, monkeypatch)
        exe = updates / "QingxinTranslator-Setup-0.3.16.exe"
        exe.write_bytes(b"good installer bytes")

        # 未记录在已验证清单 → false
        assert um.verify_installer(str(exe)) is False

        um._record_verified(exe, _sha(b"good installer bytes"), "0.3.16")
        assert um.verify_installer(str(exe)) is True

        # 文件被篡改 → false
        exe.write_bytes(b"tampered")
        assert um.verify_installer(str(exe)) is False

    def test_verify_rejects_outside_dir_and_bad_name(self, tmp_path, monkeypatch):
        updates = self._setup_paths(tmp_path, monkeypatch)
        outside = tmp_path / "QingxinTranslator-Setup-0.3.16.exe"
        outside.write_bytes(b"x")
        um._record_verified(outside, _sha(b"x"))
        assert um.verify_installer(str(outside)) is False

        wrong_name = updates / "evil.exe"
        wrong_name.write_bytes(b"x")
        assert um.verify_installer(str(wrong_name)) is False

    def test_get_installer_path_only_returns_verified(self, tmp_path, monkeypatch):
        updates = self._setup_paths(tmp_path, monkeypatch)
        bad = updates / "QingxinTranslator-Setup-0.3.16.exe"
        bad.write_bytes(b"unverified")
        assert um.get_installer_path() == ""

        good = updates / "QingxinTranslator-Setup-0.3.17.exe"
        good.write_bytes(b"verified")
        um._record_verified(good, _sha(b"verified"), "0.3.17")
        assert um.get_installer_path() == str(good)

    def test_save_pending_rejects_unverified(self, tmp_path, monkeypatch):
        updates = self._setup_paths(tmp_path, monkeypatch)
        exe = updates / "QingxinTranslator-Setup-0.3.16.exe"
        exe.write_bytes(b"unverified")
        with pytest.raises(ValueError):
            um.save_pending_install(str(exe))

        um._record_verified(exe, _sha(b"unverified"), "0.3.16")
        um.save_pending_install(str(exe))
        assert (tmp_path / "pending_install.json").exists()

    def test_run_installer_rejects_unverified(self, tmp_path, monkeypatch):
        self._setup_paths(tmp_path, monkeypatch)
        called = []
        monkeypatch.setattr(um.subprocess, "Popen", lambda *a, **k: called.append(a))
        assert um.run_installer(str(tmp_path / "fake.exe")) is False
        assert called == []


class _FakeResponse:
    def __init__(self, status, headers=None, body=b""):
        self.status_code = status
        self.headers = headers or {}
        self._body = body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise IOError(f"HTTP {self.status_code}")

    def iter_bytes(self, chunk_size=64 * 1024):
        yield self._body


class _FakeHttpx:
    def __init__(self, responses, seen):
        self._responses = responses
        self._seen = seen

    @contextmanager
    def stream(self, method, url, **kwargs):
        self._seen.append(url)
        resp = self._responses.pop(0)
        yield resp


class TestStreamDownloadRedirects:
    def test_redirect_to_disallowed_host_rejected(self, tmp_path):
        fake = _FakeHttpx(
            [_FakeResponse(302, {"location": "https://evil.example.com/file.exe"})],
            seen := [],
        )
        with pytest.raises(ValueError):
            um._stream_download_once(fake, VALID_URL, None, False, 10, tmp_path / "a.part", 1)
        assert seen == [VALID_URL]

    def test_allowed_redirect_then_download(self, tmp_path):
        fake = _FakeHttpx(
            [
                _FakeResponse(302, {"location": "https://objects.githubusercontent.com/asset"}),
                _FakeResponse(200, {"content-length": "5"}, b"hello"),
            ],
            seen := [],
        )
        tmp = tmp_path / "a.part"
        n = um._stream_download_once(fake, VALID_URL, None, False, 10, tmp, 1)
        assert n == 5
        assert tmp.read_bytes() == b"hello"
        assert seen[1] == "https://objects.githubusercontent.com/asset"

    def test_stream_reports_progress(self, tmp_path):
        events = []
        fake = _FakeHttpx(
            [_FakeResponse(200, {"content-length": "5"}, b"hello")],
            [],
        )
        tmp = tmp_path / "a.part"
        n = um._stream_download_once(
            fake, VALID_URL, None, False, 10, tmp, 1,
            on_progress=events.append)
        assert n == 5
        assert events
        assert all(e["phase"] == "downloading" for e in events)
        assert events[-1]["downloaded"] == 5
        assert events[-1]["total"] == 5
        assert events[-1]["percent"] == 100


class TestDownloadUpdate:
    def _setup_paths(self, tmp_path, monkeypatch):
        updates = tmp_path / "updates"
        updates.mkdir()
        monkeypatch.setattr(um, "UPDATE_DIR", updates)
        monkeypatch.setattr(um, "VERIFIED_FILE", tmp_path / "verified_updates.json")
        monkeypatch.setattr(um, "PENDING_FILE", tmp_path / "pending_install.json")
        return updates

    def test_rejects_non_whitelist_url(self, tmp_path, monkeypatch):
        self._setup_paths(tmp_path, monkeypatch)
        done = threading.Event()
        errors = []
        um.download_update("https://evil.example.com/a.exe", "0.3.16",
                           lambda p: done.set(),
                           lambda e: (errors.append(e), done.set()),
                           expected_sha256="a" * 64)
        assert done.wait(3)
        assert errors and "白名单" in errors[0]

    def test_rejects_missing_checksum(self, tmp_path, monkeypatch):
        self._setup_paths(tmp_path, monkeypatch)
        done = threading.Event()
        errors = []
        um.download_update(VALID_URL, "0.3.16",
                           lambda p: done.set(),
                           lambda e: (errors.append(e), done.set()),
                           expected_sha256="")
        assert done.wait(3)
        assert errors and "SHA-256" in errors[0]

    def test_checksum_mismatch_rejected_without_running_installer(self, tmp_path, monkeypatch):
        updates = self._setup_paths(tmp_path, monkeypatch)
        body = b"tampered installer"

        def fake_stream(httpx_mod, url, proxy, use_env, timeout_s, tmp, min_speed,
                        on_progress=None, cancel_event=None):
            tmp.write_bytes(body)
            return len(body)

        monkeypatch.setattr(um, "_stream_download_once", fake_stream)
        done = threading.Event()
        errors = []
        um.download_update(VALID_URL, "0.3.16",
                           lambda p: done.set(),
                           lambda e: (errors.append(e), done.set()),
                           expected_sha256=_sha(b"expected different bytes"))
        assert done.wait(3)
        assert errors and "SHA-256" in errors[0]
        assert list(updates.glob("*.exe")) == []

    def test_successful_download_records_verified(self, tmp_path, monkeypatch):
        self._setup_paths(tmp_path, monkeypatch)
        body = b"good installer bytes" * 10

        def fake_stream(httpx_mod, url, proxy, use_env, timeout_s, tmp, min_speed,
                        on_progress=None, cancel_event=None):
            tmp.write_bytes(body)
            if on_progress:
                on_progress({"phase": "downloading", "downloaded": len(body),
                             "total": len(body), "percent": 100, "speed": 1})
            return len(body)

        monkeypatch.setattr(um, "_stream_download_once", fake_stream)
        done = threading.Event()
        results = []
        errors = []
        progress = []
        um.download_update(VALID_URL, "0.3.16",
                           lambda p: (results.append(p), done.set()),
                           lambda e: (errors.append(e), done.set()),
                           expected_sha256=_sha(body),
                           on_progress=progress.append)
        assert done.wait(3)
        assert not errors
        assert len(results) == 1
        installer = Path(results[0])
        assert installer.exists()
        assert um.verify_installer(str(installer)) is True
        assert um.get_installer_path() == str(installer)
        phases = [p.get("phase") for p in progress]
        assert "connecting" in phases
        assert "downloading" in phases
        assert "verifying" in phases

    def test_cancel_download_cleans_partial_file(self, tmp_path, monkeypatch):
        updates = self._setup_paths(tmp_path, monkeypatch)
        started = threading.Event()

        def fake_stream(httpx_mod, url, proxy, use_env, timeout_s, tmp, min_speed,
                        on_progress=None, cancel_event=None):
            tmp.write_bytes(b"partial")
            if on_progress:
                on_progress({"phase": "downloading", "downloaded": 7,
                             "total": 100, "percent": 7, "speed": 7})
            started.set()
            assert cancel_event.wait(3)
            raise um.UpdateCancelledError("已取消下载更新")

        monkeypatch.setattr(um, "_stream_download_once", fake_stream)
        cancel_event = threading.Event()
        cancelled = threading.Event()
        done = threading.Event()
        errors = []
        um.download_update(VALID_URL, "0.3.16",
                           lambda p: done.set(),
                           lambda e: (errors.append(e), done.set()),
                           expected_sha256="a" * 64,
                           cancel_event=cancel_event,
                           on_cancelled=cancelled.set)
        assert started.wait(3)
        cancel_event.set()
        assert cancelled.wait(3)
        assert not done.is_set()
        assert not errors
        assert list(updates.glob("*.part")) == []
        assert list(updates.glob("*.exe")) == []

    def test_run_installer_relaunch_flag(self, tmp_path, monkeypatch):
        updates = self._setup_paths(tmp_path, monkeypatch)
        exe = updates / "QingxinTranslator-Setup-0.3.16.exe"
        exe.write_bytes(b"verified installer")
        um._record_verified(exe, _sha(b"verified installer"), "0.3.16")
        calls = []
        monkeypatch.setattr(um.subprocess, "Popen", lambda *a, **k: calls.append(a))
        assert um.run_installer(str(exe), relaunch=True) is True
        args = calls[0][0]
        assert "/RELAUNCH=1" in args
        assert any(a.startswith("/DIR=") for a in args)


def test_release_checksums_script(tmp_path):
    exe = tmp_path / "QingxinTranslator-Setup-0.3.16.exe"
    exe.write_bytes(b"installer data")
    out = generate_checksums(tmp_path)
    content = out.read_text(encoding="utf-8")
    assert content.strip() == f"{_sha(b'installer data')}  {exe.name}"
    assert um.parse_checksum_text(content, exe.name) == _sha(b"installer data")
