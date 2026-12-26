"""save.py 和请求事务的测试。"""
import json
import os
import sys
from datetime import date, datetime, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.core.errors import GameError                           # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server import save as S                                      # noqa: E402
from server.save import Store                                      # noqa: E402


def test_save_writes_keys_atomically_and_keeps_backup(tmp_path):
    p = tmp_path / "save_state.json"
    s = Store(str(p), ["quests", "items", "mine"])
    s.save({"quests": {"101": 1}, "items": {}, "junk": 1})        # 空值和白名单外的键不写
    assert json.loads(p.read_text(encoding="utf-8")) == {"version": S.VERSION, "quests": {"101": 1}}
    s.save({"quests": {"101": 2}, "mine": [1]})
    assert s.load() == {"version": S.VERSION, "quests": {"101": 2}, "mine": [1]}
    assert json.loads((tmp_path / "save_state.json.bak").read_text(encoding="utf-8")) == {"version": S.VERSION, "quests": {"101": 1}}
    assert sorted(os.listdir(tmp_path)) == ["save_state.json", "save_state.json.bak"]      # 没留临时文件
    s.save({"mine": [2]})                                          # 没有任务进度：不写（读档失败时的空状态）
    assert s.load() == {"version": S.VERSION, "quests": {"101": 2}, "mine": [1]}


class FakeStore:
    keys = ("gold", "count")

    def __init__(self):
        self.saved = []

    def save(self, state):
        self.saved.append(json.loads(json.dumps(state)))


def test_save_waits_for_a_file_in_use(tmp_path, monkeypatch):
    path, real, fails = tmp_path / "s.json", os.replace, [1, 1]

    def busy(src, dst):
        if fails:
            fails.pop()
            raise PermissionError
        real(src, dst)
    monkeypatch.setattr("server.save.os.replace", busy)
    monkeypatch.setattr("server.save.time.sleep", lambda s: None)
    Store(str(path), ["quests"]).save({"quests": {"1": 1}})
    assert json.loads(path.read_text(encoding="utf-8")) == {"version": S.VERSION, "quests": {"1": 1}}
    monkeypatch.setattr("server.save.os.replace", lambda src, dst: (_ for _ in ()).throw(PermissionError()))
    with pytest.raises(PermissionError):
        Store(str(path), ["quests"]).save({"quests": {"1": 2}})
    assert not list(tmp_path.glob("*.tmp"))


def test_state_commits_only_on_success():
    r, store = Router(), FakeStore()
    session = {"gold": {"n": 10}, "quests": {"1": 1}}

    @r.route(5, 1)
    def spend(ctx, q):
        g = ctx.state("gold")
        g["n"] -= q.u32[1][0]
        if g["n"] < 0:
            raise GameError("不够", Rpc.make(6, u32=[[1], [1]]))
        ctx.put("count", ctx.state("count", 0) + 1)

    ctx = lambda: Ctx(FixedClock(datetime(2026, 11, 3, tzinfo=timezone.utc)), session, store)
    r.dispatch(ctx(), Rpc.make(5, u32=[[1], [3]]))
    assert session["gold"] == {"n": 7} and session["count"] == 1 and len(store.saved) == 1
    r.dispatch(ctx(), Rpc.make(5, u32=[[1], [30]]))                # 失败：改了一半的状态不留
    assert session["gold"] == {"n": 7} and session["count"] == 1 and len(store.saved) == 1

    @r.route(5, 2)
    def look(ctx, q):
        ctx.send(6, u32=[[2], [ctx.state("gold")["n"]]])

    assert r.dispatch(ctx(), Rpc.make(5, u32=[[2]])) == [Rpc.make(6, u32=[[2], [7]])]
    assert len(store.saved) == 1                                   # 只读：不落盘


def test_save_failure_keeps_reply(caplog):
    class Broken:
        keys = ("gold",)

        def save(self, state):
            raise OSError("磁盘满")

    r, session = Router(), {"gold": 1, "quests": {"1": 1}}

    @r.route(5, 1)
    def add(ctx, q):
        ctx.put("gold", ctx.state("gold") + 1)
        ctx.send(6, u32=[[1]])

    c = Ctx(FixedClock(datetime(2026, 11, 3, tzinfo=timezone.utc)), session, Broken())
    assert r.dispatch(c, Rpc.make(5, u32=[[1]])) == [Rpc.make(6, u32=[[1]])]
    assert session["gold"] == 2 and "磁盘满" in caplog.text


