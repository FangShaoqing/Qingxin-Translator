"""
Qingxin Translator - Provider Catalog
预置供应商、模型价格与峰谷规则快照（2026-12-21）。

价格单位：人民币元 / 百万 tokens，键名：
- cache_hit：输入缓存命中
- cache_miss：输入缓存未命中
- output：输出
"""

import copy
import datetime
import re
from typing import Optional
from urllib.parse import urlsplit

from app.constants import PROVIDER_IDS

PRICING_UPDATED = "2026-12-21"
PRICING_CURRENCY = "CNY"
PRICING_UNIT = "CNY / 1M tokens"
# Token Plan 积分按目录价折算：1,000 Credits = ¥7
MINIMAX_CREDITS_PER_CNY = 1000.0 / 7.0


def directory_cost_to_credits(cost_cny: float) -> float:
    """把目录价费用（人民币元）折算为 Token Plan Credits。"""
    return round(float(cost_cny or 0.0) * MINIMAX_CREDITS_PER_CNY, 8)


def credits_to_directory_cost(credits: float) -> float:
    """把 Token Plan Credits 按目录价折算回人民币元。"""
    return round(float(credits or 0.0) / MINIMAX_CREDITS_PER_CNY, 8)


def minimax_cost_to_credits(cost_cny: float) -> float:
    """兼容旧调用：把目录价费用折算为 Credits。"""
    return directory_cost_to_credits(cost_cny)


# 各供应商 Token Plan / Coding Plan 档位月费（人民币元）
TOKEN_PLAN_TIER_PRICES = {
    "minimax": {
        "go": 49, "plus": 49,
        "explore": 119, "max": 119,
        "build": 469, "ultra": 469,
        "scale": 1299,
    },
    "kimi": {
        "plus": 99, "pro": 199, "max": 699, "ultra": 1399,
    },
    "glm": {
        "lite": 118, "pro": 538, "max": 1078,
    },
    "mimo": {
        "lite": 39, "standard": 99, "pro": 329, "max": 659,
    },
}

_PLAN_TITLE_KEYS = (
    "current_subscribe_title", "current_plan_title", "combo_title",
    "subscription_title", "plan_title", "current_combo_card", "plan_name", "plan",
)


def _normalized_plan_token(text) -> str:
    return re.sub(r"[\s_\-·]+", "", str(text or "").strip().lower())


def _normalize_price_values(raw) -> list:
    if isinstance(raw, dict):
        raw = list(raw.values())
    if not isinstance(raw, (list, tuple)):
        return []
    prices = set()
    for item in raw:
        try:
            value = float(item)
        except (TypeError, ValueError):
            continue
        if value > 0 and value <= 100000:
            prices.add(round(value, 2))
    return sorted(prices)


def token_plan_price_options(provider_id: str, override=None) -> list:
    """返回供应商可选套餐月费列表（去重升序），供配置页手动选择档位。"""
    override_prices = _normalize_price_values(override)
    if override_prices:
        return override_prices
    prices = TOKEN_PLAN_TIER_PRICES.get((provider_id or "").strip().lower(), {})
    return sorted({float(value) for value in prices.values()})


def parse_plan_price_text(text) -> Optional[float]:
    """从档位标题中读取显式人民币月费，例如“99元档”。"""
    match = re.search(r"(\d+(?:\.\d+)?)\s*元", str(text or ""))
    if not match:
        return None
    try:
        value = float(match.group(1))
    except ValueError:
        return None
    return value if value > 0 else None


def resolve_token_plan_price_cny(provider_id: str, tier: str = "",
                                 title: str = "") -> Optional[float]:
    """根据供应商档位标识或标题解析套餐月费（人民币元）。"""
    explicit = parse_plan_price_text(title) or parse_plan_price_text(tier)
    if explicit is not None:
        return explicit
    prices = TOKEN_PLAN_TIER_PRICES.get((provider_id or "").strip().lower(), {})
    if not prices:
        return None
    for raw in (tier, title):
        text = str(raw or "").strip().lower()
        if not text:
            continue
        direct = prices.get(text)
        if direct is not None:
            return float(direct)
        key = _normalized_plan_token(text)
        for name in sorted(prices, key=lambda item: -len(item)):
            if _normalized_plan_token(name) in key:
                return float(prices[name])
    return None


def _extract_plan_titles(data, body=None) -> list:
    sources = [body, data]
    titles = []
    for source in sources:
        if not isinstance(source, dict):
            continue
        for key in _PLAN_TITLE_KEYS:
            value = source.get(key)
            if isinstance(value, dict):
                value = value.get("title") or value.get("name")
            if isinstance(value, str) and value.strip():
                titles.append(value.strip())
    return titles


def _extract_plan_price(data, body=None) -> Optional[float]:
    for source in (body, data):
        if not isinstance(source, dict):
            continue
        for key in ("price_cny", "plan_price_cny", "monthly_price", "plan_price",
                    "subscribe_price", "current_subscribe_price", "price"):
            value = source.get(key)
            if value is None:
                continue
            numeric = _to_float(value)
            if numeric is not None and numeric > 0:
                return numeric
            parsed = parse_plan_price_text(value)
            if parsed is not None:
                return parsed
    return None


def _extract_plan_total_credits(data, body=None) -> Optional[float]:
    for source in (body, data):
        if not isinstance(source, dict):
            continue
        for key in ("total_credits", "plan_total_credits", "total_credit", "total_points"):
            numeric = _to_float(source.get(key))
            if numeric is not None and numeric > 0:
                return numeric
    return None


