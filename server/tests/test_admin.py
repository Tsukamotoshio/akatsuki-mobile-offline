"""管理页（server/admin）：目录筛选、保存配置、HTTP 的本机和格式限制。不依赖游戏数据，表是假的。"""
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server import admin                                    # noqa: E402
from server.services import schedule                         # noqa: E402
from server.tests import test_gacha_catalog as TC            # noqa: E402

BOXES = [{"_id": 30100, "_gachaGroupId": 30100, "_endTime": "202301010000"}, {"_id": 30101, "_gachaGroupId": 30101, "_endTime": "202301010000"},
         {"_id": 30102, "_gachaGroupId": 30102, "_endTime": "202301010000"}, {"_id": 30110, "_gachaGroupId": 30110, "_endTime": "202301010000"},
         {"_id": 30471, "_gachaGroupId": 30120, "_endTime": "202306300000"},                       # 现有的限定池：卡池号和组号不同
         {"_id": 5, "_gachaGroupId": 30130, "_endTime": "205001010000"}]                           # 常驻池：不在目录里


class Design(TC.Design):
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


def test_save_writes_schedule_keeps_other_keys_and_rejects_unknown_boxes():
    with tempfile.TemporaryDirectory() as tmp:
        pools, cfg = make(tmp)
        with open(cfg, "w", encoding="utf-8") as f:
            json.dump({"campaign": ["x"], "gacha_limited": [30471, 5]}, f)                              # 5：配置里原来就留着的、目录里没有的号
        with isolated(cfg):
            pools.save([30102, 30102, 30471, 5])                                                        # 原样带回来不拒
            with open(cfg, encoding="utf-8") as f:
                assert json.load(f) == {"campaign": ["x"], "gacha_limited": [5, 30102, 30471]}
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


def test_start_survives_a_taken_port():
    import socket
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        assert admin.start({"admin_port": taken.getsockname()[1]}, Design(TC.ROWS)) is None            # 端口被占：只记日志，游戏服照常
    assert admin.start({"admin_port": 0}, Design(TC.ROWS)) is None
