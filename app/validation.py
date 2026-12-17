"""
Qingxin Translator - Shared Validation Rules (domain)
共享校验规则：API URL 安全限制等（纯标准库，不依赖 GUI/网络/DB）。
"""

from urllib.parse import urlparse


def is_allowed_api_url(url: str) -> bool:
    """API URL 必须为 https；仅本机地址允许 http。"""
    try:
        u = (url or "").strip()
        if not u:
            return False
        parsed = urlparse(u)
        if parsed.scheme == "https" and parsed.netloc:
            return True
        if parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1", "::1"):
            return True
        return False
    except Exception:
        return False


def validate_api_url(url: str) -> str:
    """返回空串表示合法，否则返回中文错误原因。"""
    u = (url or "").strip()
    if not u:
        return "API URL 不能为空"
    if is_allowed_api_url(u):
        return ""
    return "API URL 必须使用 https://（仅 localhost/127.0.0.1 允许 http://）"


def is_allowed_open_url(url: str) -> bool:
    """外部浏览器打开仅允许 http/https，拒绝 file:// 等自定义协议。"""
    try:
        parsed = urlparse(str(url or "").strip())
        return parsed.scheme in ("http", "https") and bool(parsed.netloc)
    except Exception:
        return False
