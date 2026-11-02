# -*- coding: utf-8 -*-
"""自动训练（Rush / cmd4）自测。

客户端：PanelQuickBattle.RushButtonOnClickAction -> SendRushReq
  -> PlayerTrainingEvent.HandleRushReplyCmd(intArgs=[errno, te, exp],
     strArgs[0]=GiftBoxResultInfo)
服务器：★3 已达成 + 自動訓練チケット(98)×1 + AP -> 直接发奖并回 cmd20。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rpc_ids as R
import training as T
import quests as Q
import items as IT
import energy as E
import currency as C


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


Q.persist = lambda conn: None


def prep(stars=True, ticket=True, ap=100, ent=None):
    c = FakeConn()
    # 等级固定 Lv110，避免 540 经验触发升级 → AP 回满（真实存档就是 Lv110）
    c.state["player_lv"] = 110
    c.state["player_xp"] = 0
    c.state["energies"] = {"1": ap}
    if stars:
        c.state["achievements"] = {"100020": 1, "100050": 1, "100080": 1}
    if ticket:
        IT.grant(c, 98, 1)
    if ent:
        c.state["qb_entrance"] = dict(ent)
    c.pushes = []
    return c


def last(c):
    ps = [p for p in c.pushes if p[0] == R.C_TRAINING_EVENT]
    assert ps, "没有 C_TRAINING_EVENT 回包"
    return ps[-1]


# ---- R1 成功：1012（★3 + 票 + AP） --------------------------------------
c = prep()
before_items = {iid: IT.count(c, iid) for iid in (1116, 1077, 131)}
before_mira = C.get(c, 16)
before_xp = int(c.state.get("player_xp") or 0)
T.handle(c, [[4], [1012, 30056]], [[900]], [], [])
p = last(c)
assert p[1] == [[20], [0, 1012, 540]], p
assert p[2] == [[900]], p
gift = json.loads(p[4][0][0])
assert set(gift) == {"currency", "item", "role"}, gift
assert int(gift["currency"].get("16", 0)) >= 250, gift
assert int(gift["item"].get("1116", 0)) >= 5, gift
assert int(gift["item"].get("1077", 0)) >= 1, gift
assert int(gift["item"].get("131", 0)) >= 1, gift
assert IT.count(c, 98) == 0, "应扣 1 张自動訓練チケット"
assert E.get(c, 1) == 94, E.get(c, 1)
assert c.state["qb_entrance"]["1012"] == 1, c.state["qb_entrance"]
assert int(c.state.get("player_xp") or 0) == before_xp + 540
# 报告内容与实际到账一致（含食材/奖励编辑追加）
for iid in (1116, 1077, 131):
    got = IT.count(c, iid) - before_items[iid]
    assert got == int(gift["item"].get(str(iid), 0)), (iid, got, gift)
assert C.get(c, 16) - before_mira == int(gift["currency"].get("16", 0))
assert c.state.get("qb_clear_count") == 1, c.state.get("qb_clear_count")
print("R1 OK：自动训练 1012 -> cmd20 [0,1012,540]，票-1 / AP 100->94 / 报告三键")

# 不推战斗
assert not any(p[0] == R.C_BATTLE for p in c.pushes), "自动训练不应开战斗"
print("R2 OK：没有推战斗包")

# ---- R3 未拿到★3 -> RushError -------------------------------------------
c = prep(stars=False)
T.handle(c, [[4], [1012, 30056]], [[901]], [], [])
assert last(c)[1] == [[20], [20]], last(c)
assert IT.count(c, 98) == 1 and E.get(c, 1) == 100
print("R3 OK：★3 未达成 -> RushError，不扣票/AP")

# ---- R4 没有自動訓練チケット -> RushError --------------------------------
c = prep(ticket=False)
T.handle(c, [[4], [1012, 30056]], [[902]], [], [])
assert last(c)[1] == [[20], [20]], last(c)
assert E.get(c, 1) == 100, "失败不应扣 AP"
print("R4 OK：没票 -> RushError，不扣 AP")

# ---- R5 AP 不足 -> RushError --------------------------------------------
c = prep(ap=0)
T.handle(c, [[4], [1012, 30056]], [[903]], [], [])
assert last(c)[1] == [[20], [20]], last(c)
assert IT.count(c, 98) == 1, "失败不应扣票"
print("R5 OK：AP 不足 -> RushError，不扣票")

# ---- R6 每日次数已用完（1161，_dailyTimes=5） ---------------------------
c = FakeConn()
c.state["energies"] = {"1": 100}
c.state["achievements"] = {"116011": 1, "116022": 1, "116033": 1}
c.state["qb_entrance"] = {"1161": 5}
# 2026-11-02：挑战次数按日复位后，计数必须带"今天"的基线，
# 否则首次调用会被当成跨日清零（见 training._rollover_daily）。
c.state["qb_entrance_day"] = E.business_day()
IT.grant(c, 98, 1)
c.pushes = []
T.handle(c, [[4], [1161, 30000]], [[904]], [], [])
assert last(c)[1] == [[20], [20]], last(c)
assert IT.count(c, 98) == 1
print("R6 OK：次数 5/5 -> RushError")

# ---- R7 非法关卡 -> RushError ------------------------------------------
c = prep()
T.handle(c, [[4], [999999, 0]], [[905]], [], [])
assert last(c)[1] == [[20], [20]], last(c)
print("R7 OK：未知关卡 -> RushError")

print("ALL OK")
