"""管理页（server/admin）：目录筛选、保存配置、HTTP 的本机和格式限制。不依赖游戏数据，表是假的。"""
import csv
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from datetime import timedelta
from http.server import ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server import accounts as accounts_module                     # noqa: E402
from server import admin                                    # noqa: E402
from server.save import Store                                      # noqa: E402
from server.services import schedule                         # noqa: E402
from server.tests import test_gacha_catalog as TC            # noqa: E402

BOXES = [{"_id": 30100, "_gachaGroupId": 30100, "_endTime": "202301010000"}, {"_id": 30101, "_gachaGroupId": 30101, "_endTime": "202301010000"},
         {"_id": 30102, "_gachaGroupId": 30102, "_endTime": "202301010000"}, {"_id": 30110, "_gachaGroupId": 30110, "_endTime": "202301010000"},
         {"_id": 30471, "_gachaGroupId": 30120, "_endTime": "202306300000"},                       # 现有的限定池：卡池号和组号不同
         {"_id": 5, "_gachaGroupId": 30130, "_endTime": "205001010000"}]                           # 常驻池：不在目录里


class Design(TC.Design):
    lang = "zh"
    CHINESE = {3: "情人節·亞妮拉絲"}

    def row(self, name, rid):
        if name == "text_zh":
            return {"_text": self.CHINESE[rid]} if rid in self.CHINESE else None
        return super().row(name, rid)

    def table(self, name):
        return {b["_id"]: b for b in BOXES} if name == "gacha_box" else super().table(name)


def make(tmp):
    """配置文件放临时目录；服务器读的是 schedule.CONFIG_PATH，也指过去（调用的测试用 isolated() 包住，免得读到本机真实的配置）。"""
    cfg = os.path.join(tmp, "schedule.json")
    pools = admin.Pools(Design(TC.ROWS), cfg, tmp, TC.WIKI, [])
    return pools, cfg


class isolated:
    def __init__(self, cfg):
        self.cfg = cfg

    def __enter__(self):
        self.old = schedule.CONFIG_PATH, dict(schedule._cache)
        schedule.CONFIG_PATH = self.cfg
        schedule._cache.update(path=None, mtime=None, data=schedule.DEFAULTS)

    def __exit__(self, *a):
        schedule.CONFIG_PATH = self.old[0]
        schedule._cache.update(self.old[1])


def test_catalog_lists_only_limited_pools_that_have_a_box_row():
    with tempfile.TemporaryDirectory() as tmp:
        pools, _ = make(tmp)
        assert sorted(it["id"] for it in pools.items()) == [30100, 30101, 30102, 30110, 30120]      # 30130 是常驻池、30140 没有卡池行
        by_id = {it["id"]: it for it in pools.items()}
        assert by_id[30120]["boxes"] == [30471] and pools.box_ids() == {30100, 30101, 30102, 30110, 30471}


def test_search_merges_by_default_and_filters():
    with tempfile.TemporaryDirectory() as tmp:
        pools, cfg = make(tmp)
        with isolated(cfg):
            total, rows = pools.search({})
            assert total == 3 and [r["id"] for r in rows] == [30120, 30110, 30102]                     # 30100、30101 并进了 30102
            assert rows[2]["merged"] == [30100, 30101]
            assert pools.search({"merge": ["0"]})[0] == 5
            assert [r["id"] for r in pools.search({"name": ["アネラス"], "merge": ["0"]})[1]] == [30100, 30101, 30102]
            assert pools.search({"status": ["none"]})[1][0]["id"] == 30120 and pools.search({"from": ["x"], "name": ["zzz"]})[0] == 0
            assert pools.search({"from": ["²"]})[0] == 3                                           # 上标数字不是数字，当没给（不抛异常）


def test_chinese_names_and_banners_are_offered_where_they_exist():
    with tempfile.TemporaryDirectory() as tmp:
        pools, cfg = make(tmp)
        open(os.path.join(tmp, "tc_30102.jpg"), "wb").close()
        with isolated(cfg):
            assert pools.names()["バレンタイン・アネラス"] == "情人節·亞妮拉絲"                                   # 官方表里按编号查得到的
            assert pools.names()["カムバックキャンペーン"] == "回歸活動"                                           # rules/names_zh.json 里的
            rows = pools.search({"name": ["亞妮拉絲"]})[1]
            assert [(r["id"], r["cover_zh"]) for r in rows] == [(30102, "tc_30102.jpg")]
            assert [r["cover_zh"] for r in pools.search({"from": ["30110"]})[1]] == [None, None]
            assert "tc_30102.jpg" in pools.cover_files() and "../accounts.json" not in pools.cover_files()


