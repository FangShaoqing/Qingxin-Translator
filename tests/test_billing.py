"""Tests for model billing: provider catalog, peak pricing, usage, persistence and UI."""

import datetime
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import pytest


ROOT = Path(__file__).resolve().parent.parent


class FakeConfig(dict):
    def get(self, key, default=None):
        return super().get(key, default)

    def set(self, key, value):
        self[key] = value


def _make_api(config_values):
    from api import Api
    obj = Api.__new__(Api)
    obj._config = FakeConfig(**config_values)
    return obj


# ---------------- Provider catalog / pricing ----------------

class TestProviderCatalog:
    def test_five_presets_with_base_urls_and_pricing(self):
        from core.provider_catalog import list_providers
        providers = {p["id"]: p for p in list_providers()}
        assert {"deepseek", "minimax", "mimo", "kimi", "glm", "custom"} <= set(providers)
        assert providers["deepseek"]["base_url"] == "https://api.deepseek.com/v1"
        assert providers["minimax"]["base_url"] == "https://api.minimax.cn"
        assert providers["mimo"]["base_url"] == "https://api.xiaomimimo.com/v1"
        assert providers["kimi"]["base_url"] == "https://api.moonshot.cn/v1"
        assert providers["glm"]["base_url"] == "https://open.bigmodel.cn/api/paas/v4"
        for pid in ("deepseek", "minimax", "mimo", "kimi", "glm"):
            assert providers[pid]["models"], pid
            assert providers[pid]["pricing_url"].startswith("https://")
            for entry in providers[pid]["models"].values():
                assert set(entry["peak"]) == {"cache_hit", "cache_miss", "output"}
                assert set(entry["off_peak"]) == {"cache_hit", "cache_miss", "output"}

    def test_token_plan_price_options_match_official_tiers(self):
        from core.provider_catalog import token_plan_price_options
        assert token_plan_price_options("minimax") == [49.0, 119.0, 469.0, 1299.0]
        assert token_plan_price_options("kimi") == [99.0, 199.0, 699.0, 1399.0]
        assert token_plan_price_options("glm") == [118.0, 538.0, 1078.0]
        assert token_plan_price_options("mimo") == [39.0, 99.0, 329.0, 659.0]

    def test_detect_provider_from_urls(self):
        from core.provider_catalog import detect_provider
        assert detect_provider("https://api.deepseek.com/v1") == "deepseek"
        assert detect_provider("https://api.minimax.cn/v1") == "minimax"
        assert detect_provider("https://api.minimaxi.com/v1") == "minimax"
        assert detect_provider("https://api.xiaomimimo.com/v1") == "mimo"
        assert detect_provider("https://api.moonshot.cn/v1") == "kimi"
        assert detect_provider("https://open.bigmodel.cn/api/paas/v4") == "glm"
        assert detect_provider("https://example.com/v1", "deepseek") == "custom"
        assert detect_provider("", "kimi") == "kimi"
        assert detect_provider("", "unknown") == "custom"

    def test_lookup_model_is_case_insensitive_and_supports_alias(self):
        from core.provider_catalog import lookup_model_pricing
        entry = lookup_model_pricing("deepseek", "DEEPSEEK-FLASH")
        assert entry["model"] == "deepseek-flash"
        assert entry["peak"]["cache_miss"] == 2.0
        alias = lookup_model_pricing("deepseek", "deepseek-v4-flash")
        assert alias["model"] == "deepseek-flash"
        assert lookup_model_pricing("deepseek", "not-a-model") is None
        assert lookup_model_pricing("custom", "deepseek-flash") is None

    def test_peak_schedule_workday_windows_weekend_and_holiday(self):
        from core.provider_catalog import CN_TZ, is_peak_time, lookup_model_pricing
        schedule = lookup_model_pricing("deepseek", "deepseek-flash")["peak_schedule"]
        # 2026-12-21 是周一
        assert is_peak_time(schedule, datetime.datetime(2026, 12, 21, 9, 0, tzinfo=CN_TZ)) is True
        assert is_peak_time(schedule, datetime.datetime(2026, 12, 21, 11, 59, tzinfo=CN_TZ)) is True
        assert is_peak_time(schedule, datetime.datetime(2026, 12, 21, 12, 0, tzinfo=CN_TZ)) is False
        assert is_peak_time(schedule, datetime.datetime(2026, 12, 21, 14, 0, tzinfo=CN_TZ)) is True
        assert is_peak_time(schedule, datetime.datetime(2026, 12, 21, 18, 0, tzinfo=CN_TZ)) is False
        # 周末
        assert is_peak_time(schedule, datetime.datetime(2026, 12, 20, 10, 0, tzinfo=CN_TZ)) is False
        # 2026 国庆节假日（周四）
        assert is_peak_time(schedule, datetime.datetime(2026, 10, 1, 10, 0, tzinfo=CN_TZ)) is False
        # UTC 时间换算北京时间 10:00
        utc = datetime.timezone.utc
        assert is_peak_time(schedule, datetime.datetime(2026, 12, 21, 2, 0, tzinfo=utc)) is True

    def test_compute_cost_peak_and_off_peak(self):
        from core.provider_catalog import CN_TZ, compute_cost
        usage = {"prompt_tokens": 1000, "cached_tokens": 200, "completion_tokens": 500}
        peak = compute_cost(
            "deepseek", "deepseek-flash", usage,
            at=datetime.datetime(2026, 12, 21, 10, 0, tzinfo=CN_TZ))
        off = compute_cost(
            "deepseek", "deepseek-flash", usage,
            at=datetime.datetime(2026, 12, 21, 20, 0, tzinfo=CN_TZ))
        assert peak["known"] and peak["is_peak"] is True
        assert off["known"] and off["is_peak"] is False
        assert peak["cost"] == pytest.approx(0.005608, abs=1e-9)
        assert off["cost"] == pytest.approx(0.002804, abs=1e-9)
        # 统一单价供应商无峰谷差异
        flat_peak = compute_cost(
            "kimi", "kimi-k3.1-pro", usage,
            at=datetime.datetime(2026, 12, 21, 10, 0, tzinfo=CN_TZ))
        flat_off = compute_cost(
            "kimi", "kimi-k3.1-pro", usage,
            at=datetime.datetime(2026, 12, 21, 20, 0, tzinfo=CN_TZ))
        assert flat_peak["cost"] == pytest.approx(flat_off["cost"])
        assert flat_peak["is_peak"] is False

    def test_minimax_deepseek_flash_has_peak_pricing(self):
        from core.provider_catalog import compute_cost, lookup_model_pricing
        pricing = lookup_model_pricing("minimax", "DeepSeek-Flash")
        assert pricing["peak_schedule"] is not None
        usage = {"prompt_tokens": 1000000, "cached_tokens": 0, "completion_tokens": 0}
        peak = compute_cost("minimax", "DeepSeek-Flash", usage,
                            at=datetime.datetime(2026, 12, 21, 10, 0))
        off = compute_cost("minimax", "DeepSeek-Flash", usage,
                           at=datetime.datetime(2026, 12, 21, 21, 0))
        assert peak["is_peak"] is True and off["is_peak"] is False
        assert peak["cost"] == pytest.approx(2.0)
        assert off["cost"] == pytest.approx(1.0)

    def test_unknown_model_and_zero_cost(self):
        from core.provider_catalog import compute_cost
        result = compute_cost("glm", "glm-unknown", {"prompt_tokens": 100, "completion_tokens": 50})
        assert result["known"] is False
        assert result["cost"] == 0.0
        zero = compute_cost("kimi", "kimi-k3.1-pro", {"prompt_tokens": 0, "completion_tokens": 0})
        assert zero["known"] is True and zero["cost"] == 0.0

    def test_parse_balance_formats(self):
        from core.provider_catalog import parse_balance
        ds = parse_balance("deepseek", {
            "is_available": True,
            "balance_infos": [{
                "currency": "CNY", "total_balance": "12.50",
                "granted_balance": "2.50", "topped_up_balance": "10.00",
            }],
        })
        assert ds["currency"] == "CNY" and ds["available"] == 12.5
        assert ds["details"] == {"granted": 2.5, "topped_up": 10.0}
        km = parse_balance("kimi", {
            "code": 0, "status": True,
            "data": {"available_balance": 8.8, "voucher_balance": 1.0, "cash_balance": 7.8},
        }, fallback_currency="CNY")
        assert km["available"] == 8.8 and km["details"]["cash"] == 7.8
        mm = parse_balance("minimax", {
            "base_resp": {"status_code": 0}, "available_amount": 3.25,
        })
        assert mm["available"] == 3.25
        glm = parse_balance("glm", {
            "code": 200, "success": True,
            "data": {
                "availableBalance": 12.34, "giveAmount": 2.0,
                "rechargeAmount": 10.0, "frozenBalance": 0.5,
            },
        })
        assert glm["available"] == 12.34
        assert glm["details"] == {"granted": 2.0, "topped_up": 10.0, "frozen": 0.5}
        mimo = parse_balance("mimo", {
            "object": "balance", "is_available": True,
            "balance_infos": [{
                "currency": "CNY", "cash_balance": "100.50", "gift_balance": "20.00",
                "frozen_balance": "0.00", "credit_limit": "500.00",
                "credit_available": "380.00", "total_available": "500.50",
            }],
        })
        assert mimo["available"] == 500.5
        assert mimo["details"] == {"cash": 100.5, "gift": 20.0, "credit": 380.0, "frozen": 0.0}
        assert parse_balance("glm", {"code": 1000, "success": False}) is None
        assert parse_balance("deepseek", {"balance_infos": []}) is None
        assert parse_balance("kimi", {"code": 1004, "data": {}}) is None

    def test_minimax_token_plan_requests_and_quota_parsing(self):
        from core.provider_catalog import parse_token_plan_quota, token_plan_requests
        cn = token_plan_requests("minimax", "https://api.minimax.cn")
        assert [item["url"] for item in cn] == [
            "https://api.minimax.cn/backend/account/token_plan/remains_percent",
            "https://api.minimax.cn/v1/token_plan/remains",
        ]
        io = token_plan_requests("minimax", "https://api.minimax.io/v1")
        assert io[0]["url"] == "https://api.minimax.io/backend/account/token_plan/remains_percent"
        assert token_plan_requests("deepseek", "https://api.deepseek.com/v1") == []

        quota = parse_token_plan_quota({
            "base_resp": {"status_code": 0, "status_msg": "success"},
            "model_remains": [{
                "model_name": "general",
                "current_interval_used_percent": "8%",
                "current_interval_total_percent": "100%",
                "current_interval_status": 1,
                "end_time": 1796731215319,
                "remains_time": 1553506,
                "current_weekly_used_percent": "19%",
                "current_weekly_total_percent": "100%",
                "current_weekly_status": 1,
                "weekly_end_time": 1797274352477,
                "weekly_remains_time": 544690664,
            }],
        })
        assert quota["plan_type"] == "token_plan"
        assert quota["model_name"] == "general"
        assert len(quota["windows"]) == 2
        interval, weekly = quota["windows"]
        assert interval["key"] == "interval" and interval["label"] == "5 小时"
        assert interval["used_percent"] == 8.0
        assert interval["remaining_percent"] == 92.0
        assert interval["exhausted"] is False
        assert interval["end_time_ms"] == 1796731215319
        assert interval["remains_ms"] == 1553506
        assert weekly["key"] == "weekly" and weekly["used_percent"] == 19.0
        assert weekly["end_time_ms"] == 1797274352477
        assert weekly["remains_ms"] == 544690664

        remaining = parse_token_plan_quota({
            "model_remains": [{
                "model_name": "general",
                "current_interval_remaining_percent": 65,
                "current_interval_status": 1,
                "current_weekly_remaining_percent": "0%",
                "current_weekly_status": 2,
            }],
        })
        assert remaining["windows"][0]["used_percent"] == 35.0
        assert remaining["windows"][1]["used_percent"] == 100.0
        assert remaining["windows"][1]["exhausted"] is True

        unlimited = parse_token_plan_quota({
            "model_remains": [{
                "model_name": "general",
                "current_interval_used_percent": "8%",
                "current_interval_status": 1,
                "current_weekly_used_percent": "10%",
                "current_weekly_status": 3,
            }],
        })
        assert [w["key"] for w in unlimited["windows"]] == ["interval"]

        counts = parse_token_plan_quota({
            "model_remains": [{
                "model_name": "general",
                "current_interval_total_count": 1000,
                "current_interval_usage_count": 250,
                "current_weekly_total_count": 10000,
                "current_weekly_remaining_count": 8000,
            }],
        })
        assert counts["windows"][0]["used_percent"] == 25.0
        assert counts["windows"][1]["used_percent"] == 20.0
        assert counts["windows"][0]["used"] == 250.0
        assert counts["windows"][0]["total"] == 1000.0
        assert counts["windows"][1]["total"] == 10000.0
        assert counts["plan_total_credits"] == 10000.0

        titled = parse_token_plan_quota({
            "current_subscribe_title": "MiniMax Token Plan 99元档",
            "model_remains": [{
                "model_name": "general",
                "current_interval_used_percent": 8,
                "current_interval_status": 1,
            }],
        })
        assert titled["plan_price_cny"] == 99.0

        assert parse_token_plan_quota({
            "base_resp": {"status_code": 2062, "status_msg": "no active plan"},
            "model_remains": [{"model_name": "general", "current_interval_used_percent": "8%"}],
        }) is None
        assert parse_token_plan_quota({"model_remains": []}) is None
        assert parse_token_plan_quota({"model_remains": [{"model_name": "general"}]}) is None

    def test_other_providers_token_plan_requests(self):
        from core.provider_catalog import token_plan_requests
        kimi = token_plan_requests("kimi", "https://api.moonshot.cn/v1", "sk-kimi-abc")
        assert kimi[0]["url"] == "https://api.kimi.com/coding/v1/usages"
        assert kimi[0]["auth"] == "kimi"
        kimi_intl = token_plan_requests("kimi", "https://api.moonshot.ai/v1", "sk-kimi-abc")
        assert kimi_intl[0]["url"] == "https://api.kimi.ai/coding/v1/usages"
        kimi_direct = token_plan_requests("kimi", "https://api.kimi.com/coding/v1", "sk-kimi-abc")
        assert kimi_direct[0]["url"] == "https://api.kimi.com/coding/v1/usages"

        glm = token_plan_requests("glm", "https://open.bigmodel.cn/api/paas/v4", "id.secret")
        assert [item["url"] for item in glm] == [
            "https://open.bigmodel.cn/api/monitor/usage/quota/limit",
            "https://open.bigmodel.cn/api/monitor/usage/quota/limit",
        ]
        assert [item["auth"] for item in glm] == ["bare", "bearer"]
        glm_z = token_plan_requests("glm", "https://api.z.ai/api/paas/v4", "id.secret")
        assert [item["auth"] for item in glm_z] == ["bearer", "bare"]

        mimo_direct = token_plan_requests(
            "mimo", "https://token-plan-sgp.xiaomimimo.com/v1", "tp-abc")
        assert [item["url"] for item in mimo_direct] == [
            "https://token-plan-sgp.xiaomimimo.com/v1/platform/token_plan",
        ]
        mimo_tp = token_plan_requests("mimo", "https://api.xiaomimimo.com/v1", "tp-abc")
        assert [item["url"] for item in mimo_tp] == [
            "https://token-plan-cn.xiaomimimo.com/v1/platform/token_plan",
            "https://token-plan-sgp.xiaomimimo.com/v1/platform/token_plan",
            "https://token-plan-ams.xiaomimimo.com/v1/platform/token_plan",
        ]
        assert token_plan_requests("mimo", "https://api.xiaomimimo.com/v1", "sk-abc") == []

    def test_kimi_coding_quota_formats(self):
        from core.provider_catalog import parse_token_plan_quota
        ratio = parse_token_plan_quota({
            "usages": {
                "limit_5h": {"used_ratio": "0.9309", "reset_time": "2026-10-24T11:30:21Z"},
                "limit_7d": {"used_ratio": 0.6607, "reset_time": "2026-10-30T02:30:22Z"},
                "limit_month_total": {"used_ratio": 0.0056, "reset_time": "2026-10-17T00:00:00Z"},
                "limit_month_code": {"used_ratio": 0.9},
            },
            "user": {"membership": {"level": "plus"}},
        }, "kimi")
        assert ratio["plan_name"] == "Kimi Token Plan"
        assert ratio["plan_tier"] == "plus"
        assert ratio["plan_price_cny"] == 99.0
        assert [w["key"] for w in ratio["windows"]] == ["interval", "weekly", "monthly"]
        assert ratio["windows"][0]["used_percent"] == 93.09
        assert ratio["windows"][1]["used_percent"] == 66.07
        assert ratio["windows"][2]["used_percent"] == 0.56
        expected_ms = int(datetime.datetime(
            2026, 10, 24, 11, 30, 21, tzinfo=datetime.timezone.utc).timestamp() * 1000)
        assert ratio["windows"][0]["end_time_ms"] == expected_ms

        counted = parse_token_plan_quota({
            "limits": [{
                "window": {"duration": 300, "timeUnit": "TIME_UNIT_MINUTE"},
                "detail": {
                    "limit": "100", "used": "93", "remaining": "7",
                    "resetTime": "2026-10-24T11:30:22Z",
                },
            }],
            "usage": {
                "limit": "100", "remaining": "34",
                "resetTime": "2026-10-30T02:30:22Z",
            },
        }, "kimi")
        assert counted["windows"][0]["key"] == "interval"
        assert counted["windows"][0]["used_percent"] == 93.0
        assert counted["windows"][1]["key"] == "weekly"
        assert counted["windows"][1]["used_percent"] == 66.0
        assert counted["windows"][0]["total"] == 100.0
        assert counted["plan_total_credits"] == 100.0

        zero_ratio = parse_token_plan_quota({
            "usages": {"limit_5h": {"used_ratio": 0, "reset_time": "2026-10-24T11:30:22Z"}},
            "limits": [{
                "window": {"duration": 300, "timeUnit": "TIME_UNIT_MINUTE"},
                "detail": {
                    "limit": "100", "remaining": "7",
                    "resetTime": "2026-10-24T11:30:22Z",
                },
            }],
        }, "kimi")
        assert zero_ratio["windows"][0]["used_percent"] == 93.0
        assert parse_token_plan_quota({"error": "unauthorized"}, "kimi") is None

    def test_glm_coding_quota_formats(self):
        from core.provider_catalog import parse_glm_quota, parse_token_plan_quota
        data = {
            "code": 200, "msg": "Operation successful", "success": True,
            "data": {
                "level": "pro",
                "limits": [
                    {
                        "type": "TOKENS_LIMIT", "unit": 3, "number": 5,
                        "usage": 800000000, "currentValue": 127694464,
                        "remaining": 672305536, "percentage": 15,
                        "nextResetTime": 1770648402389,
                    },
                    {
                        "type": "TIME_LIMIT", "unit": 5, "number": 1,
                        "usage": 4000, "currentValue": 1828,
                        "remaining": 2172, "percentage": 45,
                        "nextResetTime": 1773596236982,
                    },
                    {
                        "type": "TOKENS_LIMIT", "unit": 6, "number": 1,
                        "percentage": 53, "nextResetTime": 1772272043542,
                    },
                ],
            },
        }
        quota = parse_token_plan_quota(data, "glm")
        assert quota["plan_name"] == "GLM Token Plan"
        assert quota["plan_tier"] == "pro"
        assert quota["plan_price_cny"] == 538.0
        assert [w["key"] for w in quota["windows"]] == ["interval", "weekly"]
        assert quota["windows"][0]["used_percent"] == 15.0
        assert quota["windows"][0]["end_time_ms"] == 1770648402389
        assert quota["windows"][1]["used_percent"] == 53.0

        fallback_pct = parse_glm_quota({
            "code": 200, "success": True,
            "data": {"level": "lite", "limits": [{
                "type": "CREDIT_LIMIT", "unit": 3, "number": 5,
                "usage": 1000, "currentValue": 250,
            }]},
        })
        assert fallback_pct["windows"][0]["used_percent"] == 25.0
        assert fallback_pct["plan_price_cny"] == 118.0
        assert fallback_pct["plan_total_credits"] == 1000.0
        legacy = parse_glm_quota({
            "code": 200, "success": True,
            "data": {"level": "max", "fiveHourPercent": 20, "weeklyPercent": 40},
        })
        assert [w["used_percent"] for w in legacy["windows"]] == [20.0, 40.0]
        assert parse_glm_quota({"code": 1000, "msg": "身份验证失败", "success": False}) is None
        assert parse_glm_quota({"code": 200, "success": True, "data": {"limits": []}}) is None

    def test_mimo_token_plan_quota_format(self):
        from core.provider_catalog import parse_token_plan_quota
        data = {
            "object": "token_plan",
            "plan_code": "pro",
            "period": {
                "start_at": "2026-09-21 23:59:59",
                "end_at": "2027-09-21 23:59:59",
            },
            "quota": {
                "total_credits": 38000000000,
                "used_credits": 5700000000,
                "remaining_credits": 32300000000,
            },
            "auto_renew": False,
            "claw_enabled": False,
        }
        quota = parse_token_plan_quota(data, "mimo")
        assert quota["plan_name"] == "MiMo Token Plan"
        assert quota["plan_tier"] == "pro"
        assert quota["plan_price_cny"] == 329.0
        assert quota["plan_total_credits"] == 38000000000.0
        window = quota["windows"][0]
        assert window["label"] == "当前周期"
        assert window["used_percent"] == 15.0
        assert window["used"] == 5700000000.0
        assert window["total"] == 38000000000.0
        assert window["remaining"] == 32300000000.0
        assert window["unit"] == "Credits"
        expected_ms = int(datetime.datetime(
            2027, 9, 21, 23, 59, 59, tzinfo=datetime.timezone.utc).timestamp() * 1000)
        assert window["end_time_ms"] == expected_ms
        assert parse_token_plan_quota({"object": "error", "message": "invalid key"}, "mimo") is None
        assert parse_token_plan_quota({"object": "token_plan", "quota": {"total_credits": 0}}, "mimo") is None


