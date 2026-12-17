"""Tests for v0.3.17 performance optimizations (PF2/PF5/PF8/PF9)."""

import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from api import _StreamChunkPusher
from core.translator import TranslationResult
from models.database import init_db, close_db, get_db
from services.records import FavoriteService, HistoryService
from services.update import UpdateService
from ui.windows.aux_factory import AuxWindowFactory


class FakeConfig:
    def __init__(self, **values):
        self.values = {"history_dedupe": True, "history_retention_days": 0}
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


# ---------- PF5 database ----------

def test_init_db_creates_indexes_idempotently(tmp_path):
    close_db()
    db_path = tmp_path / "history.db"
    init_db(db_path)
    try:
        names = {
            row[0] for row in get_db().execute_sql(
                "SELECT name FROM sqlite_master WHERE type='index'").fetchall()
        }
        assert {"idx_history_created_at", "idx_history_source_text",
                "idx_favorite_source_text"} <= names
        init_db(db_path)
        names_after = {
            row[0] for row in get_db().execute_sql(
                "SELECT name FROM sqlite_master WHERE type='index'").fetchall()
        }
        assert names <= names_after
    finally:
        close_db()


def test_history_uses_batch_favorite_lookup(db):
    history = HistoryService(config_store=FakeConfig())
    for i in range(6):
        history.add(f"src{i}", f"dst{i}", "en", "zh", "online")

    class BatchFavorite:
        def __init__(self):
            self.batch_calls = []
            self.single_calls = 0

        def get_map_by_sources(self, texts):
            self.batch_calls.append(list(texts))
            return {
                "src1": {"id": 10, "group_id": 2, "group_name": "工作"},
                "src3": {"id": 11, "group_id": 1, "group_name": "默认分组"},
            }

        def get_by_source(self, text):
            self.single_calls += 1
            return None

    fav = BatchFavorite()
    history._favorites = fav
    rows = history.get_history()
    assert len(rows) == 6
    assert len(fav.batch_calls) == 1
    assert fav.single_calls == 0
    by_src = {r["source_text"]: r for r in rows}
    assert by_src["src1"]["is_favorited"] is True
    assert by_src["src1"]["favorite_id"] == 10
    assert by_src["src1"]["group_name"] == "工作"
    assert by_src["src0"]["is_favorited"] is False
    only = history.get_history(favorites_only=True)
    assert {r["source_text"] for r in only} == {"src1", "src3"}


def test_batch_favorite_lookup_with_real_db_and_group_counts(db):
    favorites = FavoriteService()
    history = HistoryService(config_store=FakeConfig(), favorite_service=favorites)
    history.add("hello", "你好", "en", "zh", "online")
    history.add("world", "世界", "en", "zh", "online")
    default = favorites.list_groups()[0]
    work = favorites.create_group("工作")
    favorites.add("hello", "你好", "en", "zh")
    favorites.add("world", "世界", "en", "zh", group_id=work["id"])
    rows = {r["source_text"]: r for r in history.get_history()}
    assert rows["hello"]["is_favorited"] and rows["hello"]["group_name"] == "默认分组"
    assert rows["world"]["group_id"] == work["id"]
    counts = {g["name"]: g["count"] for g in favorites.list_groups()}
    assert counts == {"默认分组": 1, "工作": 1}
    assert default["id"] != work["id"]


def test_async_history_write_flushes(db):
    history = HistoryService(config_store=FakeConfig())
    for i in range(10):
        history.add_async(f"a{i}", f"b{i}", "en", "zh", "online")
    assert history.flush(timeout=3.0) is True
    assert history.get_count() == 10


def test_async_history_write_swallows_errors(db):
    history = HistoryService(config_store=FakeConfig())
    history.add_async("a", "b", "en", "zh", "online")
    assert history.flush(timeout=3.0) is True
    assert history.get_count() == 1


# ---------- PF8 update cache ----------

def _release(tag="v0.3.18"):
    return {
        "tag_name": tag,
        "html_url": "https://github.com/FangShaoqing/Qingxin-Translator/releases/tag/" + tag,
        "body": "notes",
        "assets": [{
            "name": f"QingxinTranslator-Setup-{tag.lstrip('v')}.exe",
            "browser_download_url": f"https://github.com/x/Setup-{tag.lstrip('v')}.exe",
            "digest": "sha256:" + "a" * 64,
        }],
    }


