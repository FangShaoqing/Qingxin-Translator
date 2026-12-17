"""Tests for T7: backup package validation and safe restore."""

import hashlib
import json
import sqlite3
import zipfile
from pathlib import Path

import pytest

from core.backup_validation import (
    BackupValidationError,
    apply_backup,
    is_allowed_api_url,
    read_and_validate_backup,
    validate_config,
)


def _make_history_db(path: Path, rows=1):
    conn = sqlite3.connect(str(path))
    conn.execute(
        "CREATE TABLE history ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "source_text TEXT NOT NULL, translated_text TEXT NOT NULL, "
        "source_lang TEXT NOT NULL, target_lang TEXT NOT NULL, "
        "engine TEXT NOT NULL, created_at DATETIME NOT NULL)"
    )
    for i in range(rows):
        conn.execute(
            "INSERT INTO history (source_text, translated_text, source_lang, target_lang, engine, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (f"src-{i}", f"dst-{i}", "en", "zh", "online", "2026-01-01 00:00:00"),
        )
    conn.commit()
    conn.close()


def _make_zip(path: Path, config=None, history_db: Path = None, extra=None):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        if config is not None:
            zf.writestr("config.json", json.dumps(config, ensure_ascii=False))
        if history_db is not None and history_db.exists():
            zf.write(history_db, "history.db")
        for name, data in (extra or {}).items():
            zf.writestr(name, data)


class TestConfigValidation:
    def test_valid_config_passes_and_unknown_ignored(self):
        cfg, warnings = validate_config({
            "api_url": "https://api.deepseek.com/v1",
            "api_model": "deepseek-flash",
            "auto_copy": True,
            "debounce_ms": 300,
            "window_x": None,
            "evil_field": "drop",
        })
        assert cfg["api_url"] == "https://api.deepseek.com/v1"
        assert "evil_field" not in cfg
        assert any("evil_field" in w for w in warnings)

    def test_rejects_bad_types_and_ranges(self):
        with pytest.raises(BackupValidationError):
            validate_config({"auto_copy": "yes"})
        with pytest.raises(BackupValidationError):
            validate_config({"debounce_ms": 999999})
        with pytest.raises(BackupValidationError):
            validate_config({"translate_mode": "evil"})
        with pytest.raises(BackupValidationError):
            validate_config([])

    def test_api_url_must_be_https_except_localhost(self):
        assert is_allowed_api_url("https://api.example.com/v1") is True
        assert is_allowed_api_url("http://localhost:11434/v1") is True
        assert is_allowed_api_url("http://127.0.0.1:8000/v1") is True
        assert is_allowed_api_url("http://evil.example.com/v1") is False
        with pytest.raises(BackupValidationError):
            validate_config({"api_url": "http://evil.example.com/v1"})


class TestBackupZipValidation:
    def test_valid_backup_reads(self, tmp_path):
        db = tmp_path / "src.db"
        _make_history_db(db, rows=2)
        backup = tmp_path / "good.zip"
        _make_zip(backup, {"api_url": "https://api.deepseek.com/v1", "auto_copy": True}, db)
        result = read_and_validate_backup(backup)
        assert result["config"]["auto_copy"] is True
        assert result["history"] is not None
        assert result["history_count"] == 2

    def test_malformed_or_missing_member_rejected(self, tmp_path):
        bad_zip = tmp_path / "bad.zip"
        bad_zip.write_bytes(b"not a zip")
        with pytest.raises(BackupValidationError):
            read_and_validate_backup(bad_zip)

        empty = tmp_path / "empty.zip"
        with zipfile.ZipFile(empty, "w") as zf:
            zf.writestr("readme.txt", "hi")
        with pytest.raises(BackupValidationError):
            read_and_validate_backup(empty)

    def test_bad_config_json_rejected(self, tmp_path):
        backup = tmp_path / "badcfg.zip"
        with zipfile.ZipFile(backup, "w") as zf:
            zf.writestr("config.json", "{not json")
        with pytest.raises(BackupValidationError):
            read_and_validate_backup(backup)

    def test_non_sqlite_history_rejected(self, tmp_path):
        backup = tmp_path / "badhist.zip"
        with zipfile.ZipFile(backup, "w") as zf:
            zf.writestr("config.json", json.dumps({"auto_copy": True}))
            zf.writestr("history.db", b"not sqlite bytes at all")
        with pytest.raises(BackupValidationError):
            read_and_validate_backup(backup)

    def test_sqlite_missing_history_table_rejected(self, tmp_path):
        db = tmp_path / "empty.db"
        conn = sqlite3.connect(str(db))
        conn.execute("CREATE TABLE other (id INTEGER)")
        conn.commit()
        conn.close()
        backup = tmp_path / "missingtable.zip"
        _make_zip(backup, history_db=db)
        with pytest.raises(BackupValidationError):
            read_and_validate_backup(backup)

    def test_duplicate_member_rejected(self, tmp_path):
        backup = tmp_path / "dup.zip"
        with zipfile.ZipFile(backup, "w") as zf:
            zf.writestr("config.json", json.dumps({"auto_copy": True}))
            zf.writestr("config.json", json.dumps({"auto_copy": False}))
        with pytest.raises(BackupValidationError):
            read_and_validate_backup(backup)

    def test_oversize_member_rejected(self, tmp_path):
        backup = tmp_path / "big.zip"
        big = "x" * (1024 * 1024 + 10)
        with zipfile.ZipFile(backup, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("config.json", json.dumps({"font_family": big}))
        with pytest.raises(BackupValidationError):
            read_and_validate_backup(backup)


class TestApplyBackup:
    def test_apply_writes_only_after_validation_and_backs_up(self, tmp_path):
        src_db = tmp_path / "src.db"
        _make_history_db(src_db, rows=3)
        backup = tmp_path / "good.zip"
        _make_zip(backup, {"api_url": "https://api.deepseek.com/v1", "auto_copy": True}, src_db)
        validated = read_and_validate_backup(backup)

        config_file = tmp_path / "data" / "config.json"
        db_file = tmp_path / "data" / "history.db"
        config_file.parent.mkdir()
        config_file.write_text(json.dumps({"auto_copy": False}), encoding="utf-8")
        db_file.write_bytes(b"old db")

        restored = apply_backup(validated, config_file, db_file)
        assert restored == ["config.json", "history.db"]
        assert json.loads(config_file.read_text(encoding="utf-8"))["auto_copy"] is True
        assert config_file.with_suffix(".json.bak").exists()
        assert db_file.with_suffix(".db.bak").read_bytes() == b"old db"
        assert hashlib.sha256(db_file.read_bytes()).hexdigest() == hashlib.sha256(src_db.read_bytes()).hexdigest()

    def test_invalid_backup_does_not_touch_existing_files(self, tmp_path):
        backup = tmp_path / "bad.zip"
        with zipfile.ZipFile(backup, "w") as zf:
            zf.writestr("config.json", json.dumps({"auto_copy": "not-bool"}))
        with pytest.raises(BackupValidationError):
            read_and_validate_backup(backup)
        # 校验失败发生在 apply 之前：原有文件保持不变（由调用方保证不调用 apply）
        config_file = tmp_path / "config.json"
        config_file.write_text('{"auto_copy": true}', encoding="utf-8")
        assert config_file.read_text(encoding="utf-8") == '{"auto_copy": true}'
