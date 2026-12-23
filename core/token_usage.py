"""
Qingxin Translator - Token Usage Normalization
把 OpenAI 兼容响应中的 usage 字段归一化；供应商未返回 usage 时按字符数估算。
"""

from typing import Optional


def _to_int(value) -> int:
    try:
        if value is None or isinstance(value, bool):
            return 0
        return max(0, int(float(value)))
    except (TypeError, ValueError):
        return 0


def normalize_usage(raw, model: str = "", estimated: bool = False) -> Optional[dict]:
    """将多种供应商 usage 结构归一化为统一字段；空/无效数据返回 None。"""
    if not isinstance(raw, dict):
        return None
    prompt_tokens = _to_int(raw.get("prompt_tokens", raw.get("input_tokens", 0)))
    completion_tokens = _to_int(raw.get("completion_tokens", raw.get("output_tokens", 0)))
    total_tokens = _to_int(raw.get("total_tokens", 0))
    if total_tokens and not prompt_tokens and not completion_tokens:
        completion_tokens = total_tokens
    elif total_tokens and not prompt_tokens:
        prompt_tokens = max(0, total_tokens - completion_tokens)
    elif total_tokens and not completion_tokens:
        completion_tokens = max(0, total_tokens - prompt_tokens)
    if not total_tokens:
        total_tokens = prompt_tokens + completion_tokens
    if prompt_tokens <= 0 and completion_tokens <= 0:
        return None

    details = raw.get("prompt_tokens_details")
    if not isinstance(details, dict):
        details = raw.get("input_tokens_details")
    if not isinstance(details, dict):
        details = {}
    cached_raw = raw.get("prompt_cache_hit_tokens")
    if cached_raw is None:
        cached_raw = details.get("cached_tokens")
    if cached_raw is None:
        cached_raw = raw.get("cache_read_input_tokens")
    if cached_raw is None:
        cached_raw = raw.get("cached_tokens", 0)
    cached_tokens = min(_to_int(cached_raw), prompt_tokens)

    out_details = raw.get("completion_tokens_details")
    if not isinstance(out_details, dict):
        out_details = {}
    reasoning_tokens = _to_int(
        out_details.get("reasoning_tokens", raw.get("reasoning_tokens", 0)))

    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "cached_tokens": cached_tokens,
        "reasoning_tokens": reasoning_tokens,
        "model": str(model or ""),
        "estimated": bool(estimated),
    }


def estimate_tokens(text: str) -> int:
    """粗略估算文本 tokens：CJK 字符约 1 token，其他非空白字符约 0.28 token。"""
    total = 0.0
    for ch in text or "":
        if ch.isspace():
            continue
        if ord(ch) >= 0x2E80:
            total += 1.0
        else:
            total += 0.28
    return max(1, int(round(total))) if text and text.strip() else 0


def estimate_usage(source_text: str, translated_text: str, model: str = "",
                   prompt_overhead: int = 80) -> dict:
    """供应商未返回 usage 时的保守估算，并标记 estimated=True。"""
    prompt_tokens = estimate_tokens(source_text) + max(0, int(prompt_overhead))
    completion_tokens = estimate_tokens(translated_text)
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
        "cached_tokens": 0,
        "reasoning_tokens": 0,
        "model": str(model or ""),
        "estimated": True,
    }


def fill_usage(usage_out: dict, raw_usage, model: str,
               source_text: str, translated_text: str) -> None:
    """把真实 usage（优先）或估算 usage 写入调用方提供的 dict。"""
    if usage_out is None:
        return
    normalized = normalize_usage(raw_usage, model=model)
    if normalized is not None:
        usage_out.clear()
        usage_out.update(normalized)
        return
    usage_out.clear()
    usage_out.update(estimate_usage(source_text, translated_text, model=model))