def test_activity_names_are_the_ones_the_game_shows():
    path = os.path.join(admin.ROOT, "translations", "mobile_text_manual.csv")
    if not os.path.exists(path):
        pytest.skip("没有译文表")
    with open(path, encoding="utf-8-sig", newline="") as f:
        game = {r["ja"]: r["zh"] for r in csv.DictReader(f)}
    names = admin._rules("names_zh.json")["activities"]
    assert names == {ja: game[ja] for ja in names}


def test_a_group_with_a_calendar_pool_offers_its_other_pool(monkeypatch):
    monkeypatch.setattr(schedule, "_campaigns", lambda: {"gacha": {"30100": [1], "30110": [6]}})
    monkeypatch.setattr(sys.modules[__name__], "BOXES", [*BOXES, {"_id": 33100, "_gachaGroupId": 30100, "_endTime": "202301010000"}])
    with tempfile.TemporaryDirectory() as tmp:
        pools, cfg = make(tmp)
        boxes = {it["group"]: it["boxes"] for it in pools.items()}
        assert boxes[30100] == [33100] and boxes[30110] == [30110]                # 只有按日历开的那个池时还是它
        with open(cfg, "w", encoding="utf-8") as f:
            json.dump({"gacha_limited": [30100, 30102]}, f)
        monkeypatch.setattr(schedule, "MOVED", {30100: 33100})
        with isolated(cfg):                                                        # 以前选了按日历开的那个：换成另一个
            assert pools.active() == [33100, 30102] and [r["id"] for r in pools.state()["active"]] == [30102, 30100]


def test_save_writes_schedule_keeps_other_keys_and_rejects_unknown_boxes():
    with tempfile.TemporaryDirectory() as tmp:
        pools, cfg = make(tmp)
        with open(cfg, "w", encoding="utf-8") as f:
            json.dump({"campaign": ["x"], "gacha_limited": [30471, 5]}, f)                              # 5：配置里原来就留着的、目录里没有的号
        with isolated(cfg):
            pools.save([30102, 30102, 30471, 5])                                                        # 原样带回来不拒
            with open(cfg, encoding="utf-8") as f:
                assert json.load(f) == {"campaign": ["x"], "gacha_limited": [5, 30102, 30471], "period": ""}
            assert pools.active() == [5, 30102, 30471]
            state = pools.state()
            assert [r["id"] for r in state["active"]] == [30102, 30120] and state["unknown"] == [5]
            for bad in ([999], "30102", [True], None):                                                  # 999 不在配置里也不在目录里
                try:
                    pools.save(bad)
                except ValueError:
                    continue
                raise AssertionError("应该拒绝 %r" % (bad,))


def test_save_refuses_to_overwrite_a_config_it_cannot_read():
    with tempfile.TemporaryDirectory() as tmp:
        pools, cfg = make(tmp)
        for text in ('{"campaign": ["x"],}', "[1, 2]"):                                                 # 多了逗号 / 顶层不是对象
            with open(cfg, "w", encoding="utf-8") as f:
                f.write(text)
            with pytest.raises(ValueError):
                pools.save([30102])
            with open(cfg, encoding="utf-8") as f:
                assert f.read() == text                                                                # 原样还在，别的项没丢


