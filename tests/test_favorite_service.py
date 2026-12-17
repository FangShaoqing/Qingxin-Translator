"""Tests for F1 FavoriteService / HistoryService (records context)."""

import datetime
import pytest

from models.database import init_db, close_db
from services.records import FavoriteService, HistoryService


class FakeConfig:
    def __init__(self, **values):
        self.values = {
            "history_dedupe": True,
            "history_retention_days": 0,
        }
        self.values.update(values)

    def get(self, key, default=None):
        return self.values.get(key, default)


@pytest.fixture
def db(tmp_path):
    close_db()
    init_db(tmp_path / "history.db")
    try:
        yield
    finally:
        close_db()


class TestFavoriteService:
    def test_toggle_add_list_remove(self, db):
        svc = FavoriteService()
        assert svc.is_favorited("hello") is False
        assert svc.toggle("hello", "你好", "en", "zh") is True
        assert svc.is_favorited("hello") is True
        assert svc.count() == 1
        favs = svc.list_favorites(keyword="你好")
        assert len(favs) == 1 and favs[0]["source_text"] == "hello"
        assert svc.toggle("hello", "你好", "en", "zh") is False
        assert svc.count() == 0

    def test_add_is_idempotent(self, db):
        svc = FavoriteService()
        first = svc.add("a", "b", "en", "zh")
        second = svc.add("a", "b", "en", "zh")
        assert first["id"] == second["id"]
        assert svc.count() == 1

    def test_groups(self, db):
        svc = FavoriteService()
        groups = svc.list_groups()
        assert any(g["name"] == "默认分组" for g in groups)
        group = svc.create_group("工作")
        assert group["name"] == "工作"
        assert svc.create_group("工作")["id"] == group["id"]
        fav = svc.add("term", "术语", "en", "zh", group_id=group["id"])
        assert fav["group_id"] == group["id"]
        assert len(svc.list_favorites(group_id=group["id"])) == 1
        assert svc.delete_group(group["id"]) is True
        assert svc.count() == 0

    def test_empty_group_name_rejected(self, db):
        with pytest.raises(ValueError):
            FavoriteService().create_group("   ")

    def test_set_group_moves_favorite(self, db):
        svc = FavoriteService()
        group = svc.create_group("工作")
        fav = svc.add("term", "术语", "en", "zh")
        assert fav["group_name"] == "默认分组"
        assert svc.set_group("term", group["id"]) is True
        moved = svc.get_by_source("term")
        assert moved["group_id"] == group["id"]
        assert moved["group_name"] == "工作"
        assert svc.set_group("missing", group["id"]) is False
        assert svc.set_group("term", 999999) is False

    def test_remove_by_id_and_text(self, db):
        svc = FavoriteService()
        fav = svc.add("a", "b", "en", "zh")
        assert svc.remove(favorite_id=fav["id"]) is True
        svc.add("c", "d", "en", "zh")
        assert svc.remove(source_text="c") is True
        assert svc.count() == 0


class TestHistoryService:
    def test_dedupe_keeps_one_row(self, db):
        svc = HistoryService(config_store=FakeConfig(history_dedupe=True))
        first = svc.add("hello", "你好", "en", "zh", "online")
        second = svc.add("hello", "你好", "en", "zh", "online")
        assert first.id == second.id
        assert svc.get_count() == 1

    def test_dedupe_disabled_appends(self, db):
        svc = HistoryService(config_store=FakeConfig(history_dedupe=False))
        svc.add("hello", "你好", "en", "zh", "online")
        svc.add("hello", "你好", "en", "zh", "online")
        assert svc.get_count() == 2

    def test_favorites_annotation_and_filter(self, db):
        favorites = FavoriteService()
        history = HistoryService(config_store=FakeConfig(), favorite_service=favorites)
        history.add("hello", "你好", "en", "zh", "online")
        history.add("world", "世界", "en", "zh", "online")
        favorites.add("hello", "你好", "en", "zh")
        all_items = history.get_history()
        assert len(all_items) == 2
        assert {i["source_text"]: i["is_favorited"] for i in all_items} == {
            "hello": True, "world": False}
        fav_item = next(i for i in all_items if i["source_text"] == "hello")
        assert fav_item["group_name"] == "默认分组"
        only_fav = history.get_history(favorites_only=True)
        assert [i["source_text"] for i in only_fav] == ["hello"]

    def test_purge_expired(self, db):
        history = HistoryService(config_store=FakeConfig(history_retention_days=7))
        history.add("old", "旧", "en", "zh", "online")
        history.add("new", "新", "en", "zh", "online")
        from models.history import History
        old = History.get(History.source_text == "old")
        old.created_at = datetime.datetime.now() - datetime.timedelta(days=30)
        old.save()
        assert history.purge_expired() == 1
        assert history.get_count() == 1
        assert history.purge_expired(retention_days=0) == 0