def _quota_total_credits(windows) -> Optional[float]:
    totals = []
    for window in windows or []:
        if not isinstance(window, dict):
            continue
        try:
            total = float(window.get("total"))
        except (TypeError, ValueError):
            continue
        unit = str(window.get("unit") or "").lower()
        if total > 0 and "token" not in unit:
            totals.append(total)
    return max(totals) if totals else None


def _attach_plan_pricing(result: dict, provider_id: str, data=None, body=None) -> dict:
    titles = _extract_plan_titles(data, body)
    title_text = " ".join(titles)
    tier = str(result.get("plan_tier") or "").strip()
    if not tier and title_text:
        prices = TOKEN_PLAN_TIER_PRICES.get(provider_id, {})
        normalized = _normalized_plan_token(title_text)
        for name in sorted(prices, key=lambda item: -len(item)):
            if _normalized_plan_token(name) in normalized:
                tier = name
                result["plan_tier"] = tier
                break
    price = _extract_plan_price(data, body)
    if price is None:
        price = resolve_token_plan_price_cny(provider_id, tier, title_text)
    if price is not None:
        result["plan_price_cny"] = price
    total = _extract_plan_total_credits(data, body)
    if total is None:
        total = _quota_total_credits(result.get("windows"))
    if total is not None:
        result["plan_total_credits"] = total
    return result

# 按北京时间判断的峰谷时段（DeepSeek 全系与 MiniMax DeepSeek-Flash 共用）
CN_TZ = datetime.timezone(datetime.timedelta(hours=8))

DEEPSEEK_PEAK_SCHEDULE = {
    "kind": "workday_windows",
    "timezone": "Asia/Shanghai",
    "weekdays": [0, 1, 2, 3, 4],
    "windows": [[540, 720], [840, 1080]],
    "holidays": "CN",
    "description": "北京时间工作日 09:00–12:00、14:00–18:00 为高峰价；"
                   "其余时段、周末及中国法定节假日为低谷价。",
}


def _expand_holiday_ranges(ranges):
    dates = set()
    for start, end in ranges:
        day = datetime.date.fromisoformat(start)
        last = datetime.date.fromisoformat(end)
        while day <= last:
            dates.add(day.isoformat())
            day += datetime.timedelta(days=1)
    return dates


# 中国法定节假日（放假日，含调休形成的连休；周末调休上班日仍按周末低谷处理）
CN_HOLIDAYS = _expand_holiday_ranges([
    # 2024
    ("2024-01-01", "2024-01-01"),
    ("2024-02-10", "2024-02-17"),
    ("2024-04-04", "2024-04-06"),
    ("2024-05-01", "2024-05-05"),
    ("2024-06-08", "2024-06-10"),
    ("2024-09-15", "2024-09-17"),
    ("2024-10-01", "2024-10-07"),
    # 2025
    ("2025-01-01", "2025-01-01"),
    ("2025-01-28", "2025-02-04"),
    ("2025-04-04", "2025-04-06"),
    ("2025-05-01", "2025-05-05"),
    ("2025-05-31", "2025-06-02"),
    ("2025-10-01", "2025-10-08"),
    # 2026
    ("2026-01-01", "2026-01-03"),
    ("2026-02-15", "2026-02-23"),
    ("2026-04-04", "2026-04-06"),
    ("2026-05-01", "2026-05-05"),
    ("2026-06-19", "2026-06-21"),
    ("2026-09-25", "2026-09-27"),
    ("2026-10-01", "2026-10-07"),
])


def _pricing(cache_hit: float, cache_miss: float, output: float) -> dict:
    return {
        "cache_hit": float(cache_hit),
        "cache_miss": float(cache_miss),
        "output": float(output),
    }


def _model(cache_hit: float, cache_miss: float, output: float,
           off_peak: Optional[tuple] = None, schedule: Optional[dict] = None,
           note: str = "") -> dict:
    peak = _pricing(cache_hit, cache_miss, output)
    low = _pricing(*off_peak) if off_peak is not None else copy.deepcopy(peak)
    return {
        "currency": PRICING_CURRENCY,
        "unit": PRICING_UNIT,
        "peak": peak,
        "off_peak": low,
        "peak_schedule": copy.deepcopy(schedule) if schedule else None,
        "note": note,
    }


