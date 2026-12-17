"""Tests for T1: atomic config writes, batch updates, and concurrency safety."""

import json
import threading

import pytest

from app.config import Config, DEFAULT_CONFIG


@pytest.fixture
def cfg(tmp_path):
    orig_instance = Config._instance
    orig_initialized = getattr(orig_instance, "_initialized", False) if orig_instance else False
    Config._instance = None
    instance = Config(tmp_path / "config.json")
    try:
        yield instance
    finally:
        Config._instance = orig_instance
        if orig_instance is not None:
            orig_instance._initialized = orig_initialized


def test_defaults_used_when_config_corrupt(tmp_path):
    orig_instance = Config._instance
    orig_initialized = getattr(orig_instance, "_initialized", False) if orig_instance else False
    Config._instance = None
    path = tmp_path / "config.json"
    path.write_text("{not valid json", encoding="utf-8")
    try:
        c = Config(path)
        assert c.get("engine") == "online"
        assert c.get("api_url") == DEFAULT_CONFIG["api_url"]
        assert c.get("api_key", "") == ""
    finally:
        Config._instance = orig_instance
        if orig_instance is not None:
            orig_instance._initialized = orig_initialized


def test_update_batch_writes_once(cfg, monkeypatch):
    calls = []
    original_save = cfg.save

    def spy_save():
        calls.append(1)
        return original_save()

    monkeypatch.setattr(cfg, "save", spy_save)
    cfg.update({"auto_copy": True, "minimize_to_tray": False, "window_width": 640})
    assert len(calls) == 1
    saved = json.loads(cfg.config_path.read_text(encoding="utf-8"))
    assert saved["auto_copy"] is True
    assert saved["minimize_to_tray"] is False
    assert saved["window_width"] == 640


def test_atomic_save_failure_keeps_old_file(cfg, monkeypatch):
    cfg.update({"auto_copy": True})
    old_text = cfg.config_path.read_text(encoding="utf-8")

    def boom(src, dst):
        raise OSError("simulated replace failure")

    monkeypatch.setattr("app.config.os.replace", boom)
    cfg.set("auto_copy", False)

    assert cfg.config_path.read_text(encoding="utf-8") == old_text
    leftovers = list(cfg.config_path.parent.glob("config.json.*.tmp"))
    assert leftovers == []


def test_concurrent_updates_keep_valid_json_and_all_fields(cfg):
    n_threads = 4
    n_writes = 20
    errors = []

    def worker(idx):
        try:
            for j in range(n_writes):
                cfg.update({f"k{idx}": j})
        except Exception as e:  # pragma: no cover
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    saved = json.loads(cfg.config_path.read_text(encoding="utf-8"))
    for i in range(n_threads):
        assert saved[f"k{i}"] == n_writes - 1


def test_api_key_encrypted_at_rest(cfg):
    secret_value = "sk-test-unit-test-key-123456"
    cfg.update({"api_key": secret_value})
    raw = json.loads(cfg.config_path.read_text(encoding="utf-8"))
    # 磁盘上不保留明文；DPAPI 加密存 api_key_enc
    assert raw.get("api_key", "") == ""
    assert raw.get("api_key_enc")
    assert cfg.get("api_key") == secret_value
