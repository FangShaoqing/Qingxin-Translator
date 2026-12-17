"""
Qingxin Translator - Records Services (services/records layer)

HistoryService / FavoriteService：封装 Peewee 模型，提供去重、收藏筛选、保留期清理等业务方法。
"""

import datetime
from typing import List, Optional


class FavoriteService:
    """收藏夹用例服务（分组、收藏切换、查询）。"""

    def __init__(self):
        self._favorite_cls = None
        self._group_cls = None

    def _models(self):
        if self._favorite_cls is None:
            from models.favorite import Favorite, FavoriteGroup
            self._favorite_cls = Favorite
            self._group_cls = FavoriteGroup
        return self._favorite_cls, self._group_cls

    def list_favorites(self, keyword: str = None, group_id: int = None) -> List[dict]:
        Favorite, FavoriteGroup = self._models()
        query = Favorite.select()
        if group_id is not None:
            query = query.where(Favorite.group == group_id)
        if keyword:
            query = query.where(
                (Favorite.source_text.contains(keyword)) |
                (Favorite.translated_text.contains(keyword)))
        return [f.to_dict() for f in query]

    def is_favorited(self, source_text: str) -> bool:
        Favorite, _ = self._models()
        return bool(Favorite.select().where(Favorite.source_text == source_text).exists())

    def get_by_source(self, source_text: str) -> Optional[dict]:
        Favorite, _ = self._models()
        fav = Favorite.select().where(Favorite.source_text == source_text).first()
        return fav.to_dict() if fav is not None else None

    def set_group(self, source_text: str, group_id: int) -> bool:
        """移动收藏到指定分组；收藏或分组不存在时返回 False。"""
        Favorite, FavoriteGroup = self._models()
        fav = Favorite.select().where(Favorite.source_text == source_text).first()
        if fav is None:
            return False
        try:
            group = FavoriteGroup.get(FavoriteGroup.id == int(group_id))
        except Exception:
            return False
        fav.group = group
        fav.save()
        return True

    def toggle(self, source_text: str, translated_text: str, source_lang: str,
               target_lang: str, group_id: int = None) -> bool:
        """切换收藏状态，返回切换后是否已收藏。"""
        Favorite, FavoriteGroup = self._models()
        existing = Favorite.select().where(Favorite.source_text == source_text).first()
        if existing is not None:
            existing.delete_instance()
            return False
        group = None
        if group_id is not None:
            try:
                group = FavoriteGroup.get(FavoriteGroup.id == group_id)
            except FavoriteGroup.DoesNotExist:
                group = FavoriteGroup.get_or_create_default()
        Favorite.add(source_text, translated_text, source_lang, target_lang, group)
        return True

    def add(self, source_text: str, translated_text: str, source_lang: str,
            target_lang: str, group_id: int = None) -> dict:
        Favorite, FavoriteGroup = self._models()
        existing = Favorite.select().where(Favorite.source_text == source_text).first()
        if existing is not None:
            return existing.to_dict()
        group = None
        if group_id is not None:
            try:
                group = FavoriteGroup.get(FavoriteGroup.id == group_id)
            except FavoriteGroup.DoesNotExist:
                group = FavoriteGroup.get_or_create_default()
        fav = Favorite.add(source_text, translated_text, source_lang, target_lang, group)
        return fav.to_dict()

    def remove(self, favorite_id: int = None, source_text: str = None) -> bool:
        Favorite, _ = self._models()
        if favorite_id is not None:
            return Favorite.delete_by_id(int(favorite_id))
        if source_text is not None:
            deleted = Favorite.delete().where(Favorite.source_text == source_text).execute()
            return deleted > 0
        return False

    def list_groups(self) -> List[dict]:
        _, FavoriteGroup = self._models()
        FavoriteGroup.get_or_create_default()
        return [g.to_dict() for g in FavoriteGroup.get_all_groups()]

    def create_group(self, name: str) -> dict:
        _, FavoriteGroup = self._models()
        clean = (name or "").strip()
        if not clean:
            raise ValueError("分组名称不能为空")
        if len(clean) > 100:
            raise ValueError("分组名称过长")
        existing = FavoriteGroup.select().where(FavoriteGroup.name == clean).first()
        if existing:
            return existing.to_dict()
        group = FavoriteGroup.create_group(clean)
        return group.to_dict()

    def delete_group(self, group_id: int) -> bool:
        _, FavoriteGroup = self._models()
        return bool(FavoriteGroup.delete_group(int(group_id)))

    def count(self) -> int:
        Favorite, _ = self._models()
        return Favorite.get_count()


class HistoryService:
    """历史记录用例服务：去重、收藏标记/筛选、保留期清理。"""

    def __init__(self, config_store=None, favorite_service: Optional[FavoriteService] = None):
        self._config = config_store
        self._favorites = favorite_service or FavoriteService()

    def _history(self):
        from models.history import History
        return History

    @property
    def config(self):
        if self._config is None:
            from app.config import config as global_config
            self._config = global_config
        return self._config

    def add(self, source_text: str, translated_text: str,
            source_lang: str, target_lang: str, engine: str):
        History = self._history()
        if self.config.get("history_dedupe", True):
            try:
                existing = (
                    History.select()
                    .where(
                        (History.source_text == source_text) &
                        (History.translated_text == translated_text) &
                        (History.engine == engine)
                    )
                    .order_by(History.created_at.desc())
                    .first()
                )
                if existing is not None:
                    existing.created_at = datetime.datetime.now()
                    existing.save()
                    return existing
            except Exception:
                pass
        return History.add(source_text, translated_text, source_lang, target_lang, engine)

    def get_history(self, keyword: str = None, favorites_only: bool = False,
                    limit: int = 100) -> List[dict]:
        History = self._history()
        if keyword:
            records = list(History.search(keyword, limit=limit))
        else:
            records = list(History.get_recent(limit=limit))
        result = []
        for record in records:
            data = record.to_dict()
            fav = None
            if hasattr(self._favorites, "get_by_source"):
                fav = self._favorites.get_by_source(record.source_text)
                is_fav = fav is not None
            else:
                is_fav = self._favorites.is_favorited(record.source_text)
            data["is_favorited"] = is_fav
            if fav is not None:
                data["favorite_id"] = fav.get("id")
                data["group_id"] = fav.get("group_id")
                data["group_name"] = fav.get("group_name")
            if favorites_only and not is_fav:
                continue
            result.append(data)
        return result

    def delete_by_id(self, record_id: int) -> bool:
        return bool(self._history().delete_by_id(record_id))

    def clear_all(self) -> int:
        return self._history().clear_all()

    def get_count(self) -> int:
        return self._history().get_count()

    def purge_expired(self, retention_days: Optional[int] = None,
                      now: Optional[datetime.datetime] = None) -> int:
        """按保留天数清理旧历史；retention_days<=0 表示永久保留。"""
        if retention_days is None:
            retention_days = int(self.config.get("history_retention_days", 0) or 0)
        if not retention_days or retention_days <= 0:
            return 0
        History = self._history()
        cutoff = (now or datetime.datetime.now()) - datetime.timedelta(days=int(retention_days))
        return int(History.delete().where(History.created_at < cutoff).execute())
