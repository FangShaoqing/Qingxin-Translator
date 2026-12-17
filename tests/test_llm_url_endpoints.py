"""Tests for F2 endpoint URL resolution and F1 terminology prompt injection."""

from unittest.mock import patch

from core.llm_translator import LLMTranslator


def _url(raw):
    with patch("core.llm_translator.config") as mock_cfg:
        mock_cfg.get.return_value = raw
        return LLMTranslator()._build_api_url()


class TestEndpointResolution:
    def test_deepseek_v1(self):
        assert _url("https://api.deepseek.com/v1") == \
            "https://api.deepseek.com/v1/chat/completions"

    def test_trailing_slash(self):
        assert _url("https://api.deepseek.com/v1/") == \
            "https://api.deepseek.com/v1/chat/completions"

    def test_complete_endpoint_unchanged(self):
        assert _url("https://api.example.com/v1/chat/completions") == \
            "https://api.example.com/v1/chat/completions"

    def test_v1beta_openai(self):
        assert _url("https://generativelanguage.googleapis.com/v1beta/openai") == \
            "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"

    def test_compatible_mode_v1(self):
        assert _url("https://dashscope.aliyuncs.com/compatible-mode/v1") == \
            "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"

    def test_azure_deployment_preserves_query(self):
        raw = ("https://demo.openai.azure.com/openai/deployments/gpt4/"
               "chat/completions?api-version=2024-02-01")
        # 已含完整路径 + query：保持不变
        assert _url(raw) == raw
        raw2 = "https://demo.openai.azure.com/openai/deployments/gpt4?api-version=2024-02-01"
        assert _url(raw2) == (
            "https://demo.openai.azure.com/openai/deployments/gpt4/"
            "chat/completions?api-version=2024-02-01")

    def test_root_and_empty(self):
        assert _url("https://api.example.com") == \
            "https://api.example.com/v1/chat/completions"
        assert _url("") == ""


class TestTerminologyPrompt:
    def test_glossary_injected_in_system_or_user_prompt(self):
        with patch("core.llm_translator.config") as mock_cfg:
            mock_cfg.get.return_value = "https://api.example.com/v1"
            translator = LLMTranslator()
            payload = translator._build_payload(
                "青欣翻译", "zh", "en", stream=False,
                terminology=[{"source": "青欣", "target": "Qingxin"}])
        messages = payload["messages"]
        joined = "\n".join(m.get("content", "") for m in messages)
        assert "青欣" in joined and "Qingxin" in joined

    def test_no_terminology_no_glossary_block(self):
        with patch("core.llm_translator.config") as mock_cfg:
            mock_cfg.get.return_value = "https://api.example.com/v1"
            translator = LLMTranslator()
            payload = translator._build_payload("hello", "en", "zh", stream=False)
        joined = "\n".join(m.get("content", "") for m in payload["messages"])
        assert "术语表" not in joined
