"""Tests for A1 TranslationService: direction rules, hooks, fallback, cancel, streaming."""

import threading


from app.errors import TranslationCancelledError
from core.translator import TranslationResult
from services.translation import TranslationService


class FakeConfig:
    def __init__(self, **values):
        self.values = {
            "source_lang": "auto",
            "target_lang": "zh",
            "use_streaming": True,
            "bing_fallback_enabled": False,
            "use_builtin_terminology": False,
            "custom_terminology": [],
        }
        self.values.update(values)

    def get(self, key, default=None):
        return self.values.get(key, default)


class FakeEngine:
    def __init__(self, engine_name="online", result=None, chunks=None, error=None):
        self.engine_name = engine_name
        self.result = result
        self.chunks = chunks
        self.error = error
        self.calls = []

    def _build(self, text, source_lang, target_lang):
        if self.error:
            raise self.error
        if self.result is not None:
            return self.result
        return TranslationResult(
            source_text=text, translated_text=f"{source_lang}->{target_lang}",
            source_lang=source_lang, target_lang=target_lang,
            engine=self.engine_name, success=True)

    def translate(self, text, source_lang, target_lang, is_mixed=False,
                  terminology=None, cancel_event=None):
        self.calls.append(("translate", text, source_lang, target_lang, is_mixed, terminology))
        return self._build(text, source_lang, target_lang)

    def translate_stream(self, text, source_lang, target_lang, on_chunk,
                         terminology=None, cancel_event=None):
        self.calls.append(("stream", text, source_lang, target_lang, terminology))
        if self.chunks is not None:
            for c in self.chunks:
                if cancel_event is not None and cancel_event.is_set():
                    raise TranslationCancelledError("cancelled")
                on_chunk(c)
            return TranslationResult(
                source_text=text, translated_text="".join(self.chunks),
                source_lang=source_lang, target_lang=target_lang,
                engine=self.engine_name, success=True)
        result = self._build(text, source_lang, target_lang)
        if result.success and on_chunk:
            on_chunk(result.translated_text)
        return result


def _make(primary=None, fallback=None, cfg=None, **kwargs):
    history, copied = [], []
    service = TranslationService(
        primary=primary or FakeEngine(),
        fallback=fallback,
        config_store=cfg or FakeConfig(),
        history_sink=lambda *a: history.append(a),
        auto_copy=copied.append,
        detector=lambda text: "zh" if any('一' <= c <= '鿿' for c in text) else "en",
        **kwargs,
    )
    return service, history, copied


class TestDirections:
    def test_auto_zh_to_en(self):
        svc, history, copied = _make()
        r = svc.translate("你好")
        assert r.success and r.source_lang == "zh" and r.target_lang == "en"
        assert len(history) == 1 and copied == ["zh->en"]

    def test_auto_en_to_zh(self):
        svc, _, _ = _make()
        r = svc.translate("hello")
        assert r.source_lang == "en" and r.target_lang == "zh"

    def test_mixed_auto_goes_english(self):
        svc, _, _ = _make()
        r = svc.translate("你好 hello")
        assert r.target_lang == "en"

    def test_explicit_ja_to_zh(self):
        svc, _, _ = _make()
        r = svc.translate("こんにちは", source_lang="ja", target_lang="zh")
        assert r.source_lang == "ja" and r.target_lang == "zh"

    def test_same_language_returns_original_without_engine(self):
        engine = FakeEngine()
        svc, history, copied = _make(primary=engine)
        chunks = []
        r = svc.translate("hello", source_lang="en", target_lang="en", on_chunk=chunks.append)
        assert r.success and r.translated_text == "hello"
        assert engine.calls == []
        assert chunks == ["hello"]
        assert len(history) == 1 and copied == ["hello"]

    def test_empty_text_error_localized(self):
        svc, history, copied = _make()
        r = svc.translate("   ")
        assert not r.success and r.error_code == "empty_text"
        assert "输入" in r.error_message or "文本" in r.error_message
        assert history == [] and copied == []