def test_http_only_serves_localhost_and_json_posts():
    with tempfile.TemporaryDirectory() as tmp:
        pools, cfg = make(tmp)
        server = ThreadingHTTPServer(("127.0.0.1", 0), admin.handler(pools))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = "http://127.0.0.1:%d" % server.server_address[1]
        try:
            def call(path, data=None, headers=None):
                req = urllib.request.Request(base + path, data=data, headers=headers or {})
                try:
                    with urllib.request.urlopen(req) as r:
                        return r.status, r.read()
                except urllib.error.HTTPError as e:
                    return e.code, e.read()
            JSON = {"Content-Type": "application/json"}
            with isolated(cfg):
                assert call("/")[0] == 200 and b"<select" in call("/")[1]
                assert json.loads(call("/api/pools?name=%E3%82%A2%E3%83%8D%E3%83%A9%E3%82%B9")[1])["total"] == 1
                assert call("/api/pools", headers={"Host": "evil.example"})[0] == 403                       # DNS 重绑：Host 不是本机
                body = json.dumps({"active": [30102]}).encode()
                assert call("/api/active", body, {"Content-Type": "text/plain"})[0] == 400                    # 跨站表单只能发 text/plain
                assert call("/api/active", body, {"Content-Type": "text/plain;application/json"})[0] == 400   # 浏览器按 MIME 解析仍是 text/plain，不预检；只看子串会放行
                assert call("/api/active", body, {**JSON, "Origin": "http://evil.example"})[0] == 400          # 带别的来源
                assert call("/api/active", body, {**JSON, "Sec-Fetch-Site": "cross-site"})[0] == 400
                assert call("/api/active", b"nope", JSON)[0] == 400
                assert call("/api/active", b"x" * (admin.MAX_BODY + 1), JSON)[0] == 400                       # 太大
                assert call("/api/active", json.dumps({"active": [5]}).encode(), JSON)[0] == 400
                status, data = call("/api/active", body, {**JSON, "Origin": "http://127.0.0.1:%d" % server.server_address[1]})
                assert status == 200 and [r["id"] for r in json.loads(data)["active"]] == [30102]
                assert call("/cover/../../etc/passwd")[0] == 404
        finally:
            server.shutdown()


def test_the_emulator_address_is_accepted_only_when_configured():
    with tempfile.TemporaryDirectory() as tmp:
        pools, cfg = make(tmp)
        servers = [ThreadingHTTPServer(("127.0.0.1", 0), admin.handler(pools, hosts=h)) for h in (admin.LOCAL, (*admin.LOCAL, "10.0.2.2"))]
        for server in servers:
            threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            def status(server, path, data=None, headers=None):
                req = urllib.request.Request("http://127.0.0.1:%d%s" % (server.server_address[1], path), data=data, headers=headers or {})
                try:
                    with urllib.request.urlopen(req) as r:
                        return r.status
                except urllib.error.HTTPError as e:
                    return e.code
            plain, emulator = servers
            body, kind = json.dumps({"active": [30102]}).encode(), {"Content-Type": "application/json"}
            with isolated(cfg):
                assert status(plain, "/", headers={"Host": "10.0.2.2:22711"}) == 403
                assert status(emulator, "/", headers={"Host": "10.0.2.2:22711"}) == 200                     # 模拟器里的小圆点打开管理页
                assert status(emulator, "/api/active", body, {**kind, "Host": "10.0.2.2:22711", "Origin": "http://10.0.2.2:22711"}) == 200
                assert status(emulator, "/api/active", body, {**kind, "Origin": "http://evil.example"}) == 400
                assert status(emulator, "/", headers={"Host": "evil.example"}) == 403
        finally:
            for server in servers:
                server.shutdown()


def test_start_also_accepts_the_configured_game_host():
    server = admin.start({"admin_port": 0}, Design(TC.ROWS))
    assert server is None
    import socket
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = admin.start({"admin_port": port, "game_host": "10.0.2.2"}, Design(TC.ROWS))
    try:
        req = urllib.request.Request("http://127.0.0.1:%d/" % port, headers={"Host": "10.0.2.2:%d" % port})
        with urllib.request.urlopen(req) as r:
            assert r.status == 200
    finally:
        server.shutdown()


def test_start_survives_a_taken_port():
    import socket
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        assert admin.start({"admin_port": taken.getsockname()[1]}, Design(TC.ROWS)) is None            # 端口被占：只记日志，游戏服照常
    assert admin.start({"admin_port": 0}, Design(TC.ROWS)) is None


def test_backup_and_restore_keep_the_current_save_and_reject_bad_names(tmp_path):
    save = tmp_path / "save_state.json"
    save.write_text('{"quests": {"1": 1}}', encoding="utf-8")
    saves = admin.Saves(Store(str(save), ()), str(tmp_path / "backups"))
    assert saves.list() == []
    name = saves.backup()
    assert [b["name"] for b in saves.list()] == [name]
    save.write_text('{"quests": {"2": 2}}', encoding="utf-8")
    saves.restore(name)
    assert json.loads(save.read_text(encoding="utf-8")) == {"quests": {"1": 1}}                      # 覆盖成备份的内容
    before = [b["name"] for b in saves.list() if b["name"].startswith("before_restore_")]
    assert len(before) == 1 and json.loads((tmp_path / "backups" / before[0]).read_text(encoding="utf-8")) == {"quests": {"2": 2}}     # 回档前的存档另存了
    for bad in ("../save_state.json", "nope.json", None, "save_20260101_000000.json"):                 # 不在备份列表里的名字（含路径穿越）都拒
        with pytest.raises(ValueError):
            saves.restore(bad)
    (tmp_path / "backups" / "save_20260101_000000.json").write_text("[1]", encoding="utf-8")
    with pytest.raises(ValueError):                                                                    # 备份不是存档
        saves.restore("save_20260101_000000.json")
    assert json.loads(save.read_text(encoding="utf-8")) == {"quests": {"1": 1}}                      # 失败不动存档


