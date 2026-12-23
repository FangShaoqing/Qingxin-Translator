"""
Qingxin Translator - Translation Service (services layer)

统一翻译管道：方向解析 → 主引擎（可流式/可取消）→ 可选降级 → 自动复制/历史钩子。
不依赖 webview / ctypes / subprocess / httpx / peewee（引擎由组合根或调用方注入）。
"""

from dataclasses import dataclass
from typing import Callable, Optional

from app.errors import (
    ERROR_MESSAGES, TranslationCancelledError, localize_error_message,
)
from app.translation_rules import resolve_direction
from core.logger import log, redact_text
from core.translator import TranslationResult


@dataclass
class TranslationEvent:
    """轻量翻译事件：chunk / done / error"""
    type: str
    text: str = ""
    error: str = ""
    error_code: str = ""
    cancelled: bool = False


def _default_detector(text: str) -> str:
    try:
        from core.language_detector import language_detector
        return language_detector.detect(text)
    except Exception:
        return "unknown"


class TranslationService:
    """翻译用例编排（引擎、配置、记录/剪贴板钩子全部可注入）。"""

    def __init__(self, primary=None, fallback=None, config_store=None,
                 history_sink: Optional[Callable] = None,
                 auto_copy: Optional[Callable] = None,
                 detector: Optional[Callable] = None,
                 terminology_provider: Optional[Callable] = None,
                 usage_sink: Optional[Callable] = None):
        self._primary = primary
        self._fallback = fallback
        self._config = config_store
        self._history_sink = history_sink
        self._auto_copy = auto_copy
        self._usage_sink = usage_sink
        self._detector = detector or _default_detector
        self._terminology_provider = terminology_provider

    # ---- 依赖延迟解析（保持测试可注入、不引入导入副作用） ----
    @property
    def config(self):
        if self._config is None:
            from app.config import config as global_config
            self._config = global_config
        return self._config

    @property
    def primary(self):
        if self._primary is None:
            from core.llm_translator import llm_translator
            self._primary = llm_translator
        return self._primary

    def _get_fallback(self):
        if self._fallback is None:
            from core.bing_translator import bing_translator
            self._fallback = bing_translator
        return self._fallback

    def _collect_terminology(self, text: str, explicit_terms=None) -> list:
        if explicit_terms is not None:
            return list(explicit_terms)
        if self._terminology_provider is not None:
            try:
                return list(self._terminology_provider(text) or [])
            except Exception as e:
                log.debug(f"Terminology provider failed: {e}")
                return []
        terms = []
        cfg = self.config
        if cfg.get("use_builtin_terminology", False):
            try:
                from core.terminology import TERMINOLOGY
                terms.extend(
                    {"source": zh, "target": en}
                    for zh, en in TERMINOLOGY.items()
                    if zh and zh in (text or "")
                )
            except Exception as e:
                log.debug(f"Builtin terminology unavailable: {e}")
        custom = cfg.get("custom_terminology", []) or []
        if isinstance(custom, list):
            terms.extend(custom)
        return terms

    @staticmethod
    def _emit(on_event, event: TranslationEvent) -> None:
        if on_event is None:
            return
        try:
            on_event(event)
        except Exception as e:
            log.debug(f"Translation event callback failed: {e}")

    def _invoke_engine(self, engine, text, source_lang, target_lang, is_mixed,
                       on_chunk, cancel_event, terminology, streaming):
        if streaming and hasattr(engine, "translate_stream"):
            return engine.translate_stream(
                text, source_lang, target_lang, on_chunk,
                terminology=terminology, cancel_event=cancel_event)
        return engine.translate(
            text, source_lang, target_lang, is_mixed=is_mixed,
            terminology=terminology, cancel_event=cancel_event)

    def translate(self, text: str, source_lang=None, target_lang=None,
                  on_chunk: Optional[Callable[[str], None]] = None,
                  on_event: Optional[Callable[[TranslationEvent], None]] = None,
                  cancel_event=None, terminology=None,
                  allow_fallback: Optional[bool] = None) -> TranslationResult:
        """执行翻译并返回最终结果；chunk 通过回调/事件推送。"""
        if not text or not text.strip():
            result = TranslationResult(
                source_text=text or "", translated_text="",
                source_lang=source_lang or "auto", target_lang=target_lang or "zh",
                engine=getattr(self.primary, "engine_name", "online"),
                success=False, error_message=ERROR_MESSAGES["empty_text"],
                error_code="empty_text",
            )
            self._emit(on_event, TranslationEvent("error", error=result.error_message,
                                                  error_code="empty_text"))
            return result

        cfg = self.config
        if source_lang is None:
            source_lang = cfg.get("source_lang", "auto")
        if target_lang is None:
            target_lang = cfg.get("target_lang", "zh")
        resolved_src, resolved_tgt, is_mixed = resolve_direction(
            text, source_lang, target_lang, detector=self._detector)
        log.info(
            f"Translation direction: {resolved_src} -> {resolved_tgt} "
            f"(mixed={is_mixed}, text {redact_text(text)})")

        engine = self.primary
        engine_name = getattr(engine, "engine_name", "online")
        # 源=目标且非中英混合：原样返回
        if resolved_src == resolved_tgt and not is_mixed:
            if on_chunk:
                try:
                    on_chunk(text)
                except Exception as e:
                    log.debug(f"on_chunk failed: {e}")
            self._emit(on_event, TranslationEvent("chunk", text=text))
            result = TranslationResult(
                source_text=text, translated_text=text,
                source_lang=resolved_src, target_lang=resolved_tgt,
                engine=engine_name, success=True)
            self._finalize(result)
            self._emit(on_event, TranslationEvent("done", text=text))
            return result

        terms = self._collect_terminology(text, terminology)
        streaming = bool(cfg.get("use_streaming", True)) and on_chunk is not None
        accumulated = []

        def wrapped_chunk(chunk: str):
            if cancel_event is not None and cancel_event.is_set():
                raise TranslationCancelledError(ERROR_MESSAGES["cancelled"])
            accumulated.append(chunk)
            if on_chunk:
                try:
                    on_chunk(chunk)
                except Exception as e:
                    log.debug(f"on_chunk failed: {e}")
            self._emit(on_event, TranslationEvent("chunk", text=chunk))

        try:
            result = self._invoke_engine(
                engine, text, resolved_src, resolved_tgt, is_mixed,
                wrapped_chunk, cancel_event, terms, streaming)
        except TranslationCancelledError:
            result = TranslationResult(
                source_text=text, translated_text="",
                source_lang=resolved_src, target_lang=resolved_tgt,
                engine=engine_name, success=False,
                error_message=ERROR_MESSAGES["cancelled"],
                error_code="cancelled", cancelled=True)
        except Exception as e:
            code, message = localize_error_message(str(e))
            result = TranslationResult(
                source_text=text, translated_text="",
                source_lang=resolved_src, target_lang=resolved_tgt,
                engine=engine_name, success=False,
                error_message=message, error_code=code)

        if result.success:
            # 非流式路径：把完整译文作为单个 chunk 通知前端
            if on_chunk and not accumulated:
                try:
                    on_chunk(result.translated_text)
                except Exception as e:
                    log.debug(f"on_chunk failed: {e}")
                self._emit(on_event, TranslationEvent("chunk", text=result.translated_text))
            self._finalize(result)
            self._emit(on_event, TranslationEvent("done", text=result.translated_text))
            return result

        if result.cancelled or (cancel_event is not None and cancel_event.is_set()):
            cancelled_result = result if result.cancelled else TranslationResult(
                source_text=text, translated_text="",
                source_lang=resolved_src, target_lang=resolved_tgt,
                engine=engine_name, success=False,
                error_message=ERROR_MESSAGES["cancelled"],
                error_code="cancelled", cancelled=True)
            self._emit(on_event, TranslationEvent(
                "error", error=cancelled_result.error_message,
                error_code="cancelled", cancelled=True))
            return cancelled_result

        # 只有尚未推送任何片段时才允许降级（避免与已输出内容冲突）
        fallback_enabled = (
            bool(cfg.get("bing_fallback_enabled", False))
            if allow_fallback is None else bool(allow_fallback)
        )
        if fallback_enabled and not accumulated:
            log.warning(f"Primary engine failed: {redact_text(result.error_message)}; trying Bing fallback")
            try:
                fb = self._get_fallback()
                fb_result = fb.translate(
                    text, resolved_src, resolved_tgt, is_mixed=is_mixed)
            except Exception as e:
                log.warning(f"Bing fallback error: {e}")
                fb_result = None
            if fb_result is not None and fb_result.success:
                fb_result.used_fallback = True
                fb_result.fallback_reason = result.error_message
                if on_chunk:
                    try:
                        on_chunk(fb_result.translated_text)
                    except Exception as e:
                        log.debug(f"on_chunk failed: {e}")
                    self._emit(on_event, TranslationEvent(
                        "chunk", text=fb_result.translated_text))
                self._finalize(fb_result)
                self._emit(on_event, TranslationEvent("done", text=fb_result.translated_text))
                log.info(f"Bing fallback success: {redact_text(fb_result.translated_text)}")
                return fb_result

        # 统一本地化（引擎可能已本地化；这里保留原始错误在 debug 日志）
        code = result.error_code or localize_error_message(result.error_message)[0]
        localized = localize_error_message(result.error_message, code=code)[1]
        if localized != result.error_message:
            result.error_code = code
            result.error_message = localized
        log.debug(f"Translation failed: code={code}, raw={redact_text(result.error_message)}")
        self._emit(on_event, TranslationEvent(
            "error", error=result.error_message, error_code=code))
        return result

    def _finalize(self, result: TranslationResult) -> None:
        """成功后写入历史并自动复制（各一次；钩子异常不影响翻译结果）。"""
        if not result.success:
            return
        if self._auto_copy is not None:
            try:
                self._auto_copy(result.translated_text)
            except Exception as e:
                log.warning(f"Auto copy hook failed: {e}")
        if self._history_sink is not None:
            try:
                self._history_sink(
                    result.source_text, result.translated_text,
                    result.source_lang, result.target_lang, result.engine)
            except Exception as e:
                log.warning(f"History hook failed: {e}")
        if self._usage_sink is not None and getattr(result, "usage", None):
            try:
                self._usage_sink(result)
            except Exception as e:
                log.warning(f"Usage hook failed: {e}")
