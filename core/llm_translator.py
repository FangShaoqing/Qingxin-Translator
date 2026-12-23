"""
Qingxin Translator - LLM Online Translation Engine
大模型在线翻译引擎
支持 OpenAI 兼容 API（如 ChatGPT、Deepseek、本地 Ollama 等）
"""

import json
import re
import threading
from typing import Optional, Callable
from urllib.parse import urlsplit, urlunsplit

try:
    import httpx
    HTTPX_AVAILABLE = True
except ImportError:
    HTTPX_AVAILABLE = False

from core.translator import TranslatorEngine, TranslationEngine, TranslationResult
from core.language_detector import language_detector
from core.logger import log, redact_text, log_debug_text
from core.token_usage import fill_usage
from app.config import config
from app.errors import (
    ERROR_MESSAGES, TranslationCancelledError, localize_error_message,
)
from app.translation_rules import build_glossary_instruction


# 语言名称映射（用于提示词）
LANG_NAMES = {
    "zh": "中文",
    "en": "English",
    "ja": "日本語",
    "ko": "한국어",
    "fr": "Français",
    "de": "Deutsch",
    "es": "Español",
    "ru": "Русский",
    "it": "Italiano",
    "pt": "Português",
    "ar": "العربية",
}

DEFAULT_MAX_TOKENS = 1024
DEFAULT_MAX_TOKENS_CAP = 4096
MAX_TOKENS_LIMIT = 32768

# 已知接受 OpenAI 兼容扩展字段 thinking: {"type": "disabled"} 的模型族；
# 其它供应商/严格网关不发送该字段，避免 400（T3）。
THINKING_SUPPORTED_MODEL_PATTERNS = ("deepseek", "mimo")


def _supports_thinking_param(model: str) -> bool:
    name = (model or "").lower()
    return any(pattern in name for pattern in THINKING_SUPPORTED_MODEL_PATTERNS)


def _compute_max_tokens(text: str, cap=None) -> int:
    """按输入字符数估算 token 上限：至少 1024，不超过可配置的 cap（默认 4096）。"""
    try:
        cap_value = int(cap) if cap is not None else DEFAULT_MAX_TOKENS_CAP
    except (TypeError, ValueError):
        cap_value = DEFAULT_MAX_TOKENS_CAP
    cap_value = max(DEFAULT_MAX_TOKENS, min(cap_value, MAX_TOKENS_LIMIT))
    estimated = max(DEFAULT_MAX_TOKENS, len(text or "") * 3)
    return min(cap_value, estimated)


# 翻译提示词（平衡速度和质量）
SYSTEM_PROMPT_TEMPLATE = """You are a professional translator. Translate text from {source} to {target}.

Rules:
1. Output ONLY the translated text, nothing else.
2. Preserve original meaning accurately.
3. Keep proper nouns, brand names, and game titles as-is or use their well-known translations.
4. No explanations, no quotes, no extra formatting."""

# 译文质量模式提示词
TRANSLATE_MODE_PROMPTS = {
    "literal": SYSTEM_PROMPT_TEMPLATE,
    "paraphrase": """You are a professional translator. Translate text from {source} to {target} using free paraphrase.

Rules:
1. Output ONLY the translated text, nothing else.
2. Faithfully convey the meaning, but express it in a natural way that a native {target} speaker would use.
3. Do not stick rigidly to the original sentence structure.
4. Keep proper nouns, brand names, and game titles as-is or use their well-known translations.
5. No explanations, no quotes, no extra formatting.""",
    "polish": """You are a professional translator and editor. Translate text from {source} to {target} with careful polishing.

Rules:
1. Output ONLY the polished translated text, nothing else.
2. Faithfully preserve the original meaning.
3. Elevate the language: refine word choice, improve flow and rhythm, make it elegant and readable.
4. Keep proper nouns, brand names, and game titles as-is or use their well-known translations.
5. No explanations, no quotes, no extra formatting.""",
}