PROVIDERS = {
    "deepseek": {
        "id": "deepseek",
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "hosts": ["api.deepseek.com"],
        "pricing_url": "https://api-docs.deepseek.com/zh-cn/quick_start/pricing",
        "pricing_updated": PRICING_UPDATED,
        "peak_policy": "按量计费存在峰谷价：北京时间工作日 09:00–12:00、14:00–18:00 为高峰价，"
                       "其余时段、周末及中国法定节假日为低谷价（约 5 折）。",
        "models": {
            "deepseek-flash": _model(
                0.04, 2.0, 8.0, off_peak=(0.02, 1.0, 4.0),
                schedule=DEEPSEEK_PEAK_SCHEDULE),
            "deepseek-v4-pro": _model(
                0.30, 9.0, 27.0, off_peak=(0.15, 4.5, 13.5),
                schedule=DEEPSEEK_PEAK_SCHEDULE),
        },
        "aliases": {
            "deepseek-v4-flash": "deepseek-flash",
        },
    },
    "minimax": {
        "id": "minimax",
        "name": "MiniMax",
        "base_url": "https://api.minimax.cn",
        "hosts": ["api.minimax.cn", "api.minimaxi.com", "api.minimax.io"],
        "pricing_url": "https://platform.minimaxi.com/docs/pricing/overview",
        "pricing_updated": PRICING_UPDATED,
        "peak_policy": "MiniMax 自有模型按统一单价；DeepSeek-Flash 按北京时间工作日 "
                       "09:00–12:00、14:00–18:00 高峰价计费，其余时段、周末及中国法定节假日为低谷价。",
        "models": {
            "MiniMax-M4": _model(0.3, 5.0, 20.0),
            "MiniMax-M4-Highspeed": _model(0.6, 10.0, 40.0),
            "MiniMax-Internal-Model": _model(0.3, 5.0, 20.0),
            "MiniMax-M3.1-Flash": _model(0.1, 1.0, 4.0),
            "DeepSeek-Flash": _model(
                0.04, 2.0, 8.0, off_peak=(0.02, 1.0, 4.0),
                schedule=DEEPSEEK_PEAK_SCHEDULE,
                note="该模型遵循 DeepSeek 峰谷计价规则。"),
        },
        "aliases": {},
    },
    "mimo": {
        "id": "mimo",
        "name": "MiMo",
        "base_url": "https://api.xiaomimimo.com/v1",
        "hosts": [
            "api.xiaomimimo.com",
            "token-plan-cn.xiaomimimo.com",
            "token-plan-sgp.xiaomimimo.com",
            "token-plan-ams.xiaomimimo.com",
        ],
        "pricing_url": "https://platform.xiaomimimo.com/",
        "pricing_updated": PRICING_UPDATED,
        "peak_policy": "按量 API 统一单价，无峰谷价（Token Plan 夜间 credits 折扣不适用于按量 API）。",
        "models": {
            "mimo-v2.6-pro": _model(0.025, 3.0, 6.0),
            "mimo-v2.6-flash": _model(0.02, 1.0, 2.0),
            "mimo-v2.6-pro-ultraspeed": _model(0.25, 30.0, 60.0),
        },
        "aliases": {},
    },
    "kimi": {
        "id": "kimi",
        "name": "Kimi",
        "base_url": "https://api.moonshot.cn/v1",
        "hosts": ["api.moonshot.cn", "api.moonshot.ai", "api.kimi.com", "api.kimi.ai"],
        "pricing_url": "https://platform.kimi.com/docs/",
        "pricing_updated": PRICING_UPDATED,
        "peak_policy": "按量 API 统一单价，无官方峰谷价。",
        "models": {
            "kimi-k3.1-pro": _model(1.3, 13.0, 68.0),
            "kimi-k3.1-pro-highspeed": _model(1.3, 26.0, 136.0),
            "kimi-k3": _model(2.0, 20.0, 100.0),
            "kimi-k2.7-code": _model(1.3, 6.5, 27.0),
            "kimi-k2.7-code-highspeed": _model(2.6, 13.0, 54.0),
            "kimi-k2.6": _model(1.1, 6.5, 27.0),
        },
        "aliases": {},
    },
    "glm": {
        "id": "glm",
        "name": "GLM",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "hosts": ["open.bigmodel.cn", "api.z.ai"],
        "pricing_url": "https://docs.bigmodel.cn/cn/guide/start/pricing",
        "pricing_updated": PRICING_UPDATED,
        "peak_policy": "按量 API 统一单价，无官方峰谷价（Coding Plan 订阅的时段抵扣不适用于按量 API）。",
        "models": {
            "glm-5.4": _model(2.0, 8.0, 28.0),
            "glm-5.3": _model(2.0, 8.0, 28.0),
            "glm-5.3-flash": _model(0.23, 0.8, 2.8),
            "glm-5.3-flashx": _model(0.57, 2.0, 7.0),
            "glm-5.3-flashx-legal": _model(0.57, 2.0, 7.0),
            "glm-5.2": _model(2.0, 8.0, 28.0),
            "glm-5.1": _model(
                1.3, 6.0, 24.0,
                note="基础档价格；输入长度 ≥32K 时官方价格更高（2 / 8 / 28）。"),
            "glm-5-turbo": _model(1.2, 5.0, 22.0),
            "glm-5": _model(1.0, 4.0, 18.0),
        },
        "aliases": {},
    },
}

CUSTOM_PROVIDER = {
    "id": "custom",
    "name": "自定义",
    "base_url": "",
    "hosts": [],
    "pricing_url": "",
    "pricing_updated": "",
    "peak_policy": "自定义供应商暂无内置价格；用量仍会记录，但费用按 ¥0 显示。",
    "models": {},
    "aliases": {},
    "is_custom": True,
}


def get_provider_meta(provider_id: str) -> dict:
    pid = (provider_id or "").strip().lower()
    if pid in PROVIDERS:
        return PROVIDERS[pid]
    return CUSTOM_PROVIDER


def provider_name(provider_id: str) -> str:
    return get_provider_meta(provider_id)["name"]


def detect_provider(api_url: str, provider_id: Optional[str] = None) -> str:
    """根据 API URL 主机识别预置供应商；未命中时回退到显式 provider_id 或 custom。"""
    explicit = (provider_id or "").strip().lower()
    try:
        host = (urlsplit((api_url or "").strip()).hostname or "").lower()
    except Exception:
        host = ""
    if host:
        for pid, meta in PROVIDERS.items():
            if host in meta.get("hosts", []):
                return pid
        return "custom"
    if explicit in PROVIDER_IDS:
        return explicit
    return "custom"


