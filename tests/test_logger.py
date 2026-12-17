"""
Tests for core.logger redaction and core/llm_translator/OCR log hygiene (T4)
"""

import base64
from types import SimpleNamespace
from unittest.mock import Mock, patch

from core.logger import LOG_FILE, redact_text


CANARY = "CANARY_SECRET_TEXT_123"


def _log_offset():
    return LOG_FILE.stat().st_size if LOG_FILE.exists() else 0


def _appended(offset):
    if not LOG_FILE.exists():
        return ""
    with open(LOG_FILE, "rb") as fh:
        fh.seek(offset)
        return fh.read().decode("utf-8", errors="replace")


def _mock_config_get(key, default=""):
    values = {
        "api_url": "https://api.openai.com/v1",
        "api_key": "test-key",
        "api_model": "gpt-3.5-turbo",
        "engine": "online",
    }
    return values.get(key, default)


def _make_response(content):
    response = Mock()
    response.status_code = 200
    response.text = f'{{"choices":[{{"message":{{"content":"{content}"}}}}]}}'
    response.json.return_value = {
        "choices": [{"message": {"content": content}}]
    }
    return response


def test_redact_text_returns_metadata_without_body():
    meta = redact_text(CANARY, "en")
    assert CANARY not in meta
    assert f"len={len(CANARY)}" in meta
    assert "lang=en" in meta
    assert "sha256=" in meta
    assert redact_text("") == "len=0 sha256=" + redact_text("").split("sha256=")[-1]
    assert redact_text(None).startswith("len=0 ")


@patch("core.llm_translator.HTTPX_AVAILABLE", True)
@patch("core.llm_translator.config")
def test_translate_does_not_log_text_by_default(mock_config):
    mock_config.get.side_effect = _mock_config_get
    from core.llm_translator import LLMTranslator

    before = _log_offset()
    with patch("core.llm_translator.httpx.Client") as mock_client_class:
        client = Mock()
        client.post.return_value = _make_response(f"{CANARY}_译文")
        mock_client_class.return_value = client

        translator = LLMTranslator()
        result = translator.translate(CANARY, "en", "zh")

    assert result.success is True
    appended = _appended(before)
    assert CANARY not in appended
    assert "sha256=" in appended


@patch("core.llm_translator.HTTPX_AVAILABLE", True)
@patch("core.llm_translator.config")
def test_test_connection_does_not_log_response_body(mock_config):
    mock_config.get.side_effect = _mock_config_get
    from core.llm_translator import LLMTranslator

    before = _log_offset()
    with patch("core.llm_translator.httpx.Client") as mock_client_class:
        client = Mock()
        client.post.return_value = _make_response(CANARY)
        mock_client_class.return_value.__enter__.return_value = client

        ok, _ = LLMTranslator().test_connection()

    assert ok is True
    appended = _appended(before)
    assert CANARY not in appended
    assert "Test response: status=200" in appended


def test_ocr_log_does_not_include_recognized_text(monkeypatch):
    from core.ocr import WindowsOcr

    before = _log_offset()
    ocr = WindowsOcr()
    ocr.close()
    monkeypatch.setattr(ocr, "_persistent_enabled", False)
    monkeypatch.setattr(ocr, "_available", True)
    encoded = base64.b64encode(CANARY.encode("utf-8")).decode("ascii")
    fake_run = Mock(return_value=SimpleNamespace(stdout=f"__OCR_BASE64__:{encoded}"))
    monkeypatch.setattr("core.ocr.subprocess.run", fake_run)

    text = ocr.ocr_image(b"fake-image-bytes")

    assert text == CANARY
    appended = _appended(before)
    assert CANARY not in appended
    assert "OCR result: len=" in appended


def test_clipboard_check_does_not_log_text():
    from core.clipboard_monitor import ClipboardMonitor

    before = _log_offset()
    monitor = ClipboardMonitor()
    seen = []
    monitor._on_text = seen.append
    monitor._check_text(CANARY)

    assert seen == [CANARY]
    appended = _appended(before)
    assert CANARY not in appended


@patch("core.llm_translator.HTTPX_AVAILABLE", True)
@patch("core.llm_translator.config")
def test_debug_log_text_enabled_only_logs_debug_level(mock_config, monkeypatch):
    from app.config import config as real_config
    from core.llm_translator import LLMTranslator

    mock_config.get.side_effect = _mock_config_get
    monkeypatch.setitem(real_config.data, "debug_log_text", True)

    before = _log_offset()
    with patch("core.llm_translator.httpx.Client") as mock_client_class:
        client = Mock()
        client.post.return_value = _make_response(CANARY)
        mock_client_class.return_value = client

        translator = LLMTranslator()
        result = translator.translate(CANARY, "en", "zh")

    assert result.success is True
    appended = _appended(before)
    canary_lines = [line for line in appended.splitlines() if CANARY in line]
    assert canary_lines, "debug_log_text=True 时应在 DEBUG 日志中记录正文"
    assert all("| DEBUG" in line for line in canary_lines)


class TestLogger:
    """Existing Logger behavior tests"""

    def test_singleton(self):
        from core.logger import Logger
        logger1 = Logger()
        logger2 = Logger()
        assert logger1 is logger2

    def test_logger_setup(self):
        import logging
        from core.logger import Logger
        logger = Logger()
        assert logger._logger.name == "QingxinTranslator"
        assert logger._logger.level == logging.DEBUG

    def test_log_methods(self):
        from core.logger import Logger
        logger = Logger()

        with patch.object(logger._logger, 'debug') as mock_debug:
            logger.debug("test debug")
            mock_debug.assert_called_once_with("test debug")

        with patch.object(logger._logger, 'info') as mock_info:
            logger.info("test info")
            mock_info.assert_called_once_with("test info")

        with patch.object(logger._logger, 'warning') as mock_warning:
            logger.warning("test warning")
            mock_warning.assert_called_once_with("test warning")

        with patch.object(logger._logger, 'error') as mock_error:
            logger.error("test error")
            mock_error.assert_called_once_with("test error")

        with patch.object(logger._logger, 'exception') as mock_exception:
            logger.exception("test exception")
            mock_exception.assert_called_once_with("test exception")

    def test_get_log_file(self):
        from core.logger import Logger, LOG_FILE
        logger = Logger()
        assert logger.get_log_file() == LOG_FILE

    def test_handlers_setup(self):
        from core.logger import Logger
        logger = Logger()
        assert len(logger._logger.handlers) >= 2

    def test_global_instance(self):
        from core.logger import log
        assert log is not None
        assert hasattr(log, 'info')
        assert hasattr(log, 'error')