def test_http_saves_and_restart_need_a_supervisor(tmp_path):
    save = tmp_path / "save_state.json"
    save.write_text('{"quests": {"1": 1}}', encoding="utf-8")
    calls = []
    JSON = {"Content-Type": "application/json"}

    def serve(supervised):
        pools, _ = make(str(tmp_path))
        server = ThreadingHTTPServer(("127.0.0.1", 0), admin.handler(pools, admin.Saves(Store(str(save), ()), str(tmp_path / "b")), lambda: calls.append(1), supervised))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server

    def call(server, path, body=None):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (server.server_address[1], path), data=None if body is None else json.dumps(body).encode(), headers=JSON)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    plain = serve(False)
    try:
        status, data = call(plain, "/api/saves/backup", {})
        assert status == 200 and data["saves"][0]["name"] == data["name"]
        assert call(plain, "/api/info")[1] == {"supervised": False, "saves": True, "lang": "zh", "release": None}
        assert call(plain, "/api/restart", {})[0] == 400 and calls == []                                # 没人拉起就不自己退出
        status, data = call(plain, "/api/saves/restore", {"name": data["name"]})
        assert status == 400 and "手动重启" in data["error"]                                              # 回档做了，提示手动重启
    finally:
        plain.shutdown()
    managed = serve(True)
    try:
        assert call(managed, "/api/restart", {}) == (200, {"restarting": True}) and calls == [1]
        assert call(managed, "/api/saves/restore", {"name": "nope.json"})[0] == 400 and calls == [1]       # 回档失败不重启
    finally:
        managed.shutdown()