def list_providers() -> list:
    """返回前端可用的供应商与内置价格目录（不含任何密钥）。"""
    result = []
    for pid in PROVIDER_IDS:
        if pid == "custom":
            result.append(copy.deepcopy(CUSTOM_PROVIDER))
        else:
            meta = PROVIDERS[pid]
            item = {
                "id": meta["id"],
                "name": meta["name"],
                "base_url": meta["base_url"],
                "hosts": list(meta.get("hosts", [])),
                "pricing_url": meta["pricing_url"],
                "pricing_updated": meta["pricing_updated"],
                "peak_policy": meta["peak_policy"],
                "models": copy.deepcopy(meta["models"]),
                "aliases": dict(meta.get("aliases", {})),
                "is_custom": False,
            }
            result.append(item)
    return result


def resolve_model(provider_id: str, model_id: str) -> tuple:
    """返回 (规范模型 ID, 价格条目)；未知模型返回 (原始 ID, None)。"""
    meta = get_provider_meta(provider_id)
    models = meta.get("models", {})
    raw = str(model_id or "").strip()
    if not raw:
        return raw, None
    if raw in models:
        return raw, copy.deepcopy(models[raw])
    lower_map = {name.lower(): name for name in models}
    canonical = lower_map.get(raw.lower())
    if canonical:
        return canonical, copy.deepcopy(models[canonical])
    aliases = {k.lower(): v for k, v in meta.get("aliases", {}).items()}
    alias_target = aliases.get(raw.lower())
    if alias_target and alias_target in models:
        return alias_target, copy.deepcopy(models[alias_target])
    return raw, None


def lookup_model_pricing(provider_id: str, model_id: str) -> Optional[dict]:
    meta = get_provider_meta(provider_id)
    canonical, entry = resolve_model(provider_id, model_id)
    if entry is None:
        return None
    entry = copy.deepcopy(entry)
    entry.update({
        "provider_id": meta["id"],
        "provider_name": meta["name"],
        "model": canonical,
        "pricing_url": meta["pricing_url"],
        "pricing_updated": meta["pricing_updated"],
    })
    return entry


def is_peak_time(schedule: Optional[dict], at: Optional[datetime.datetime] = None) -> bool:
    """按北京时间判断给定时刻是否处于高峰时段；无峰谷规则的模型始终返回 False。"""
    if not schedule or schedule.get("kind") != "workday_windows":
        return False
    if at is None:
        at = datetime.datetime.now(CN_TZ)
    elif at.tzinfo is None:
        at = at.replace(tzinfo=CN_TZ)
    else:
        at = at.astimezone(CN_TZ)
    if schedule.get("holidays") == "CN" and at.date().isoformat() in CN_HOLIDAYS:
        return False
    if at.weekday() not in schedule.get("weekdays", []):
        return False
    minutes = at.hour * 60 + at.minute
    for start, end in schedule.get("windows", []):
        if start <= minutes < end:
            return True
    return False


def compute_cost(provider_id: str, model_id: str, usage: dict,
                 at: Optional[datetime.datetime] = None) -> dict:
    """根据价格目录与峰谷时刻计算单次调用费用。"""
    pricing = lookup_model_pricing(provider_id, model_id)
    if pricing is None:
        return {
            "known": False,
            "cost": 0.0,
            "currency": PRICING_CURRENCY,
            "is_peak": False,
            "rates": None,
            "pricing": None,
            "model": str(model_id or ""),
        }
    peak = is_peak_time(pricing.get("peak_schedule"), at)
    rates = pricing["peak"] if peak else pricing["off_peak"]
    usage = usage or {}
    try:
        prompt_tokens = max(0, int(usage.get("prompt_tokens", 0) or 0))
        completion_tokens = max(0, int(usage.get("completion_tokens", 0) or 0))
        cached_tokens = max(0, int(usage.get("cached_tokens", 0) or 0))
    except (TypeError, ValueError):
        prompt_tokens = completion_tokens = cached_tokens = 0
    cached_tokens = min(cached_tokens, prompt_tokens)
    uncached_tokens = prompt_tokens - cached_tokens
    from decimal import Decimal
    cost = (
        Decimal(cached_tokens) * Decimal(str(rates["cache_hit"]))
        + Decimal(uncached_tokens) * Decimal(str(rates["cache_miss"]))
        + Decimal(completion_tokens) * Decimal(str(rates["output"]))
    ) / Decimal(1000000)
    return {
        "known": True,
        "cost": float(cost),
        "currency": pricing.get("currency", PRICING_CURRENCY),
        "is_peak": bool(peak),
        "rates": copy.deepcopy(rates),
        "pricing": {
            "model": pricing["model"],
            "currency": pricing["currency"],
            "unit": pricing.get("unit", PRICING_UNIT),
            "peak": pricing["peak"],
            "off_peak": pricing["off_peak"],
            "peak_schedule": pricing.get("peak_schedule"),
            "pricing_updated": pricing["pricing_updated"],
            "pricing_url": pricing["pricing_url"],
        },
        "model": pricing["model"],
    }


def auth_headers(auth_mode: str, api_key: str) -> dict:
    """按供应商要求构建认证请求头。"""
    key = str(api_key or "")
    if auth_mode == "bare":
        return {"Authorization": key}
    if auth_mode == "x-api-key":
        return {"x-api-key": key}
    if auth_mode == "kimi":
        return {"Authorization": f"Bearer {key}", "x-api-key": key}
    if auth_mode == "mimo":
        return {"api-key": key, "Authorization": f"Bearer {key}"}
    return {"Authorization": f"Bearer {key}"}


