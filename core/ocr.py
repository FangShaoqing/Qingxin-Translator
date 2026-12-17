"""
Qingxin Translator - Windows OCR Engine
使用 Windows 10/11 自带 OCR（Windows.Media.Ocr）识别图片中的文字

零依赖方案：通过 PowerShell 调用系统 WinRT OCR，无需额外模型或 Python 包。
为提高连续识别速度，默认复用常驻 PowerShell 会话（-Server），异常时回退单次调用。
"""

import base64
import io
import queue
import re
import subprocess
import tempfile
import threading
from pathlib import Path

from core.logger import log, redact_text, log_debug_text

_CJK_CHARS = (
    r"⺀-鿿豈-﫿぀-ヿ가-힯"
    r"　-〿＀-￯"
)
_CJK_TAIL_PUNCT = r"[，。！？；：、,.!?;:）】》」』”’]"
_CJK_HEAD_PUNCT = r"[（【《「『“‘]"
_HSPACE_RE = re.compile(r"[ \t 　]+")
_CJK_SPACE_RE = re.compile(rf"(?<=[{_CJK_CHARS}]) (?=[{_CJK_CHARS}])")
_SPACE_BEFORE_PUNCT_RE = re.compile(rf" (?={_CJK_TAIL_PUNCT})")
_SPACE_AFTER_OPEN_RE = re.compile(rf"(?<={_CJK_HEAD_PUNCT}) ")


def _prepare_ocr_candidates(image_bytes: bytes) -> list:
    """生成 OCR 候选图：深色反色、灰度增强、小图放大并留白，原图作为兜底。"""
    if not image_bytes:
        return []
    candidates = []
    try:
        from PIL import Image, ImageOps, ImageStat
        with Image.open(io.BytesIO(image_bytes)) as img:
            img.load()
            rgb = img.convert("RGB")
            w, h = rgb.size
            if w < 4 or h < 4:
                return [image_bytes]
            gray = ImageOps.grayscale(rgb)
            mean_lum = ImageStat.Stat(gray).mean[0]
            if mean_lum < 110:
                gray = ImageOps.invert(gray)
            gray = ImageOps.autocontrast(gray, cutoff=1)
            scale = 1
            if max(w, h) < 1600:
                scale = 2
            if max(w, h) < 900:
                scale = 3
            if h <= 64 or w < 260:
                scale = max(scale, 4)
            if scale > 1:
                tw = min(4096, max(1, int(round(w * scale))))
                th = min(4096, max(1, int(round(h * scale))))
                gray = gray.resize((tw, th), Image.Resampling.LANCZOS)
            pad = 16
            canvas = Image.new("L", (gray.width + pad * 2, gray.height + pad * 2), 255)
            canvas.paste(gray, (pad, pad))
            buf = io.BytesIO()
            canvas.save(buf, format="PNG")
            candidates.append(buf.getvalue())
    except Exception as e:
        log.debug(f"OCR preprocessing skipped: {e}")
        return [image_bytes]
    if candidates and candidates[0] != image_bytes:
        candidates.append(image_bytes)
    return candidates or [image_bytes]


def _is_blank_image(image_bytes: bytes) -> bool:
    """近乎纯色的图片（空白选区等）直接判空，避免启动 OCR 白耗时间。"""
    try:
        from PIL import Image, ImageStat
        with Image.open(io.BytesIO(image_bytes)) as img:
            img.load()
            gray = img.convert("L")
            lo, hi = gray.getextrema()
            if hi - lo > 4:
                return False
            return ImageStat.Stat(gray).stddev[0] < 1.0
    except Exception:
        return False


def normalize_ocr_text(text: str) -> str:
    """Normalize Windows OCR output.

    Windows OCR joins CJK glyphs with spaces (e.g. "你 好 世 界") and can leave
    stray spaces around punctuation. Collapse horizontal spaces and drop spaces
    between CJK characters/punctuation while preserving single spaces between
    Latin words and around Latin words in mixed text.
    """
    if not text:
        return ""
    normalized = str(text).replace("\r\n", "\n").replace("\r", "\n")
    lines = []
    for raw_line in normalized.split("\n"):
        line = raw_line.strip()
        line = _HSPACE_RE.sub(" ", line)
        line = _CJK_SPACE_RE.sub("", line)
        line = _SPACE_BEFORE_PUNCT_RE.sub("", line)
        line = _SPACE_AFTER_OPEN_RE.sub("", line)
        lines.append(line)
    return "\n".join(lines).strip()


