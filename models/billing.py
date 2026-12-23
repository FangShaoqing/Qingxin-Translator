"""
Qingxin Translator - Usage / Billing Record Model
模型调用用量与费用记录
"""

import datetime

from peewee import (
    BooleanField, CharField, DateTimeField, FloatField, IntegerField, TextField,
)

from models.database import BaseModel


class UsageRecord(BaseModel):
    """单次翻译模型调用的 token 用量与估算费用"""

    created_at = DateTimeField(default=datetime.datetime.now, index=True, verbose_name="调用时间")
    provider_id = CharField(max_length=30, default="custom", verbose_name="供应商 ID")
    provider_name = CharField(max_length=50, default="", verbose_name="供应商名称")
    model = CharField(max_length=120, default="", index=True, verbose_name="模型")
    source_lang = CharField(max_length=10, default="", verbose_name="源语言")
    target_lang = CharField(max_length=10, default="", verbose_name="目标语言")
    input_tokens = IntegerField(default=0, verbose_name="输入 tokens")
    cached_tokens = IntegerField(default=0, verbose_name="缓存命中 tokens")
    output_tokens = IntegerField(default=0, verbose_name="输出 tokens")
    total_tokens = IntegerField(default=0, verbose_name="总 tokens")
    cost = FloatField(default=0.0, verbose_name="费用")
    currency = CharField(max_length=8, default="CNY", verbose_name="币种")
    is_peak = BooleanField(default=False, verbose_name="是否高峰价")
    pricing_known = BooleanField(default=False, verbose_name="是否有价格数据")
    estimated = BooleanField(default=False, verbose_name="是否估算用量")
    pricing_snapshot = TextField(default="", verbose_name="计费快照 JSON")

    class Meta:
        table_name = "usage_record"
        order_by = ("-created_at",)

    @classmethod
    def add(cls, **kwargs) -> "UsageRecord":
        return cls.create(**kwargs)