def balance_request(provider_id: str, api_url: str) -> Optional[dict]:
    """返回预置供应商的余额查询请求信息（失败/未知返回 None）。"""
    pid = detect_provider(api_url, provider_id)
    if pid not in PROVIDERS:
        return None
    try:
        parts = urlsplit((api_url or "").strip())
        scheme = parts.scheme or "https"
        netloc = parts.netloc
    except Exception:
        return None
    if not netloc:
        return None
    origin = f"{scheme}://{netloc}"
    host = netloc.split(":", 1)[0].lower()
    if pid == "deepseek":
        return {"url": origin + "/user/balance", "kind": "deepseek", "currency": "CNY"}
    if pid == "kimi":
        currency = "CNY" if host.endswith(".cn") else "USD"
        return {"url": origin + "/v1/users/me/balance", "kind": "kimi", "currency": currency}
    if pid == "glm":
        currency = "USD" if host.endswith(".z.ai") else "CNY"
        return {
            "url": origin + "/api/biz/account/query-customer-account-report",
            "kind": "glm", "currency": currency,
            "auth": "bearer" if host.endswith(".z.ai") else "bare",
        }
    if pid == "mimo":
        return {
            "url": origin + "/v1/platform/balance",
            "kind": "mimo", "currency": "CNY", "auth": "mimo",
        }
    if pid == "minimax":
        currency = "USD" if host.endswith(".io") else "CNY"
        return {"url": origin + "/account/query_balance", "kind": "minimax", "currency": currency}
    return None


def token_plan_requests(provider_id: str, api_url: str, api_key: str = "") -> list:
    """返回各供应商套餐额度查询候选请求（含认证方式）。"""
    pid = detect_provider(api_url, provider_id)
    if pid not in PROVIDERS:
        return []
    try:
        parts = urlsplit((api_url or "").strip())
        scheme = parts.scheme or "https"
        netloc = parts.netloc
    except Exception:
        return []
    if not netloc:
        return []
    origin = f"{scheme}://{netloc}"
    host = netloc.split(":", 1)[0].lower()
    if pid == "minimax":
        return [
            {
                "url": origin + "/backend/account/token_plan/remains_percent",
                "kind": "token_plan", "parser": "minimax", "auth": "bearer",
            },
            {
                "url": origin + "/v1/token_plan/remains",
                "kind": "token_plan", "parser": "minimax", "auth": "bearer",
            },
        ]
    if pid == "kimi":
        if host in ("api.kimi.com", "api.kimi.ai"):
            kimi_origin = origin
        elif host.endswith(".ai"):
            kimi_origin = "https://api.kimi.ai"
        else:
            kimi_origin = "https://api.kimi.com"
        return [{
            "url": kimi_origin + "/coding/v1/usages",
            "kind": "token_plan", "parser": "kimi", "auth": "kimi",
        }]
    if pid == "glm":
        url = origin + "/api/monitor/usage/quota/limit"
        first_auth = "bearer" if host.endswith(".z.ai") else "bare"
        second_auth = "bare" if first_auth == "bearer" else "bearer"
        return [
            {"url": url, "kind": "token_plan", "parser": "glm", "auth": first_auth},
            {"url": url, "kind": "token_plan", "parser": "glm", "auth": second_auth},
        ]
    if pid == "mimo":
        key = str(api_key or "")
        if host.startswith("token-plan-"):
            origins = [origin]
        elif key.startswith("sk-"):
            return []
        elif key.startswith(("tp-", "ttp-")):
            origins = [
                "https://token-plan-cn.xiaomimimo.com",
                "https://token-plan-sgp.xiaomimimo.com",
                "https://token-plan-ams.xiaomimimo.com",
            ]
        else:
            origins = ["https://token-plan-cn.xiaomimimo.com"]
        return [
            {
                "url": item + "/v1/platform/token_plan",
                "kind": "token_plan", "parser": "mimo", "auth": "mimo",
            }
            for item in origins
        ]
    return []


def _to_float(value) -> Optional[float]:
    try:
        if value is None or isinstance(value, bool):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_balance(kind: str, data, fallback_currency: str = "CNY") -> Optional[dict]:
    """把供应商余额响应归一化为 {currency, available, details}。"""
    if not isinstance(data, dict):
        return None
    if kind == "deepseek":
        infos = data.get("balance_infos")
        if not isinstance(infos, list) or not infos:
            return None
        chosen = None
        for item in infos:
            if isinstance(item, dict) and str(item.get("currency", "")).upper() == fallback_currency:
                chosen = item
                break
        if chosen is None:
            chosen = next((item for item in infos if isinstance(item, dict)), None)
        if chosen is None:
            return None
        available = _to_float(chosen.get("total_balance"))
        if available is None:
            return None
        details = {}
        granted = _to_float(chosen.get("granted_balance"))
        topped = _to_float(chosen.get("topped_up_balance"))
        if granted is not None:
            details["granted"] = granted
        if topped is not None:
            details["topped_up"] = topped
        return {
            "currency": str(chosen.get("currency", fallback_currency)).upper(),
            "available": available,
            "details": details,
        }
    if kind == "kimi":
        if data.get("code") not in (0, None):
            return None
        body = data.get("data") if isinstance(data.get("data"), dict) else data
        available = _to_float(body.get("available_balance"))
        if available is None:
            return None
        details = {}
        voucher = _to_float(body.get("voucher_balance"))
        cash = _to_float(body.get("cash_balance"))
        if voucher is not None:
            details["voucher"] = voucher
        if cash is not None:
            details["cash"] = cash
        return {"currency": fallback_currency, "available": available, "details": details}
    if kind == "minimax":
        base_resp = data.get("base_resp")
        if isinstance(base_resp, dict) and base_resp.get("status_code") not in (0, None):
            return None
        body = data.get("data") if isinstance(data.get("data"), dict) else data
        available = _to_float(body.get("available_amount"))
        if available is None:
            available = _to_float(data.get("available_amount"))
        if available is None:
            return None
        return {"currency": fallback_currency, "available": available, "details": {}}
    if kind == "glm":
        if data.get("code") not in (0, 200, None) or data.get("success") is False:
            return None
        body = data.get("data") if isinstance(data.get("data"), dict) else data
        available = _to_float(body.get("availableBalance"))
        if available is None:
            available = _to_float(body.get("balance"))
        if available is None:
            return None
        details = {}
        for field, label in (
            ("giveAmount", "granted"),
            ("rechargeAmount", "topped_up"),
            ("frozenBalance", "frozen"),
        ):
            value = _to_float(body.get(field))
            if value is not None:
                details[label] = value
        return {"currency": fallback_currency, "available": available, "details": details}
    if kind == "mimo":
        infos = data.get("balance_infos")
        if not isinstance(infos, list) or not infos:
            return None
        chosen = None
        for item in infos:
            if isinstance(item, dict) and str(item.get("currency", "")).upper() == fallback_currency:
                chosen = item
                break
        if chosen is None:
            chosen = next((item for item in infos if isinstance(item, dict)), None)
        if chosen is None:
            return None
        available = _to_float(chosen.get("total_available"))
        if available is None:
            available = _to_float(chosen.get("cash_balance"))
        if available is None:
            return None
        details = {}
        for field, label in (
            ("cash_balance", "cash"),
            ("gift_balance", "gift"),
            ("credit_available", "credit"),
            ("frozen_balance", "frozen"),
        ):
            value = _to_float(chosen.get(field))
            if value is not None:
                details[label] = value
        return {
            "currency": str(chosen.get("currency", fallback_currency)).upper(),
            "available": available,
            "details": details,
        }
    return None


