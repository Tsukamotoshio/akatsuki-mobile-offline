# -*- coding: utf-8 -*-
"""③⁷⁹g 莉夏（制服・リーシャ 62112 / craftGroup 6601）全被动实装自测。

用户问："莉夏这个人物的全被动都修好了吗，根据技能描述检查有没有没发动的"。
实证：passive_inject 此前**只挂图标**，数值效果一条没进战斗公式。本次按
status case 实装（apply 后的技能 = craft_swap 版本）：

  1322172 月光の凶刃・EX Ⅱ（Command/Aura，味方全体）
      8109 case516 → STR+15%；8432 case678 → クリティカル率+8%；
      12308 case1068 → ダメージ+50%
  1322181 不死蝶・極（Passive，自身）
      12309 case1058 cap4 → 戦闘不能回避 4 回（再獲得）
      8244 → 一撃での戦闘不能を無効化
      12312 case772 cap5 params[0]=7 → 魔法攻撃 5 回/7 回合無効
  1322192 護るべき絆 Ⅱ（Passive）→ 使用クラフト时味方全体「微笑Ⅱ」
  1322202 御伽語り・改 Ⅱ（Passive）→ 战斗开始味方全体「微笑Ⅱ」3 回合
      12332 case1068 300% / AT+15 / CP+30

覆盖：
  L0 fx 解析值（aura / 个人 / 微笑）
  L1 战斗开始微笑挂到味方全体（pstatus 12332 ×4）
  L2 ダメージ倍率：味方（非持有者）也吃到 Command+微笑（约 ×5.175）
  L3 クリティカル率 100% → ×1.5 + 返回 crit=True
  L4 戦闘不能回避（近战再獲得 / アーツ递减）
  L5 魔法攻撃無効（伤害 0、次数递减、回合递减）
"""
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B
import quests as Q

Q.persist = lambda conn: None

SWAP = {"6601": {"1322171": 1322172, "1322191": 1322192,
                 "1322201": 1322202}}
ROSTER = [2505, 302, 62112, 62006]


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn(deploy=None):
    c = FakeConn({"deploy": list(deploy or ROSTER), "craft_swap": SWAP})
    spec = {"roles": [100128], "uids": ["t-100128"], "group": 1, "lv": 1,
            "spds": [16.0], "hps": [50000.0], "atk": [9301],
            "atk_list": [9301]}
    B.run_auto_battle(c, spec)
    n = max(4, (max(B.PLAYER_ORDERS) + 1) if B.PLAYER_ORDERS else 1)
    c.state["role_hp"] = [5000] * n
    c.state["role_hp_max"] = [5000] * n
    return c


# ---- L0 fx 解析 ------------------------------------------------------------
c = make_conn()
fx = c.state.get("passive_fx") or {}
a = (fx.get("auras") or [{}])[0] if fx.get("auras") else {}
# 62112 是 ROSTER 第 3 人（order 2）
a = next((x for x in fx.get("auras") or [] if x["order"] == 2), {})
assert a.get("str_pct") == 15.0 and a.get("crit") == 8.0, a
# 1068 现在按 [伤害类型, 技能类型, min, max] 存；50% 在 dmg_by_skill_type 里
assert a.get("dmg_pct") == 50.0 or \
    [0, 0, 50.0, 50.0] in (a.get("dmg_by_skill_type") or []), a
p = (fx.get("roles") or {}).get("2") or {}
assert p.get("instant_death_immune") is True, p
assert p.get("survive_cap") == 4 and p.get("survive_left") == 4, p
assert p.get("survive_reacquire") is True, p
assert p.get("magic_null_cap") == 5 and p.get("magic_null_left") == 5 \
    and p.get("magic_null_turns") == 7, p
assert p.get("smile_id") == 12332 and p.get("smile_turns") == 3, p
assert p.get("smile_start") is True and p.get("smile_on_craft") is True, p
print("L0 OK：Command STR+15/暴击+8/伤害+50；不死蝶回避4/即死无效/"
      "魔法无效5次7回合；微笑Ⅱ300%×3回合")