def _cached_service(tmp_path, fetcher, clock, version="0.3.17", ttl=86400):
    return UpdateService(
        version=version,
        release_fetcher=fetcher,
        allowed_url_checker=lambda url, initial=True: True,
        checksum_fetcher=lambda url, proxy=None: "",
        checksum_parser=lambda text, name: "",
        proxy_getter=lambda: None,
        cache_path=tmp_path / "update_cache.json",
        cache_ttl_seconds=ttl,
        clock=clock,
    )


def test_update_check_cache_hit_and_force_refresh(tmp_path):
    now = [1000.0]
    calls = []

    def fetcher(repo, proxy=None):
        calls.append(now[0])
        return _release()

    svc = _cached_service(tmp_path, fetcher, lambda: now[0])
    first = svc.check_update()
    assert first["has_update"] is True
    assert len(calls) == 1
    now[0] += 60
    second = svc.check_update()
    assert second == first
    assert len(calls) == 1
    forced = svc.check_update(force=True)
    assert forced["has_update"] is True
    assert len(calls) == 2
    now[0] += 86401
    svc.check_update()
    assert len(calls) == 3


def test_update_cache_version_mismatch_and_corruption(tmp_path):
    calls = []

    def fetcher(repo, proxy=None):
        calls.append(1)
        return {"tag_name": "v0.3.17"}

    svc = _cached_service(tmp_path, fetcher, lambda: 1000.0, version="0.3.17")
    svc.check_update()
    assert len(calls) == 1
    svc_other = _cached_service(tmp_path, fetcher, lambda: 1001.0, version="0.3.18")
    svc_other.check_update()
    assert len(calls) == 2
    (tmp_path / "update_cache.json").write_text("{broken", encoding="utf-8")
    svc.check_update()
    assert len(calls) == 3


def test_update_cache_does_not_store_errors(tmp_path):
    calls = []

    def boom(repo, proxy=None):
        calls.append(1)
        raise TimeoutError("timed out")

    svc = _cached_service(tmp_path, boom, lambda: 1000.0)
    assert svc.check_update()["has_update"] is False
    assert not (tmp_path / "update_cache.json").exists()
    svc.check_update()
    assert len(calls) == 2


def test_update_cache_restores_download_state(tmp_path):
    svc1 = _cached_service(tmp_path, lambda repo, proxy=None: _release(), lambda: 1000.0)
    svc1.check_update()
    svc2 = _cached_service(tmp_path, lambda repo, proxy=None: (_ for _ in ()).throw(AssertionError("should use cache")),
                           lambda: 1001.0)
    result = svc2.check_update()
    assert result["can_auto_update"] is True
    assert svc2._state["download_url"].endswith("Setup-0.3.18.exe")
    assert svc2._state["sha256"] == "a" * 64


# ---------- PF9 streaming chunk batching ----------

def test_stream_chunk_pusher_batches_after_first_chunk():
    now = [0.0]
    sent = []
    pusher = _StreamChunkPusher(sent.append, interval=0.04, clock=lambda: now[0])
    pusher.push("a")
    assert sent == ["a"]
    now[0] = 0.01
    pusher.push("b")
    now[0] = 0.02
    pusher.push("c")
    assert sent == ["a"]
    now[0] = 0.04
    pusher.push("d")
    assert sent == ["a", "bcd"]
    pusher.push("e")
    pusher.flush()
    assert sent == ["a", "bcd", "e"]


def test_api_translate_batches_chunks_and_flushes_before_done():
    from api import Api

    class FakeTranslationService:
        def translate(self, text, source_lang=None, target_lang=None, on_chunk=None,
                      cancel_event=None, **kwargs):
            for chunk in ["你", "好", "世", "界"]:
                on_chunk(chunk)
            return TranslationResult(
                source_text=text, translated_text="你好世界",
                source_lang="en", target_lang="zh",
                engine="online", success=True)

    class FakeWindow:
        def __init__(self):
            self.scripts = []

        def evaluate_js(self, script):
            self.scripts.append(script)

    inst = Api.__new__(Api)
    inst._window = FakeWindow()
    inst._translation_service = FakeTranslationService()
    inst._translate_lock = threading.Lock()
    inst._translate_cancels = {}
    result = inst.translate("hello", request_id="req1")
    assert result["success"] is True
    chunk_scripts = [s for s in inst._window.scripts if "__onTranslateChunk" in s]
    done_scripts = [s for s in inst._window.scripts if "__onTranslateDone" in s]
    assert done_scripts
    assert len(chunk_scripts) == 2  # 首块立即 + 其余合并为一次
    joined = "".join(
        json.loads(s.split("(", 1)[1].rsplit(")", 1)[0].split(",", 1)[0])
        for s in chunk_scripts
    )
    assert joined == "你好世界"
    assert inst._window.scripts.index(chunk_scripts[-1]) < inst._window.scripts.index(done_scripts[0])