def _parse_percent(value) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if text.endswith("%"):
        text = text[:-1].strip()
    if not text:
        return None
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _parse_status(value) -> int:
    if value is None or isinstance(value, bool):
        return 1
    try:
        return int(value)
    except (TypeError, ValueError):
        return 1


def _to_timestamp_ms(value) -> Optional[int]:
    number = _to_float(value)
    if number is None or number <= 0:
        return None
    if number < 100000000000:
        number *= 1000
    return int(number)


def _to_duration_ms(value) -> Optional[int]:
    number = _to_float(value)
    if number is None or number <= 0:
        return None
    return int(number)


def _parse_datetime_ms(value) -> Optional[int]:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    elif " " in text and "T" not in text:
        text = text.replace(" ", "T", 1)
    match = re.match(r"^(.*\.)(\d+)(.*)$", text)
    if match and len(match.group(2)) > 6:
        text = match.group(1) + match.group(2)[:6] + match.group(3)
    try:
        parsed = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return int(parsed.timestamp() * 1000)


def _quota_window(key: str, label: str, used_percent: float, *,
                  status: int = 1, end_time_ms=None, remains_ms=None,
                  used_value=None, total_value=None, remaining_value=None,
                  unit: str = "") -> dict:
    used = round(max(0.0, min(100.0, float(used_percent))), 2)
    item = {
        "key": key,
        "label": label,
        "used_percent": used,
        "remaining_percent": round(max(0.0, 100.0 - used), 2),
        "status": status,
        "exhausted": status == 2 or used >= 100.0,
        "end_time_ms": end_time_ms,
        "remains_ms": remains_ms,
    }
    if used_value is not None:
        item["used"] = float(used_value)
    if total_value is not None:
        item["total"] = float(total_value)
    if remaining_value is not None:
        item["remaining"] = float(remaining_value)
    if unit:
        item["unit"] = unit
    return item


def parse_minimax_token_plan_quota(data) -> Optional[dict]:
    """把 MiniMax Token Plan 额度响应归一化为 5 小时 / 每周窗口消耗。"""
    if not isinstance(data, dict):
        return None
    body = data.get("data") if isinstance(data.get("data"), dict) else data
    base_resp = data.get("base_resp")
    if not isinstance(base_resp, dict):
        base_resp = body.get("base_resp")
    if isinstance(base_resp, dict) and base_resp.get("status_code") not in (0, None):
        return None
    entries = body.get("model_remains")
    if not isinstance(entries, list):
        entries = data.get("model_remains")
    if not isinstance(entries, list) or not entries:
        return None
    entry = None
    for item in entries:
        if isinstance(item, dict) and str(item.get("model_name", "")).strip().lower() == "general":
            entry = item
            break
    if entry is None:
        entry = next((item for item in entries if isinstance(item, dict)), None)
    if entry is None:
        return None

    windows = []
    specs = (
        ("interval", "5 小时", "end_time", "remains_time"),
        ("weekly", "每周", "weekly_end_time", "weekly_remains_time"),
    )
    for key, label, end_key, remains_key in specs:
        status = _parse_status(entry.get(f"current_{key}_status"))
        if status == 3:
            continue
        used = _parse_percent(entry.get(f"current_{key}_used_percent"))
        if used is None:
            remaining = _parse_percent(entry.get(f"current_{key}_remaining_percent"))
            if remaining is None:
                remaining = _parse_percent(entry.get(f"current_{key}_remains_percent"))
            if remaining is not None:
                used = 100.0 - remaining
        used_value = total_value = remaining_value = None
        unit = ""
        if used is None:
            total = _to_float(entry.get(f"current_{key}_total_count"))
            used_count = _to_float(entry.get(f"current_{key}_used_count"))
            if used_count is None:
                used_count = _to_float(entry.get(f"current_{key}_usage_count"))
            remaining_count = _to_float(entry.get(f"current_{key}_remaining_count"))
            if remaining_count is None:
                remaining_count = _to_float(entry.get(f"current_{key}_remains_count"))
            if total is not None and total > 0:
                if used_count is None and remaining_count is not None:
                    used_count = max(0.0, total - remaining_count)
                if used_count is not None:
                    used = used_count / total * 100.0
                    used_value = used_count
                    total_value = total
                    remaining_value = (
                        remaining_count if remaining_count is not None
                        else max(0.0, total - used_count)
                    )
                    unit = "Credits"
        if used is None:
            continue
        if status == 2:
            used = 100.0
        windows.append(_quota_window(
            key, label, used, status=status,
            end_time_ms=_to_timestamp_ms(entry.get(end_key)),
            remains_ms=_to_duration_ms(entry.get(remains_key)),
            used_value=used_value, total_value=total_value,
            remaining_value=remaining_value, unit=unit,
        ))
    if not windows:
        return None
    result = {
        "plan_type": "token_plan",
        "provider_id": "minimax",
        "plan_name": "MiniMax Token Plan",
        "model_name": str(entry.get("model_name", "general")),
        "windows": windows,
    }
    return _attach_plan_pricing(result, "minimax", data=data, body=body)


