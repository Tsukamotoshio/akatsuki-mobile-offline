# -*- coding: utf-8 -*-
"""③⁷⁹j 探索地重复战斗 / 撤退耀晶片 自测（2026-10-17）。

用户实报（附 19:02 之后的服务器/客户端日志）：
  1. "利塔街道中级4采集不了，我试了1是正常的"
     → 客户端 BreakBoxCtrler._interactCount 计数卡死（BreakBoxCtrler.
       OnInteractAnimeFinish 只在 Success=true 时 --），HasInteractExecutable()
       恒 false → 圆盘（采集/剧情点）被
       "There has some break box interact is executabling" 拦下。
       服务器侧能做的：278 回包**永远 success=1**（无内容用 type=0），避免
       失败分支再把计数 +1。
  2. "探索地有时候会重复进两次战斗"
     → 同一 uid 的 S_INTERACT cmd2 连发两包（19:06:37/39、19:09:05/11）。
       修复：战斗进行中（in_battle）或本局已击破（dungeon_mob_done）时
       整包忽略；push_end_battle 胜利瞬间记账。
  3. "撤退的时候耀晶片还是显示在这里"（截图：クリアボーナス 宝石 +685）
     → 撤退 259 的 cashGetStatus/cashCount 改回 0/0。

覆盖：
  J1 in_battle 中的重复请求：零回包（连 258 都不回）；
  J2 已击破待抹除的重复请求：只补 514，不开战斗；
  J3 push_end_battle(win) 记账 / 输了不记 / 不重复；
  J4 撤退 259 载荷：cashGetStatus=0、cashCount=0；
  J5 破坏箱回包 success 恒 "1"（含已用/无数据分支）。
"""
import copy
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B
import dungeon as DU
import quests as Q

Q.persist = lambda conn: None
# 延迟抹除不启真线程
DU.push_remove_later = lambda conn, uid, kind, delay=4.0: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def cmd_pushes(conn, head):
    return [(s32, strs) for _, _, s32, strs in conn.pushes
            if s32 and s32[0] and s32[0][0] == head]


BASE = {"dungeon_section": 5046, "dungeon_floor_idx": 0,
        "dungeon_floor_name": "50501_00003", "quests": {}}

# J1 战斗进行中：重复包整包忽略（不推 258/不推战斗）
c = FakeConn(copy.deepcopy(BASE))
c.state["in_battle"] = True
DU.handler(c, [[2], [101000307, 1, 26, 13]], [["0", "0", "1"]])
assert c.pushes == [], ("战斗中的重复请求不得有任何回包", c.pushes)
print("J1 战斗中重复请求 -> 整包忽略 OK")

# J2 已击破待抹除：只补 514，不开第二场
# 2026-11-02：done 账改为按楼层分桶 {floor: [uid]}
c = FakeConn(copy.deepcopy(BASE))
c.state["dungeon_mob_done"] = {DU._cur_floor(c): ["101000106"]}
DU.handler(c, [[2], [101000106, 1, 12, 28]], [["0", "0", "0"]])
rem = cmd_pushes(c, DU.C_REMOVE_INTERACT)
assert len(c.pushes) == 1 and rem, ("应只推 514", c.pushes)
assert c.state.get("in_battle") is None, "不得开新战斗"
print("J2 已击破重复请求 -> 仅补 514 OK")

# J3 胜利瞬间记账；输了不记；重复不叠加
B.reward_json = lambda conn, win: {}
c = FakeConn({"dungeon_mob_uid": 101000307,
              "dungeon_mob_floor": "50501_00003", "battle_won": False})
B.push_end_battle(c, win=True)
assert "101000307" in (c.state.get("dungeon_mob_done") or {}).get(
    "50501_00003", []), c.state
B.push_end_battle(c, win=True)
assert sum(len(v) for v in c.state["dungeon_mob_done"].values()) == 1, c.state
c2 = FakeConn({"dungeon_mob_uid": 101000308,
               "dungeon_mob_floor": "50501_00003", "battle_won": False})
B.push_end_battle(c2, win=False)
assert not c2.state.get("dungeon_mob_done"), c2.state
print("J3 push_end_battle 记账（胜/负/去重）OK")

# J4 撤退 259：不显示耀晶片（0/0），即使本局捡了很多
c = FakeConn({"dungeon_loot": {"currency": {"35": 685}}})
DU.push_reward(c, DU.GAME_RETREAT, section_id=5046, rank="D",
               result_json="{}")
p = [x for x in c.pushes
     if x[2] and x[2][0] and x[2][0][0] == DU.C_REWARD][-1]
args = p[2][1]
assert args[2] == DU.GAME_RETREAT, args
assert args[3] == 0 and args[8] == 0, ("撤退不应显示耀晶片", args)
print("J4 撤退 259 cashGetStatus/cashCount=0/0 OK")

# J5 破坏箱回包 success 恒 "1"（无数据 / 已用）
c = FakeConn(copy.deepcopy(BASE))
DU._on_break_box(c, 999999999)
bp = cmd_pushes(c, DU.C_BREAK_BOX)
assert bp and bp[-1][1][0][0] == "1", ("无数据分支也必须 success=1", bp)
# ③⁸⁰ 続4：isLock 必须回 1 —— BreakBoxSpawner 的
# IBChangeTileMovableWithLock 用 IsLcok 当"可通行"，0 = 破坏后仍挡路。
assert bp[-1][0][1][2] == 1, ("278 首次回包 isLock 必须=1", bp[-1][0])
DU._on_break_box(c, 999999999)          # 已用分支
bp = cmd_pushes(c, DU.C_BREAK_BOX)
assert bp[-1][1][0][0] == "1", ("已用分支也必须 success=1", bp)
assert bp[-1][1][0][1] == "0", ("无内容走 type=0", bp)
assert bp[-1][0][1][2] == 1, ("已用分支 isLock 也应=1", bp[-1][0])
print("J5 破坏箱 278 success=1 / isLock=1（type=0 静默、破坏后可通行）OK")

print("ALL OK")
