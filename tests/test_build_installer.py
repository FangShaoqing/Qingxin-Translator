"""Tests for the custom installer build pipeline (build_installer.py)."""

import struct

import build_installer as bi
from app.constants import APP_VERSION


def test_numeric_version_normalizes_and_pads():
    assert bi.numeric_version("0.3.17") == "0.3.17.0"
    assert bi.numeric_version("1.2.3.4.5") == "1.2.3.4"
    assert bi.numeric_version("v0.3.17-beta") == "0.3.17.0"


def test_version_matches_app_constants():
    assert bi.read_version() == APP_VERSION


def test_test_guid_is_isolated_from_production():
    assert bi.TEST_APP_GUID != bi.DEFAULT_APP_GUID


def test_assemble_installer_appends_payload_footer(tmp_path):
    ui = tmp_path / "ui.bin"
    payload = tmp_path / "payload.bin"
    out = tmp_path / "setup.exe"
    ui.write_bytes(b"UI-HEADER" * 10)
    payload.write_bytes(b"PAYLOAD-DATA" * 100)
    bi.assemble_installer(ui, payload, out)
    data = out.read_bytes()
    payload_len = len(payload.read_bytes())
    assert data[: len(ui.read_bytes())] == ui.read_bytes()
    assert data[-16:-8] == struct.pack("<Q", payload_len)
    assert data[-8:] == bi.FOOTER_MAGIC
    assert data[-16 - payload_len : -16] == payload.read_bytes()


def test_build_info_generation_contains_version_and_guid(tmp_path, monkeypatch):
    monkeypatch.setattr(bi, "BUILD_DIR", tmp_path)
    path = bi.write_build_info("11111111-2222-3333-4444-555555555555", "0.3.17")
    text = path.read_text(encoding="utf-8-sig")
    assert 'Version = "0.3.17"' in text
    assert 'AppGuid = "11111111-2222-3333-4444-555555555555"' in text
    assert 'AssemblyVersion("0.3.17.0")' in text


def test_upgrade_install_hides_startup_checkbox_and_preserves_task():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    cs = (root / "installer_ui" / "InstallerUi.cs").read_text(encoding="utf-8")
    assert "if (!existingInstall)\n                DrawCheckboxRow(g, rowStartup" in cs
    assert 'if (!existingInstall && rowStartup.Contains(p)) return "chkStartup";' in cs
    assert 'if (!existingInstall && rowStartup.Contains(p)) { chkStartup = !chkStartup; Invalidate(); return; }' in cs
    assert 'if (!existingInstall && chkStartup) tasks += (tasks.Length > 0 ? "," : "") + "startupicon";' in cs
    assert "保留现有配置、历史记录和开机自启动设置" in cs