# ---- L1 战斗开始微笑 ------------------------------------------------------
n_pl = len(B.player_starter_roles(c))
for o in range(n_pl):
    assert B._smile_info(c, o), ("微笑未挂", o)
assert B._smile_info(c, 0)[1] == 300, B._smile_info(c, 0)
print("L1 OK：御伽語り・改 战斗开始 → 味方全体微笑Ⅱ（%d 人，+300%%）" % n_pl)

# ---- L2 伤害倍率（非持有者也吃 Command）----------------------------------
efo = B.enemy_first_order(c)
# 基准：清掉被动/微笑
base_state = (dict(c.state.get("passive_fx") or {}),
              json.loads(json.dumps(c.state.get("pstatus") or {})))
# 62006 的「撃鉄」现在按文本正确挂到敌人（敌方受伤害+100%），
# 会污染“Command+微笑”倍率断言 → 本段只保留我方 pstatus。
_player_p = {k: v for k, v in base_state[1].items() if int(k) < efo}
c.state["passive_fx"] = {}
c.state["pstatus"] = {}          # 基准：连微笑 pstatus 也清掉
random.seed(1234)
d0, _, _ = B.player_damage(c, 0, 8012, efo)
# 恢复被动/我方 pstatus，但把 crit 归零（避免随机暴击影响倍率断言）
c.state["passive_fx"] = base_state[0]
c.state["pstatus"] = dict(_player_p)
for au in c.state["passive_fx"].get("auras") or []:
    au["crit"] = 0.0
for k in (c.state["passive_fx"].get("roles") or {}):
    c.state["passive_fx"]["roles"][k]["crit"] = 0.0
random.seed(1234)
d1, _, _ = B.player_damage(c, 0, 8012, efo)
ratio = d1 / max(d0, 1)
# 期望倍率 = STR(1+Σ%) × ダメージ(1+Σ%)；队伍里 62006 也带 Command +50%，
# 所以实际是 STR 1.15 × ダメージ 5.0（Rixia50 + Shirley50 + 微笑300）。
_pt = B._fx_party(c)
_sm = B._smile_info(c, 0)
_fx0 = B._fx_role(c, 0)
_m = (1.0 + (float(_pt.get("str_pct") or 0)
             + float(_fx0.get("str_pct") or 0)) / 100.0) \
    * (1.0 + (float(_pt.get("dmg_pct") or 0)
              + float(_fx0.get("dmg_pct") or 0)
              + B._skill_type_bonus(_pt, 8012, False)
              + B._skill_type_bonus(_fx0, 8012, False)
              + (float(_sm[1]) if _sm else 0.0)) / 100.0)
# 伤害%乘在减防之后，所以实际倍率会略高于理论积（DEF 也被放大）——
# 这里只做量级断言（≈STR1.15 × 伤害5.0）。
assert _m * 0.90 <= ratio <= _m * 1.10, (d0, d1, ratio, _m)
print("L2 OK：味方普攻 %d → %d（×%.2f，理论 %.2f）" % (d0, d1, ratio, _m))

# ---- L3 暴击率 100% -------------------------------------------------------
for au in c.state["passive_fx"].get("auras") or []:
    if au["order"] == 2:
        au["crit"] = 100.0
d2, crit2, _ = B.player_damage(c, 2, 8012, efo)
assert crit2 is True, (d2, crit2)
for au in c.state["passive_fx"].get("auras") or []:
    if au["order"] == 2:
        au["crit"] = 0.0
random.seed(99)
d3, crit3, _ = B.player_damage(c, 2, 8012, efo)
assert crit3 is False
# wa226：味方全体の暴伤（case1080）也进 aura → 用实际 crit_extra 算期望倍率
_fx2 = B._fx_role(c, 2)
_pt2 = B._fx_party_at(c, 2)
_ce2 = (float(_fx2.get("crit_extra") or 0)
        + float(_pt2.get("crit_extra") or 0))
