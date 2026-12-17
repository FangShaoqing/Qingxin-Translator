"""
Qingxin Translator - Translation Rules (domain)
纯函数：语言方向判定、中英混合规则、术语表 Prompt 注入。
不依赖 webview / ctypes / httpx / peewee。
"""

from app.constants import LANGUAGES


def normalize_lang(lang) -> str:
    code = str(lang or "").strip().lower()
    if code in ("", "auto"):
        return "auto"
    if code in ("zh-cn", "zh-tw", "zh-hans", "zh-hant"):
        return "zh"
    return code if code in LANGUAGES else code


def count_text_chars(text: str) -> tuple:
    """返回 (中文字符数, 英文字母数, 是否中英混合)。"""
    s = text or ""
    zh = sum(1 for c in s if "一" <= c <= "鿿")
    en = sum(1 for c in s if "a" <= c.lower() <= "z")
    return zh, en, zh > 0 and en > 0


def resolve_direction(text: str, source_lang="auto", target_lang=None, detector=None) -> tuple:
    """解析翻译方向。

    Returns:
        (source_lang, target_lang, is_mixed)
    - 自动模式：保留现有规则（纯中文→英、纯英文→中、中英混合→英、其他语言→中）
    - 显式模式：尊重用户选择的源/目标语言；目标为空/auto 时按中↔外默认互译
    """
    zh_chars, en_chars, mixed = count_text_chars(text)
    src = normalize_lang(source_lang)
    tgt = normalize_lang(target_lang)

    if src == "auto":
        if zh_chars > 0 and en_chars == 0:
            detected = "zh"
        elif en_chars > 0 and zh_chars == 0:
            detected = "en"
        elif detector is not None:
            try:
                detected = normalize_lang(detector(text))
            except Exception:
                detected = "unknown"
            if detected in ("", "auto", "unknown"):
                detected = "zh" if zh_chars > 0 else ("en" if en_chars > 0 else "en")
        else:
            detected = "zh" if zh_chars > 0 else "en"
        resolved_src = detected
        if tgt not in ("auto", "zh"):
            resolved_tgt = tgt
        elif mixed:
            resolved_tgt = "en"
        elif resolved_src == "zh":
            resolved_tgt = "en"
        else:
            resolved_tgt = "zh"
        return resolved_src, resolved_tgt, mixed

    resolved_src = src
    if tgt != "auto":
        resolved_tgt = tgt
    elif mixed:
        resolved_tgt = "en"
    elif resolved_src == "zh":
        resolved_tgt = "en"
    else:
        resolved_tgt = "zh"
    return resolved_src, resolved_tgt, mixed


def normalize_terminology(terms, limit: int = 200) -> list:
    """规范化术语表为 [(source, target)]，过滤空项/重复项并清理换行。"""
    result = []
    seen = set()
    for item in terms or []:
        if len(result) >= limit:
            break
        if isinstance(item, dict):
            src = item.get("source", item.get("from", ""))
            tgt = item.get("target", item.get("to", ""))
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            src, tgt = item[0], item[1]
        else:
            continue
        if not isinstance(src, str) or not isinstance(tgt, str):
            continue
        src = " ".join(src.splitlines()).strip()
        tgt = " ".join(tgt.splitlines()).strip()
        if not src or not tgt:
            continue
        if src in seen:
            continue
        seen.add(src)
        result.append((src, tgt))
    return result


def build_glossary_instruction(terms, source_lang=None, target_lang=None) -> str:
    """把术语表转为 Prompt 约束段；空词表返回空串。顺序与输入一致。"""
    normalized = normalize_terminology(terms)
    if not normalized:
        return ""
    lines = ["术语表（翻译时必须严格使用以下对应译法，不得改写术语）："]
    for src, tgt in normalized:
        lines.append(f"- {src} => {tgt}")
    return "\n".join(lines)