class WindowsOcr:
    """Windows 自带 OCR 引擎（线程安全）"""

    _instance = None
    _persistent_enabled = True
    _worker_start_timeout = 8.0
    _worker_request_timeout = 30.0

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._available = None  # 懒检测
        self._lock = threading.Lock()
        self._script_path = Path(__file__).parent / "ocr.ps1"
        self._worker_proc = None
        self._worker_queue = None
        self._worker_reader = None
        self._initialized = True

    def _check_available(self) -> bool:
        """检查 OCR 脚本是否存在"""
        if self._available is not None:
            return self._available
        self._available = self._script_path.exists()
        if not self._available:
            log.warning(f"OCR script not found: {self._script_path}")
        return self._available

    @staticmethod
    def _parse_output(output: str):
        output = (output or "").strip()
        if output.startswith("__OCR_BASE64__:"):
            b64_data = output[len("__OCR_BASE64__:"):].strip()
            text = base64.b64decode(b64_data).decode("utf-8", errors="replace")
            return "text", normalize_ocr_text(text)
        if output.startswith("__OCR_ERROR__:"):
            b64_data = output[len("__OCR_ERROR__:"):].strip()
            try:
                err_msg = base64.b64decode(b64_data).decode("utf-8", errors="replace")
            except Exception:
                err_msg = b64_data
            return "error", err_msg
        if "__OCR_EMPTY__" in output:
            return "empty", ""
        if output:
            return "text", normalize_ocr_text(output)
        return "empty", ""

    def _build_command(self, server: bool = False) -> list:
        cmd = [
            "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-WindowStyle", "Hidden",
            "-File", str(self._script_path),
        ]
        if server:
            cmd.append("-Server")
        return cmd

    def _recognize_once(self, image_bytes: bytes):
        """单次 PowerShell 调用（回退路径），返回 (status, text/err)。"""
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp.write(image_bytes)
            tmp_path = tmp.name
        try:
            cmd = self._build_command(server=False) + ["-ImagePath", tmp_path]
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.run(
                cmd,
                capture_output=True,
                timeout=60,
                encoding="utf-8",
                errors="replace",
                creationflags=creationflags
            )
            return self._parse_output(proc.stdout)
        finally:
            try:
                Path(tmp_path).unlink(missing_ok=True)
            except Exception:
                pass

    @staticmethod
    def _reader_loop(proc, out_queue):
        try:
            for line in proc.stdout:
                line = line.strip()
                if line:
                    out_queue.put(line)
        except Exception:
            pass
        finally:
            out_queue.put(None)

    def _stop_worker(self, graceful: bool = True) -> None:
        proc = self._worker_proc
        self._worker_proc = None
        self._worker_queue = None
        self._worker_reader = None
        if proc is None:
            return
        if graceful:
            try:
                if proc.stdin:
                    proc.stdin.write("__EXIT__\n")
                    proc.stdin.flush()
            except Exception:
                pass
        try:
            proc.wait(timeout=1.0 if graceful else 0.1)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=1.0)
            except Exception:
                pass

    def _ensure_worker(self) -> bool:
        if self._worker_proc is not None and self._worker_proc.poll() is None:
            return True
        self._stop_worker(graceful=False)
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.Popen(
                self._build_command(server=True),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creationflags,
            )
        except Exception as e:
            log.warning(f"OCR worker start failed, using one-shot mode: {e}")
            return False
        out_queue = queue.Queue()
        reader = threading.Thread(
            target=self._reader_loop, args=(proc, out_queue),
            daemon=True, name="OcrWorkerReader")
        reader.start()
        try:
            ready = out_queue.get(timeout=self._worker_start_timeout)
        except queue.Empty:
            ready = None
        if ready != "__OCR_READY__":
            log.warning("OCR worker did not become ready, using one-shot mode")
            try:
                proc.kill()
            except Exception:
                pass
            self._stop_worker(graceful=False)
            return False
        self._worker_proc = proc
        self._worker_queue = out_queue
        self._worker_reader = reader
        log.info("OCR persistent worker started")
        return True

    def _recognize_via_worker(self, image_bytes: bytes):
        """常驻 worker 识别；worker 不可用返回 ("unavailable", "") 由调用方回退。"""
        if not self._ensure_worker():
            return "unavailable", ""
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp.write(image_bytes)
            tmp_path = tmp.name
        try:
            proc = self._worker_proc
            if proc is None or proc.poll() is not None:
                self._stop_worker(graceful=False)
                return "unavailable", ""
            try:
                proc.stdin.write(tmp_path + "\n")
                proc.stdin.flush()
            except Exception:
                self._stop_worker(graceful=False)
                return "unavailable", ""
            try:
                line = self._worker_queue.get(timeout=self._worker_request_timeout)
            except queue.Empty:
                log.error("OCR worker timed out")
                self._stop_worker(graceful=False)
                return "timeout", ""
            if line is None:
                log.warning("OCR worker exited unexpectedly, falling back")
                self._stop_worker(graceful=False)
                return "unavailable", ""
            return self._parse_output(line)
        finally:
            try:
                Path(tmp_path).unlink(missing_ok=True)
            except Exception:
                pass

    def _recognize_with_fallback(self, image_bytes: bytes):
        if self._persistent_enabled:
            status, value = self._recognize_via_worker(image_bytes)
            if status == "timeout":
                log.warning("OCR worker timed out, retrying one-shot")
                return self._recognize_once(image_bytes)
            if status != "unavailable":
                return status, value
        return self._recognize_once(image_bytes)

    def close(self) -> None:
        """关闭常驻 PowerShell 会话（退出应用或测试清理时调用）。"""
        try:
            self._stop_worker(graceful=True)
        except Exception:
            pass

    def ocr_image(self, image_bytes: bytes) -> str:
        """
        识别图片中的文字

        Args:
            image_bytes: 图片原始字节（PNG/JPEG 等）

        Returns:
            str: 识别出的文本（可能为空）
        """
        if not self._check_available():
            return ""

        with self._lock:
            try:
                if _is_blank_image(image_bytes):
                    log.info("OCR: blank image skipped")
                    return ""
                candidates = _prepare_ocr_candidates(image_bytes)
                for index, candidate in enumerate(candidates):
                    try:
                        status, value = self._recognize_with_fallback(candidate)
                    except subprocess.TimeoutExpired:
                        log.error("OCR timed out")
                        return ""
                    except Exception as e:
                        log.error(f"OCR failed: {e}", exc_info=True)
                        return ""
                    if status == "text" and value:
                        log.info(f"OCR result: {redact_text(value)}")
                        log_debug_text("OCR result text", value)
                        return value
                    if status == "error":
                        log.warning(f"OCR error (candidate {index}): {value}")
                log.info("OCR: no text recognized")
                return ""
            except Exception as e:
                log.error(f"OCR failed: {e}", exc_info=True)
                return ""


# 全局实例
ocr_engine = WindowsOcr()
