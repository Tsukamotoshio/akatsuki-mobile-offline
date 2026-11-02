# -*- coding: utf-8 -*-
"""③⁸² 大乱闘攻略阵容（royale_rosters.json）回归。

覆盖：
  R1 48 个 book2 战斗关都有阵容；
  R2 第1章第1关 = サラ + ハロウィン・ブルブラン；
  R3 第1章第8关 = サラ + 4 名協力者（5 只）；
  R4 第2章第3关 = シャロン BOSS + 協力者シャロン（同角色两只）；
  R5 第3章第8关 = トヴァル + エリオット/ツァイト/ユーシス/キリカ；
  R6 trigger_mob_spec 读合并后的 roster（roles/hps/spds/uids 对齐）。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B
import items as IT
import quests as Q
import training as T

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "royale_rosters.json"), encoding="utf-8") as f:
    ROY = json.load(f)

with open(os.path.join(HERE, "training_events.json"), encoding="utf-8") as f:
    TE = json.load(f)

# R1
book2 = [tid for tid, row in TE.items()
         if int(row.get("_book") or 0) == 2 and int(row.get("_type") or 0) == 1]
assert len(book2) == 48, len(book2)
assert len(ROY) == 48, len(ROY)
print("R1 OK：48 关都有阵容")

# R2
r = ROY["8011"]
assert [e["name"] for e in r["roster"]] == ["サラ", "ハロウィン・ブルブラン"], r
assert [e["role"] for e in r["roster"]] == [18803, 14501], r
print("R2 OK：8011 サラ + ハロウィン・ブルブラン")

# R3
r = ROY["8018"]
assert len(r["roster"]) == 5, r
assert [e["name"] for e in r["roster"]] == [
    "サラ", "エオリア", "リゾート・サーシャ", "教官・ミレイユ",
    "ハロウィン・ブルブラン"], r
print("R3 OK：8018 5 只")

# R4
r = ROY["8023"]
names = [e["name"] for e in r["roster"]]
assert names[0] == "シャロン" and names.count("シャロン") == 2, r
assert len(r["roster"]) == 3, r
print("R4 OK：8023 シャロン BOSS + 協力者シャロン")

# R5
r = ROY["8038"]
assert [e["name"] for e in r["roster"]] == [
    "トヴァル", "エリオット", "ツァイト", "ユーシス", "キリカ"], r
print("R5 OK：8038 トヴァル + 4 名")

# R6：所有条目数值合法
for mg, tab in ROY.items():
    ros = tab["roster"]
    assert ros, mg
    for e in ros:
        assert int(e["role"]) > 0 and float(e["hp"]) > 0, (mg, e)
        assert float(e["spd"]) > 0 and int(e["atk"]) > 0, (mg, e)
print("R6a OK：角色/HP/SPD/ATK 均合法")

# R6b：trigger_mob_spec 读到合并后的 roster
# wa252：大乱闘数值按章节加强（BOSS 第1位 ×1.5 HP），阵容/atk 保持不变。
spec = B.trigger_mob_spec(None, 8011, 310, 80111)
assert spec and spec.get("roster") is None
ros = ROY["8011"]["roster"]
assert spec["roles"] == [e["role"] for e in ros], spec
assert spec["hps"] == [135000.0, 90000.0], spec["hps"]
assert spec["spds"] == [55.0, 55.0], spec["spds"]
assert len(set(spec["uids"])) == len(ros), spec
assert spec["atk_list"] == [e["atk"] for e in ros], spec
assert len(spec.get("enemy_roles") or []) == len(ros), spec.get("tuned")
print("R6 OK：trigger_mob_spec roster %s（BOSS HP135000/協力者90000）"
      % spec["roles"])

# R7 角色推荐状映射（不是 1116 みっしぃ）
for te, want in ((3011, 1203), (3021, 1195), (3031, 1227),
                 (3041, 1203), (3051, 1195), (3061, 1227)):
    got = T._royale_letter_iid(T.stage(te) or {})
    assert got == want, (te, got, want)
print("R7 OK：大乱闘角色推荐状 1203/1195/1227")

# R8 30% 额外掉落：命中后写进战后奖励列表（out.items），回城再实发
c = FakeConn({"items": {}, "item_slot_next": 1, "roles_owned": [],
              "quickbattle": {"te": 3051, "quest": 43051, "trigger": 80151}})
out = {"items": {}}
old_rate = T.ROYALE_EXTRA_DROP_RATE
T.ROYALE_EXTRA_DROP_RATE = 1.0
try:
    T.extend_reward_json(c, out)
finally:
    T.ROYALE_EXTRA_DROP_RATE = old_rate
assert out["items"].get(1195) == 1, out
assert c.state.get("qb_extra_letter") == 1195, c.state
# 隔离额外掉落：跳过关卡礼盒/食材，只验证 qb_extra_letter 的实发
_old_grant = T._grant_stage_rewards
_old_food = T._grant_food_drops
T._grant_stage_rewards = lambda conn, row: None
T._grant_food_drops = lambda conn, te: {}
try:
    c.state["qb_pending"] = {"te": 3051, "quest": 0, "check": 0}
    T._flush_pending(c)
finally:
    T._grant_stage_rewards = _old_grant
    T._grant_food_drops = _old_food
assert IT.count(c, 1195) == 1, IT.count(c, 1195)
print("R8 OK：额外推荐状进奖励列表 + 回城实发 %s" % 1195)

print("ALL OK")