def test_keys_outside_the_save_are_not_written():
    r, store, session = Router(), FakeStore(), {"quests": {"1": 1}}
    r.route(5, 1)(lambda ctx, q: ctx.put("fight", {"turns": 1}))
    r.dispatch(Ctx(FixedClock(datetime(2026, 11, 3, tzinfo=timezone.utc)), session, store), Rpc.make(5, u32=[[1]]))
    assert session["fight"] == {"turns": 1} and store.saved == []


def test_an_online_session_cannot_undo_a_swapped_save(tmp_path):
    store = Store(str(tmp_path / "save.json"), ["quests"])
    store.save({"quests": {"1": 1}})
    store.overwrite({"quests": {"2": 2}})
    store.save({"quests": {"1": 1}})                      # 还在线的会话用旧状态落盘
    assert store.load() == {"quests": {"2": 2}}
    assert store.restore() == {"quests": {"2": 2}}        # 重新登录后照常落盘
    store.save({"quests": {"3": 3}})
    assert store.load()["quests"] == {"3": 3}


def test_an_older_save_is_migrated_and_the_original_kept(tmp_path, monkeypatch):
    path = tmp_path / "save.json"
    path.write_text(json.dumps({"quests": {"1": 1}, "old": 5}), encoding="utf-8")
    monkeypatch.setattr(S, "VERSION", 2)
    monkeypatch.setattr(S, "MIGRATIONS", {1: lambda data: data.update(new=data.pop("old") + 1)})
    store = Store(str(path), ["quests", "new"])
    state = store.restore()
    assert state == {"quests": {"1": 1}, "new": 6}
    store.save(state)
    assert store.load()["version"] == 2 and store.restore() == state                      # 第二次读：已经是新版本，不再迁移
    assert json.loads((tmp_path / "save.json.v0").read_text(encoding="utf-8")) == {"quests": {"1": 1}, "old": 5}


def test_a_save_from_a_newer_server_is_refused(tmp_path):
    path = tmp_path / "save.json"
    text = json.dumps({"version": S.VERSION + 1, "quests": {"1": 1}})
    path.write_text(text, encoding="utf-8")
    store = Store(str(path), ["quests"])
    for attempt in (store.restore, lambda: store.overwrite(json.loads(text))):
        with pytest.raises(ValueError):
            attempt()
    assert path.read_text(encoding="utf-8") == text


def test_restoring_an_older_save_migrates_it_once(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "VERSION", 2)
    monkeypatch.setattr(S, "MIGRATIONS", {1: lambda data: data["quests"].update(n=data["quests"]["n"] + 1)})
    path = tmp_path / "save.json"
    (tmp_path / "save.json.v1").write_text("first")
    store = Store(str(path), ["quests"])
    store.overwrite({"version": 1, "quests": {"n": 0}})
    assert store.load() == {"version": 1, "quests": {"n": 0}} and store.restore() == {"quests": {"n": 1}}
    assert (tmp_path / "save.json.v1").read_text() == "first"                 # 最早那份不盖掉


@pytest.mark.parametrize("text", ["{", "[]", "null", '{"version": 1, "quests": 5}'])
def test_a_broken_save_is_a_value_error_and_not_copied(tmp_path, monkeypatch, text):
    monkeypatch.setattr(S, "VERSION", 2)
    monkeypatch.setattr(S, "MIGRATIONS", {1: lambda data: data["quests"]["n"]})
    path = tmp_path / "save.json"
    path.write_text(text)
    with pytest.raises(ValueError):
        Store(str(path), ["quests"]).restore()
    S.keep_copy(str(path), str(tmp_path / "b"), date(2026, 1, 1))
    assert not (tmp_path / "b").exists()


def test_a_moved_save_is_copied_once(tmp_path):
    old, new = tmp_path / "old.json", tmp_path / "saves" / "1.json"
    S.adopt(str(old), str(new))
    assert not new.exists()
    for text in ("1", "2"):
        old.write_text(text)
        S.adopt(str(old), str(new))
    assert new.read_text() == "1" and old.read_text() == "2"


def test_only_the_latest_daily_copies_stay(tmp_path):
    path, folder = tmp_path / "save.json", tmp_path / "b"
    path.write_text("{}")
    folder.mkdir()
    (folder / "save_20200101_000000.json").write_text("{}")
    for day in range(1, 6):
        S.keep_copy(str(path), str(folder), date(2026, 1, day), keep=3)
    assert sorted(os.listdir(folder)) == ["daily_20260103_000000.json", "daily_20260104_000000.json", "daily_20260105_000000.json", "save_20200101_000000.json"]