class TestTerminology:
    def test_custom_terms_injected(self):
        cfg = FakeConfig(custom_terminology=[{"source": "青欣", "target": "Qingxin"}])
        engine = FakeEngine()
        svc, _, _ = _make(primary=engine, cfg=cfg)
        svc.translate("青欣翻译")
        call = engine.calls[0]
        terms = call[-1]
        assert {"source": "青欣", "target": "Qingxin"} in terms

    def test_builtin_terms_only_when_enabled(self):
        engine = FakeEngine()
        svc, _, _ = _make(primary=engine, cfg=FakeConfig())
        svc.translate("微信好用")
        assert engine.calls[0][-1] == []

        engine2 = FakeEngine()
        svc2, _, _ = _make(primary=engine2, cfg=FakeConfig(use_builtin_terminology=True))
        svc2.translate("微信好用")
        assert any(t["source"] == "微信" for t in engine2.calls[0][-1])


class TestStreamingAndCancel:
    def test_streaming_chunks_emitted_and_hooks_once(self):
        engine = FakeEngine(chunks=["你", "好"])
        svc, history, copied = _make(primary=engine)
        chunks = []
        r = svc.translate("hello", on_chunk=chunks.append)
        assert chunks == ["你", "好"]
        assert r.translated_text == "你好"
        assert len(history) == 1 and len(copied) == 1

    def test_non_streaming_single_chunk(self):
        engine = FakeEngine(result=TranslationResult(
            source_text="hello", translated_text="你好", source_lang="en",
            target_lang="zh", engine="online", success=True))
        svc, _, _ = _make(primary=engine, cfg=FakeConfig(use_streaming=False))
        chunks = []
        svc.translate("hello", on_chunk=chunks.append)
        assert chunks == ["你好"]
        assert engine.calls[0][0] == "translate"

    def test_cancel_stops_and_skips_hooks_and_fallback(self):
        event = threading.Event()
        engine = FakeEngine(chunks=["a", "b"])
        fallback = FakeEngine(engine_name="bing")
        svc, history, copied = _make(primary=engine, fallback=fallback,
                                     cfg=FakeConfig(bing_fallback_enabled=True))
        chunks = []

        def on_chunk(c):
            chunks.append(c)
            event.set()

        r = svc.translate("hello", on_chunk=on_chunk, cancel_event=event)
        assert r.cancelled is True and not r.success
        assert chunks == ["a"]
        assert history == [] and copied == []
        assert fallback.calls == []


class TestFallback:
    def test_fallback_disabled_by_default(self):
        fallback = FakeEngine(engine_name="bing")
        primary = FakeEngine(error=RuntimeError("boom"))
        svc, history, _ = _make(primary=primary, fallback=fallback)
        r = svc.translate("hello")
        assert not r.success
        assert fallback.calls == []
        assert history == []

    def test_fallback_enabled_marks_used_fallback(self):
        fallback = FakeEngine(engine_name="bing")
        primary = FakeEngine(error=RuntimeError("boom"))
        svc, history, copied = _make(
            primary=primary, fallback=fallback,
            cfg=FakeConfig(bing_fallback_enabled=True))
        chunks = []
        r = svc.translate("hello", on_chunk=chunks.append)
        assert r.success and r.used_fallback is True and r.engine == "bing"
        assert chunks == ["en->zh"]
        assert len(history) == 1 and copied == ["en->zh"]

    def test_bing_failure_returns_error(self):
        fallback = FakeEngine(engine_name="bing", error=RuntimeError("network down"))
        primary = FakeEngine(error=RuntimeError("boom"))
        svc, _, _ = _make(primary=primary, fallback=fallback,
                          cfg=FakeConfig(bing_fallback_enabled=True))
        r = svc.translate("hello")
        assert not r.success
        assert r.error_code in ("network_error", "unknown", "")
        assert r.error_message


def test_default_auto_copy_and_history_not_duplicated_on_failure():
    engine = FakeEngine(error=RuntimeError("401 unauthorized"))
    svc, history, copied = _make(primary=engine)
    r = svc.translate("hello")
    assert not r.success
    assert history == [] and copied == []
    assert r.error_code == "unauthorized" or "密钥" in r.error_message or "鉴权" in r.error_message
