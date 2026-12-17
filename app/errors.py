"""
Qingxin Translator - Error Mapping (domain)
错误码 -> 中文可操作提示。原始错误保留在调试日志中。
"""

import re


class TranslationCancelledError(Exception):
    """用户中止流式翻译。"""


ERROR_MESSAGES = {
    "missing_api_config": "未配置 API Key，请前往「设置 → 翻译引擎」填写",
    "httpx_missing": "缺少网络组件 httpx，请重新安装应用",
    "empty_text": "请输入要翻译的文本",
    "empty_response": "翻译服务返回空结果，请重试或更换模型",
    "network_error": "网络连接失败，请检查网络或代理设置",
    "timeout": "请求超时，请检查网络或代理设置后重试",
    "unauthorized": "API Key 无效或已过期（401），请检查设置中的 API Key",
    "forbidden": "无权访问该模型或接口（403），请检查 Key 权限与模型名称",
    "rate_limited": "请求过于频繁或额度不足（429），请稍后重试并检查账户余额",
    "server_error": "翻译服务暂时不可用（HTTP 5xx），请稍后重试",
    "bad_request": "请求被翻译服务拒绝（400），请检查模型名称与 API 地址",
    "cancelled": "已停止生成",
    "fallback_disabled_hint": "主引擎翻译失败；如需自动降级 Bing，请在设置中开启备用引擎",
}


def classify_error(message: str, fallback_code: str = "unknown") -> str:
    raw = str(message or "")
    low = raw.lower()
    if not raw.strip():
        return "empty_response"
    if "httpx is not installed" in low:
        return "httpx_missing"
    if "api url or api key is not configured" in low or "未配置 api key" in low:
        return "missing_api_config"
    if "empty text" in low or "请输入要翻译" in raw:
        return "empty_text"
    if "empty response" in low or "empty translation" in low or "返回空" in raw or "no choices" in low:
        return "empty_response"
    if "已停止生成" in raw:
        return "cancelled"
    if "timeout" in low or "timed out" in low:
        return "timeout"
    if any(kw in low for kw in ("getaddrinfo", "connect", "connection", "proxy", "network", "网络")):
        return "network_error"

    status = None
    m = re.search(r"\((\d{3})\)", raw)
    if not m:
        m = re.search(r"(?:http\s*|\b)(400|401|403|404|429|5\d{2})\b", low)
    if m:
        try:
            status = int(m.group(1))
        except ValueError:
            status = None
    if status == 401:
        return "unauthorized"
    if status == 403:
        return "forbidden"
    if status == 429:
        return "rate_limited"
    if status == 400:
        return "bad_request"
    if status and 500 <= status <= 599:
        return "server_error"
    if "无法获取 bing" in raw or "bing api" in low:
        return "network_error"
    return fallback_code


def localize_error_message(message: str, code: str = None) -> tuple:
    """返回 (error_code, 中文提示)。未知错误保留原文但尽量可读。"""
    raw = str(message or "").strip()
    if code and code in ERROR_MESSAGES:
        return code, ERROR_MESSAGES[code]
    code = classify_error(raw)
    if code in ERROR_MESSAGES:
        return code, ERROR_MESSAGES[code]
    return code, raw or "翻译失败"
