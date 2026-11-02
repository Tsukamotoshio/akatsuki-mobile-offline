# -*- coding: utf-8 -*-
"""2026-10-27 用户 wa303 批次离线测试。

覆盖：
  O1 OnOffShip（S_ROLE 259）→ 回 515，船员从舱室撤下（「游戏卡住了」根因）
  F1 友情池（priceType=-3）单抽/十连在友情点 0 时也能抽（离线免收）
  R1 回想战斗 2101-2121 → recollection_scenes.json 背景映射
  T1 新人訓練 37：回想通关 cum_recollect +1；老档按已完成 421xx 自愈
  D1 毒/炎伤/冻结每回合伤害 8%/8%/6%
"""
import copy
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import quests as Q          # noqa: E402
Q.persist = lambda conn: None
import battle as B          # noqa: E402
import training as T        # noqa: E402
import achv as A            # noqa: E402
import handlers as H        # noqa: E402
import player_data as PD    # noqa: E402
import currency as CUR      # noqa: E402

real = json.load(io.open(os.path.join(HERE, "save_state.json"),
                         encoding="utf-8"))


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))

    def last(self, cmd):
        for p in reversed(self.pushes):
            if p[1] and int(p[1][0][0]) == int(cmd):
                return p
        return None


# ---- O1 OnOffShip 259 → 515 + 撤下船员 ----
s = copy.deepcopy(real)
c = FakeConn(s)
inst = {int(pid): uid for pid, uid, _rid in PD.role_instances(c)}
# 找一只在舱室里的实例（存档里有複製体/本体船员）
target_uid = None
target_pid = None
for slot, cab in (s.get("airship") or {}).get("cabins", {}).items():
    for u in cab.get("crew") or []:
        for pid, uid in inst.items():
            if uid == u:
                target_uid, target_pid = uid, pid
                break
        if target_uid:
            break
    if target_uid:
        break
assert target_uid and target_pid, "存档里没有可测试的船员"
H.h_role(c, [[259], []], [], [], [[json.dumps({str(target_pid): 0})]])
assert c.last(515), "259 必须回 515，否则客户端 EditTeam loading 永远转圈"
assert target_uid not in [u for cab in s["airship"]["cabins"].values()
                          for u in (cab.get("crew") or [])], target_uid
print("O1 OK：259 OnOffShip → 515，船员 %s 已撤下" % target_uid)

# ---- F1 友情池 0 友情点也能抽 ----
s2 = copy.deepcopy(real)
s2.setdefault("currencies", {})["48"] = [0, 0]
c2 = FakeConn(s2)
_orig_roll, _orig_grant = H._roll_gacha, H._grant_rolled_roles
H._roll_gacha = lambda box_id, mtype, num, conn=None: [11, 21]
H._grant_rolled_roles = lambda conn, rolled: ["role-local-11", "role-local-21"]
try:
    H.h_gacha(c2, [[1], [31, 2, 1]], [], [], [])
finally:
    H._roll_gacha, H._grant_rolled_roles = _orig_roll, _orig_grant
p = c2.last(2)
assert p and int(p[1][1][0]) == 0, p
assert int(p[1][1][1]) == 0, p           # errno 0
assert CUR.get(c2, 48) == 0               # 没有扣友情点
print("F1 OK：友情池十连在友情点=0 时成功（离线免收），errno=0")

# ---- R1 回想背景映射 ----
assert T._recollection_scene(2001) == 41
assert T._recollection_scene(2004) == 10
assert T._recollection_scene(2101) == 41
assert T._recollection_scene(2104) == 10
assert T._recollection_scene(2110) == 1
assert T._recollection_scene(2121) == 45
assert T._recollection_scene(1001) == 0   # 普通训练不覆盖
print("R1 OK：回想书页 2001-2021 / 2101-2121 背景映射")

# ---- T1 新人訓練 37 ----
s3 = copy.deepcopy(real)
s3["quickbattle"] = {"te": 2101, "quest": 42101, "trigger": 80001}
s3["achv_cum"] = {}
c3 = FakeConn(s3)
T.after_battle(c3, 80001)
assert int((s3.get("achv_cum") or {}).get("cum_recollect") or 0) == 1, \
    s3.get("achv_cum")
# 老档自愈：已完成 3 场回想但计数为空
s4 = {"quests": {str(q): {"id": q, "status": 4}
                 for q in (42101, 42102, 42103)}, "achv_cum": {}}
c4 = FakeConn(s4)
assert A.heal_recollect(c4) == 3, s4["achv_cum"]
assert int(s4["achv_cum"]["cum_recollect"]) == 3
print("T1 OK：回想通关 cum_recollect +1；老档 3 场 → 自愈 3（9537）")

# ---- N1 指名召集计数 → 新人訓練 43 ----
sN = copy.deepcopy(real)
sN.setdefault("achv_cum", {})["cum_gacha_named"] = 19
sN.setdefault("items", {})["1147"] = {"a": 100, "slot": 44, "bp": 9}
sN.setdefault("achievements", {}).pop("9543", None)
cN = FakeConn(sN)
H.h_role_shop(cN, [[272], [31, 2, 1]], [], [], [])
assert int(sN["achv_cum"]["cum_gacha_named"]) == 20, sN["achv_cum"]
assert "9543" in (sN.get("achievements") or {}), sN.get("achievements")
print("N1 OK：指名召集 ×1 → cum_gacha_named 19→20，9543 授予")
s5 = {"achievements": {"9543": 1}, "achv_cum": {}}
c5 = FakeConn(s5)
assert A.heal_named(c5) == 20, s5["achv_cum"]
assert int(s5["achv_cum"]["cum_gacha_named"]) == 20
print("N2 OK：9543 已达成但计数为空 → 自愈 cum_gacha_named=20")

# ---- D1 DOT 8/8/6 ----
assert B.STATUS_DOT_PCT == {1046: 8, 1047: 8, 1048: 6}, B.STATUS_DOT_PCT
print("D1 OK：毒 8% / 炎伤 8% / 冻结 6%")

print("ALL OK — wa303")
