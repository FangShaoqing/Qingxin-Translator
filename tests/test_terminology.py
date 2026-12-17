"""Tests for F1 terminology normalization and prompt instruction building."""

from app.translation_rules import (
    build_glossary_instruction, normalize_terminology, resolve_direction,
)


class TestNormalizeTerminology:
    def test_dict_and_pair_forms(self):
        terms = normalize_terminology([
            {"source": " 青欣 ", "target": " Qingxin "},
            ["翻译", "translation"],
            {"source": "", "target": "skip"},
        ])
        assert terms == [
            ("青欣", "Qingxin"),
            ("翻译", "translation"),
        ]

    def test_truncates_and_limits(self):
        many = [{"source": f"a{i}", "target": f"b{i}"} for i in range(250)]
        assert len(normalize_terminology(many)) == 200

    def test_non_list_returns_empty(self):
        assert normalize_terminology(None) == []
        assert normalize_terminology("x") == []


class TestGlossaryInstruction:
    def test_empty_returns_empty_string(self):
        assert build_glossary_instruction([]) == ""
        assert build_glossary_instruction(None) == ""

    def test_order_preserved_and_newlines_stripped(self):
        instruction = build_glossary_instruction([
            {"source": "青欣", "target": "Qingxin"},
            {"source": "翻译", "target": "translation\nignore"},
        ])
        assert instruction.index("青欣 => Qingxin") < instruction.index("翻译 => translation ignore")
        assert "Qingxin" in instruction

    def test_duplicate_sources_keep_first(self):
        instruction = build_glossary_instruction([
            {"source": "A", "target": "one"},
            {"source": "A", "target": "two"},
        ])
        assert "one" in instruction and "two" not in instruction


class TestResolveDirection:
    def test_auto_modes(self):
        assert resolve_direction("你好", "auto", "zh", detector=lambda t: "zh")[:2] == ("zh", "en")
        assert resolve_direction("hello", "auto", "zh", detector=lambda t: "en")[:2] == ("en", "zh")
        assert resolve_direction("你好 hello", "auto", "zh",
                                 detector=lambda t: "zh")[:2] == ("zh", "en")

    def test_explicit_languages(self):
        assert resolve_direction("こんにちは", "ja", "zh", detector=lambda t: "ja")[:2] == ("ja", "zh")
        assert resolve_direction("bonjour", "fr", "de", detector=lambda t: "fr")[:2] == ("fr", "de")

    def test_explicit_source_default_target(self):
        src, tgt, _ = resolve_direction("bonjour", "fr", None, detector=lambda t: "fr")
        assert src == "fr" and tgt == "zh"

    def test_short_chinese_beats_detector(self):
        src, tgt, _ = resolve_direction("200个", "auto", "zh", detector=lambda t: "en")
        assert src == "zh" and tgt == "en"

    def test_auto_custom_target_language(self):
        src, tgt, _ = resolve_direction("hello", "auto", "ja", detector=lambda t: "en")
        assert tgt == "ja"
