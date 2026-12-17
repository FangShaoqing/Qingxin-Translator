"""
Tests for core.ocr module
"""

from unittest.mock import Mock, patch

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.ocr import WindowsOcr, normalize_ocr_text, _prepare_ocr_candidates


@pytest.fixture(autouse=True)
def _disable_persistent_worker(monkeypatch):
    ocr = WindowsOcr()
    ocr.close()
    monkeypatch.setattr(ocr, "_persistent_enabled", False)
    yield
    ocr.close()


def _non_blank_png(width=200, height=50):
    import io
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([10, 10, width - 10, height - 10], fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class TestWindowsOcr:
    """Test WindowsOcr class"""

    def test_singleton(self):
        a = WindowsOcr()
        b = WindowsOcr()
        assert a is b

    def test_not_available_when_script_missing(self):
        ocr = WindowsOcr()
        # 重置缓存状态，模拟全新实例
        ocr._available = None
        # 指向不存在的脚本
        original_path = ocr._script_path
        ocr._script_path = Path("nonexistent.ps1")
        try:
            assert ocr._check_available() is False
        finally:
            ocr._script_path = original_path

    @patch('subprocess.run')
    def test_ocr_success_base64(self, mock_run):
        import base64
        text = "你好世界"
        b64 = base64.b64encode(text.encode("utf-8")).decode()

        mock_proc = Mock()
        mock_proc.stdout = f"__OCR_BASE64__:{b64}"
        mock_run.return_value = mock_proc

        ocr = WindowsOcr()
        ocr._available = True  # 重置缓存状态
        result = ocr.ocr_image(b"fake-image-bytes")
        assert result == "你好世界"

    @patch('subprocess.run')
    def test_ocr_empty(self, mock_run):
        mock_proc = Mock()
        mock_proc.stdout = "__OCR_EMPTY__"
        mock_run.return_value = mock_proc

        ocr = WindowsOcr()
        ocr._available = True
        result = ocr.ocr_image(b"fake-image-bytes")
        assert result == ""

    @patch('subprocess.run')
    def test_ocr_error(self, mock_run):
        import base64
        err_msg = "OCR engine failed"
        b64 = base64.b64encode(err_msg.encode("utf-8")).decode()

        mock_proc = Mock()
        mock_proc.stdout = f"__OCR_ERROR__:{b64}"
        mock_run.return_value = mock_proc

        ocr = WindowsOcr()
        ocr._available = True
        result = ocr.ocr_image(b"fake-image-bytes")
        assert result == ""

    @patch('subprocess.run')
    def test_ocr_timeout(self, mock_run):
        import subprocess
        mock_run.side_effect = subprocess.TimeoutExpired("powershell", 60)

        ocr = WindowsOcr()
        ocr._available = True
        result = ocr.ocr_image(b"fake-image-bytes")
        assert result == ""

    @patch('subprocess.run')
    def test_ocr_plain_text_fallback(self, mock_run):
        """兼容旧格式：直接输出纯文本"""
        mock_proc = Mock()
        mock_proc.stdout = "Hello World"
        mock_run.return_value = mock_proc

        ocr = WindowsOcr()
        ocr._available = True
        result = ocr.ocr_image(b"fake-image-bytes")
        assert result == "Hello World"

    @patch('subprocess.run')
    def test_ocr_hides_console_window(self, mock_run):
        import base64
        import subprocess
        b64 = base64.b64encode("你好".encode("utf-8")).decode()
        mock_proc = Mock()
        mock_proc.stdout = f"__OCR_BASE64__:{b64}"
        mock_run.return_value = mock_proc

        ocr = WindowsOcr()
        ocr._available = True
        ocr.ocr_image(b"fake-image-bytes")
        cmd = mock_run.call_args.args[0]
        assert "-WindowStyle" in cmd and "Hidden" in cmd
        flags = mock_run.call_args.kwargs.get("creationflags", 0)
        assert flags == getattr(subprocess, "CREATE_NO_WINDOW", 0)

    def test_prepare_candidates_upscales_and_inverts_dark_image(self):
        import io
        from PIL import Image

        img = Image.new("RGB", (200, 40), (20, 20, 20))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        candidates = _prepare_ocr_candidates(buf.getvalue())
        assert len(candidates) == 2
        with Image.open(io.BytesIO(candidates[0])) as prepared:
            assert prepared.width > 200
            assert prepared.height > 40
            # 深色底反色后应变为浅色底（均值接近白色）
            from PIL import ImageStat
            assert ImageStat.Stat(prepared.convert("L")).mean[0] > 200

    def test_prepare_candidates_falls_back_on_invalid_bytes(self):
        assert _prepare_ocr_candidates(b"not-an-image") == [b"not-an-image"]
        assert _prepare_ocr_candidates(b"") == []

    def test_ocr_retries_original_candidate_when_enhanced_empty(self):
        ocr = WindowsOcr()
        ocr._available = True
        calls = []

        def fake_recognize(data):
            calls.append(data)
            if len(calls) == 1:
                return "empty", ""
            return "text", "识别成功"

        with patch.object(ocr, '_recognize_once', side_effect=fake_recognize):
            result = ocr.ocr_image(_non_blank_png())
        assert result == "识别成功"
        assert len(calls) == 2

    def test_blank_image_skips_ocr(self):
        import io
        from PIL import Image
        img = Image.new("RGB", (200, 50), (245, 245, 245))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        ocr = WindowsOcr()
        ocr._available = True
        with patch.object(ocr, '_recognize_once') as mocked:
            assert ocr.ocr_image(buf.getvalue()) == ""
        mocked.assert_not_called()

    def test_persistent_worker_recognizes_via_server(self, monkeypatch):
        import base64
        text = "你好世界"
        b64 = base64.b64encode(text.encode("utf-8")).decode()

        class FakeStdin:
            def __init__(self):
                self.written = []

            def write(self, data):
                self.written.append(data)

            def flush(self):
                pass

        class FakePopen:
            calls = []

            def __init__(self, cmd, **kwargs):
                FakePopen.calls.append((cmd, kwargs))
                self.cmd = cmd
                self.stdin = FakeStdin()
                self.stdout = ["__OCR_READY__", f"__OCR_BASE64__:{b64}"]
                self.returncode = None

            def poll(self):
                return None

            def wait(self, timeout=None):
                self.returncode = 0
                return 0

            def kill(self):
                self.returncode = -9

        monkeypatch.setattr("core.ocr.subprocess.Popen", FakePopen)
        ocr = WindowsOcr()
        ocr._available = True
        ocr._persistent_enabled = True
        draw_png = _non_blank_png()
        result = ocr.ocr_image(draw_png)
        assert result == text
        assert "-Server" in FakePopen.calls[0][0]
        assert FakePopen.calls[0][1].get("creationflags") is not None

    def test_worker_crash_falls_back_to_oneshot(self, monkeypatch):
        class FakeStdin:
            def write(self, data):
                pass

            def flush(self):
                pass

        class FakePopen:
            def __init__(self, cmd, **kwargs):
                self.stdin = FakeStdin()
                self.stdout = ["__OCR_READY__"]  # EOF immediately after ready
                self.returncode = None

            def poll(self):
                return None

            def wait(self, timeout=None):
                self.returncode = 0
                return 0

            def kill(self):
                pass

        monkeypatch.setattr("core.ocr.subprocess.Popen", FakePopen)
        ocr = WindowsOcr()
        ocr._available = True
        ocr._persistent_enabled = True
        with patch.object(ocr, "_recognize_once", return_value=("text", "回退成功")) as fallback:
            status, value = ocr._recognize_with_fallback(_non_blank_png())
        assert (status, value) == ("text", "回退成功")
        fallback.assert_called_once()

    def test_worker_timeout_falls_back_to_oneshot(self, monkeypatch):
        class FakeStdin:
            def write(self, data):
                pass

            def flush(self):
                pass

        class FakePopen:
            def __init__(self, cmd, **kwargs):
                self.stdin = FakeStdin()
                self.stdout = ["__OCR_READY__"]
                self.returncode = None

            def poll(self):
                return None

            def wait(self, timeout=None):
                self.returncode = 0
                return 0

            def kill(self):
                self.returncode = -9

        monkeypatch.setattr("core.ocr.subprocess.Popen", FakePopen)
        ocr = WindowsOcr()
        ocr._available = True
        ocr._persistent_enabled = True
        ocr._worker_request_timeout = 0.05
        with patch.object(ocr, "_recognize_once", return_value=("text", "超时回退")) as fallback:
            status, value = ocr._recognize_with_fallback(_non_blank_png())
        assert (status, value) == ("text", "超时回退")
        fallback.assert_called_once()

    def test_worker_start_failure_falls_back_to_oneshot(self, monkeypatch):
        def boom(*args, **kwargs):
            raise OSError("no powershell")

        monkeypatch.setattr("core.ocr.subprocess.Popen", boom)
        ocr = WindowsOcr()
        ocr._available = True
        ocr._persistent_enabled = True
        with patch.object(ocr, "_recognize_once", return_value=("text", "启动回退")) as fallback:
            status, value = ocr._recognize_with_fallback(_non_blank_png())
        assert (status, value) == ("text", "启动回退")
        fallback.assert_called_once()


class TestNormalizeOcrText:
    def test_removes_spaces_between_cjk_chars(self):
        assert normalize_ocr_text("你 好 世 界") == "你好世界"
        assert normalize_ocr_text("中 文 测 试\n第 二 行") == "中文测试\n第二行"

    def test_collapses_punctuation_spaces_and_preserves_latin(self):
        assert normalize_ocr_text("你 好 ， 世 界 ！") == "你好，世界！"
        assert normalize_ocr_text("Hello   World  !") == "Hello World!"
        assert normalize_ocr_text("你 好 Hello 世 界") == "你好 Hello 世界"

    def test_strips_lines_and_handles_empty(self):
        assert normalize_ocr_text("  你好  \r\n\r\n  世界  ") == "你好\n\n世界"
        assert normalize_ocr_text("") == ""
        assert normalize_ocr_text(None) == ""