def test_save_can_be_exported_and_imported(tmp_path):
    save, calls = tmp_path / "save.json", []
    mine = {"currencies": {"1": 5}, "items": {}, "roles_owned": [201], "quests": {"101": {}}}
    save.write_text(json.dumps(mine), encoding="utf-8")
    pools, _ = make(str(tmp_path))
    server = ThreadingHTTPServer(("127.0.0.1", 0), admin.handler(pools, admin.Saves(Store(str(save), ()), str(tmp_path / "b")), lambda: calls.append(1), True))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % server.server_address[1]

    def post(body):
        req = urllib.request.Request(base + "/api/saves/import", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    with urllib.request.urlopen(base + "/api/saves/export?account=1") as r:
        assert "attachment" in r.headers["Content-Disposition"] and json.loads(r.read()) == mine
    for bad in (None, [], {}, {"items": {}}, dict(mine, quests={}), dict(mine, quests=[1]), dict(mine, items=[])):
        assert post({"account": 1, "save": bad}) == 400
    assert json.loads(save.read_text(encoding="utf-8")) == mine and not calls
    other = dict(mine, currencies={"1": 9}, note="x" * admin.MAX_BODY)
    assert post({"account": 1, "save": other}) == 200
    assert json.loads(save.read_text(encoding="utf-8")) == other and calls == [1]
    kept, = (tmp_path / "b").iterdir()
    assert kept.name.startswith("before_restore_") and json.loads(kept.read_text(encoding="utf-8")) == mine
    server.shutdown()


def test_http_accounts_have_separate_backups_and_resettable_passwords(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts_module, "ROUNDS", 1)
    accounts = accounts_module.Accounts(str(tmp_path / "accounts.json"), str(tmp_path / "saves"), ["quests"], str(tmp_path / "b"))
    store = accounts.store(1)
    accounts.register("Lloyd", "pass", 0)
    accounts.login("Lloyd", b"pass", 1)[1].save({"quests": {"1": 1}})
    pools, _ = make(str(tmp_path))
    server = ThreadingHTTPServer(("127.0.0.1", 0), admin.handler(pools, admin.Saves(store, str(tmp_path / "b")), lambda: None, True, accounts=accounts))
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(path, body=None):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (server.server_address[1], path), None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json"})
        try:
            return json.load(urllib.request.urlopen(req))
        except urllib.error.HTTPError as e:
            return e.code

    try:
        assert call("/api/accounts/register", {"name": "lloyd", "password": "pass"}) == 400
        call("/api/accounts/register", {"name": "Elie", "password": "pass"})
        accounts.login("Elie", b"pass", 2)[1].save({"quests": {"2": 2}})
        assert [a["name"] for a in call("/api/accounts")["accounts"]] == ["Lloyd", "Elie"]
        name = call("/api/saves/backup", {"account": 2})["name"]
        assert json.loads((tmp_path / "b" / "2" / name).read_text(encoding="utf-8"))["quests"] == {"2": 2}
        assert call("/api/saves")["saves"] == [] and [s["name"] for s in call("/api/saves?account=2")["saves"]] == [name]
        accounts.store(2).save({"quests": {"3": 3}})
        call("/api/saves/restore", {"account": 2, "name": name})
        assert accounts.store(2).load()["quests"] == {"2": 2} and store.load()["quests"] == {"1": 1}          # 只动选中的账号
        assert call("/api/saves/backup", {"account": 9}) == call("/api/saves?account=x") == call("/api/accounts/reset", {"account": 9}) == 400
        assert call("/api/accounts/rename", {"account": 2, "name": "Lloyd"}) == 400 and call("/api/accounts/rename", {"account": 2, "name": "Tio1"})["accounts"][1]["name"] == "Tio1"
        call("/api/accounts/reset", {"account": 2})
        assert accounts.login("Tio1", b"newpass", 3)[0] == 2
    finally:
        server.shutdown()


class EventsDesign:
    ROWS = {1: {"_id": 1, "_book": 3, "_chapter": 5, "_chapterStr": 100, "_dateStart": "202008131100", "_dateEnd": "202009031100"},
            2: {"_id": 2, "_book": 3, "_chapter": 5, "_chapterStr": 100, "_dateStart": "202008151100", "_dateEnd": "202009031100"},
            3: {"_id": 3, "_book": 3, "_chapter": 6, "_chapterStr": 101, "_dateStart": "202009151100", "_dateEnd": "202009301100"}}
    TEXT = {100: {"_id": 100, "_text": "桜まつり"}, 101: {"_id": 101, "_text": "字符串编号错误。我是来自字符串表的错误讯息"}}

    DUNGEONS = {1001: {"_id": 1001, "_instanceId": 1001, "_passLimit": "-1", "_bannerSortOrder": 99},
                1006: {"_id": 1006, "_instanceId": 1006, "_passLimit": "2", "_bannerSortOrder": 99}}
    CRON = {0: {"_action": 3, "_intargs": [1001, 17, 0, 0], "_wday": "", "_year": "2019", "_month": "10", "_day": "24"}}

    def table(self, name):
        return {"training_event": self.ROWS, "event_dungeon": self.DUNGEONS, "cron": self.CRON}.get(name, {})

    def row(self, name, rid):
        if name == "dgn_instance_info":
            return {"_instNameId": 200 + rid - 1000}
        return {**self.TEXT, 201: {"_text": "執行者の栄光"}, 206: {"_text": "白の姫救出大作戦"}}.get(rid) if name == "text_jp" else None


def test_events_lists_activities_with_names_and_saves_open_days_keeping_other_keys():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = os.path.join(tmp, "schedule.json")
        with open(cfg, "w", encoding="utf-8") as f:
            json.dump({"gacha_limited": [7]}, f)
        events = admin.Events(EventsDesign(), cfg)
        with isolated(cfg):
            items = events.items()
            assert [(it["key"], it["name"], it["stages"], it["days"]) for it in items] == [("3-5", "桜まつり", 2, 2), ("3-6", "（没有名字）", 1, 0)]
            events.save({"3-5": "2026-11-20"})
            assert json.load(open(cfg, encoding="utf-8")) == {"gacha_limited": [7], "training_event": {"3-5": "2026-11-20"}, "period": ""}
            assert events.state()["active"] == {"3-5": "2026-11-20"} and 1 <= events.state()["brawl_week"] <= 5 and len(events.state()["today"]) == 10
            for bad in ({"9-9": "2026-11-20"}, {"3-5": "2026-13-01"}, {"3-5": 5}, [], None):
                with pytest.raises(ValueError):
                    events.save(bad)
            events.save({})
            assert json.load(open(cfg, encoding="utf-8"))["training_event"] == {}


def test_events_http_get_and_post_are_local_json_only():
    with tempfile.TemporaryDirectory() as tmp:
        pools, cfg = make(tmp)
        pools.design = EventsDesign()
        with isolated(cfg):
            server = ThreadingHTTPServer(("127.0.0.1", 0), admin.handler(pools, supervised=False))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            base = "http://127.0.0.1:%d" % server.server_address[1]
            try:
                state = json.load(urllib.request.urlopen(base + "/api/events"))
                assert [it["key"] for it in state["items"]] == ["3-5", "3-6"]
                req = urllib.request.Request(base + "/api/events/active", json.dumps({"active": {"3-6": "2026-11-25"}}).encode(), {"Content-Type": "application/json"})
                assert json.load(urllib.request.urlopen(req))["active"] == {"3-6": "2026-11-25"}
                bad = urllib.request.Request(base + "/api/events/active", json.dumps({"active": {"x": "2026-11-25"}}).encode(), {"Content-Type": "application/json"})
                with pytest.raises(urllib.error.HTTPError) as e:
                    urllib.request.urlopen(bad)
                assert e.value.code == 400
            finally:
                server.shutdown()


def test_dungeons_list_candidates_with_original_dates_and_save_keeps_other_keys():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = os.path.join(tmp, "schedule.json")
        with open(cfg, "w", encoding="utf-8") as f:
            json.dump({"gacha_limited": [7], "event_dungeon": [1001]}, f)
        events = admin.Events(EventsDesign(), cfg)
        with isolated(cfg):
            assert events.dungeons() == [{"id": 1001, "name": "執行者の栄光", "start": "2019-10-24", "end": "2019-10-24", "active": True},
                                         {"id": 1006, "name": "白の姫救出大作戦", "start": "", "end": "", "active": False}]
            events.save_dungeons([1006])
            assert json.load(open(cfg, encoding="utf-8")) == {"gacha_limited": [7], "event_dungeon": [1006], "period": ""}
            assert [d["active"] for d in events.state()["dungeons"]] == [False, True]
            for bad in ([9999], ["1001"], [True], None):
                with pytest.raises(ValueError):
                    events.save_dungeons(bad)


def test_choosing_an_original_period_opens_its_pools_and_events_together():
    banners = [{"file": "a.png", "column": "購入コインガチャ", "start": "2020-08-12", "end": "2020-08-26", "names": ["バレンタイン・アネラス"]},
               {"file": "b.png", "column": "特設ガチャ", "start": "2020-08-19", "end": "2020-08-26", "names": ["デュバリィ", "緋のローゼリア"]}]
    with tempfile.TemporaryDirectory() as tmp:
        cfg = os.path.join(tmp, "schedule.json")
        with open(cfg, "w", encoding="utf-8") as f:
            json.dump({"campaign": ["x"], "gacha_limited": [30471], "event_dungeon": [1001]}, f)
        pools = admin.Pools(Design(TC.ROWS), cfg, tmp, TC.WIKI, banners)
        events = EventsDesign()
        with isolated(cfg):
            pools.items()                                                                              # 目录用假卡池表建好，活动换成假活动表
            pools.design = events
            server = ThreadingHTTPServer(("127.0.0.1", 0), admin.handler(pools, supervised=False))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            base = "http://127.0.0.1:%d" % server.server_address[1]

            def choose(start):
                return json.load(urllib.request.urlopen(urllib.request.Request(base + "/api/period", json.dumps({"start": start}).encode(), {"Content-Type": "application/json"})))
            try:
                state = json.load(urllib.request.urlopen(base + "/api/periods"))
                assert state["current"] == "" and [p["start"] for p in state["periods"]] == ["2020-08-12", "2020-08-19"]
                assert choose("2020-08-19")["current"] == "2020-08-19"
                with pytest.raises(urllib.error.HTTPError) as e:
                    choose("2020-08-20")
                assert e.value.code == 400
            finally:
                server.shutdown()
            with open(cfg, encoding="utf-8") as f:
                data = json.load(f)
            today = admin.business_day(admin.datetime.now(admin.timezone.utc))
            assert data["campaign"] == ["x"] and data["event_dungeon"] == [] and 30110 in data["gacha_limited"] and 30471 not in data["gacha_limited"]
            assert data["training_event"] == {"3-5": (today - timedelta(6)).isoformat()}           # 原版 08-13 开始，到 08-19 已经开了 6 天
            assert schedule.config()["period"] == "2020-08-19"
            admin.Events(events, cfg).save({})                                                          # 高级设置里改过：不再算某一期
            assert schedule.config()["period"] == ""