_mult2 = 1.5 + _ce2 / 100.0
assert _mult2 * 0.85 <= d2 / max(d3, 1) <= _mult2 * 1.15, (
    d3, d2, _ce2)
print("L3 OK：クリティカル率100%% → 暴击 %d / 非暴击 %d" % (d2, d3))

# ---- L4 戦闘不能回避 ------------------------------------------------------
c4 = make_conn()
c4.state["role_hp"] = [5000, 5000, 10, 5000]
fx4 = c4.state["passive_fx"]["roles"]["2"]
applied, procd = B._apply_player_damage(c4, 2, 999, magic=False,
                                        reacquire=True)
assert procd and c4.state["role_hp"][2] == 1, (applied, c4.state["role_hp"])
assert fx4["survive_left"] == 4, fx4["survive_left"]     # 近战触发 → 再獲得
# アーツ触发不重新获得 → 递减；先清掉魔法无效次数免得被挡
fx4["magic_null_left"] = 0
applied, procd = B._apply_player_damage(c4, 2, 999, magic=True,
                                        reacquire=False)
assert procd and fx4["survive_left"] == 3, (applied, fx4["survive_left"])
print("L4 OK：戦闘不能回避（近战 HP→1 再獲得4 / アーツ递减 4→3）")

# ---- L5 魔法攻撃無効 ------------------------------------------------------
c5 = make_conn()
c5.state["role_hp"] = [5000] * 4
fx5 = c5.state["passive_fx"]["roles"]["2"]
applied, _ = B._apply_player_damage(c5, 2, 500, magic=True)
assert applied == 0 and c5.state["role_hp"][2] == 5000, applied
assert fx5["magic_null_left"] == 4, fx5["magic_null_left"]
B._status_tick(c5, 2)
assert fx5["magic_null_turns"] == 6, fx5["magic_null_turns"]
print("L5 OK：魔法攻撃無効（0 伤害，次数 5→4，回合 7→6）")

# ---- L6 核心回路 ピクシィ「戦闘開始時 ATSアップ」 -------------------------
# 2026-10-18 用户："莉夏的核心回路解锁了一条 ability，开场 ATS 上升 2 回合，
# 这个肯定是有图标的"。91252 = quartz 1602 → 2 回合 ATS+15%。
c6 = FakeConn({"deploy": list(ROSTER), "craft_swap": SWAP,
               "orbments": {"role-local-62112": {"master_iid": 91252}}})
B.passive_inject(c6)
seq = (c6.state.get("pstatus") or {}).get("2") or []
mq = [it for it in seq if int(it.get("id") or 0) == B._MQ_ATS_STATUS]
assert mq and mq[0]["params"] == [2, 2, 15, 0, 0, 0] \
    and mq[0]["left"] == 2, seq
flat, pct = B._attr_mods(c6, 2, include_passive=False)
assert pct.get(8) == 15.0, (flat, pct)
meta = B._status_meta().get(str(B._MQ_ATS_STATUS)) or {}
assert int(meta.get("iconId") or 0) == 1022, meta     # ATS up 图标
assert int(meta.get("case") or 0) == 520, meta        # IncreaseAts
print("L6 OK：ピクシィ rank2 → status 2027 ATS+15%%/2回合（icon 1022）")
# 两次行动后到期（2 回合）
B._status_tick(c6, 2)
mq = [it for it in (c6.state.get("pstatus") or {}).get("2") or []
      if int(it.get("id") or 0) == B._MQ_ATS_STATUS]
assert mq and mq[0]["left"] == 1, mq
B._status_tick(c6, 2)
mq = [it for it in (c6.state.get("pstatus") or {}).get("2") or []
      if int(it.get("id") or 0) == B._MQ_ATS_STATUS]
assert not mq, mq
print("L6b OK：ATS buff 2 回合后到期（left 2→1→解除）")

print()
print("ALL OK")
