"""
Qingxin Translator - Billing Service (services layer)

在翻译成功后记录 usage、按内置价格与峰谷时段实时计算费用，并按天/模型聚合给计费页。
"""

import datetime
import json
from collections import Counter
from typing import Optional

from core.logger import log
from core.provider_catalog import (
    CN_TZ, compute_cost, credits_to_directory_cost, detect_provider,
    directory_cost_to_credits, get_provider_meta, lookup_model_pricing, provider_name,
)
from core.token_usage import estimate_usage
from models.billing import UsageRecord
from models.database import get_db


def _round_money(value: float) -> float:
    return round(float(value or 0.0), 8)


class BillingService:
    def __init__(self, config_store=None, clock=None):
        self._config = config_store
        self._clock = clock

    @property
    def config(self):
        if self._config is None:
            from app.config import config as global_config
            self._config = global_config
        return self._config

    def _now(self) -> datetime.datetime:
        """统一使用北京时间（naive），保证峰谷判断与按日聚合不受系统时区影响。"""
        if self._clock is not None:
            try:
                value = self._clock()
                if isinstance(value, datetime.datetime):
                    if value.tzinfo is not None:
                        value = value.astimezone(CN_TZ).replace(tzinfo=None)
                    return value
            except Exception:
                pass
        return datetime.datetime.now(CN_TZ).replace(tzinfo=None)

    def _cfg_get(self, key: str, default=""):
        try:
            return self.config.get(key, default)
        except Exception:
            return default

    def _provider_plan_type(self, provider_id: str) -> str:
        plans = self._cfg_get("provider_plan_types", {})
        if isinstance(plans, dict):
            value = str(plans.get(provider_id, "") or "").strip().lower()
            if value in ("token_plan", "pay_as_you_go"):
                return value
        return ""

    def _is_token_plan_mode(self, provider_id: str) -> bool:
        return self._provider_plan_type(provider_id) == "token_plan"

    def _provider_plan_info(self, provider_id: str) -> dict:
        infos = self._cfg_get("provider_plan_info", {})
        if isinstance(infos, dict):
            info = infos.get(provider_id)
            if isinstance(info, dict):
                return info
        return {}

    @staticmethod
    def _positive_float(value) -> float:
        try:
            number = float(value or 0.0)
        except (TypeError, ValueError):
            return 0.0
        return number if number > 0 else 0.0

    def _token_plan_cost_cny_from_info(self, info: dict, credits: float) -> float:
        if not isinstance(info, dict):
            info = {}
        price = self._positive_float(info.get("price_cny") or info.get("plan_price_cny"))
        total = self._positive_float(info.get("total_credits") or info.get("plan_total_credits"))
        if price > 0 and total > 0:
            return _round_money(float(credits or 0.0) / total * price)
        return credits_to_directory_cost(credits)

    def _token_plan_cost_cny(self, provider_id: str, credits: float) -> float:
        return self._token_plan_cost_cny_from_info(
            self._provider_plan_info(provider_id), credits)

    def _token_plan_snapshot(self, provider_id: str, credits: float) -> dict:
        info = self._provider_plan_info(provider_id)
        price = self._positive_float(info.get("price_cny") or info.get("plan_price_cny"))
        total = self._positive_float(info.get("total_credits") or info.get("plan_total_credits"))
        if price <= 0 or total <= 0:
            return {}
        return {
            "plan_price_cny": price,
            "plan_total_credits": total,
            "plan_cost_cny": self._token_plan_cost_cny_from_info(info, credits),
        }

    def _row_cost_cny(self, provider_id: str, currency: str, cost: float,
                      snapshot: dict) -> float:
        snapshot = snapshot if isinstance(snapshot, dict) else {}
        is_token_plan = (
            snapshot.get("billing_mode") == "token_plan"
            or currency == "CREDITS"
            or self._is_token_plan_mode(provider_id)
        )
        if not is_token_plan:
            return _round_money(cost)
        stored = self._positive_float(snapshot.get("plan_cost_cny"))
        if stored > 0 or snapshot.get("plan_cost_cny") == 0:
            try:
                return _round_money(float(snapshot["plan_cost_cny"]))
            except (TypeError, ValueError):
                pass
        if currency == "CREDITS":
            credits = cost
        elif currency == "CNY":
            credits = directory_cost_to_credits(cost)
        else:
            credits = cost
        snap_price = self._positive_float(snapshot.get("plan_price_cny"))
        snap_total = self._positive_float(snapshot.get("plan_total_credits"))
        if snap_price > 0 and snap_total > 0:
            return _round_money(float(credits or 0.0) / snap_total * snap_price)
        return self._token_plan_cost_cny(provider_id, credits)

    def _cost_fields(self, provider_id: str, computed: dict) -> tuple:
        cost = float(computed.get("cost", 0.0) or 0.0)
        currency = str(computed.get("currency", "CNY") or "CNY").upper()
        if self._is_token_plan_mode(provider_id):
            return directory_cost_to_credits(cost), "CREDITS", "token_plan"
        return cost, currency, "pay_as_you_go"

    def record_result(self, result, at: Optional[datetime.datetime] = None):
        """TranslationService usage_sink：记录一次成功翻译的用量与费用。"""
        usage = getattr(result, "usage", None)
        if not isinstance(usage, dict):
            return None
        prompt_tokens = int(usage.get("prompt_tokens", 0) or 0)
        completion_tokens = int(usage.get("completion_tokens", 0) or 0)
        total_tokens = int(usage.get("total_tokens", 0) or 0)
        if prompt_tokens <= 0 and completion_tokens <= 0 and total_tokens <= 0:
            return None

        api_url = str(self._cfg_get("api_url", "") or "")
        provider_id = detect_provider(api_url, self._cfg_get("provider_id", ""))
        model = str(usage.get("model") or self._cfg_get("api_model", "") or "").strip()
        at = at or self._now()
        computed = compute_cost(provider_id, model, usage, at=at)
        record_cost, record_currency, billing_mode = self._cost_fields(provider_id, computed)
        snapshot = {
            "known": computed["known"],
            "is_peak": computed["is_peak"],
            "rates": computed["rates"],
            "pricing": computed.get("pricing"),
            "model": computed.get("model") or model,
        }
        if billing_mode == "token_plan":
            snapshot.update({
                "billing_mode": "token_plan",
                "quota_unit": "credits",
                "list_cost": computed["cost"],
                "list_currency": computed.get("currency", "CNY"),
            })
            snapshot.update(self._token_plan_snapshot(provider_id, record_cost))
        try:
            record = UsageRecord.create(
                created_at=at,
                provider_id=provider_id,
                provider_name=provider_name(provider_id),
                model=model,
                source_lang=str(getattr(result, "source_lang", "") or ""),
                target_lang=str(getattr(result, "target_lang", "") or ""),
                input_tokens=prompt_tokens,
                cached_tokens=int(usage.get("cached_tokens", 0) or 0),
                output_tokens=completion_tokens,
                total_tokens=total_tokens or (prompt_tokens + completion_tokens),
                cost=record_cost,
                currency=record_currency,
                is_peak=bool(computed["is_peak"]),
                pricing_known=bool(computed["known"]),
                estimated=bool(usage.get("estimated")),
                pricing_snapshot=json.dumps(snapshot, ensure_ascii=False),
            )
            return {
                "id": record.id,
                "provider_id": provider_id,
                "model": model,
                "cost": record_cost,
                "currency": record_currency,
                "is_peak": computed["is_peak"],
                "pricing_known": computed["known"],
            }
        except Exception as e:
            log.debug(f"Record usage failed: {e}")
            return None

    @staticmethod
    def _normalize_cn_time(value):
        if not isinstance(value, datetime.datetime):
            return None
        if value.tzinfo is not None:
            value = value.astimezone(CN_TZ).replace(tzinfo=None)
        return value

    @staticmethod
    def _parse_snapshot(raw) -> dict:
        try:
            data = json.loads(raw or "{}")
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}

    def import_history_estimates(self) -> dict:
        """把旧版翻译历史按字符估算为 token 用量，并按当前供应商/模型价格回算费用。

        导入记录写入 usage_record，estimated=True 并在 pricing_snapshot 中标记
        source=history_estimate / history_id，用于提示估算来源和重复导入去重。
        """
        from models.history import History

        provider_id = detect_provider(
            str(self._cfg_get("api_url", "") or ""),
            self._cfg_get("provider_id", ""),
        )
        model = str(self._cfg_get("api_model", "") or "").strip()
        provider = provider_name(provider_id)

        stats = {
            "imported": 0,
            "total_history": 0,
            "skipped_existing": 0,
            "skipped_non_llm": 0,
            "skipped_invalid": 0,
            "skipped_covered": 0,
            "unknown_pricing": 0,
            "total_tokens": 0,
            "total_cost": 0.0,
            "provider_id": provider_id,
            "provider_name": provider,
            "model": model,
        }
        if not History.table_exists() or not UsageRecord.table_exists():
            return stats

        imported_ids = set()
        covered_since = None
        for row in UsageRecord.select(UsageRecord.created_at, UsageRecord.pricing_snapshot):
            snapshot = self._parse_snapshot(row.pricing_snapshot)
            if snapshot.get("source") == "history_estimate":
                history_id = snapshot.get("history_id")
                if history_id is not None:
                    try:
                        imported_ids.add(int(history_id))
                    except (TypeError, ValueError):
                        pass
                continue
            ts = self._normalize_cn_time(row.created_at)
            if ts is not None and (covered_since is None or ts < covered_since):
                covered_since = ts

        records = list(History.select().order_by(History.created_at.asc()))
        stats["total_history"] = len(records)
        imported = 0
        total_tokens = 0
        total_cost = 0.0
        unknown_pricing = 0
        with get_db().atomic():
            for record in records:
                if record.id in imported_ids:
                    stats["skipped_existing"] += 1
                    continue
                if str(record.engine or "").strip().lower() == "bing":
                    stats["skipped_non_llm"] += 1
                    continue
                source = record.source_text or ""
                translated = record.translated_text or ""
                if not source.strip() or not translated.strip():
                    stats["skipped_invalid"] += 1
                    continue
                at = self._normalize_cn_time(record.created_at)
                if at is None:
                    stats["skipped_invalid"] += 1
                    continue
                # 0.4.0 起的新翻译已有真实/实时估算计费记录，避免回溯时重复计入。
                if covered_since is not None and at >= covered_since - datetime.timedelta(seconds=5):
                    stats["skipped_covered"] += 1
                    continue
                usage = estimate_usage(source, translated, model=model)
                computed = compute_cost(provider_id, model, usage, at=at)
                record_cost, record_currency, billing_mode = self._cost_fields(
                    provider_id, computed)
                snapshot = {
                    "known": computed["known"],
                    "is_peak": computed["is_peak"],
                    "rates": computed["rates"],
                    "pricing": computed.get("pricing"),
                    "model": computed.get("model") or model,
                    "source": "history_estimate",
                    "history_id": int(record.id),
                }
                if billing_mode == "token_plan":
                    snapshot.update({
                        "billing_mode": "token_plan",
                        "quota_unit": "credits",
                        "list_cost": computed["cost"],
                        "list_currency": computed.get("currency", "CNY"),
                    })
                    snapshot.update(self._token_plan_snapshot(provider_id, record_cost))
                UsageRecord.create(
                    created_at=at,
                    provider_id=provider_id,
                    provider_name=provider,
                    model=model,
                    source_lang=str(record.source_lang or ""),
                    target_lang=str(record.target_lang or ""),
                    input_tokens=int(usage["prompt_tokens"]),
                    cached_tokens=0,
                    output_tokens=int(usage["completion_tokens"]),
                    total_tokens=int(usage["total_tokens"]),
                    cost=record_cost,
                    currency=record_currency,
                    is_peak=bool(computed["is_peak"]),
                    pricing_known=bool(computed["known"]),
                    estimated=True,
                    pricing_snapshot=json.dumps(snapshot, ensure_ascii=False),
                )
                imported += 1
                total_tokens += int(usage["total_tokens"])
                total_cost += float(record_cost)
                if not computed["known"]:
                    unknown_pricing += 1

        stats["imported"] = imported
        stats["total_tokens"] = total_tokens
        stats["total_cost"] = _round_money(total_cost)
        stats["unknown_pricing"] = unknown_pricing
        return stats

    def clear(self) -> int:
        try:
            if not UsageRecord.table_exists():
                return 0
            return int(UsageRecord.delete().execute())
        except Exception as e:
            log.debug(f"Clear billing records failed: {e}")
            return 0

    def get_summary(self, days: int = 30) -> dict:
        """返回指定时间范围（7/30/0=全部）的汇总、按日模型序列与模型列表。"""
        try:
            days_int = int(days)
        except (TypeError, ValueError):
            days_int = 30
        if days_int <= 0:
            days_int = 0
        else:
            days_int = min(days_int, 3650)

        now = self._now()
        today = now.date()
        params = []
        sql = (
            "SELECT substr(created_at, 1, 10) AS day, provider_id, provider_name, model, "
            "UPPER(COALESCE(currency, 'CNY')) AS currency, "
            "input_tokens, cached_tokens, output_tokens, total_tokens, cost, "
            "pricing_known, estimated, pricing_snapshot "
            "FROM usage_record "
        )
        start_date = None
        if days_int > 0:
            start_date = today - datetime.timedelta(days=days_int - 1)
            sql += "WHERE created_at >= ? "
            params.append(start_date.isoformat() + " 00:00:00")
        sql += "ORDER BY created_at ASC, provider_id ASC, model ASC"

        rows = []
        try:
            db = get_db()
            cursor = db.execute_sql(sql, tuple(params))
            columns = [col[0] for col in cursor.description]
            rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
        except Exception as e:
            log.debug(f"Billing summary query failed: {e}")
            rows = []

        result = self._empty_summary(days_int, now)
        if not rows:
            return result

        model_map = {}
        day_map = {}
        for row in rows:
            day = str(row.get("day") or "")
            if not day:
                continue
            provider_id = str(row.get("provider_id") or "custom")
            model = str(row.get("model") or "")
            provider = str(row.get("provider_name") or provider_name(provider_id))
            currency = str(row.get("currency") or "CNY").upper()
            snapshot = self._parse_snapshot(row.get("pricing_snapshot"))
            row_cost = self._row_cost_cny(
                provider_id, currency, float(row.get("cost") or 0.0), snapshot)
            currency = "CNY"
            key = f"{provider_id}::{model or 'unknown'}"
            metrics = {
                "calls": 1,
                "input_tokens": int(row.get("input_tokens") or 0),
                "cached_tokens": int(row.get("cached_tokens") or 0),
                "output_tokens": int(row.get("output_tokens") or 0),
                "total_tokens": int(row.get("total_tokens") or 0),
                "cost": row_cost,
                "unknown_calls": 0 if int(row.get("pricing_known") or 0) else 1,
                "estimated_calls": 1 if int(row.get("estimated") or 0) else 0,
            }
            day_bucket = day_map.setdefault(day, {})
            day_entry = day_bucket.setdefault(key, {
                "model_key": key,
                "model": model,
                "provider_id": provider_id,
                "provider_name": provider,
                "currency": currency,
                "calls": 0,
                "input_tokens": 0,
                "cached_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "cost": 0.0,
                "unknown_calls": 0,
                "estimated_calls": 0,
            })
            for field, value in metrics.items():
                day_entry[field] += value
            agg = model_map.setdefault(key, {
                "model_key": key,
                "model": model,
                "provider_id": provider_id,
                "provider_name": provider,
                "currency": currency,
                "calls": 0,
                "input_tokens": 0,
                "cached_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "cost": 0.0,
                "unknown_calls": 0,
                "estimated_calls": 0,
            })
            for field, value in metrics.items():
                agg[field] += value

        if days_int > 0:
            range_start = start_date
            range_end = today
        else:
            recorded_days = sorted(day_map.keys())
            range_start = datetime.date.fromisoformat(recorded_days[0])
            last_day = datetime.date.fromisoformat(recorded_days[-1])
            range_end = max(today, last_day)

        series = []
        cursor_day = range_start
        while cursor_day <= range_end:
            day_key = cursor_day.isoformat()
            day_models = list(day_map.get(day_key, {}).values())
            day_models.sort(key=lambda item: item["model_key"])
            day_cost = sum(item["cost"] for item in day_models)
            day_calls = sum(item["calls"] for item in day_models)
            day_tokens = sum(item["total_tokens"] for item in day_models)
            series.append({
                "date": day_key,
                "cost": _round_money(day_cost),
                "calls": day_calls,
                "tokens": day_tokens,
                "models": [
                    {**item, "cost": _round_money(item["cost"])}
                    for item in day_models
                ],
            })
            cursor_day += datetime.timedelta(days=1)

        name_counts = Counter(item["model"] for item in model_map.values())
        models = []
        for item in model_map.values():
            label = item["model"] or "未知模型"
            if name_counts[item["model"]] > 1 and item["provider_name"]:
                label = f"{item['provider_name']} · {label}"
            item = {**item, "label": label, "cost": _round_money(item["cost"])}
            models.append(item)
        models.sort(key=lambda item: (-item["cost"], item["model_key"]))

        total_cost = sum(item["cost"] for item in model_map.values())
        total_calls = sum(item["calls"] for item in model_map.values())
        total_tokens = sum(item["total_tokens"] for item in model_map.values())
        total_input = sum(item["input_tokens"] for item in model_map.values())
        total_cached = sum(item["cached_tokens"] for item in model_map.values())
        total_output = sum(item["output_tokens"] for item in model_map.values())
        unknown_calls = sum(item["unknown_calls"] for item in model_map.values())
        estimated_calls = sum(item["estimated_calls"] for item in model_map.values())
        active_days = sum(
            1 for day in series if day["calls"] > 0 or day["models"])

        result["unit"] = "CNY"
        result["series"] = series
        result["models"] = models
        result["summary"] = {
            "total_cost": _round_money(total_cost),
            "total_tokens": total_tokens,
            "total_calls": total_calls,
            "input_tokens": total_input,
            "cached_tokens": total_cached,
            "output_tokens": total_output,
            "model_count": len(models),
            "active_days": active_days,
            "avg_daily_cost": _round_money(total_cost / active_days) if active_days else 0.0,
            "unknown_calls": unknown_calls,
            "estimated_calls": estimated_calls,
        }
        result["range"] = {
            "days": days_int,
            "start_date": range_start.isoformat(),
            "end_date": range_end.isoformat(),
            "generated_at": now.isoformat(timespec="seconds"),
        }
        return result

    def _empty_summary(self, days_int: int, now: datetime.datetime) -> dict:
        today = now.date()
        start = today - datetime.timedelta(days=days_int - 1) if days_int > 0 else today
        return {
            "unit": "CNY",
            "series": [],
            "models": [],
            "summary": {
                "total_cost": 0.0,
                "total_tokens": 0,
                "total_calls": 0,
                "input_tokens": 0,
                "cached_tokens": 0,
                "output_tokens": 0,
                "model_count": 0,
                "active_days": 0,
                "avg_daily_cost": 0.0,
                "unknown_calls": 0,
                "estimated_calls": 0,
            },
            "range": {
                "days": days_int,
                "start_date": start.isoformat(),
                "end_date": today.isoformat(),
                "generated_at": now.isoformat(timespec="seconds"),
            },
        }

    def get_model_pricing(self, provider_id: str, model: str) -> dict:
        """供设置页/调试使用的单模型价格查询。"""
        provider_id = detect_provider("", provider_id)
        pricing = lookup_model_pricing(provider_id, model)
        meta = get_provider_meta(provider_id)
        return {
            "provider_id": meta["id"],
            "provider_name": meta["name"],
            "peak_policy": meta["peak_policy"],
            "pricing_url": meta.get("pricing_url", ""),
            "pricing_updated": meta.get("pricing_updated", ""),
            "pricing": pricing,
        }
