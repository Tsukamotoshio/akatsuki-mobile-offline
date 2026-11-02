# -*- coding: utf-8 -*-
"""wa244：整合工具「奖励编辑」追加奖励账本回归。

R1 账本解析：tower/training/royale 三类、items/mira、非法值过滤
R2 RO.grant：物品 + 米拉实际到账
R3 训练结算预览：extend_reward_json 把追加物品塞进 Reward.items
R4 训练回城结算：_flush_pending 实发追加物品/米拉
R5 无限之塔：battle_reward 合并追加物品 + 米拉
"""
import copy
import io
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import currency as CUR      # noqa: E402
import items as IT          # noqa: E402
import quests as Q          # noqa: E402
import rewards as RW        # noqa: E402
import reward_overrides as RO  # noqa: E402
import training as T        # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []
        self.addr = "wa244"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def _real_state():
    with io.open(os.path.join(HERE, "save_state.json"),
                 encoding="utf-8") as f:
        return json.load(f)


def _set_overrides(data):
    tmpdir = tempfile.mkdtemp(prefix="wa244_ro_")
    path = os.path.join(tmpdir, "reward_overrides.json")
    with io.open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    old_path = RO.PATH
    old_cache = dict(RO._CACHE)
    RO.PATH = path
    RO._CACHE["mtime"] = None
    RO._CACHE["data"] = {}
    return tmpdir, old_path, old_cache


def _restore_overrides(tmpdir, old_path, old_cache):
    RO.PATH = old_path
    RO._CACHE.clear()
    RO._CACHE.update(old_cache)
    shutil.rmtree(tmpdir, ignore_errors=True)


DATA = {
    "version": 1,
    "tower": {"1": {"items": {"304001": 2}, "mira": 500}},
    "training": {"1002": {"items": {"304001": 3}, "mira": 10}},
    "royale": {"3011": {"items": {"1116": 4}}},
}

tmpdir, old_path, old_cache = _set_overrides(DATA)
try:
    # ---- R1 账本解析 ----
    assert RO.items("tower", 1) == {304001: 2}, RO.items("tower", 1)
    assert RO.mira("tower", 1) == 500
    assert RO.items("training", 1002) == {304001: 3}
    assert RO.items("royale", 3011) == {1116: 4}
    assert RO.items("tower", 999) == {}
    assert RO.mira("tower", 999) == 0
    dst = {}
    RO.merge_into(dst, "training", 1002)
    assert dst == {304001: 3}, dst
    print("R1 账本解析/合并 OK")

    # ---- R2 grant 实际到账 ----
    st = _real_state()
    c = FakeConn(st)
    before_items = IT.count(c, 304001)
    before_mira = CUR.get(c, 16)
    got = RO.grant(c, "training", 1002, tag="测试")
    assert got["items"] == {304001: 3}, got
    assert got["mira"] == 10, got
    assert IT.count(c, 304001) == before_items + 3, IT.count(c, 304001)
    assert CUR.get(c, 16) == before_mira + 10, CUR.get(c, 16)
    print("R2 RO.grant 物品+米拉到账 OK")

    # ---- R3 训练结算预览 ----
    c3 = FakeConn({"quickbattle": {"te": 1002, "quest": 41002,
                                   "trigger": 70001}})
    out = {"items": {}}
    T.extend_reward_json(c3, out)
    assert int(out["items"].get(304001, 0)) >= 3, out["items"]
    print("R3 训练结算预览含追加物品 OK")

    # ---- R4 训练回城结算实发 ----
    c4 = FakeConn(_real_state())
    c4.state["qb_pending"] = {"te": 1002, "quest": 0, "check": 0}
    old_gift = T._grant_stage_rewards
    old_food = T._grant_food_drops
    T._grant_stage_rewards = lambda conn, row: None
    T._grant_food_drops = lambda conn, te: {}
    try:
        before = IT.count(c4, 304001)
        before_mira = CUR.get(c4, 16)
        T._flush_pending(c4)
        assert IT.count(c4, 304001) == before + 3, IT.count(c4, 304001)
        assert CUR.get(c4, 16) == before_mira + 10, CUR.get(c4, 16)
    finally:
        T._grant_stage_rewards = old_gift
        T._grant_food_drops = old_food
    print("R4 训练回城结算实发 OK")

    # ---- R5 无限之塔 battle_reward ----
    c5 = FakeConn(_real_state())
    c5.state["battle_mobs"] = {"roles": [21], "lv": 5}
    c5.state["tower_battle"] = 1
    c5.state.pop("battle_rewarded", None)
    before_key = IT.count(c5, 304001)
    before_mira = CUR.get(c5, 16)
    rw = RW.battle_reward(c5)
    assert int(rw["items"].get("304001", 0)) >= 2, rw["items"]
    assert IT.count(c5, 304001) >= before_key + 2, IT.count(c5, 304001)
    assert CUR.get(c5, 16) == before_mira + 500, CUR.get(c5, 16)
    print("R5 无限之塔追加物品/米拉 OK")
finally:
    _restore_overrides(tmpdir, old_path, old_cache)

print("ALL OK（wa244 奖励编辑追加账本）")
