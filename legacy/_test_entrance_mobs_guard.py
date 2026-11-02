# -*- coding: utf-8 -*-
"""关底球清怪前拦截（2026-11-01，U020）。

用户实报 long021：3x 跑图时当前层「魔獣討伐数 0/1」先撞到关底球，
服务器直接推进/结算 -> 客户端状态错乱卡住；撤退重进正常。

修复：普通探索地 `_on_entrance` 前检查 FLOOR_MOBS 里当前层是否还有
未击破的怪；有就回空交互（uid=0, enable=0），不推进/不结算。

E1 有怪未清 -> 列出剩余
E2 全清 -> 空
E3 非探索地 section -> 不拦
E4 楼层无 FLOOR_MOBS 数据 -> 不拦
E5 重复/脏 done 账 -> 仍正确
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dungeon as D  # noqa: E402

FAIL = []


def chk(cond, name, detail=""):
    print(("PASS " if cond else "FAIL ") + name
          + (" " + str(detail) if detail else ""))
    if not cond:
        FAIL.append(name)


class FakeConn:
    def __init__(self, state=None):
        self.state = state or {}


_orig_cur = D._cur_floor
_orig_mobs = D.FLOOR_MOBS
_orig_is = D._is_explore_section
try:
    D.FLOOR_MOBS = {"5003_00001": {"101000001": {}, "101000002": {}}}
    D._cur_floor = lambda conn: "5003_00001"
    D._is_explore_section = lambda sec: int(sec) == 5003

    # ---- E1 ------------------------------------------------------------
    # 2026-11-02：done 账改为按楼层分桶 {floor: [uid]}
    c = FakeConn({"dungeon_section": 5003,
                  "dungeon_mob_done": {"5003_00001": ["101000001"]}})
    left = D._explore_mobs_left(c)
    chk(left == ["101000002"], "E1 有怪未清 -> 列出剩余", left)

    # ---- E2 ------------------------------------------------------------
    c = FakeConn({"dungeon_section": 5003,
                  "dungeon_mob_done": {"5003_00001": ["101000001",
                                                      "101000002"]}})
    chk(D._explore_mobs_left(c) == [], "E2 全清 -> 空", D._explore_mobs_left(c))

    # ---- E3 ------------------------------------------------------------
    c = FakeConn({"dungeon_section": 60001,
                  "dungeon_mob_done": {}})
    chk(D._explore_mobs_left(c) == [], "E3 非探索地 section -> 不拦",
        D._explore_mobs_left(c))

    # ---- E4 ------------------------------------------------------------
    D.FLOOR_MOBS = {"5003_00001": {}}
    c = FakeConn({"dungeon_section": 5003,
                  "dungeon_mob_done": {}})
    chk(D._explore_mobs_left(c) == [], "E4 楼层无怪数据 -> 不拦",
        D._explore_mobs_left(c))

    # ---- E5 ------------------------------------------------------------
    D.FLOOR_MOBS = {"5003_00001": {"101000001": {}, "101000002": {}}}
    c = FakeConn({"dungeon_section": 5003,
                  "dungeon_mob_done": {"5003_00001": ["101000001",
                                                     "101000001", 101000002]}})
    chk(D._explore_mobs_left(c) == [], "E5 脏 done 账仍正确",
        D._explore_mobs_left(c))

    # ---- E6（2026-11-02）同 uid 跨层：别的层的击破账不影响本层 ----------
    D.FLOOR_MOBS = {"5003_00001": {"101000173": {}},
                    "5003_00002": {"101000173": {}}}
    c = FakeConn({"dungeon_section": 5003,
                  "dungeon_mob_done": {"5003_00001": ["101000173"]}})
    D._cur_floor = lambda conn: "5003_00002"
    chk(D._explore_mobs_left(c) == ["101000173"],
        "E6 上层的同 uid 不误伤本层怪", D._explore_mobs_left(c))
finally:
    D._cur_floor = _orig_cur
    D.FLOOR_MOBS = _orig_mobs
    D._is_explore_section = _orig_is

print()
print("ALL OK — entrance mobs guard" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