# ---------------- Token usage normalization ----------------

class TestTokenUsage:
    def test_normalize_openai_and_cache_variants(self):
        from core.token_usage import normalize_usage
        usage = normalize_usage({
            "prompt_tokens": 100,
            "completion_tokens": 30,
            "total_tokens": 130,
            "prompt_tokens_details": {"cached_tokens": 40},
            "completion_tokens_details": {"reasoning_tokens": 5},
        }, model="model-a")
        assert usage["prompt_tokens"] == 100
        assert usage["cached_tokens"] == 40
        assert usage["reasoning_tokens"] == 5
        assert usage["total_tokens"] == 130
        assert usage["model"] == "model-a"
        assert usage["estimated"] is False

        ds = normalize_usage({
            "prompt_tokens": 80, "completion_tokens": 20,
            "prompt_cache_hit_tokens": 30,
        })
        assert ds["cached_tokens"] == 30
        assert normalize_usage({}) is None
        assert normalize_usage(None) is None
        # 缓存命中数不能超过输入 token
        clamp = normalize_usage({"prompt_tokens": 10, "cached_tokens": 99})
        assert clamp["cached_tokens"] == 10

    def test_fill_usage_estimates_when_missing(self):
        from core.token_usage import fill_usage
        out = {}
        fill_usage(out, None, "m", "你好世界", "Hello world")
        assert out["estimated"] is True
        assert out["prompt_tokens"] > 0 and out["completion_tokens"] > 0
        assert out["total_tokens"] == out["prompt_tokens"] + out["completion_tokens"]

        out2 = {}
        fill_usage(out2, {
            "prompt_tokens": 12, "completion_tokens": 3,
            "prompt_tokens_details": {"cached_tokens": 2},
        }, "m", "x", "y")
        assert out2["estimated"] is False
        assert out2["prompt_tokens"] == 12 and out2["cached_tokens"] == 2