class LLMTranslator(TranslatorEngine):
    """
    大模型在线翻译引擎
    支持 OpenAI 兼容 API（流式 + 非流式）
    """
    
    def __init__(self):
        self._available = HTTPX_AVAILABLE
        self._client: Optional[httpx.Client] = None
        self._client_lock = threading.Lock()
    
    @property
    def engine_name(self) -> str:
        return "online"
    
    @property
    def engine_type(self) -> TranslationEngine:
        return TranslationEngine.ONLINE
    
    def _get_client(self) -> httpx.Client:
        """获取或创建复用的 HTTP 客户端（连接池）"""
        if self._client is None or self._client.is_closed:
            with self._client_lock:
                if self._client is None or self._client.is_closed:
                    from core.proxy_manager import get_proxy_url
                    proxy = get_proxy_url()
                    self._client = httpx.Client(
                        timeout=httpx.Timeout(connect=5.0, read=60.0, write=5.0, pool=5.0),
                        proxy=proxy,
                        limits=httpx.Limits(max_connections=10, max_keepalive_connections=5)
                    )
        return self._client
    
    def is_available(self) -> bool:
        """检查引擎是否可用"""
        if not self._available:
            return False
        
        api_url = config.get("api_url", "")
        api_key = config.get("api_key", "")
        
        return bool(api_url and api_key)
    
    def detect_language(self, text: str) -> str:
        """检测语言"""
        return language_detector.detect(text)
    
    def _build_api_url(self, api_url: str = None) -> str:
        """构建 API URL（兼容 OpenAI 兼容端点/网关/Azure 查询参数）"""
        raw = (api_url if api_url is not None else config.get("api_url", "")).strip()
        if not raw:
            return ""
        parts = urlsplit(raw)
        path = parts.path.rstrip("/")
        query = parts.query.lower()
        if path.endswith("/chat/completions"):
            new_path = path
        elif re.search(r"/(v\d+[^/]*|compatible-mode/v\d+|openai)$", path, re.IGNORECASE):
            new_path = path + "/chat/completions"
        elif "/deployments/" in path.lower() or "api-version=" in query:
            new_path = path + "/chat/completions"
        elif path in ("", "/"):
            new_path = "/v1/chat/completions"
        else:
            new_path = path + "/v1/chat/completions"
        return urlunsplit((parts.scheme, parts.netloc, new_path, parts.query, parts.fragment))

    def _build_payload(self, text: str, source_lang: str, target_lang: str, stream: bool = False,
                       is_mixed: bool = False, model: str = None, terminology=None) -> dict:
        """构建请求 payload（兼容 MiMo API / 术语表注入）"""
        source_name = LANG_NAMES.get(source_lang, source_lang)
        target_name = LANG_NAMES.get(target_lang, target_lang)

        if is_mixed and target_lang == "en":
            # 中英混合 → 英文
            system_prompt = "You are a translator. Output ONLY the translated text."
            user_prompt = (
                "[MIXED MODE] The following text contains both Chinese and English. "
                "You MUST translate ALL Chinese characters into English. "
                "Keep English words like pyperclip, import, SendInput exactly as they are. "
                "Do NOT output any Chinese characters in your response.\n\n"
                f"Text: {text}"
            )
            log.info(f"LLM: using MIXED prompt, text {redact_text(text, source_lang)}")
            log_debug_text("LLM user_prompt", user_prompt)
        elif is_mixed and target_lang == "zh":
            # 中英混合 → 中文
            system_prompt = "You are a translator. 只输出译文。"
            user_prompt = (
                "The following text contains both Chinese and English. "
                "将所有英文部分翻译成中文。中文部分保持不变。"
                "不要把中文翻译成英文。\n\n"
                f"{text}"
            )
        else:
            # 根据译文质量模式选择 system prompt（直译/意译/润色）
            mode = config.get("translate_mode", "literal")
            mode_prompt = TRANSLATE_MODE_PROMPTS.get(mode, SYSTEM_PROMPT_TEMPLATE)
            system_prompt = mode_prompt.format(source=source_name, target=target_name)
            user_prompt = f"Translate the following {source_name} text to {target_name}:\n{text}"
            log.info(f"LLM: translate_mode={mode}")

        glossary = build_glossary_instruction(terminology)
        if glossary:
            system_prompt = f"{system_prompt}\n\n{glossary}"
        
        # 回退值必须是 DeepSeek 端点认识的模型：此前写死的 "mimo-v2.5-pro" 不属于
        # api.deepseek.com，一旦 api_model 为空会直接 400（v0.3.14 修复）
        model = model or config.get("api_model") or "deepseek-flash"
        
        # 根据模型选择正确的 token 参数名
        # MiMo: max_completion_tokens | DeepSeek/GLM/其他: max_tokens
        token_key = "max_completion_tokens" if "mimo" in model.lower() else "max_tokens"

        max_tokens = _compute_max_tokens(text, config.get("max_tokens_cap", DEFAULT_MAX_TOKENS_CAP))

        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            token_key: max_tokens,
            "stream": stream,
        }

        # 仅对确认支持该扩展字段的模型发送 thinking；其余供应商不发送，避免 400
        if config.get("disable_thinking", True) and _supports_thinking_param(model):
            payload["thinking"] = {"type": "disabled"}

        return payload
    
    def translate(self, text: str, source_lang: str, target_lang: str, is_mixed: bool = False,
                  terminology=None, cancel_event=None) -> TranslationResult:
        """
        翻译文本（非流式，兼容旧接口）
        """
        if not self._available:
            return self._create_error_result(text, source_lang, target_lang, ERROR_MESSAGES["httpx_missing"])
        if not self.is_available():
            return self._create_error_result(text, source_lang, target_lang, ERROR_MESSAGES["missing_api_config"])
        if not text or not text.strip():
            return self._create_error_result(text, source_lang, target_lang, ERROR_MESSAGES["empty_text"])

        if source_lang == "auto":
            source_lang = self.detect_language(text)

        if source_lang == target_lang and not is_mixed:
            return TranslationResult(
                source_text=text, translated_text=text,
                source_lang=source_lang, target_lang=target_lang,
                engine=self.engine_name, success=True
            )

        try:
            if cancel_event is not None and cancel_event.is_set():
                raise TranslationCancelledError(ERROR_MESSAGES["cancelled"])
            usage_out = {}
            translated_text = self._call_api(
                text, source_lang, target_lang, is_mixed=is_mixed,
                terminology=terminology, cancel_event=cancel_event,
                usage_out=usage_out)
            return TranslationResult(
                source_text=text, translated_text=translated_text,
                source_lang=source_lang, target_lang=target_lang,
                engine=self.engine_name, success=True,
                usage=usage_out or None
            )
        except TranslationCancelledError:
            r = self._create_error_result(text, source_lang, target_lang, ERROR_MESSAGES["cancelled"])
            r.error_code = "cancelled"
            r.cancelled = True
            return r
        except Exception as e:
            error_msg = str(e)
            if any(kw in error_msg.lower() for kw in ('getaddrinfo', 'connect', 'timeout', 'connection')):
                error_msg = ERROR_MESSAGES["network_error"]
                self._reset_client()
            else:
                code, error_msg = localize_error_message(error_msg)
            return self._create_error_result(text, source_lang, target_lang, error_msg)

    def translate_stream(self, text: str, source_lang: str, target_lang: str,
                         on_chunk: Callable[[str], None],
                         terminology=None, cancel_event=None) -> TranslationResult:
        """
        流式翻译文本
        """
        log.info(f"translate_stream called: source={source_lang}, target={target_lang}, text {redact_text(text)}")
        log_debug_text("translate_stream text", text)

        if not self._available:
            return self._create_error_result(text, source_lang, target_lang, ERROR_MESSAGES["httpx_missing"])
        if not self.is_available():
            return self._create_error_result(text, source_lang, target_lang, ERROR_MESSAGES["missing_api_config"])
        if not text or not text.strip():
            return self._create_error_result(text, source_lang, target_lang, ERROR_MESSAGES["empty_text"])

        if source_lang == "auto":
            source_lang = self.detect_language(text)
            log.info(f"Re-detected language from 'auto' to: {source_lang}")

        if source_lang == target_lang:
            log.info(f"Source and target are same ({source_lang}), returning original text")
            on_chunk(text)
            return TranslationResult(
                source_text=text, translated_text=text,
                source_lang=source_lang, target_lang=target_lang,
                engine=self.engine_name, success=True
            )

        try:
            if cancel_event is not None and cancel_event.is_set():
                raise TranslationCancelledError(ERROR_MESSAGES["cancelled"])
            usage_out = {}
            translated_text = self._call_api_stream(
                text, source_lang, target_lang, on_chunk,
                terminology=terminology, cancel_event=cancel_event,
                usage_out=usage_out)
            return TranslationResult(
                source_text=text, translated_text=translated_text,
                source_lang=source_lang, target_lang=target_lang,
                engine=self.engine_name, success=True,
                usage=usage_out or None
            )
        except TranslationCancelledError:
            r = self._create_error_result(text, source_lang, target_lang, ERROR_MESSAGES["cancelled"])
            r.error_code = "cancelled"
            r.cancelled = True
            return r
        except Exception as e:
            error_msg = str(e)
            if any(kw in error_msg.lower() for kw in ('getaddrinfo', 'connect', 'timeout', 'connection')):
                error_msg = ERROR_MESSAGES["network_error"]
                self._reset_client()
            else:
                code, error_msg = localize_error_message(error_msg)
            return self._create_error_result(text, source_lang, target_lang, error_msg)
    
    # ========== 重试机制 ==========
    
    # 可重试的 HTTP 状态码（429 限流、5xx 服务端错误）
    RETRYABLE_STATUS = {429, 500, 502, 503, 504}
    # 最大尝试次数（1 次原始 + 2 次重试）
    MAX_ATTEMPTS = 3
    # 重试退避基数（秒），每次重试等待 base * 2^attempt
    RETRY_BACKOFF_BASE = 1.0
    
    def _is_retryable_error(self, e: Exception) -> bool:
        """判断错误是否值得重试"""
        # 网络层错误
        if isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout,
                          httpx.ReadTimeout, httpx.ReadError,
                          httpx.PoolTimeout, httpx.RemoteProtocolError)):
            return True
        
        # HTTP 状态码错误
        if isinstance(e, httpx.HTTPStatusError):
            return e.response.status_code in self.RETRYABLE_STATUS
        
        # API 业务错误（通过 ValueError 抛出，携带状态码）
        if isinstance(e, ValueError):
            msg = str(e)
            for code in self.RETRYABLE_STATUS:
                if f"({code})" in msg:
                    return True
        
        return False
    
    def _wait_before_retry(self, attempt: int):
        """指数退避等待"""
        import time
        wait = self.RETRY_BACKOFF_BASE * (2 ** attempt)
        log.info(f"Retrying in {wait:.1f}s... (attempt {attempt + 1}/{self.MAX_ATTEMPTS})")
        time.sleep(wait)
    
    def _call_api(self, text: str, source_lang: str, target_lang: str, is_mixed: bool = False,
                  terminology=None, cancel_event=None, usage_out: Optional[dict] = None) -> str:
        """调用 LLM API（非流式，带重试）"""
        api_url = self._build_api_url()
        api_key = config.get("api_key", "")
        payload = self._build_payload(
            text, source_lang, target_lang, stream=False, is_mixed=is_mixed,
            terminology=terminology)

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}"
        }

        log.info(f"Calling API: {api_url} (model: {payload['model']})")
        log.info(f"Request payload keys: {list(payload.keys())}")

        last_error: Exception = None
        for attempt in range(self.MAX_ATTEMPTS):
            try:
                if cancel_event is not None and cancel_event.is_set():
                    raise TranslationCancelledError(ERROR_MESSAGES["cancelled"])
                client = self._get_client()
                response = client.post(api_url, headers=headers, json=payload)

                if response.status_code != 200:
                    api_err = ""
                    try:
                        err_body = response.json()
                        api_err = err_body.get("error", {}).get("message", "")
                    except Exception:
                        api_err = response.text[:200]

                    error_msg = api_err or f"HTTP {response.status_code}"
                    last_error = ValueError(f"API error ({response.status_code}): {error_msg}")

                    if response.status_code in self.RETRYABLE_STATUS and attempt < self.MAX_ATTEMPTS - 1:
                        self._wait_before_retry(attempt)
                        continue
                    raise last_error

                result = response.json()
                log.debug(f"API response: {redact_text(result)}")
                log_debug_text("API response raw", result)

                choices = result.get("choices", [])
                if not choices:
                    error_msg = result.get("error", {}).get("message", "Empty response from API")
                    raise ValueError(f"API returned no choices: {error_msg}")

                message = choices[0].get("message", {})
                translated_text = message.get("content", "").strip()

                if not translated_text:
                    raise ValueError("API returned empty translation")

                if usage_out is not None:
                    fill_usage(
                        usage_out, result.get("usage"),
                        str(result.get("model") or payload.get("model") or ""),
                        text, translated_text)

                log.info(f"Translation OK: {redact_text(translated_text, target_lang)}")
                return translated_text

            except TranslationCancelledError:
                raise
            except (httpx.ConnectError, httpx.ConnectTimeout,
                    httpx.ReadTimeout, httpx.ReadError,
                    httpx.PoolTimeout, httpx.RemoteProtocolError) as e:
                last_error = e
                log.warning(f"Network error (attempt {attempt + 1}/{self.MAX_ATTEMPTS}): {e}")
                if attempt < self.MAX_ATTEMPTS - 1:
                    self._wait_before_retry(attempt)
                    continue
                self._reset_client()

        raise last_error

    def _call_api_stream(self, text: str, source_lang: str, target_lang: str,
                         on_chunk: Callable[[str], None],
                         terminology=None, cancel_event=None,
                         usage_out: Optional[dict] = None) -> str:
        """调用 LLM API（流式，带重试与取消检查）

        统一复用 _get_client() 创建的客户端（同一代理配置），不再每次新建。
        重试策略：仅在尚未收到任何内容时重试（避免重复输出）。
        """
        api_url = self._build_api_url()
        api_key = config.get("api_key", "")
        payload = self._build_payload(
            text, source_lang, target_lang, stream=True, terminology=terminology)
        # OpenAI 兼容流式接口需显式请求 usage；不支持的网关会在下方 400 时自动降级重试
        payload["stream_options"] = {"include_usage": True}

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}"
        }

        log.info(f"Calling API (stream): {api_url} (model: {payload['model']})")

        last_error: Exception = None

        for attempt in range(self.MAX_ATTEMPTS):
            full_text = []
            received_any = False
            raw_usage = None
            response_model = ""

            try:
                if cancel_event is not None and cancel_event.is_set():
                    raise TranslationCancelledError(ERROR_MESSAGES["cancelled"])
                client = self._get_client()
                with client.stream("POST", api_url, headers=headers, json=payload) as response:
                    if response.status_code != 200:
                        err_text = response.read().decode("utf-8", errors="replace")
                        api_err = ""
                        try:
                            import json as _json
                            err_body = _json.loads(err_text)
                            api_err = err_body.get("error", {}).get("message", "")
                        except Exception:
                            api_err = err_text[:200]

                        error_msg = api_err or f"HTTP {response.status_code}"
                        last_error = ValueError(f"API error ({response.status_code}): {error_msg}")

                        if (response.status_code == 400 and "stream_options" in payload
                                and "stream_options" in (api_err + " " + err_text).lower()):
                            payload.pop("stream_options", None)
                            continue
                        if response.status_code in self.RETRYABLE_STATUS and attempt < self.MAX_ATTEMPTS - 1:
                            self._wait_before_retry(attempt)
                            continue
                        raise last_error

                    for line in response.iter_lines():
                        if cancel_event is not None and cancel_event.is_set():
                            raise TranslationCancelledError(ERROR_MESSAGES["cancelled"])
                        if not line:
                            continue

                        if line.startswith("data: "):
                            line = line[6:]

                        if line.strip() == "[DONE]":
                            break

                        try:
                            chunk = json.loads(line)
                            log.debug(f"Stream chunk: {redact_text(chunk)}")
                            log_debug_text("Stream chunk raw", chunk)

                            if isinstance(chunk.get("usage"), dict):
                                raw_usage = chunk.get("usage")
                            chunk_model = chunk.get("model")
                            if isinstance(chunk_model, str) and chunk_model:
                                response_model = chunk_model

                            choices = chunk.get("choices", [])
                            if not choices:
                                error = chunk.get("error")
                                if error:
                                    raise ValueError(f"Stream error: {error.get('message', 'Unknown error')}")
                                continue

                            delta = choices[0].get("delta", {})
                            content = delta.get("content", "")

                            if content:
                                full_text.append(content)
                                received_any = True
                                on_chunk(content)
                        except json.JSONDecodeError:
                            continue

                result = "".join(full_text).strip()

                if not result:
                    raise ValueError("Stream returned empty translation")

                if usage_out is not None:
                    fill_usage(
                        usage_out, raw_usage,
                        response_model or str(payload.get("model") or ""),
                        text, result)

                log.info(f"Stream translation OK: {redact_text(result, target_lang)}")
                return result

            except TranslationCancelledError:
                raise
            except (httpx.ConnectError, httpx.ConnectTimeout,
                    httpx.ReadTimeout, httpx.ReadError,
                    httpx.PoolTimeout, httpx.RemoteProtocolError) as e:
                last_error = e
                if received_any:
                    log.warning(f"Stream interrupted after receiving content: {e}")
                    raise e
                log.warning(f"Stream network error (attempt {attempt + 1}/{self.MAX_ATTEMPTS}): {e}")
                if attempt < self.MAX_ATTEMPTS - 1:
                    self._wait_before_retry(attempt)
                    continue
                self._reset_client()
            except ValueError as e:
                last_error = e
                if not received_any and self._is_retryable_error(e) and attempt < self.MAX_ATTEMPTS - 1:
                    self._wait_before_retry(attempt)
                    continue
                raise e

        raise last_error
    
    def test_connection(self, api_url: str = None, api_key: str = None, model: str = None) -> tuple[bool, str]:
        """测试 API 连接（使用短超时）

        显式传入 api_url / api_key / model 时按参数测试，**不读取也不修改持久化配置**；
        省略参数时按原行为从配置读取。
        """
        log.info("Testing LLM connection...")
        
        if not self._available:
            return False, ERROR_MESSAGES["httpx_missing"]

        url = api_url if api_url is not None else config.get("api_url", "")
        key = api_key if api_key is not None else config.get("api_key", "")

        if not url or not key:
            return False, ERROR_MESSAGES["missing_api_config"]
        
        try:
            # 使用短超时发送测试请求
            api_url = self._build_api_url(url)
            payload = self._build_payload("Hello", "en", "zh", stream=False, model=model)
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {key}"
            }
            
            log.info(f"Test connection: url={api_url}, model={payload.get('model')}, keys={list(payload.keys())}")
            
            with httpx.Client(timeout=httpx.Timeout(connect=5.0, read=15.0, write=5.0, pool=5.0)) as client:
                response = client.post(api_url, headers=headers, json=payload)
                
                log.info(f"Test response: status={response.status_code}, body {redact_text(response.text)}")
                log_debug_text("Test response raw", response.text)
                
                if response.status_code != 200:
                    api_err = ""
                    try:
                        err_body = response.json()
                        api_err = err_body.get("error", {}).get("message", "")
                    except Exception:
                        api_err = response.text[:200]
                    raw = f"API error ({response.status_code}): {api_err}" if api_err else f"API error ({response.status_code}): HTTP {response.status_code}"
                    _, localized = localize_error_message(raw)
                    return False, localized

                result = response.json()
                choices = result.get("choices", [])
                if choices:
                    return True, "Connection successful"
                return False, ERROR_MESSAGES["empty_response"]

        except Exception as e:
            error_msg = str(e)
            log.error(f"Test connection failed: {error_msg}")
            if any(kw in error_msg.lower() for kw in ('getaddrinfo', 'connect', 'timeout', 'connection')):
                return False, ERROR_MESSAGES["network_error"]
            _, localized = localize_error_message(error_msg)
            return False, localized
    
    def close(self):
        """关闭 HTTP 客户端"""
        if self._client and not self._client.is_closed:
            self._client.close()
    
    def _reset_client(self):
        """重置 HTTP 客户端（网络错误后调用，下次请求重新创建）"""
        with self._client_lock:
            if self._client and not self._client.is_closed:
                try:
                    self._client.close()
                except Exception:
                    pass
            self._client = None


# 全局实例
llm_translator = LLMTranslator()
