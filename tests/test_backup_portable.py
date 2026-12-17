"""Tests for F3 portable encrypted backup via BackupService."""

import json
import sqlite3
import zipfile
from pathlib import Path


from app.config import ConfigStore
from core.secret import encrypt
from services.backup import BackupService


def _make_history_db(path: Path, rows=1):
    conn = sqlite3.connect(str(path))
    conn.execute(
        "CREATE TABLE history ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, source_text TEXT NOT NULL, "
        "translated_text TEXT NOT NULL, source_lang TEXT NOT NULL, "
        "target_lang TEXT NOT NULL, engine TEXT NOT NULL, created_at DATETIME NOT NULL)"
    )
    for i in range(rows):
        conn.execute(
            "INSERT INTO history VALUES (NULL, ?, ?, 'en', 'zh', 'online', '2026-01-01 00:00:00')",
            (f"src-{i}", f"dst-{i}"))
    conn.commit()
    conn.close()


def _service(tmp_path, cfg_file, db_file, **kwargs):
    cfg = ConfigStore(cfg_file)
    return cfg, BackupService(
        config_store=cfg, config_file=cfg_file, database_file=db_file, **kwargs)


class TestPortableExportImport:
    def test_password_export_encrypts_key_and_roundtrips(self, tmp_path):
        src_cfg_file = tmp_path / "src_config.json"
        src_db = tmp_path / "src_history.db"
        _make_history_db(src_db, rows=2)
        cfg, svc = _service(tmp_path, src_cfg_file, src_db)
        cfg.update({
            "api_key": "sk-portable-secret-123456",
            "api_url": "https://api.example.com/v1",
            "theme": "dark",
        })
        backup = tmp_path / "backup.zip"
        result = svc.export_backup(str(backup), password="pw-123")
        assert result["success"] is True
        assert result["password_protected"] is True

        with zipfile.ZipFile(backup) as zf:
            raw = zf.read("config.json").decode("utf-8")
            assert "sk-portable-secret-123456" not in raw
            saved = json.loads(raw)
            assert saved.get("api_key_portable", "").startswith("pbgcm1:")
            assert "api_key_enc" not in saved
            assert "history.db" in zf.namelist()

        # 无密码预览 → 提示需要密码
        preview = svc.preview_backup(str(backup))
        assert preview["success"] is False and preview.get("need_password") is True
        # 错误密码 → 失败且不修改现有配置
        wrong = svc.preview_backup(str(backup), password="wrong")
        assert wrong["success"] is False
        assert "密码" in wrong["error"]
        # 正确密码预览
        ok = svc.preview_backup(str(backup), password="pw-123")
        assert ok["success"] is True and ok["password_protected"] is True
        assert ok["has_history"] is True and ok["history_count"] == 2

        # 恢复到一个全新配置环境（模拟跨机）
        dst_cfg_file = tmp_path / "dst_config.json"
        dst_db = tmp_path / "dst_history.db"
        dst_cfg, dst_svc = _service(tmp_path, dst_cfg_file, dst_db)
        wrong_import = dst_svc.import_backup(str(backup), password="wrong")
        assert wrong_import["success"] is False
        assert not dst_cfg_file.exists() or (dst_cfg.get("api_key") or "") == ""
        imported = dst_svc.import_backup(str(backup), password="pw-123")
        assert imported["success"] is True
        assert dst_cfg.get("api_key") == "sk-portable-secret-123456"
        assert dst_cfg.get("theme") == "dark"
        conn = sqlite3.connect(str(dst_db))
        assert conn.execute("SELECT COUNT(*) FROM history").fetchone()[0] == 2
        conn.close()

    def test_legacy_dpapi_backup_still_importable(self, tmp_path):
        legacy_zip = tmp_path / "legacy.zip"
        legacy_cfg = {
            "api_url": "https://api.example.com/v1",
            "api_key": "",
            "api_key_enc": encrypt("sk-legacy-secret"),
            "auto_copy": True,
        }
        with zipfile.ZipFile(legacy_zip, "w") as zf:
            zf.writestr("config.json", json.dumps(legacy_cfg))
        dst_cfg_file = tmp_path / "dst.json"
        dst_cfg, svc = _service(tmp_path, dst_cfg_file, tmp_path / "h.db")
        preview = svc.preview_backup(str(legacy_zip))
        assert preview["success"] is True
        assert preview["password_protected"] is False
        imported = svc.import_backup(str(legacy_zip))
        assert imported["success"] is True
        assert dst_cfg.get("api_key") == "sk-legacy-secret"
        assert dst_cfg.get("auto_copy") is True

    def test_plain_export_without_password_keeps_dpapi_format(self, tmp_path):
        cfg_file = tmp_path / "cfg.json"
        cfg, svc = _service(tmp_path, cfg_file, tmp_path / "h.db")
        cfg.update({"api_key": "sk-plain-export"})
        backup = tmp_path / "plain.zip"
        result = svc.export_backup(str(backup))
        assert result["success"] is True and result["password_protected"] is False
        with zipfile.ZipFile(backup) as zf:
            saved = json.loads(zf.read("config.json").decode("utf-8"))
        assert "sk-plain-export" not in json.dumps(saved)
        assert saved.get("api_key_enc")