# ---------------- Database / BillingService ----------------

@pytest.fixture
def billing_db(tmp_path):
    from models.database import init_db, close_db
    close_db()
    init_db(tmp_path / "billing.db")
    yield tmp_path / "billing.db"
    close_db()


class TestBillingService:
    def _service(self, db, **cfg):
        from services.billing import BillingService
        now = datetime.datetime(2026, 12, 21, 12, 0)
        values = {
            "api_url": "https://api.deepseek.com/v1",
            "provider_id": "deepseek",
            "api_model": "deepseek-flash",
        }
        values.update(cfg)
        return BillingService(config_store=FakeConfig(values), clock=lambda: now)

    def _result(self, usage, **kwargs):
        return SimpleNamespace(
            usage=usage, source_lang=kwargs.get("source_lang", "en"),
            target_lang=kwargs.get("target_lang", "zh"),
            success=True, translated_text="t", engine="online")

    def test_record_result_persists_peak_cost(self, billing_db):
        from models.billing import UsageRecord
        svc = self._service(billing_db)
        usage = {
            "prompt_tokens": 1000, "completion_tokens": 500, "cached_tokens": 200,
            "total_tokens": 1500, "model": "deepseek-flash", "estimated": False,
        }
        info = svc.record_result(
            self._result(usage), at=datetime.datetime(2026, 12, 21, 10, 0))
        assert info["cost"] == pytest.approx(0.005608, abs=1e-9)
        assert info["is_peak"] is True
        assert info["pricing_known"] is True
        rec = UsageRecord.get_by_id(info["id"])
        assert rec.provider_id == "deepseek"
        assert rec.provider_name == "DeepSeek"
        assert rec.input_tokens == 1000
        assert rec.cached_tokens == 200
        assert rec.output_tokens == 500
        assert rec.is_peak is True
        assert rec.estimated is False
        assert '"known": true' in rec.pricing_snapshot

    def test_record_result_unknown_model_and_estimated_flag(self, billing_db):
        from models.billing import UsageRecord
        svc = self._service(billing_db, api_model="unknown-model")
        info = svc.record_result(
            self._result({"prompt_tokens": 10, "completion_tokens": 5,
                          "model": "unknown-model", "estimated": True}))
        assert info["pricing_known"] is False and info["cost"] == 0.0
        rec = UsageRecord.get_by_id(info["id"])
        assert rec.pricing_known is False and rec.estimated is True
        assert svc.record_result(self._result(None)) is None
        assert svc.record_result(self._result({"prompt_tokens": 0})) is None

    def test_summary_aggregates_days_models_and_ranges(self, billing_db):
        svc = self._service(billing_db)
        # 周日 20:00 低谷（DeepSeek-Flash），周一 10:00 高峰（v4-pro）
        first_time = datetime.datetime(2026, 12, 20, 20, 0)
        second_time = datetime.datetime(2026, 12, 21, 10, 0)
        svc.record_result(self._result({
            "prompt_tokens": 1000, "completion_tokens": 500, "cached_tokens": 200,
            "total_tokens": 1500, "model": "deepseek-flash",
        }), at=first_time)
        svc.config["api_model"] = "deepseek-v4-pro"
        svc.record_result(self._result({
            "prompt_tokens": 1000, "completion_tokens": 500, "cached_tokens": 0,
            "total_tokens": 1500, "model": "deepseek-v4-pro",
        }), at=second_time)
        data = svc.get_summary(7)
        assert len(data["series"]) == 7
        assert data["range"]["start_date"] == "2026-12-15"
        assert data["range"]["end_date"] == "2026-12-21"
        assert data["summary"]["total_calls"] == 2
        assert data["summary"]["total_tokens"] == 3000
        assert data["summary"]["model_count"] == 2
        assert data["summary"]["active_days"] == 2
        assert data["summary"]["total_cost"] == pytest.approx(
            0.002804 + (9.0 * 1000 + 27.0 * 500) / 1_000_000, abs=1e-9)
        assert data["models"][0]["label"] in ("deepseek-flash", "deepseek-v4-pro")
        last_day = data["series"][-1]
        assert last_day["date"] == "2026-12-21"
        assert last_day["calls"] == 1
        assert last_day["models"][0]["model"] == "deepseek-v4-pro"
        all_data = svc.get_summary(0)
        assert all_data["summary"]["total_calls"] == 2
        assert len(all_data["series"]) == 2

        # 7 天窗口外无记录
        svc._clock = lambda: datetime.datetime(2027, 1, 10, 12, 0)
        empty = svc.get_summary(7)
        assert empty["series"] == []
        assert empty["summary"]["total_calls"] == 0

    def test_summary_without_database_returns_empty(self):
        from models.database import close_db, db
        close_db()
        db.init(":memory:")
        try:
            svc = self._service(None)
            data = svc.get_summary(30)
            assert data["summary"]["total_calls"] == 0
            assert data["series"] == []
            assert svc.clear() == 0
        finally:
            close_db()

    def test_minimax_token_plan_records_credits(self, billing_db):
        from models.billing import UsageRecord
        svc = self._service(
            billing_db,
            api_url="https://api.minimax.cn",
            provider_id="minimax",
            api_model="MiniMax-M4",
            provider_plan_types={"minimax": "token_plan"},
        )
        usage = {
            "prompt_tokens": 1_000_000, "completion_tokens": 0,
            "total_tokens": 1_000_000, "model": "MiniMax-M4",
        }
        info = svc.record_result(
            self._result(usage), at=datetime.datetime(2026, 12, 21, 12, 0))
        expected_credits = 5.0 * 1000.0 / 7.0
        assert info["currency"] == "CREDITS"
        assert info["cost"] == pytest.approx(expected_credits, abs=1e-6)
        rec = UsageRecord.get_by_id(info["id"])
        assert rec.currency == "CREDITS"
        assert rec.cost == pytest.approx(expected_credits, abs=1e-6)
        snapshot = json.loads(rec.pricing_snapshot)
        assert snapshot["billing_mode"] == "token_plan"
        assert snapshot["quota_unit"] == "credits"
        assert snapshot["list_cost"] == pytest.approx(5.0)
        data = svc.get_summary(7)
        assert data["unit"] == "CNY"
        assert data["summary"]["total_cost"] == pytest.approx(5.0, abs=1e-6)
        assert data["models"][0]["currency"] == "CNY"
        assert data["models"][0]["cost"] == pytest.approx(5.0, abs=1e-6)
        assert data["series"][-1]["cost"] == pytest.approx(5.0, abs=1e-6)

    def test_minimax_token_plan_converts_legacy_cny_records(self, billing_db):
        from models.billing import UsageRecord
        svc = self._service(
            billing_db,
            api_url="https://api.minimax.cn",
            provider_id="minimax",
            api_model="MiniMax-M4",
            provider_plan_types={"minimax": "token_plan"},
        )
        UsageRecord.create(
            created_at=datetime.datetime(2026, 12, 21, 9, 0),
            provider_id="minimax", provider_name="MiniMax",
            model="MiniMax-M4", input_tokens=1_000_000, total_tokens=1_000_000,
            cost=7.0, currency="CNY", pricing_known=True, pricing_snapshot="{}",
        )
        data = svc.get_summary(7)
        assert data["unit"] == "CNY"
        assert data["summary"]["total_cost"] == pytest.approx(7.0)
        assert data["models"][0]["cost"] == pytest.approx(7.0)
        assert data["series"][-1]["cost"] == pytest.approx(7.0)

    def test_minimax_payg_keeps_cny_amounts(self, billing_db):
        svc = self._service(
            billing_db,
            api_url="https://api.minimax.cn",
            provider_id="minimax",
            api_model="MiniMax-M4",
            provider_plan_types={"minimax": "pay_as_you_go"},
        )
        info = svc.record_result(
            self._result({
                "prompt_tokens": 1_000_000, "completion_tokens": 0,
                "total_tokens": 1_000_000, "model": "MiniMax-M4",
            }),
            at=datetime.datetime(2026, 12, 21, 12, 0))
        assert info["currency"] == "CNY"
        assert info["cost"] == pytest.approx(5.0)
        data = svc.get_summary(7)
        assert data["unit"] == "CNY"
        assert data["summary"]["total_cost"] == pytest.approx(5.0)

    def test_summary_converts_token_plan_credits_to_plan_price(self, billing_db):
        svc = self._service(billing_db)
        svc.record_result(self._result({
            "prompt_tokens": 1000, "completion_tokens": 500, "cached_tokens": 200,
            "total_tokens": 1500, "model": "deepseek-flash",
        }), at=datetime.datetime(2026, 12, 21, 10, 0))
        svc.config["api_url"] = "https://api.minimax.cn"
        svc.config["provider_id"] = "minimax"
        svc.config["api_model"] = "MiniMax-M4"
        svc.config["provider_plan_types"] = {"minimax": "token_plan"}
        svc.config["provider_plan_info"] = {"minimax": {
            "plan_name": "MiniMax Token Plan",
            "price_cny": 99.0,
            "total_credits": 14000.0,
        }}
        svc.record_result(self._result({
            "prompt_tokens": 1_000_000, "completion_tokens": 0,
            "total_tokens": 1_000_000, "model": "MiniMax-M4",
        }), at=datetime.datetime(2026, 12, 21, 12, 0))
        data = svc.get_summary(7)
        expected_credits = 5.0 * 1000.0 / 7.0
        expected_minimax_cost = expected_credits / 14000.0 * 99.0
        assert data["unit"] == "CNY"
        assert "by_unit" not in data["summary"]
        assert data["summary"]["total_cost"] == pytest.approx(
            0.005608 + expected_minimax_cost, abs=1e-6)
        model_costs = {item["model"]: item["cost"] for item in data["models"]}
        assert model_costs["deepseek-flash"] == pytest.approx(0.005608, abs=1e-9)
        assert model_costs["MiniMax-M4"] == pytest.approx(expected_minimax_cost, abs=1e-6)
        assert all(item["currency"] == "CNY" for item in data["models"])
        day_models = {item["model"]: item for item in data["series"][-1]["models"]}
        assert day_models["MiniMax-M4"]["cost"] == pytest.approx(expected_minimax_cost, abs=1e-6)
        assert all(item["currency"] == "CNY" for item in data["series"][-1]["models"])

    def test_token_plan_records_keep_snapshot_pricing_after_plan_change(self, billing_db):
        from models.billing import UsageRecord
        svc = self._service(
            billing_db,
            api_url="https://api.minimax.cn",
            provider_id="minimax",
            api_model="MiniMax-M4",
            provider_plan_types={"minimax": "token_plan"},
            provider_plan_info={"minimax": {
                "plan_name": "MiniMax Token Plan",
                "price_cny": 99.0,
                "total_credits": 14000.0,
            }},
        )
        usage = {
            "prompt_tokens": 1_000_000, "completion_tokens": 0,
            "total_tokens": 1_000_000, "model": "MiniMax-M4",
        }
        first = svc.record_result(
            self._result(usage), at=datetime.datetime(2026, 12, 21, 10, 0))
        first_record = UsageRecord.get_by_id(first["id"])
        first_snapshot = json.loads(first_record.pricing_snapshot)
        expected_credits = 5.0 * 1000.0 / 7.0
        expected_first = expected_credits / 14000.0 * 99.0
        assert first_snapshot["plan_price_cny"] == 99.0
        assert first_snapshot["plan_total_credits"] == 14000.0
        assert first_snapshot["plan_cost_cny"] == pytest.approx(expected_first, abs=1e-8)

        svc.config["provider_plan_info"] = {"minimax": {
            "plan_name": "MiniMax Token Plan",
            "price_cny": 199.0,
            "total_credits": 28000.0,
        }}
        svc.record_result(
            self._result(usage), at=datetime.datetime(2026, 12, 21, 11, 0))
        expected_second = expected_credits / 28000.0 * 199.0
        data = svc.get_summary(7)
        assert data["summary"]["total_cost"] == pytest.approx(
            expected_first + expected_second, abs=1e-6)
        assert data["models"][0]["cost"] == pytest.approx(
            expected_first + expected_second, abs=1e-6)

    def test_minimax_token_plan_empty_summary_uses_cny_unit(self, billing_db):
        svc = self._service(
            billing_db,
            api_url="https://api.minimax.cn",
            provider_id="minimax",
            api_model="MiniMax-M4",
            provider_plan_types={"minimax": "token_plan"},
        )
        data = svc.get_summary(30)
        assert data["unit"] == "CNY"
        assert data["summary"]["total_cost"] == 0.0

    def test_clear_records(self, billing_db):
        svc = self._service(billing_db)
        svc.record_result(self._result({"prompt_tokens": 10, "completion_tokens": 5,
                                        "model": "deepseek-flash"}))
        assert svc.get_summary(7)["summary"]["total_calls"] == 1
        assert svc.clear() == 1
        assert svc.get_summary(7)["summary"]["total_calls"] == 0

    def test_custom_provider_records_without_pricing(self, billing_db):
        svc = self._service(billing_db, api_url="https://example.com/v1", provider_id="custom")
        info = svc.record_result(self._result({
            "prompt_tokens": 10, "completion_tokens": 5, "model": "local-model",
        }))
        assert info["provider_id"] == "custom"
        assert info["pricing_known"] is False

    def test_import_history_estimates_and_dedupe(self, billing_db):
        from models.billing import UsageRecord
        from models.history import History
        svc = self._service(billing_db)
        History.create(
            source_text="hello world", translated_text="你好世界",
            source_lang="en", target_lang="zh", engine="online",
            created_at=datetime.datetime(2026, 12, 20, 20, 0))
        History.create(
            source_text="good morning", translated_text="早上好",
            source_lang="en", target_lang="zh", engine="online",
            created_at=datetime.datetime(2026, 12, 21, 10, 0))
        History.create(
            source_text="bing text", translated_text="必应译文",
            source_lang="en", target_lang="zh", engine="bing",
            created_at=datetime.datetime(2026, 12, 21, 9, 0))
        History.create(
            source_text="   ", translated_text="invalid",
            source_lang="en", target_lang="zh", engine="online",
            created_at=datetime.datetime(2026, 12, 21, 9, 30))

        stats = svc.import_history_estimates()
        assert stats["imported"] == 2
        assert stats["total_history"] == 4
        assert stats["skipped_non_llm"] == 1
        assert stats["skipped_invalid"] == 1
        assert stats["skipped_covered"] == 0
        assert stats["unknown_pricing"] == 0
        assert stats["provider_id"] == "deepseek"
        assert stats["model"] == "deepseek-flash"

        rows = list(UsageRecord.select().order_by(UsageRecord.created_at.asc()))
        assert len(rows) == 2
        assert all(r.estimated and r.pricing_known for r in rows)
        assert all(r.model == "deepseek-flash" and r.cached_tokens == 0 for r in rows)
        assert rows[0].created_at == datetime.datetime(2026, 12, 20, 20, 0)
        assert rows[0].is_peak is False
        assert rows[1].created_at == datetime.datetime(2026, 12, 21, 10, 0)
        assert rows[1].is_peak is True
        snapshot = json.loads(rows[0].pricing_snapshot)
        assert snapshot["source"] == "history_estimate"
        assert isinstance(snapshot["history_id"], int)
        assert rows[0].source_lang == "en" and rows[0].target_lang == "zh"
        assert stats["total_tokens"] == sum(r.total_tokens for r in rows)
        assert stats["total_cost"] == pytest.approx(sum(r.cost for r in rows), abs=1e-8)

        summary = svc.get_summary(0)["summary"]
        assert summary["total_calls"] == 2
        assert summary["estimated_calls"] == 2

        again = svc.import_history_estimates()
        assert again["imported"] == 0
        assert again["skipped_existing"] == 2
        assert again["skipped_non_llm"] == 1
        assert again["skipped_invalid"] == 1

        # 清空计费记录后允许重新导入
        assert svc.clear() == 2
        reimport = svc.import_history_estimates()
        assert reimport["imported"] == 2

    def test_import_history_estimates_skips_records_covered_by_live_usage(self, billing_db):
        from models.billing import UsageRecord
        from models.history import History
        svc = self._service(billing_db)
        svc.record_result(self._result({
            "prompt_tokens": 100, "completion_tokens": 20,
            "model": "deepseek-flash", "estimated": False,
        }), at=datetime.datetime(2026, 12, 21, 10, 50, 2))
        History.create(
            source_text="covered", translated_text="已计费",
            source_lang="en", target_lang="zh", engine="online",
            created_at=datetime.datetime(2026, 12, 21, 10, 50, 0))
        History.create(
            source_text="old record", translated_text="旧记录",
            source_lang="en", target_lang="zh", engine="online",
            created_at=datetime.datetime(2026, 12, 20, 20, 0))

        stats = svc.import_history_estimates()
        assert stats["imported"] == 1
        assert stats["skipped_covered"] == 1
        assert UsageRecord.select().count() == 2
        summary = svc.get_summary(0)["summary"]
        assert summary["total_calls"] == 2
        assert summary["estimated_calls"] == 1

    def test_import_history_estimates_unknown_model(self, billing_db):
        from models.billing import UsageRecord
        from models.history import History
        svc = self._service(billing_db, api_model="no-such-model")
        History.create(
            source_text="hello", translated_text="你好",
            source_lang="en", target_lang="zh", engine="online",
            created_at=datetime.datetime(2026, 12, 20, 20, 0))
        stats = svc.import_history_estimates()
        assert stats["imported"] == 1
        assert stats["unknown_pricing"] == 1
        row = UsageRecord.select().first()
        assert row.pricing_known is False
        assert row.estimated is True
        assert row.cost == 0.0
        assert svc.get_summary(0)["summary"]["unknown_calls"] == 1

    def test_import_history_estimates_no_history(self, billing_db):
        svc = self._service(billing_db)
        stats = svc.import_history_estimates()
        assert stats["imported"] == 0
        assert stats["total_history"] == 0
        assert stats["total_cost"] == 0.0

    def test_end_to_end_translation_result_recorded(self, billing_db):
        from core.translator import TranslationResult
        from services.translation import TranslationService
        from tests.test_translation_service import FakeEngine
        svc = self._service(billing_db)
        usage = {
            "prompt_tokens": 1000, "completion_tokens": 500, "cached_tokens": 200,
            "total_tokens": 1500, "model": "deepseek-flash", "estimated": False,
        }
        result = TranslationResult(
            source_text="hello", translated_text="你好", source_lang="en",
            target_lang="zh", engine="online", success=True, usage=usage)
        pipeline = TranslationService(
            primary=FakeEngine(result=result), config_store=svc.config,
            detector=lambda t: "en", usage_sink=svc.record_result)
        out = pipeline.translate("hello")
        assert out.success is True
        summary = svc.get_summary(30)
        assert summary["summary"]["total_calls"] == 1
        assert summary["summary"]["total_tokens"] == 1500
        assert summary["summary"]["total_cost"] > 0