# ---------- PF2 lazy auxiliary window factory ----------

class _FakeEvent:
    def __init__(self, cancellable=False):
        self.handlers = []
        self.cancellable = cancellable

    def __iadd__(self, fn):
        self.handlers.append(fn)
        return self

    def fire(self):
        result = True
        for fn in self.handlers:
            value = fn()
            if self.cancellable and value is False:
                result = False
        return result if self.cancellable else None


class _FakeWindow:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.events = SimpleNamespace(
            loaded=_FakeEvent(), closing=_FakeEvent(cancellable=True),
            before_show=_FakeEvent(), shown=_FakeEvent())
        self.hidden = False

    def hide(self):
        self.hidden = True


class _FakeApi:
    def __init__(self):
        self._bubble_window = None
        self._tray_menu_window = None
        self._tray_tooltip_window = None
        self._hover_btn_window = None
        self._bubble_visible = False
        self._tray_tooltip_visible = False
        self._hover_btn_visible = False
        self._bubble_loaded_event = threading.Event()
        self._tray_menu_loaded_event = threading.Event()
        self._tray_tooltip_loaded_event = threading.Event()
        self._hover_btn_loaded_event = threading.Event()
        self._hover_btn_ready_event = threading.Event()
        self._hover_btn_ready = False

    def set_bubble_window(self, w):
        self._bubble_window = w

    def set_tray_menu_window(self, w):
        self._tray_menu_window = w

    def set_tray_tooltip_window(self, w):
        self._tray_tooltip_window = w

    def set_hover_btn_window(self, w):
        self._hover_btn_window = w


def test_aux_window_factory_lazy_single_creation_and_events():
    api = _FakeApi()
    created = []

    def create_window(**kwargs):
        win = _FakeWindow(**kwargs)
        created.append(win)
        return win

    factory = AuxWindowFactory(api, Path("/app"), create_window=create_window)
    assert api._bubble_window is None
    w1 = factory.ensure_bubble()
    w2 = factory.ensure_bubble()
    assert w1 is w2 and len(created) == 1
    assert api._bubble_window is w1
    assert not api._bubble_loaded_event.is_set()
    w1.events.loaded.fire()
    assert api._bubble_loaded_event.is_set()
    # 非退出时关闭拦截：隐藏并返回 False
    result = w1.events.closing.fire()
    assert result is False and w1.hidden is True

    menu = factory.ensure_tray_menu()
    assert menu is not None and factory.ensure_tray_menu() is menu
    assert api._tray_menu_window is menu
    menu.events.loaded.fire()
    assert api._tray_menu_loaded_event.is_set()

    tip = factory.ensure_tray_tooltip()
    assert factory.ensure_tray_tooltip() is tip
    tip.events.loaded.fire()
    assert api._tray_tooltip_loaded_event.is_set()

    hover = factory.ensure_hover_btn()
    assert factory.ensure_hover_btn() is hover
    assert api._hover_btn_ready is False
    hover.events.loaded.fire()
    assert api._hover_btn_ready is True
    assert api._hover_btn_ready_event.is_set()
    assert api._hover_btn_loaded_event.is_set()


def test_aux_window_factory_real_quit_allows_closing():
    api = _FakeApi()
    quit_flag = [False]

    def create_window(**kwargs):
        return _FakeWindow(**kwargs)

    factory = AuxWindowFactory(
        api, Path("/app"), is_real_quit=lambda: quit_flag[0],
        create_window=create_window)
    win = factory.ensure_bubble()
    assert win.kwargs.get("shadow") is False
    assert win.events.closing.fire() is False
    quit_flag[0] = True
    assert win.events.closing.fire() is True


def test_aux_window_factory_concurrent_ensure_single_instance():
    api = _FakeApi()
    created = []
    lock = threading.Lock()

    def create_window(**kwargs):
        with lock:
            created.append(1)
        win = _FakeWindow(**kwargs)
        return win

    factory = AuxWindowFactory(api, Path("/app"), create_window=create_window)
    results = []
    threads = [threading.Thread(target=lambda: results.append(factory.ensure_bubble()))
               for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(created) == 1
    assert all(r is results[0] for r in results)


def test_stream_chunk_pusher_empty_and_no_duplicate_flush():
    sent = []
    pusher = _StreamChunkPusher(sent.append)
    pusher.push("")
    pusher.flush()
    assert sent == []
    pusher.push("x")
    pusher.flush()
    pusher.flush()
    assert sent == ["x"]
