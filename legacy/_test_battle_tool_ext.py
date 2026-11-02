# -*- coding: utf-8 -*-
"""战斗工具扩展：敌方站位 / 全场状态 / 敌方被动（2026-10-21，用户第 6/7/8 条）。

T1 mob_overrides 楼层级字段（_enemy_statuses / _enemy_passives）与 uid 站位；
T2 dungeon.mob_spec_for 把站位/状态/被动带进 spec（mob_overrides 热载入）；
T3 battle.deployment_map 优先用 spec["positions"]；
T4 _normalize_status_spec：数字/list/dict 三种写法；
T5 _apply_enemy_config：每个敌人各推 513，pstatus 记回合；
T6 _status_tick 对敌方 uid 推 515，到期推 514。
"""
import io
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import battle as B          # noqa: E402
import dungeon as DU        # noqa: E402
import mob_overrides as MO  # noqa: E402

FLOOR = "50001_00001"
TMP = os.path.join(HERE, "_tmp_mo_ext.json")


class FakeConn:
    def __init__(self, mobs=None):
        self.state = {"battle_mobs": mobs} if mobs else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


# 测试隔离：我方 0 人，敌人 2 只（Order 0/1）
B.player_starter_roles = lambda conn=None: []
B.bench_roles = lambda conn=None: []


def write_overrides(data):
    with io.open(TMP, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.utime(TMP, None)


old_path = MO._PATH
MO._PATH = TMP
MO._cache["mtime"] = None
TEST_UID = sorted((DU.FLOOR_MOBS.get(FLOOR) or {}).keys())[0]
try:
    # ---- T1 楼层级字段 ----------------------------------------------------
    write_overrides({"floors": {
        FLOOR: {
            "_enemy_statuses": [{"id": 1, "params": [3, 2, 0, 0, 0, 0]}],
            "_enemy_passives": [2474],
            TEST_UID: {"positions": [[7, 4, 1], [9, 5, 1]]},
        }}})
    assert MO.enemy_statuses(FLOOR, TEST_UID) == [
        {"id": 1, "params": [3, 2, 0, 0, 0, 0]}], MO.enemy_statuses(FLOOR)
    assert MO.enemy_passives(FLOOR, TEST_UID) == [2474]
    assert MO.enemy_positions(FLOOR, TEST_UID) == [[7, 4, 1], [9, 5, 1]]
    print("T1 OK：楼层级状态/被动 + uid 站位读取")

    # ---- T2 mob_spec_for --------------------------------------------------
    info = (DU.FLOOR_MOBS.get(FLOOR) or {}).get(TEST_UID)
    class C2:
        state = {"dungeon_section": 5001, "dungeon_floor_idx": 0,
                 "dungeon_floor_names": [FLOOR]}
        pushes = []
        def push(self, *a, **kw):
            self.pushes.append((a, kw))
    spec = DU.mob_spec_for(C2(), TEST_UID)
    assert spec.get("positions") == [[7, 4, 1], [9, 5, 1]], spec.get("positions")
    assert spec.get("enemy_statuses") == [
        {"id": 1, "params": [3, 2, 0, 0, 0, 0]}], spec.get("enemy_statuses")
    assert spec.get("enemy_passives") == [2474], spec.get("enemy_passives")
    print("T2 OK：mob_spec_for -> positions/enemy_statuses/enemy_passives")

    # ---- T3 deployment_map ------------------------------------------------
    mobs = {"roles": [100025, 100026], "uids": ["e0", "e1"],
            "positions": [[7, 4, 1], [11, 8, 6]]}
    dm = B.deployment_map(FakeConn(mobs))
    assert dm["0"]["position"] == {"x": 7, "y": 4}, dm
    assert dm["1"]["position"] == {"x": 11, "y": 8}, dm
    assert dm["1"]["direction"] == 6, dm
    print("T3 OK：deployment_map 用自定义敌方站位（7,4）/（11,8）")

    # ---- T4 status spec ---------------------------------------------------
    sp = B._normalize_status_spec(1)
    assert sp["id"] == 1 and sp["turns"] == 3, sp
    sp2 = B._normalize_status_spec([1, 5, 2, 0, 0, 0, 0])
    assert sp2["params"][0] == 5 and sp2["turns"] == 5, sp2
    sp3 = B._normalize_status_spec({"id": 1, "turns": 7})
    assert sp3["turns"] == 7, sp3
    print("T4 OK：状态写法 数字/list/dict 均可解析")

    # ---- T5 apply enemy statuses -----------------------------------------
    adds = B._skill_adds()
    passive = None
    for sid, rows in adds.items():
        if rows:
            passive = int(sid)
            break
    assert passive, "skill_adds 为空"
    mobs = {"roles": [100025, 100026], "uids": ["e0", "e1"],
            "enemy_statuses": [{"id": 1, "params": [3, 2, 0, 0, 0, 0]}],
            "enemy_passives": [passive]}
    c = FakeConn(mobs)
    n = B._apply_enemy_config(c)
    assert n >= 2, n
    ids = [p[1][0][0] for p in c.pushes if p[0] == B.R.C_STATUS]
    assert ids and all(x == 513 for x in ids), ids
    assert str(0) in c.state["pstatus"] and str(1) in c.state["pstatus"], c.state
    print("T5 OK：%d 个敌人挂 %d 条状态，全部推 513" % (2, len(c.state["pstatus"]["0"])))

    # ---- T6 enemy status tick/remove -------------------------------------
    c = FakeConn({"roles": [100025], "uids": ["e0"]})
    c.state["pstatus"] = {"0": [{"id": 1, "case": 516,
                                 "params": [2, 2, 0, 0, 0, 0],
                                 "left": 2, "fresh": False}]}
    B._status_tick(c, 0)
    cmds = [p[1][0][0] for p in c.pushes if p[0] == B.R.C_STATUS]
    assert cmds == [515], cmds
    B._status_tick(c, 0)
    cmds = [p[1][0][0] for p in c.pushes if p[0] == B.R.C_STATUS]
    assert cmds == [515, 514], cmds
    assert "0" not in c.state["pstatus"], c.state["pstatus"]
    print("T6 OK：敌方状态 Tick 515 -> 到期 Remove 514")
finally:
    MO._PATH = old_path
    MO._cache["mtime"] = None
    try:
        os.remove(TMP)
    except OSError:
        pass

print("ALL OK")