# ---------------- TranslationService usage hook ----------------

class TestUsageHook:
    def test_usage_sink_called_on_success_only(self):
        from core.translator import TranslationResult
        from services.translation import TranslationService
        from tests.test_translation_service import FakeConfig, FakeEngine
        seen = []
        usage = {"prompt_tokens": 5, "completion_tokens": 2, "model": "m"}
        result = TranslationResult(
            source_text="hello", translated_text="你好", source_lang="en",
            target_lang="zh", engine="online", success=True, usage=usage)
        svc = TranslationService(
            primary=FakeEngine(result=result), config_store=FakeConfig(),
            detector=lambda t: "en", usage_sink=seen.append)
        svc.translate("hello")
        assert len(seen) == 1 and seen[0].usage["model"] == "m"

        seen.clear()
        plain = TranslationResult(
            source_text="hello", translated_text="你好", source_lang="en",
            target_lang="zh", engine="online", success=True)
        svc2 = TranslationService(
            primary=FakeEngine(result=plain), config_store=FakeConfig(),
            detector=lambda t: "en", usage_sink=seen.append)
        svc2.translate("hello")
        assert seen == []

    def test_usage_hook_exception_does_not_break_translation(self):
        from core.translator import TranslationResult
        from services.translation import TranslationService
        from tests.test_translation_service import FakeConfig, FakeEngine
        result = TranslationResult(
            source_text="hello", translated_text="你好", source_lang="en",
            target_lang="zh", engine="online", success=True,
            usage={"prompt_tokens": 1, "completion_tokens": 1})
        svc = TranslationService(
            primary=FakeEngine(result=result), config_store=FakeConfig(),
            detector=lambda t: "en",
            usage_sink=lambda r: (_ for _ in ()).throw(RuntimeError("boom")))
        out = svc.translate("hello")
        assert out.success is True and out.translated_text == "你好"


