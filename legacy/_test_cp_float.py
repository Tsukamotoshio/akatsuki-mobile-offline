# -*- coding: utf-8 -*-
"""wa215 战斗 CP 飘字 / CP 消耗面板 / 次の一手 图标范围 / 水の聖域 图标。

F1 _cp_add 队列语义：正增长入队；负数默认不入；show="loss" 入；
   show=False 不入（已由攻击包 diffs_cp 飘过）。
F2 _cp_float_pop 生成 skill 100000 的 BattleAttackInfo（show_cp_diff /
   diff_cp），并清空队列。
F3 push_action 带 diffs_cp 时清掉对应 Order 的待飘项（防重复飘字），
   动作收尾的 225 tick 里带上其余 CP 飘字。
F4 _sync_status_attrs 对 RoleAttribute 48/49 推 224：
   48 = 100+百分比补正（基准 100）、49 = 固定值补正。
F5 _passive_party_scope 识别「戦闘中の味方」（次の一手 125471/125561）。
F6 水の聖域・改：_passive_fx_build 落 shields（status 8035/case769/
   3 回/1-3 回合），passive_inject 推图标 status 8035。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)

import battle as B  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn(deploy=None):
    c = FakeConn({"deploy": list(deploy or [64906, 2306, 61406, 61206])})
    spec = {"roles": [100128], "uids": ["t-100128"], "group": 1, "lv": 1,
            "spds": [16.0], "hps": [50000.0], "atk": [9301],
            "atk_list": [9301]}
    B.run_auto_battle(c, spec)
    n = max(4, (max(B.PLAYER_ORDERS) + 1) if B.PLAYER_ORDERS else 1)
    c.state["role_hp"] = [5000] * n
    c.state["role_hp_max"] = [5000] * n
    return c


def _find(c, cmd):
    return [p for p in c.pushes
            if p[1] and p[1][0] and int(p[1][0][0]) == int(cmd)]


# ---- F1 队列语义 -----------------------------------------------------------
c = make_conn()
B._cp_add(c, 0, 10)
q = c.state.get("cp_float_q") or []
assert q == [[0, 10]], q
B._cp_add(c, 0, -5)                 # 默认负数不入队（战技消耗）
assert len(c.state["cp_float_q"]) == 1, c.state["cp_float_q"]
B._cp_add(c, 1, -7, show="loss")    # 被动/Command 扣减 → 入队
assert c.state["cp_float_q"][-1] == [1, -7], c.state["cp_float_q"]
B._cp_add(c, 2, 30, show=False)     # 已由别处飘 → 不入队
assert all(x[0] != 2 for x in c.state["cp_float_q"]), c.state["cp_float_q"]
print("F1 OK：正增长自动入队；负数默认不入；loss 强制入队；False 不入")


# ---- F2 _cp_float_pop ------------------------------------------------------
infos = B._cp_float_pop(c)
assert len(infos) == 2, infos
it0 = infos[0]["attackees_info"]["0"]
assert it0.get("show_cp_diff") is True and it0.get("diff_cp") == 10, it0
it1 = infos[1]["attackees_info"]["1"]
assert it1.get("diff_cp") == -7, it1
assert infos[0]["skill"] == 100000 and infos[0]["is_main_skill"] is False
assert not c.state.get("cp_float_q")
print("F2 OK：_cp_float_pop → skill 100000 info（show_cp_diff/diff_cp 正确）")


# ---- F3 push_action：diffs_cp 清队列 / 其余进 225 tick ---------------------
c = make_conn()
B._cp_add(c, 0, 10)                 # 出手者命中 +10（留到动作收尾飘）
B._cp_add(c, 1, 5)                  # 目标挨打 +5（将由攻击包 diffs_cp 飘）
c.pushes[:] = []
B.push_action(c, 0, [1], 9001, (8, 8), (9, 8), damage=100,
              diffs={1: -100}, diffs_cp={1: 5}, role_update={1: {"hp": 0}})
# 目标 1 已清；出手者 0 还在队列 → 被 _cp_float_pop 消费进 225 tick
assert not c.state.get("cp_float_q"), c.state["cp_float_q"]
ticks = [p for p in c.pushes
         if p[1] and int(p[1][0][0]) == 225
         and "100000" in json.dumps(p[3], ensure_ascii=False)
         and "diff_cp" in json.dumps(p[3], ensure_ascii=False)]
assert ticks, c.pushes
raw = ticks[-1][3][0][1]          # 非アーツ：第 2 槽 = battleTickInfo
lst = json.loads(raw)
found = any(int((i.get("attackees_info") or {}).get("0", {})
                .get("diff_cp") or 0) == 10 for i in lst)
assert found, raw[:400]
print("F3 OK：diffs_cp 目标不重复飘；出手者 +10 进 225 tick")


# ---- F4 224 AttrUpdate 48/49 ----------------------------------------------
c = make_conn()
c.state.setdefault("attr_display", {}).pop("0", None)
# 隔离：清掉被动注入的账本（64906 自带 1298221 的 CP消費-11），
# 只验证 pstatus 里的两条 case 697/694。
c.state["passive_status_params"] = {}
c.state["pstatus"] = {}
# 直接注入一个 pstatus：case 697（CP 消费固定值 -11）
c.state.setdefault("pstatus", {}).setdefault("0", []).append(
    {"id": 221, "case": 697, "params": [0, 1, 11, 0, 0, 0], "left": 99})
c.pushes[:] = []
B._sync_status_attrs(c, 0)
a49 = [p for p in c.pushes
       if p[1] and int(p[1][0][0]) == 224 and p[2]
       and int(p[2][0][0]) == 0 and int(p[2][0][1]) == 49]
assert a49 and int(a49[-1][2][0][2]) == -11, a49
# 再注入 case 694（CP 消费率 +20%）→ 48 应推 120
c.state["pstatus"]["0"].append(
    {"id": 2222, "case": 694, "params": [0, 2, 20, 0, 0, 0], "left": 99})
c.pushes[:] = []
B._sync_status_attrs(c, 0)
a48 = [p for p in c.pushes
       if p[1] and int(p[1][0][0]) == 224 and p[2]
       and int(p[2][0][0]) == 0 and int(p[2][0][1]) == 48]
assert a48 and int(a48[-1][2][0][2]) == 120, a48
print("F4 OK：224 attr49=-11 / attr48=120（战技面板 CP 消耗）")


# ---- F5 作用域：戦闘中の味方 ----------------------------------------------
assert B._passive_party_scope(125471) is True       # 次の一手（Command）
assert B._passive_party_scope(125561) is True       # 次の一手・EX
assert B._passive_party_scope(1322251) is True      # 戦闘中の味方：
assert B._passive_party_scope(129953) is True       # 首行空，作用域在第2行
assert B._passive_party_scope(1298161) is True      # 同上
assert B._passive_party_scope(125441) is False      # 敵全体（不应变成味方）
assert B._passive_party_scope(1600121) is False     # 自身：
print("F5 OK：次の一手/戦闘中の味方/空首行 判为全队；敵全体/自身 仍为 False")


# ---- F6 水の聖域・改 -------------------------------------------------------
c = make_conn()
fx = c.state.get("passive_fx") or {}
p0 = (fx.get("roles") or {}).get("0") or {}
ws = [s for s in (p0.get("shields") or [])
      if int(s.get("add") or 0) == B._WATER_SANCTUARY_STATUS]
assert ws, p0.get("shields")
assert ws[0].get("case") == 769 and ws[0].get("cap") == 3 \
    and ws[0].get("left") == 3, ws[0]
assert ws[0].get("turns") == 1, ws[0]        # Ⅰ 版 = 1 ターン
# 图标 status 11953（真实水盾图标 ui_icon_state_immune_water）推给持有者 uid
uid0 = B._unit_uid(c, 0)
assert uid0, "uid 缺失"
found_icon = False
for _p in c.pushes:
    if not _p[1] or int(_p[1][0][0]) != 513 or not _p[3]:
        continue
    _body = _p[3][0][0]
    _j = json.loads(_body)
    if int(_j.get("status", {}).get("id") or 0) == B._WATER_SANCTUARY_STATUS \
            and str(_j.get("uid")) == str(uid0):
        found_icon = True
assert found_icon, "passive_inject 没推水の聖域图标 status"
print("F6b OK：图标 513 status %s 推给 %s"
      % (B._WATER_SANCTUARY_STATUS, uid0))
print("F6 OK：水の聖域・改 shields 3 回/1 回合 + 图标 status 11953")


# ---- F7 战技消耗不飘（用户 2026-10-24 澄清） ------------------------------
# 「双飘」= 被动/Command 的**减 CP** 和 **加 CP** 都能飘；战技本身的
# CP 消耗只改 HUD 数值（cost_update），不进飘字队列。
c = FakeConn({"deploy": [62112], "team_sub": []})
B.run_auto_battle(c, {
    "roles": [100128], "uids": ["t-100128"], "group": 1, "lv": 1,
    "spds": [16.0], "hps": [100000.0], "atk": [9301], "atk_list": [9301]})
c.state["mob_hp"] = [100000.0]
c.state["role_hp"] = [5000]
c.state["role_hp_max"] = [5000]
c.state["role_hp_base_max"] = [5000]
c.state["team_sub"] = []
_cost = B._cp_skill_charge(c, 0, 132211)
assert _cost > 0, _cost
c.pushes[:] = []
_strs = [json.dumps([1]), json.dumps([2]), json.dumps(132211),
         json.dumps({"x": 7, "y": 4})]
assert B.on_player_attack(c, _strs)
_neg_cp, _pos_cp = [], []
for _p in c.pushes:
    if not (_p[1] and _p[1][0] and int(_p[1][0][0]) == 225 and _p[3] and _p[3][0]):
        continue
    for _raw in _p[3][0]:
        try:
            _arr = json.loads(_raw)
        except (ValueError, TypeError):
            continue
        if not isinstance(_arr, list):
            continue
        for _info in _arr:
            if not isinstance(_info, dict):
                continue
            _it = (_info.get("attackees_info") or {}).get("0")
            if _it and _it.get("diff_cp") is not None:
                _v = int(_it["diff_cp"])
                (_neg_cp if _v < 0 else _pos_cp).append(_v)
assert not _neg_cp, ("战技消耗不应飘负 CP", _neg_cp)
assert _pos_cp, "命中 +10 应正常飘字"
print("F7 OK：战技消耗 %d 不飘（无负 diff_cp）；获得 +%s 正常飘"
      % (_cost, _pos_cp[0]))


print("ALL OK（cp_float / scope / water sanctuary）")