def _kimi_window_spec(window) -> Optional[tuple]:
    if not isinstance(window, dict):
        return None
    duration = _to_float(window.get("duration"))
    if duration is None or duration <= 0:
        return None
    unit = str(window.get("timeUnit", "")).upper()
    if "MINUTE" in unit:
        minutes = duration
    elif "HOUR" in unit:
        minutes = duration * 60
    elif "DAY" in unit:
        minutes = duration * 1440
    elif "WEEK" in unit:
        minutes = duration * 10080
    elif "MONTH" in unit:
        minutes = duration * 43200
    else:
        return None
    if abs(minutes - 300) < 1:
        return ("interval", "5 小时")
    if abs(minutes - 10080) < 1:
        return ("weekly", "每周")
    if minutes >= 43200:
        return ("monthly", "每月")
    if minutes >= 60 and minutes % 60 == 0:
        return (f"window_{int(minutes)}", f"{int(minutes // 60)} 小时")
    return (f"window_{int(minutes)}", f"{int(minutes)} 分钟")


def _kimi_counted_window(detail, key: str, label: str) -> Optional[dict]:
    if not isinstance(detail, dict):
        return None
    limit = _to_float(detail.get("limit"))
    used = _to_float(detail.get("used"))
    remaining = _to_float(detail.get("remaining"))
    if used is None and limit is not None and remaining is not None:
        used = max(0.0, limit - remaining)
    if limit is None or limit <= 0 or used is None:
        return None
    return _quota_window(
        key, label, used / limit * 100.0,
        end_time_ms=_parse_datetime_ms(detail.get("resetTime")),
        used_value=used, total_value=limit,
        remaining_value=remaining if remaining is not None else max(0.0, limit - used),
        unit="Credits",
    )


def parse_kimi_quota(data) -> Optional[dict]:
    """解析 Kimi Coding Plan /coding/v1/usages 的比率或计数响应。"""
    if not isinstance(data, dict):
        return None
    body = data
    if isinstance(data.get("data"), dict) and any(
            key in data["data"] for key in ("usages", "limits", "usage")):
        body = data["data"]
    windows_by_key = {}

    usages = body.get("usages")
    if isinstance(usages, dict):
        for field, key, label in (
            ("limit_5h", "interval", "5 小时"),
            ("limit_7d", "weekly", "每周"),
            ("limit_month_total", "monthly", "每月"),
        ):
            item = usages.get(field)
            if not isinstance(item, dict):
                continue
            raw = _to_float(item.get("used_ratio"))
            if raw is None:
                continue
            percent = raw * 100.0 if 0 <= raw <= 1 else raw
            windows_by_key[key] = _quota_window(
                key, label, percent,
                end_time_ms=_parse_datetime_ms(item.get("reset_time")),
            )

    limits = body.get("limits")
    if isinstance(limits, list):
        for item in limits:
            if not isinstance(item, dict):
                continue
            spec = _kimi_window_spec(item.get("window"))
            if spec is None:
                continue
            detail = item.get("detail") if isinstance(item.get("detail"), dict) else item
            win = _kimi_counted_window(detail, spec[0], spec[1])
            if win is None:
                continue
            existing = windows_by_key.get(spec[0])
            if existing is None or (
                existing["used_percent"] == 0 and win["used_percent"] > 0
                and (existing.get("end_time_ms") is None
                     or existing.get("end_time_ms") == win.get("end_time_ms"))
            ):
                windows_by_key[spec[0]] = win

    usage = body.get("usage")
    if isinstance(usage, dict):
        win = _kimi_counted_window(usage, "weekly", "每周")
        if win is not None:
            existing = windows_by_key.get("weekly")
            if existing is None or (
                existing["used_percent"] == 0 and win["used_percent"] > 0
                and (existing.get("end_time_ms") is None
                     or existing.get("end_time_ms") == win.get("end_time_ms"))
            ):
                windows_by_key["weekly"] = win

    if not windows_by_key:
        return None
    order = ["interval", "weekly", "monthly"]
    windows = [windows_by_key[key] for key in order if key in windows_by_key]
    windows.extend(win for key, win in windows_by_key.items() if key not in order)

    result = {
        "plan_type": "token_plan",
        "provider_id": "kimi",
        "plan_name": "Kimi Token Plan",
        "windows": windows,
    }
    tier = ""
    user = body.get("user")
    if isinstance(user, dict):
        membership = user.get("membership")
        if isinstance(membership, dict):
            tier = str(membership.get("level") or "").strip()
        elif isinstance(membership, str):
            tier = membership.strip()
    if not tier:
        tier = str(body.get("plan") or body.get("plan_code") or "").strip()
    if tier:
        result["plan_tier"] = tier
    return _attach_plan_pricing(result, "kimi", data=data, body=body)