# ---------------- LLMTranslator usage capture ----------------

class TestLLMUsageCapture:
    def _translator(self, mock_config):
        from core.llm_translator import LLMTranslator
        mock_config.get.side_effect = lambda key, default=None: {
            "api_url": "https://api.deepseek.com/v1",
            "api_key": "test-key",
            "api_model": "deepseek-flash",
            "use_streaming": True,
            "disable_thinking": True,
        }.get(key, default)
        return LLMTranslator()

    @patch('core.llm_translator.HTTPX_AVAILABLE', True)
    @patch('core.llm_translator.config')
    @patch('core.llm_translator.httpx.Client')
    def test_non_stream_usage_and_estimated_fallback(self, mock_client_cls, mock_config):
        translator = self._translator(mock_config)
        client = MagicMock()
        client.is_closed = False
        response = Mock()
        response.status_code = 200
        response.json.return_value = {
            "model": "deepseek-flash",
            "choices": [{"message": {"content": "你好"}}],
            "usage": {
                "prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120,
                "prompt_tokens_details": {"cached_tokens": 30},
            },
        }
        client.post.return_value = response
        mock_client_cls.return_value = client

        usage = {}
        assert translator._call_api("Hello", "en", "zh", usage_out=usage) == "你好"
        assert usage["prompt_tokens"] == 100
        assert usage["completion_tokens"] == 20
        assert usage["cached_tokens"] == 30
        assert usage["estimated"] is False
        assert usage["model"] == "deepseek-flash"

        response.json.return_value = {
            "choices": [{"message": {"content": "你好"}}],
        }
        estimated = {}
        translator._call_api("Hello", "en", "zh", usage_out=estimated)
        assert estimated["estimated"] is True
        assert estimated["prompt_tokens"] > 0 and estimated["completion_tokens"] > 0

    @patch('core.llm_translator.HTTPX_AVAILABLE', True)
    @patch('core.llm_translator.config')
    @patch('core.llm_translator.httpx.Client')
    def test_stream_requests_usage_and_reads_final_chunk(self, mock_client_cls, mock_config):
        translator = self._translator(mock_config)
        client = MagicMock()
        client.is_closed = False
        stream_response = Mock()
        stream_response.status_code = 200
        stream_response.iter_lines.return_value = iter([
            'data: {"model":"deepseek-flash","choices":[{"delta":{"content":"你"}}]}',
            'data: {"model":"deepseek-flash","choices":[{"delta":{"content":"好"}}]}',
            'data: {"model":"deepseek-flash","choices":[],"usage":'
            '{"prompt_tokens":90,"completion_tokens":10,"total_tokens":100,'
            '"prompt_cache_hit_tokens":40}}',
            'data: [DONE]',
        ])
        stream_cm = MagicMock()
        stream_cm.__enter__.return_value = stream_response
        client.stream.return_value = stream_cm
        mock_client_cls.return_value = client

        chunks = []
        usage = {}
        result = translator._call_api_stream(
            "Hello", "en", "zh", chunks.append, usage_out=usage)
        assert result == "你好"
        assert "".join(chunks) == "你好"
        assert usage["prompt_tokens"] == 90
        assert usage["completion_tokens"] == 10
        assert usage["cached_tokens"] == 40
        assert usage["estimated"] is False
        _, kwargs = client.stream.call_args
        assert kwargs["json"]["stream_options"] == {"include_usage": True}

    @patch('core.llm_translator.HTTPX_AVAILABLE', True)
    @patch('core.llm_translator.config')
    @patch('core.llm_translator.httpx.Client')
    def test_translate_result_carries_usage(self, mock_client_cls, mock_config):
        translator = self._translator(mock_config)
        client = MagicMock()
        client.is_closed = False
        response = Mock()
        response.status_code = 200
        response.json.return_value = {
            "choices": [{"message": {"content": "你好"}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 5, "total_tokens": 55},
        }
        client.post.return_value = response
        mock_client_cls.return_value = client
        result = translator.translate("Hello", "en", "zh")
        assert result.success is True
        assert result.usage["prompt_tokens"] == 50
        assert result.usage["completion_tokens"] == 5
        assert result.usage["model"] == "deepseek-flash"
        # to_dict 保持旧字段兼容
        assert "usage" not in result.to_dict()


# ---------------- API: providers / models / billing endpoints ----------------

class TestBillingApi:
    def test_get_providers_returns_catalog(self):
        api_obj = _make_api({})
        result = api_obj.get_providers()
        assert result["success"] is True
        ids = [p["id"] for p in result["providers"]]
        assert ids[:5] == ["deepseek", "minimax", "mimo", "kimi", "glm"]
        assert result["pricing_updated"] == "2026-12-21"

    @patch('httpx.Client')
    @patch('core.proxy_manager.get_proxy_url', return_value=None)
    def test_get_models_returns_live_models_pricing_and_balance(self, _proxy, mock_client_cls):
        context = MagicMock()
        client = context.__enter__.return_value
        models_resp = Mock()
        models_resp.status_code = 200
        models_resp.json.return_value = {
            "data": [{"id": "deepseek-flash"}, {"id": "deepseek-v4-pro"}, {"id": "deepseek-flash"}],
        }
        balance_resp = Mock()
        balance_resp.status_code = 200
        balance_resp.json.return_value = {
            "is_available": True,
            "balance_infos": [{"currency": "CNY", "total_balance": "15.20"}],
        }
        client.get.side_effect = [models_resp, balance_resp]
        mock_client_cls.return_value = context

        api_obj = _make_api({"api_key": "saved-key"})
        result = api_obj.get_models("https://api.deepseek.com/v1", "", "deepseek")
        assert result["success"] is True
        assert [m["id"] for m in result["models"]] == ["deepseek-flash", "deepseek-v4-pro"]
        assert result["source"] == "live"
        assert result["provider"]["id"] == "deepseek"
        billing = result["billing"]
        assert billing["provider_id"] == "deepseek"
        assert billing["models"]["deepseek-flash"]["peak"]["cache_miss"] == 2.0
        assert billing["models"]["deepseek-flash"]["off_peak"]["output"] == 4.0
        assert billing["balance"]["available"] == 15.2
        calls = client.get.call_args_list
        assert calls[0].args[0] == "https://api.deepseek.com/v1/models"
        assert calls[1].args[0] == "https://api.deepseek.com/user/balance"
        assert calls[0].kwargs["headers"]["Authorization"] == "Bearer saved-key"

    @patch('httpx.Client')
    @patch('core.proxy_manager.get_proxy_url', return_value=None)
    def test_get_models_builds_minimax_glm_urls(self, _proxy, mock_client_cls):
        context = MagicMock()
        client = context.__enter__.return_value
        ok = Mock()
        ok.status_code = 200
        ok.json.return_value = {"data": [{"id": "MiniMax-M4"}]}
        not_found = Mock()
        not_found.status_code = 404
        not_found.json.return_value = {"error": {"message": "not found"}}
        client.get.return_value = not_found
        mock_client_cls.return_value = context

        api_obj = _make_api({"api_key": "k"})
        # MiniMax：没有模型接口时回退内置目录，余额请求失败不影响模型结果
        mm = api_obj.get_models("https://api.minimax.cn", "k", "minimax")
        assert mm["success"] is True and mm["source"] == "catalog"
        assert "MiniMax-M4" in [m["id"] for m in mm["models"]]
        assert mm["warning"]
        assert client.get.call_args_list[0].args[0] == "https://api.minimax.cn/v1/models"

        client.get.reset_mock()
        ok.model_dump = None
        glm_resp = Mock()
        glm_resp.status_code = 200
        glm_resp.json.return_value = {"data": [{"id": "glm-5.3"}]}
        client.get.side_effect = [glm_resp, not_found]
        glm = api_obj.get_models("https://open.bigmodel.cn/api/paas/v4", "k", "glm")
        assert glm["success"] is True
        assert client.get.call_args_list[0].args[0] == "https://open.bigmodel.cn/api/paas/v4/models"
        assert glm["billing"]["models"]["glm-5.3"]["peak"]["cache_miss"] == 8.0

    @patch('httpx.Client')
    @patch('core.proxy_manager.get_proxy_url', return_value=None)
    def test_get_models_detects_minimax_token_plan(self, _proxy, mock_client_cls):
        context = MagicMock()
        client = context.__enter__.return_value
        not_found = Mock()
        not_found.status_code = 404
        not_found.json.return_value = {"error": {"message": "not found"}}
        quota_resp = Mock()
        quota_resp.status_code = 200
        quota_resp.json.return_value = {
            "base_resp": {"status_code": 0},
            "model_remains": [{
                "model_name": "general",
                "current_interval_used_percent": "8%",
                "current_interval_status": 1,
                "end_time": 1796731215319,
                "current_weekly_used_percent": "19%",
                "current_weekly_status": 1,
                "weekly_end_time": 1797274352477,
            }],
        }
        client.get.side_effect = [not_found, quota_resp]
        mock_client_cls.return_value = context

        api_obj = _make_api({"api_key": "saved"})
        result = api_obj.get_models("https://api.minimax.cn", "token-plan-key", "minimax")
        assert result["success"] is True
        billing = result["billing"]
        assert billing["plan_type"] == "token_plan"
        assert billing["balance"] is None
        assert billing["quota"]["plan_name"] == "MiniMax Token Plan"
        assert billing["plan_prices"] == [49.0, 119.0, 469.0, 1299.0]
        assert api_obj._config.get("provider_plan_types") == {"minimax": "token_plan"}
        assert [w["used_percent"] for w in billing["quota"]["windows"]] == [8.0, 19.0]
        urls = [call.args[0] for call in client.get.call_args_list]
        assert urls == [
            "https://api.minimax.cn/v1/models",
            "https://api.minimax.cn/backend/account/token_plan/remains_percent",
        ]

    @patch('httpx.Client')
    @patch('core.proxy_manager.get_proxy_url', return_value=None)
    def test_get_models_minimax_falls_back_to_balance(self, _proxy, mock_client_cls):
        context = MagicMock()
        client = context.__enter__.return_value
        not_found = Mock()
        not_found.status_code = 404
        not_found.json.return_value = {"error": {"message": "not found"}}
        no_plan = Mock()
        no_plan.status_code = 200
        no_plan.json.return_value = {
            "base_resp": {"status_code": 2062, "status_msg": "no active plan"},
            "model_remains": [],
        }
        balance_resp = Mock()
        balance_resp.status_code = 200
        balance_resp.json.return_value = {
            "base_resp": {"status_code": 0},
            "available_amount": 3.25,
        }
        client.get.side_effect = [not_found, no_plan, not_found, balance_resp]
        mock_client_cls.return_value = context

        api_obj = _make_api({"api_key": "saved"})
        result = api_obj.get_models("https://api.minimax.cn", "payg-key", "minimax")
        assert result["success"] is True
        billing = result["billing"]
        assert billing["plan_type"] == "pay_as_you_go"
        assert billing["quota"] is None
        assert billing["balance"]["available"] == 3.25
        assert api_obj._config.get("provider_plan_types") == {"minimax": "pay_as_you_go"}
        urls = [call.args[0] for call in client.get.call_args_list]
        assert urls[-1] == "https://api.minimax.cn/account/query_balance"
        assert urls[1:3] == [
            "https://api.minimax.cn/backend/account/token_plan/remains_percent",
            "https://api.minimax.cn/v1/token_plan/remains",
        ]

    @patch('httpx.Client')
    @patch('core.proxy_manager.get_proxy_url', return_value=None)
    def test_get_models_kimi_coding_key_uses_quota_and_catalog(self, _proxy, mock_client_cls):
        context = MagicMock()
        client = context.__enter__.return_value
        unauthorized = Mock()
        unauthorized.status_code = 401
        unauthorized.json.return_value = {"error": {"message": "invalid api key"}}
        quota_resp = Mock()
        quota_resp.status_code = 200
        quota_resp.json.return_value = {
            "usages": {
                "limit_5h": {"used_ratio": 0.2, "reset_time": "2026-10-24T11:30:21Z"},
                "limit_7d": {"used_ratio": 0.6, "reset_time": "2026-10-30T02:30:22Z"},
            },
            "user": {"membership": {"level": "plus"}},
        }
        client.get.side_effect = [unauthorized, quota_resp]
        mock_client_cls.return_value = context

        api_obj = _make_api({"api_key": "saved"})
        result = api_obj.get_models(
            "https://api.moonshot.cn/v1", "sk-kimi-abc", "kimi")
        assert result["success"] is True
        assert result["source"] == "catalog"
        assert "Kimi Token Plan" in result["warning"]
        billing = result["billing"]
        assert billing["plan_type"] == "token_plan"
        assert billing["balance"] is None
        assert billing["quota"]["plan_name"] == "Kimi Token Plan"
        assert billing["quota"]["plan_price_cny"] == 99.0
        assert api_obj._config.get("provider_plan_info")["kimi"]["price_cny"] == 99.0
        assert [w["used_percent"] for w in billing["quota"]["windows"]] == [20.0, 60.0]
        calls = client.get.call_args_list
        assert [call.args[0] for call in calls] == [
            "https://api.moonshot.cn/v1/models",
            "https://api.kimi.com/coding/v1/usages",
        ]
        quota_headers = calls[1].kwargs["headers"]
        assert quota_headers["x-api-key"] == "sk-kimi-abc"
        assert quota_headers["Authorization"] == "Bearer sk-kimi-abc"

    @patch('httpx.Client')
    @patch('core.proxy_manager.get_proxy_url', return_value=None)
    def test_get_models_kimi_payg_falls_back_to_balance(self, _proxy, mock_client_cls):
        context = MagicMock()
        client = context.__enter__.return_value
        not_found = Mock()
        not_found.status_code = 404
        not_found.json.return_value = {"error": {"message": "not found"}}
        unauthorized = Mock()
        unauthorized.status_code = 401
        unauthorized.json.return_value = {"error": {"message": "unauthorized"}}
        balance_resp = Mock()
        balance_resp.status_code = 200
        balance_resp.json.return_value = {
            "code": 0, "status": True,
            "data": {"available_balance": 8.8, "cash_balance": 8.8},
        }
        client.get.side_effect = [not_found, unauthorized, balance_resp]
        mock_client_cls.return_value = context

        api_obj = _make_api({"api_key": "saved"})
        result = api_obj.get_models(
            "https://api.moonshot.cn/v1", "sk-payg", "kimi")
        assert result["success"] is True
        billing = result["billing"]
        assert billing["plan_type"] == "pay_as_you_go"
        assert billing["quota"] is None
        assert billing["balance"]["available"] == 8.8
        urls = [call.args[0] for call in client.get.call_args_list]
        assert urls == [
            "https://api.moonshot.cn/v1/models",
            "https://api.kimi.com/coding/v1/usages",
            "https://api.moonshot.cn/v1/users/me/balance",
        ]

    @patch('httpx.Client')
    @patch('core.proxy_manager.get_proxy_url', return_value=None)
    def test_get_models_glm_coding_plan_detected(self, _proxy, mock_client_cls):
        context = MagicMock()
        client = context.__enter__.return_value
        models_resp = Mock()
        models_resp.status_code = 200
        models_resp.json.return_value = {"data": [{"id": "glm-5.3"}]}
        quota_resp = Mock()
        quota_resp.status_code = 200
        quota_resp.json.return_value = {
            "code": 200, "msg": "Operation successful", "success": True,
            "data": {
                "level": "pro",
                "limits": [
                    {"type": "TOKENS_LIMIT", "unit": 3, "number": 5,
                     "percentage": 16, "nextResetTime": 1770648402389},
                    {"type": "TOKENS_LIMIT", "unit": 6, "number": 1,
                     "percentage": 48, "nextResetTime": 1772272043542},
                ],
            },
        }
        client.get.side_effect = [models_resp, quota_resp]
        mock_client_cls.return_value = context

        api_obj = _make_api({"api_key": "saved"})
        result = api_obj.get_models(
            "https://open.bigmodel.cn/api/paas/v4", "id.secret", "glm")
        assert result["success"] is True
        billing = result["billing"]
        assert billing["plan_type"] == "token_plan"
        assert billing["quota"]["plan_name"] == "GLM Token Plan"
        assert billing["quota"]["plan_tier"] == "pro"
        assert billing["quota"]["plan_price_cny"] == 538.0
        assert [w["used_percent"] for w in billing["quota"]["windows"]] == [16.0, 48.0]
        calls = client.get.call_args_list
        assert [call.args[0] for call in calls] == [
            "https://open.bigmodel.cn/api/paas/v4/models",
            "https://open.bigmodel.cn/api/monitor/usage/quota/limit",
        ]
        assert calls[1].kwargs["headers"]["Authorization"] == "id.secret"

    @patch('httpx.Client')
    @patch('core.proxy_manager.get_proxy_url', return_value=None)
    def test_get_models_glm_payg_falls_back_to_balance(self, _proxy, mock_client_cls):
        context = MagicMock()
        client = context.__enter__.return_value
        models_resp = Mock()
        models_resp.status_code = 200
        models_resp.json.return_value = {"data": [{"id": "glm-5.3"}]}
        quota_err = Mock()
        quota_err.status_code = 200
        quota_err.json.return_value = {"code": 1000, "msg": "身份验证失败", "success": False}
        balance_resp = Mock()
        balance_resp.status_code = 200
        balance_resp.json.return_value = {
            "code": 200, "success": True,
            "data": {"availableBalance": 9.9, "rechargeAmount": 9.9},
        }
        client.get.side_effect = [models_resp, quota_err, quota_err, balance_resp]
        mock_client_cls.return_value = context

        api_obj = _make_api({"api_key": "saved"})
        result = api_obj.get_models(
            "https://open.bigmodel.cn/api/paas/v4", "sk-standard", "glm")
        assert result["success"] is True
        billing = result["billing"]
        assert billing["plan_type"] == "pay_as_you_go"
        assert billing["quota"] is None
        assert billing["balance"]["available"] == 9.9
        urls = [call.args[0] for call in client.get.call_args_list]
        assert urls == [
            "https://open.bigmodel.cn/api/paas/v4/models",
            "https://open.bigmodel.cn/api/monitor/usage/quota/limit",
            "https://open.bigmodel.cn/api/monitor/usage/quota/limit",
            "https://open.bigmodel.cn/api/biz/account/query-customer-account-report",
        ]

    @patch('httpx.Client')
    @patch('core.proxy_manager.get_proxy_url', return_value=None)
    def test_get_models_mimo_token_plan_detected(self, _proxy, mock_client_cls):
        context = MagicMock()
        client = context.__enter__.return_value
        not_found = Mock()
        not_found.status_code = 404
        not_found.json.return_value = {"error": {"message": "not found"}}
        quota_resp = Mock()
        quota_resp.status_code = 200
        quota_resp.json.return_value = {
            "object": "token_plan",
            "plan_code": "lite",
            "period": {"start_at": "2026-09-21 23:59:59", "end_at": "2027-09-21 23:59:59"},
            "quota": {
                "total_credits": 4100000000,
                "used_credits": 1400000000,
                "remaining_credits": 2700000000,
            },
            "auto_renew": True,
        }
        client.get.side_effect = [not_found, quota_resp]
        mock_client_cls.return_value = context

        api_obj = _make_api({"api_key": "saved"})
        result = api_obj.get_models(
            "https://token-plan-cn.xiaomimimo.com/v1", "tp-abc", "mimo")
        assert result["success"] is True
        assert result["source"] == "catalog"
        billing = result["billing"]
        assert billing["plan_type"] == "token_plan"
        assert billing["quota"]["plan_name"] == "MiMo Token Plan"
        assert billing["quota"]["plan_tier"] == "lite"
        assert billing["quota"]["plan_price_cny"] == 39.0
        assert billing["quota"]["plan_total_credits"] == 4100000000.0
        window = billing["quota"]["windows"][0]
        assert window["used_percent"] == 34.15
        assert window["total"] == 4100000000.0
        assert window["unit"] == "Credits"
        calls = client.get.call_args_list
        assert [call.args[0] for call in calls] == [
            "https://token-plan-cn.xiaomimimo.com/v1/models",
            "https://token-plan-cn.xiaomimimo.com/v1/platform/token_plan",
        ]
        quota_headers = calls[1].kwargs["headers"]
        assert quota_headers["api-key"] == "tp-abc"
        assert quota_headers["Authorization"] == "Bearer tp-abc"

    @patch('httpx.Client')
    @patch('core.proxy_manager.get_proxy_url', return_value=None)
    def test_get_models_mimo_payg_uses_balance(self, _proxy, mock_client_cls):
        context = MagicMock()
        client = context.__enter__.return_value
        not_found = Mock()
        not_found.status_code = 404
        not_found.json.return_value = {"error": {"message": "not found"}}
        balance_resp = Mock()
        balance_resp.status_code = 200
        balance_resp.json.return_value = {
            "object": "balance", "is_available": True,
            "balance_infos": [{
                "currency": "CNY", "cash_balance": "100.50", "gift_balance": "20.00",
                "frozen_balance": "0.00", "credit_available": "380.00",
                "total_available": "500.50",
            }],
        }
        client.get.side_effect = [not_found, balance_resp]
        mock_client_cls.return_value = context

        api_obj = _make_api({"api_key": "saved"})
        result = api_obj.get_models(
            "https://api.xiaomimimo.com/v1", "sk-abc", "mimo")
        assert result["success"] is True
        billing = result["billing"]
        assert billing["plan_type"] == "pay_as_you_go"
        assert billing["quota"] is None
        assert billing["balance"]["available"] == 500.5
        assert [call.args[0] for call in client.get.call_args_list] == [
            "https://api.xiaomimimo.com/v1/models",
            "https://api.xiaomimimo.com/v1/platform/balance",
        ]

    @patch('httpx.Client')
    @patch('core.proxy_manager.get_proxy_url', return_value=None)
    def test_get_models_401_returns_error_without_catalog_fallback(self, _proxy, mock_client_cls):
        context = MagicMock()
        client = context.__enter__.return_value
        err = Mock()
        err.status_code = 401
        err.json.return_value = {"error": {"message": "invalid api key"}}
        client.get.return_value = err
        mock_client_cls.return_value = context
        api_obj = _make_api({"api_key": "k"})
        result = api_obj.get_models("https://api.deepseek.com/v1", "k", "deepseek")
        assert result["success"] is False
        assert "error" in result

    def test_save_provider_plan_price_merges_into_quota(self):
        quota_resp = Mock()
        quota_resp.status_code = 200
        quota_resp.json.return_value = {
            "base_resp": {"status_code": 0},
            "model_remains": [{
                "model_name": "general",
                "current_interval_used_percent": "8%",
                "current_interval_status": 1,
            }],
        }
        client = MagicMock()
        client.get.return_value = quota_resp
        api_obj = _make_api({"api_key": "saved"})
        saved = api_obj.save_provider_plan_price("minimax", 99)
        assert saved["success"] is True and saved["price_cny"] == 99.0
        assert api_obj._config.get("provider_plan_info")["minimax"]["price_cny"] == 99.0
        assert api_obj._config.get("provider_plan_info")["minimax"]["price_source"] == "manual"
        quota = api_obj._query_token_plan_quota(
            client, "minimax", "https://api.minimax.cn", "token-plan-key")
        assert quota["plan_price_cny"] == 99.0
        assert quota["price_source"] == "manual"
        assert api_obj.save_provider_plan_price("minimax", 0)["success"] is False

    def test_auto_plan_pricing_beats_saved_manual_overrides(self):
        quota_resp = Mock()
        quota_resp.status_code = 200
        quota_resp.json.return_value = {
            "current_subscribe_title": "MiniMax Token Plan 99元档",
            "model_remains": [{
                "model_name": "general",
                "current_interval_total_count": 1000,
                "current_interval_usage_count": 250,
                "current_weekly_total_count": 10000,
                "current_weekly_remaining_count": 8000,
            }],
        }
        client = MagicMock()
        client.get.return_value = quota_resp
        api_obj = _make_api({"api_key": "saved"})
        api_obj.save_provider_plan_price("minimax", 49)
        api_obj.save_provider_plan_total_credits("minimax", 5000)
        quota = api_obj._query_token_plan_quota(
            client, "minimax", "https://api.minimax.cn", "token-plan-key")
        assert quota["plan_price_cny"] == 99.0
        assert quota["price_source"] == "auto"
        assert quota["plan_total_credits"] == 10000.0
        assert quota["total_source"] == "auto"

    def test_save_total_credits_price_options_and_reset_pricing(self):
        quota_resp = Mock()
        quota_resp.status_code = 200
        quota_resp.json.return_value = {
            "base_resp": {"status_code": 0},
            "model_remains": [{
                "model_name": "general",
                "current_interval_used_percent": "8%",
                "current_interval_status": 1,
            }],
        }
        client = MagicMock()
        client.get.return_value = quota_resp
        api_obj = _make_api({"api_key": "saved"})
        assert api_obj.save_provider_plan_total_credits("minimax", 14000)["success"] is True
        assert api_obj.save_provider_plan_total_credits("minimax", 0)["success"] is False
        assert api_obj.save_provider_plan_price("minimax", 99)["success"] is True
        quota = api_obj._query_token_plan_quota(
            client, "minimax", "https://api.minimax.cn", "token-plan-key")
        assert quota["plan_price_cny"] == 99.0
        assert quota["plan_total_credits"] == 14000.0
        assert quota["total_source"] == "manual"

        saved = api_obj.save_provider_plan_price_options("minimax", [59, 139, 59])
        assert saved["success"] is True
        assert saved["plan_prices"] == [59.0, 139.0]
        billing = api_obj._build_billing_info("minimax")
        assert billing["plan_prices"] == [59.0, 139.0]
        assert api_obj.save_provider_plan_price_options("minimax", [-1])["success"] is False

        reset = api_obj.reset_provider_plan_pricing("minimax")
        assert reset["success"] is True
        info = api_obj._config.get("provider_plan_info").get("minimax", {})
        assert "price_cny" not in info and "total_credits" not in info
        assert api_obj._build_billing_info("minimax")["plan_prices"] == [59.0, 139.0]
        restored = api_obj.save_provider_plan_price_options("minimax", [])
        assert restored["success"] is True
        assert restored["plan_prices"] == [49.0, 119.0, 469.0, 1299.0]

    @patch('httpx.Client')
    @patch('core.proxy_manager.get_proxy_url', return_value=None)
    def test_ensure_active_provider_plan_detects_minimax_token_plan(self, _proxy, mock_client_cls):
        context = MagicMock()
        client = context.__enter__.return_value
        quota_resp = Mock()
        quota_resp.status_code = 200
        quota_resp.json.return_value = {
            "base_resp": {"status_code": 0},
            "model_remains": [{
                "model_name": "general",
                "current_interval_used_percent": 8,
                "current_interval_status": 1,
            }],
        }
        client.get.return_value = quota_resp
        mock_client_cls.return_value = context
        api_obj = _make_api({
            "api_url": "https://api.minimax.cn",
            "provider_id": "minimax",
            "api_key": "token-plan-key",
        })
        api_obj._ensure_active_provider_plan()
        assert api_obj._config.get("provider_plan_types") == {"minimax": "token_plan"}

    @patch('httpx.Client')
    @patch('core.proxy_manager.get_proxy_url', return_value=None)
    def test_ensure_active_provider_plan_detects_minimax_payg(self, _proxy, mock_client_cls):
        context = MagicMock()
        client = context.__enter__.return_value
        no_plan = Mock()
        no_plan.status_code = 200
        no_plan.json.return_value = {
            "base_resp": {"status_code": 2062, "status_msg": "no active plan"},
            "model_remains": [],
        }
        not_found = Mock()
        not_found.status_code = 404
        not_found.json.return_value = {"error": {"message": "not found"}}
        balance_resp = Mock()
        balance_resp.status_code = 200
        balance_resp.json.return_value = {
            "base_resp": {"status_code": 0}, "available_amount": 3.25,
        }
        client.get.side_effect = [no_plan, not_found, balance_resp]
        mock_client_cls.return_value = context
        api_obj = _make_api({
            "api_url": "https://api.minimax.cn",
            "provider_id": "minimax",
            "api_key": "payg-key",
        })
        api_obj._ensure_active_provider_plan()
        assert api_obj._config.get("provider_plan_types") == {"minimax": "pay_as_you_go"}

    def test_billing_summary_and_clear_api(self, billing_db):
        from services.billing import BillingService
        api_obj = _make_api({"api_url": "https://api.deepseek.com/v1",
                             "provider_id": "deepseek", "api_model": "deepseek-flash"})
        api_obj._billing_service = BillingService(config_store=api_obj._config)
        result = api_obj.get_billing_summary(30)
        assert result["success"] is True
        assert result["summary"]["total_calls"] == 0
        assert result["series"] == []
        cleared = api_obj.clear_billing_records()
        assert cleared["success"] is True

    def test_import_history_estimates_api(self, billing_db):
        from models.history import History
        from services.billing import BillingService
        History.create(
            source_text="hello", translated_text="你好",
            source_lang="en", target_lang="zh", engine="online",
            created_at=datetime.datetime(2026, 12, 20, 20, 0))
        api_obj = _make_api({"api_url": "https://api.deepseek.com/v1",
                             "provider_id": "deepseek", "api_model": "deepseek-flash"})
        api_obj._billing_service = BillingService(config_store=api_obj._config)
        result = api_obj.import_history_estimates()
        assert result["success"] is True
        assert result["imported"] == 1
        assert result["model"] == "deepseek-flash"
        assert api_obj.get_billing_summary(0)["summary"]["total_calls"] == 1


# ---------------- Config / backup compatibility ----------------

class TestProviderConfig:
    def test_provider_id_validation_and_default(self):
        from app.config import DEFAULT_CONFIG, validate_settings_updates
        from core.backup_validation import validate_config
        assert DEFAULT_CONFIG["provider_id"] == "deepseek"
        valid, errors = validate_settings_updates({"provider_id": "kimi"})
        assert valid == {"provider_id": "kimi"} and errors == {}
        valid, errors = validate_settings_updates({"provider_id": "bad"})
        assert "provider_id" not in valid and "provider_id" in errors
        sanitized, warnings = validate_config({"provider_id": "glm"})
        assert sanitized == {"provider_id": "glm"} and warnings == []
        with pytest.raises(Exception):
            validate_config({"provider_id": "bad"})

    def test_default_config_file_has_provider_id(self):
        import json
        data = json.loads((ROOT / "resources" / "default_config.json").read_text(encoding="utf-8"))
        assert data["provider_id"] == "deepseek"

    def test_backup_allows_usage_record_table(self):
        from core.backup_validation import ALLOWED_TABLES
        assert "usage_record" in ALLOWED_TABLES


# ---------------- Frontend static contracts ----------------

class TestBillingFrontend:
    def test_index_has_billing_nav_page_and_default_bar_chart(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        assert 'data-page="billing"' in html
        assert 'id="billing-page"' in html
        assert 'id="provider-config-list"' in html
        assert 'id="provider-editor"' in html
        assert 'id="add-provider-btn"' in html
        assert 'id="model-pricing-card"' in html
        for chart in ("bar", "line", "table"):
            assert f'data-chart="{chart}"' in html
        bar_btn = html.split('data-chart="bar"')[0].split("<button")[-1]
        assert "active" in bar_btn
        assert 'id="billing-legend"' in html
        assert 'id="billing-table-body"' in html
        assert 'id="billing-import"' in html
        assert 'href="styles/billing.css' in html

    def test_billing_script_and_styles_cover_required_features(self):
        js = (ROOT / "web" / "scripts" / "billing.js").read_text(encoding="utf-8")
        for token in ("renderBarChart", "renderLineChart", "renderTable", "renderLegend",
                      "billing-range", "buildSeriesMeta", "get_billing_summary",
                      "clear_billing_records", "import_history_estimates",
                      "billing-tooltip"):
            assert token in js
        assert "billing-point billing-fill-${idx}" in js
        assert "billing-point-first" not in js
        assert "r: 5" in js
        assert "pickAxisLabelIndices(n, band)" in js
        assert "last - indices[indices.length - 1] < minGap" in js
        css = (ROOT / "web" / "styles" / "billing.css").read_text(encoding="utf-8")
        assert ".billing-legend" in css and ".billing-tooltip" in css
        tokens = (ROOT / "web" / "styles" / "tokens.css").read_text(encoding="utf-8")
        for idx in range(1, 9):
            assert f"--chart-{idx}" in tokens

    def test_settings_script_wires_providers_and_pricing(self):
        js = (ROOT / "web" / "scripts" / "settings.js").read_text(encoding="utf-8")
        for token in ("get_providers", "provider_id", "get_models", "renderModelPricing",
                      "save_provider_config", "refreshTranslateModelPicker", "providerBalanceBadge"):
            assert token in js
        app = (ROOT / "web" / "scripts" / "app.js").read_text(encoding="utf-8")
        assert "'billing'" in app and "loadBilling" in app and "initBilling" in app
        constants = (ROOT / "web" / "scripts" / "constants.js").read_text(encoding="utf-8")
        assert "billing:" in constants
