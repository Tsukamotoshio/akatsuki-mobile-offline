# -*- coding: utf-8 -*-
"""wa187：真实角色 4 人队伍被动叠加（跨角色 Command）。

部署 [62112, 62006, 2505, 302]，用真实 craft_learning 被动：
  - 每个 Order 的 STR = 自身全部 516 + 其他角色 typ4 的 516（各算一次）
  - 会心率 = 自身 538/678-539/679 + 其他 typ4 的同类
  - 伤害% = 自身 702-703 + 其他 typ4 的同类
  - 观察面板 24/19/21 与上述一致（1068 取每行 max）
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None
DEP = [62112, 62006, 2505, 302]


class C:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


c = C({"deploy": list(DEP), "team_sub": []})
B.run_auto_battle(c, {
    "roles": [100128], "uids": ["wa187"], "group": 1, "lv": 1,
    "spds": [16.0], "hps": [10000000.0], "atk": 9301,
    "atk_list": [9301], "hp_override": True, "enemy_cp": 0,
})
B.passive_inject(c)
c.state["pstatus"] = {}

ENEMY = B._passive_enemy_debuff_ids()


def _typ(sid):
    return int((B._skill_passives().get(str(sid)) or {}).get("type") or 0)


def _v2(p):
    return int(p[2] if len(p) > 2 and p[2] else (p[1] if len(p) > 1 else 0))


def _sum(sid, plus, minus=()):
    total = 0
    for row in (B._skill_adds().get(str(sid)) or []):
        aid = int(row[0])
        meta = B._status_meta().get(str(aid)) or {}
        case = int(meta.get("case") or 0)
        if case in plus:
            total += _v2([int(x) for x in (row[1] or [])])
        elif case in minus:
            total -= _v2([int(x) for x in (row[1] or [])])
    return total


def _rows(sid):
    out = []
    for row in (B._skill_adds().get(str(sid)) or []):
        aid = int(row[0])
        meta = B._status_meta().get(str(aid)) or {}
        if int(meta.get("case") or 0) != 1068 or aid in B._SMILE_IDS:
            continue
        p = [int(x) for x in (row[1] or [])]
        out.append([p[1], p[2], float(p[3]),
                    float(p[4]) if len(p) > 4 else 0.0])
    return out


for o, rid in enumerate(DEP):
    sids = [int(x) for x in B._passive_skill_ids(c, rid)]
    own = [s for s in sids if s not in ENEMY]
    other4 = []
    other3 = []
    for oo, rr in enumerate(DEP):
        if oo == o:
            continue
        for s in B._passive_skill_ids(c, rr):
            s = int(s)
            if s in ENEMY:
                continue
            _t = _typ(s)
            if _t == 4:
                other4.append(s)
            elif _t == 3 and B._passive_party_scope(s):
                # wa244：type3「味方全体」的非属性效果（会心/伤害/1068）
                # 也改记 aura → 对每个队友都生效，期望值必须一并计入。
                other3.append(s)
    src = own + other4 + other3
    exp_str = sum(_sum(s, (516,)) for s in src)
    exp_crit = (sum(_sum(s, (538, 678), (539, 679)) for s in src))
    exp_dmg = sum(_sum(s, (702,), (703,)) for s in src)
    exp_ce = 50 + sum(_sum(s, (676, 1080), (677,)) for s in src)
    exp_obs_dmg = exp_dmg + sum(
        max(r[2], r[3]) for s in src for r in _rows(s))

    fx = B._fx_role(c, o) or {}
    pt = B._fx_party_at(c, o) or {}
    _flat, pct = B._attr_mods(c, o)
    act_str = float(pct.get(6) or 0) + float(pt.get("str_pct") or 0)
    act_crit = float(fx.get("crit") or 0) + float(pt.get("crit") or 0)
    act_dmg = (float(fx.get("dmg_pct") or 0)
               + float(pt.get("dmg_pct") or 0))
    act_ce = (float(fx.get("crit_extra") or 0)
              + float(pt.get("crit_extra") or 0))
    obs = B._observe_values(c, o)
    assert int(round(act_str)) == int(round(exp_str)), (
        o, "str", exp_str, act_str)
    assert int(round(act_crit)) == int(round(exp_crit)), (
        o, "crit", exp_crit, act_crit)
    assert int(round(act_dmg)) == int(round(exp_dmg)), (
        o, "dmg", exp_dmg, act_dmg)
    assert int(round(50 + act_ce)) == int(round(exp_ce)), (
        o, "crit_extra", exp_ce, act_ce)
    assert int(obs["dmg"]) == int(round(exp_obs_dmg)), (
        o, "obs.dmg", exp_obs_dmg, obs)
    assert int(obs["crit"]) == int(round(exp_crit)), (
        o, "obs.crit", exp_crit, obs)
    assert int(obs["crit_extra"]) == int(round(exp_ce)), (
        o, "obs.crit_extra", exp_ce, obs)
    print("O%d %s OK：STR %d / 会心 %d / 伤害 %d / 暴伤 %d"
          % (o, rid, round(act_str), round(act_crit),
             round(act_dmg), round(50 + act_ce)))

print("ALL OK（wa187 真实 4 人队叠加）")
