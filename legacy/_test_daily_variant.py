# -*- coding: utf-8 -*-
"""③⁸⁹c 每日讨伐"同种变体"计数自测（2026-10-19）。

用户实报：20012【巨石の砦・西区画・中級】打完没完成。
实锤：目标是 100324 ボーンウォリアー ×5 + 100325 ボーンシューター ×3；
floor_mobs 在西区画刷的是同名同模型（modelInfo 42073/42077）的
100243/100244（Lv25 变体）。玩家确实打死了名字对的怪，但计数按 role id
匹配 → 永远不计数。

修复：on_enemy_killed 在**每日讨伐对应区段内**把同 modelInfo 的 role
变体计入目标 id；③⁸⁹d 起**手配魔獣**也按同种计入（459 的 100328 在
楼层里是同模型的 100269）。

覆盖：
  D1 西区画 5137：击破 100243×5 + 100244×3 → 计入 100324/100325 → 529；
     2s 后推 check 17012；
  D2 在别的区段（5001）击破同种变体 → 不计数（每日任务限定区段）；
  D3 直接击破目标 id（100324/100325）→ 正常计数；
  D4 手配魔獣 353：击破同种变体 100408（=100227 的变体）→ 计入；
  D5 无关怪 → 不计数。
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quests as Q

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def qstate(qid, pending, completed, section, status=3):
    return {"quests": {str(qid): {"id": qid, "status": status,
                                 "pending_step": pending,
                                 "completed_step": completed,
                                 "pending_step_data": {}}},
            "dungeon_section": section,
            "scene_last_ts": 0}


def q529(c):
    out = []
    for m, u32, s32, strs in c.pushes:
        if u32 and len(u32) > 1 and u32[0] == [529]:
            out.append((u32[1], strs))
    return out


def triggers(c):
    out = []
    for m, u32, s32, strs in c.pushes:
        if u32 and len(u32) > 1 and u32[0] == [512]:
            out.append(u32[1])
    return out


# 数据前置：变体表必须存在且同名同模型
sp = Q._role_species()
assert sp.get("100243") == sp.get("100324") == 42073, sp.get("100243")
assert sp.get("100244") == sp.get("100325") == 42077, sp.get("100244")
drec = Q._daily_sites_data().get("20012") or {}
assert 5137 in [int(x) for x in (drec.get("sections") or [])], drec
print("D0 role_species / daily_sites 数据 OK")

# D1 西区画：同种变体计入
c = FakeConn(qstate(20012, 1, 0, 5137))
roles = [100243] * 5 + [100244] * 3
assert Q.on_enemy_killed(c, roles) is True
q = c.state["quests"]["20012"]
km = q["pending_step_data"].get("killed_mobs") or {}
assert km.get("100324") == 5, km
assert km.get("100325") == 3, km
assert q529(c), c.pushes
time.sleep(2.6)
assert [1, 17012] in triggers(c), c.pushes
print("D1 100243×5 + 100244×3 → 100324/100325 计数 + 529 + check 17012 OK")

# D2 别的区段不算
c = FakeConn(qstate(20012, 1, 0, 5001))
assert Q.on_enemy_killed(c, roles) is False
q = c.state["quests"]["20012"]
assert not (q["pending_step_data"].get("killed_mobs") or {}), q
assert not q529(c), c.pushes
print("D2 区段外同种变体不计数 OK")

# D3 直接击破目标 id
c = FakeConn(qstate(20012, 1, 0, 5137))
assert Q.on_enemy_killed(c, [100324] * 5 + [100325] * 3) is True
km = c.state["quests"]["20012"]["pending_step_data"]["killed_mobs"]
assert km.get("100324") == 5 and km.get("100325") == 3, km
print("D3 目标 id 直接计数 OK")

# D4 手配魔獣 353：同种变体也计入（③⁸⁹d 起与每日同规则；459 的 100328
# 与楼层 100269 同 modelInfo，必须按同种计数）
c = FakeConn(qstate(353, 1, 0, 5058))
assert Q.on_enemy_killed(c, [100408]) is True
km = c.state["quests"]["353"]["pending_step_data"].get("killed_mobs") or {}
assert km.get("100227") == 1, km
print("D4 手配魔獣同种变体计入 OK")

# D5 无关怪不计数
c = FakeConn(qstate(20012, 1, 0, 5137))
assert Q.on_enemy_killed(c, [100321, 100327]) is False
q = c.state["quests"]["20012"]
assert not (q["pending_step_data"].get("killed_mobs") or {}), q
print("D5 无关怪不计数 OK")

print("ALL OK")
