# -*- coding: utf-8 -*-
"""探索地同 uid 跨层误判已击破（2026-11-02，线上玩家 noah1391762）。

实报：bug #22「boss迷宫不触发战斗」（地下空間A区画・上級1，section 5009）。
真相：怪 uid 只在单层内唯一——
  * 第 2 层 50103_00003 的普通怪 = 101000173
  * BOSS 层 50153_00000 的 BOSS    = 101000173
玩家 13:13 在第 2 层打掉普通怪后进 BOSS 层，服务器把 BOSS 当成
「已击破待抹除」→ 不开战、补推 514 把 BOSS 抹掉（日志实锤：
`忽略重复战斗请求 uid=101000173（已击破待抹除，floor=50153_00000）`）。

修复：`dungeon_mob_done` 从整局平铺 list 改为按楼层分桶 {floor: [uid]}；
`dungeon_mob_floor` 在开战瞬间记录。

覆盖：
  U1 上层同 uid 不影响本层：BOSS 层仍计算为"有怪"
  U2 上层同 uid -> BOSS 层可以正常开战（不再被忽略/抹除）
  U3 本层真·重复请求仍然拦下（只补 514）
  U4 push_end_battle 胜利记账落到开战楼层
  U5 旧格式（list）不炸：按空账处理
"""
import copy
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B          # noqa: E402
import dungeon as DU        # noqa: E402
import quests as Q          # noqa: E402

Q.persist = lambda conn: None
DU.push_remove_later = lambda conn, uid, kind, delay=4.0: None
B.reward_json = lambda conn, win: {}

FAIL = []


def chk(cond, name, detail=""):
    print(("PASS " if cond else "FAIL ") + name
          + (" " + str(detail) if detail else ""))
    if not cond:
        FAIL.append(name)


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def cmd_pushes(conn, head):
    return [(s32, strs) for _, _, s32, strs in conn.pushes
            if s32 and s32[0] and s32[0][0] == head]


def boss_state(done=None):
    """section 5009 抽到 50102_00004 / 50103_00003，当前在 BOSS 层。"""
    st = {
        "dungeon_section": 5009,
        "dungeon_floor_idx": 2,
        "dungeon_floor_names": ["50102_00004", "50103_00003"],
        "dungeon_mob_done": done if done is not None else {},
        "quests": {},
    }
    return st


_orig_spec = DU.mob_spec_for
_orig_run = B.run_auto_battle
_started = []
try:
    DU.mob_spec_for = lambda conn, uid: {}
    B.run_auto_battle = lambda conn, spec: _started.append(
        (conn.state.get("dungeon_mob_uid"),
         conn.state.get("dungeon_mob_floor")))

    # ---- U1 上层同 uid 不影响本层 -------------------------------------
    c = FakeConn(boss_state({"50103_00003": ["101000173"]}))
    chk(DU._cur_floor(c) == "50153_00000", "U1a 当前层 = BOSS 层",
        DU._cur_floor(c))
    chk(DU._explore_mobs_left(c) == ["101000173"],
        "U1b 上层击破不误伤本层 BOSS", DU._explore_mobs_left(c))

    # ---- U2 上层同 uid -> BOSS 正常开战 --------------------------------
    c = FakeConn(boss_state({"50103_00003": ["101000173"]}))
    _started[:] = []
    DU.handler(c, [[2], [101000173, 1, 33, 52]], [["0", "0", "0"]])
    chk(_started == [(101000173, "50153_00000")],
        "U2a BOSS 战正常开打", _started)
    chk(not cmd_pushes(c, DU.C_REMOVE_INTERACT),
        "U2b 不应推 514 抹除 BOSS", c.pushes)

    # ---- U3 本层真重复仍拦下 ------------------------------------------
    c = FakeConn(boss_state({"50153_00000": ["101000173"]}))
    _started[:] = []
    DU.handler(c, [[2], [101000173, 1, 33, 52]], [["0", "0", "0"]])
    rem = cmd_pushes(c, DU.C_REMOVE_INTERACT)
    chk(_started == [], "U3a 同层重复不开战", _started)
    chk(len(c.pushes) == 1 and rem, "U3b 只补 514", c.pushes)

    # ---- U4 胜利记账落到开战楼层 --------------------------------------
    c = FakeConn({"dungeon_mob_uid": 101000173,
                  "dungeon_mob_floor": "50153_00000",
                  "battle_won": False,
                  "dungeon_mob_done": {"50103_00003": ["101000173"]}})
    B.push_end_battle(c, win=True)
    dm = c.state.get("dungeon_mob_done") or {}
    chk(dm.get("50153_00000") == ["101000173"],
        "U4a 记在 BOSS 层桶", dm)
    chk(dm.get("50103_00003") == ["101000173"],
        "U4b 第2层桶不受影响", dm)

    # ---- U5 旧格式 list 不炸 ------------------------------------------
    c = FakeConn(boss_state(["101000173"]))       # 旧格式
    chk(DU._explore_mobs_left(c) == ["101000173"],
        "U5a 旧 list 格式按空账处理（不误判）", DU._explore_mobs_left(c))
finally:
    DU.mob_spec_for = _orig_spec
    B.run_auto_battle = _orig_run

print()
print("ALL OK — dungeon mob uid cross-floor" if not FAIL
      else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