def parse_glm_quota(data) -> Optional[dict]:
    """解析 GLM Coding Plan /api/monitor/usage/quota/limit 响应。"""
    if not isinstance(data, dict):
        return None
    if data.get("code") not in (0, 200, None) or data.get("success") is False:
        return None
    body = data.get("data") if isinstance(data.get("data"), dict) else data
    windows_by_key = {}
    limits = body.get("limits")
    if isinstance(limits, list):
        for item in limits:
            if not isinstance(item, dict):
                continue
            limit_type = str(item.get("type", "")).upper()
            if limit_type not in ("TOKENS_LIMIT", "CREDIT_LIMIT"):
                continue
            unit = _to_float(item.get("unit"))
            number = _to_float(item.get("number"))
            if unit == 3:
                key, label = "interval", "5 小时"
            elif unit == 6:
                key, label = "weekly", "每周"
            elif number == 5:
                key, label = "interval", "5 小时"
            elif number == 1:
                key, label = "weekly", "每周"
            else:
                continue
            used = _parse_percent(item.get("percentage"))
            total = _to_float(item.get("usage"))
            current = _to_float(item.get("currentValue"))
            remaining = _to_float(item.get("remaining"))
            if current is None and total is not None and remaining is not None:
                current = max(0.0, total - remaining)
            if used is None and total is not None and total > 0 and current is not None:
                used = current / total * 100.0
            if used is None:
                continue
            amount_values = {}
            if total is not None and total > 0:
                amount_values = {
                    "total_value": total,
                    "used_value": current if current is not None else total * used / 100.0,
                    "remaining_value": (
                        remaining if remaining is not None
                        else max(0.0, total - (current if current is not None else 0.0))
                    ),
                    "unit": "Credits" if limit_type == "CREDIT_LIMIT" else "Tokens",
                }
            windows_by_key[key] = _quota_window(
                key, label, used,
                end_time_ms=_to_timestamp_ms(item.get("nextResetTime")),
                **amount_values,
            )
    if not windows_by_key:
        for field, key, label in (
            ("fiveHourPercent", "interval", "5 小时"),
            ("weeklyPercent", "weekly", "每周"),
        ):
            percent = _parse_percent(body.get(field))
            if percent is None:
                percent = _parse_percent(data.get(field))
            if percent is not None:
                windows_by_key[key] = _quota_window(key, label, percent)
    if not windows_by_key:
        return None
    order = ["interval", "weekly"]
    windows = [windows_by_key[key] for key in order if key in windows_by_key]
    windows.extend(win for key, win in windows_by_key.items() if key not in order)
    result = {
        "plan_type": "token_plan",
        "provider_id": "glm",
        "plan_name": "GLM Token Plan",
        "windows": windows,
    }
    tier = str(body.get("level") or data.get("level") or "").strip()
    if tier:
        result["plan_tier"] = tier
    return _attach_plan_pricing(result, "glm", data=data, body=body)


def parse_mimo_token_plan_quota(data) -> Optional[dict]:
    """解析 MiMo /v1/platform/token_plan 的 credits 额度响应。"""
    if not isinstance(data, dict):
        return None
    body = data
    if isinstance(data.get("data"), dict) and "quota" in data["data"]:
        body = data["data"]
    quota = body.get("quota")
    if not isinstance(quota, dict):
        return None
    total = _to_float(quota.get("total_credits"))
    used = _to_float(quota.get("used_credits"))
    remaining = _to_float(quota.get("remaining_credits"))
    if total is None:
        if used is not None and remaining is not None:
            total = used + remaining
        elif remaining is not None:
            total = remaining
        elif used is not None:
            total = used
    if total is None or total <= 0:
        return None
    if used is None:
        used = max(0.0, total - (remaining or 0.0))
    if remaining is None:
        remaining = max(0.0, total - used)
    used = max(0.0, min(total, used))
    remaining = max(0.0, min(total, remaining))
    period = body.get("period") if isinstance(body.get("period"), dict) else {}
    end_ms = _parse_datetime_ms(period.get("end_at"))
    window = _quota_window(
        "monthly", "当前周期", used / total * 100.0,
        end_time_ms=end_ms,
        used_value=used, total_value=total, remaining_value=remaining,
        unit="Credits",
    )
    result = {
        "plan_type": "token_plan",
        "provider_id": "mimo",
        "plan_name": "MiMo Token Plan",
        "windows": [window],
    }
    plan_code = str(body.get("plan_code") or "").strip()
    if plan_code:
        result["plan_tier"] = plan_code
    return _attach_plan_pricing(result, "mimo", data=data, body=body)


def parse_token_plan_quota(data, provider_id: str = "minimax") -> Optional[dict]:
    """按供应商解析套餐额度响应，归一化为统一的 quota 结构。"""
    pid = (provider_id or "minimax").strip().lower()
    if pid == "kimi":
        return parse_kimi_quota(data)
    if pid == "glm":
        return parse_glm_quota(data)
    if pid == "mimo":
        return parse_mimo_token_plan_quota(data)
    if pid == "minimax":
        return parse_minimax_token_plan_quota(data)
    return None
