# -*- coding: utf-8 -*-
"""wa250：辅助技目标侧/无伤害、回复 S 技不受 Guard、持续回复飘字、
月曜BOSS 属性·状态有効率覆盖。

2026-10-25 用户第 1/2/4 条：
  1. コバルトスフィア 怎么有伤害；
  2. アースグロウ没有每回合回血、メルティライズ没有每回合回复CP，
     ブレス/ホーリーブレス 总挂队首，シルフィード/クロノドライブ 挂错人，
     很多辅助技能都有伤害（全部自查）；
  4. 回复类 S 技被 AT Guard 了。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B          # noqa: E402
import quests as Q          # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []
        self.addr = "wa250"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn(mob=100113, hp=5000):
    c = FakeConn({})
    c.state["deploy"] = [401, 402, 403, 404]
    c.state["team_sub"] = [405, 406]
    c.state["battle_order_roles"] = [401, 402, 403, 404, 405, 406]
    c.state["battle_order_swap"] = {}
    c.state["battle_mobs"] = {
        "roles": [mob], "uids": ["e0"], "group": 1, "lv": 1,
        "spds": [10.0], "hps": [hp], "atk": 9001, "atk_list": [9001],
    }
    c.state["role_hp"] = [1000] * 6
    c.state["role_hp_initial"] = [1000] * 6
    c.state["role_hp_max"] = [1000] * 6
    c.state["mob_hp"] = [hp]
    c.state["passive_fx"] = {}
    c.state["passive_status_params"] = {}
    c.state["pstatus"] = {}
    c.state["at_bonus_queue"] = []
    c.state["atb"] = [[o, 10.0, (o + 1) * 10, o] for o in range(4)] + \
        [[4, 10.0, 40, 4], [5, 10.0, 50, 5], [6, 10.0, 60, 6]]
    c.state["player_pos_by_order"] = {str(o): (8, 8 + o) for o in range(4)}
    c.state["player_pos"] = (8, 8)
    c.state["role_ep"] = {o: 500 for o in range(6)}
    c.state["in_battle"] = True
    c.pushes.clear()
    return c


def cast(c, caster, skill_id, targets, point=None, is_spell=True):
    pt = point or {"x": 8, "y": 9}
    if is_spell:
        assert B.on_player_spell(c, [caster + 1, skill_id], [json.dumps(pt)])
    return B.on_player_attack(
        c, [json.dumps([caster + 1]),
            json.dumps([t + 1 for t in targets]),
            json.dumps(skill_id), json.dumps(pt)])


def tick_infos(c):
    """取最后一条 225 battleTickInfo（第二字符串槽）里的 BattleAttackInfo。"""
    out = []
    for _m, _u, s32, strs in c.pushes:
        if not (s32 and s32[0] and s32[0][0] == B.POLLING_END):
            continue
        if not strs or len(strs[0]) < 2:
            continue
        try:
            out = json.loads(strs[0][1]) or []
        except (ValueError, TypeError):
            pass
    return out


# ---- C1 效果侧看 cast flags（不是 select）----
assert B._target_side(3, 0, 7) == "ally"       # ホーリーブレス 4090
assert B._target_side(7, 0, 7) == "ally"       # ブレス/クレスト系
assert B._target_side(64, 0, 64) == "enemy"    # 敌方单体
assert B._target_side(3, 0, 3) == "self"       # 真自身
assert B._target_side(0, 1, 63) == "ally"      # 自身/队伍向（技能5）
print("C1 OK：_target_side 用 cast flags（4090/7=我方，64=敌方，3=自身）")

# ---- C2 コバルトスフィア 164：无伤害、不触发命中 CP，封魔/ADF↓照挂 ----
c = make_conn()
c.state["battle_mobs"]["resist"] = {"105": 0, "123": 0}
efo = B.enemy_first_order(c)
hp0 = c.state["mob_hp"][0]
cp0 = B._cp_get(c, 0)
assert B.on_player_attack(
    c, [json.dumps([1]), json.dumps([efo + 1]),
        json.dumps(164), json.dumps({"x": 8, "y": 8})])
assert c.state["mob_hp"][0] == hp0, c.state["mob_hp"]
assert B._cp_get(c, 0) == cp0, B._cp_get(c, 0)
seq = c.state["pstatus"].get(str(efo)) or []
assert any(int(it.get("id") or 0) == 105 for it in seq), seq
assert any(int(it.get("id") or 0) == 123 for it in seq), seq
print("C2 OK：コバルトスフィア 164 无伤害/无 CP，封魔 105+ADF↓123 上敌方")

# ---- C3 ブレス 240：客户端给的 4 人全治，不再固定队首 ----
c = make_conn()
c.state["role_hp"] = [500, 500, 1000, 1000, 1000, 1000]
assert cast(c, 0, 240, [0, 1, 2, 3])
assert c.state["role_hp"][0] > 500, c.state["role_hp"]
assert c.state["role_hp"][1] > 500, c.state["role_hp"]
assert c.state["role_hp"][2] == 1000 and c.state["role_hp"][3] == 1000
print("C3 OK：ブレス 命中客户端列表 0-3（0/1 回复，满血 2/3 不变）")

# ---- C4 ホーリーブレス 4090：attackees=[]、点很远也以施法者为中心 ----
c = make_conn()
c.state["role_hp"] = [500] * 6
assert B.on_player_spell(c, [1, 4090], [json.dumps({"x": 0, "y": 0})])
assert B.on_player_attack(
    c, [json.dumps([1]), json.dumps([]),
        json.dumps(4090), json.dumps({"x": 0, "y": 0})])
for o in range(4):
    assert c.state["role_hp"][o] > 500, (o, c.state["role_hp"])
print("C4 OK：ホーリーブレス 4090 自行锚点 → 全队 4 人回复")

# ---- C5 シルフィード 242：点在哪，范围就落在哪（不再全员/队首乱挂）----
c = make_conn()
assert B.on_player_spell(c, [1, 242], [json.dumps({"x": 8, "y": 10})])
assert B.on_player_attack(
    c, [json.dumps([1]), json.dumps([]),
        json.dumps(242), json.dumps({"x": 8, "y": 10})])
hit = [o for o in range(4)
       if any(int(x.get("id") or 0) == 525
              for x in c.state["pstatus"].get(str(o)) or [])]
assert hit == [1, 2, 3], (hit, c.state["pstatus"])
print("C5 OK：シルフィード 点在 Order2 → 522 范围 1-3（队首 0 不中）")

# ---- C6 回复技不受 AT Guard ----
c = make_conn()
c.state["role_hp"] = [500] * 6
c.state["at_guard"] = {0: True}
_orig_begin = B._at_bonus_begin
B._at_bonus_begin = lambda *a, **kw: None
try:
    assert cast(c, 0, 240, [0, 1, 2, 3])
finally:
    B._at_bonus_begin = _orig_begin
for o in range(4):
    assert c.state["role_hp"][o] > 500, (o, c.state["role_hp"])
print("C6 OK：回复技 ブレス 在 Guard 回合仍正常回复（4 人）")

# ---- C7 アースグロウ：行动结束 225 tick 飘 HP 绿字 ----
c = make_conn()
c.state["role_hp"] = [500] * 6
assert cast(c, 0, 120, [0, 1, 2, 3])
c.pushes.clear()
B._push_end_turn(c, 0)
infos = tick_infos(c)
assert infos, c.pushes
assert any(int(it.get("skill") or 0) == 100000
           and int(((it.get("attackees_info") or {}).get("0") or {})
                   .get("diff_hp") or 0) > 0 for it in infos), infos
assert c.state["role_hp"][0] > 500
print("C7 OK：アースグロウ HP+%s（225 tick 带 diff_hp）"
      % (c.state["role_hp"][0] - 500))

# ---- C7b 225 必须先发片数头 "1" 再发数据片（客户端 DataSegment 协议）----
# 2026-10-25 实机日志实锤：旧版只发 ["[]", json] → 客户端把 "[]" 当
# Int32 片数解析异常（HandleSkillPolling: Exception），tick 全丢。
idx_h = idx_d = None
for i, (_m, _u, s32, strs) in enumerate(c.pushes):
    if not (s32 and s32[0] and s32[0][0] == B.POLLING_END) or not strs:
        continue
    if strs[0] == ["1"]:
        idx_h = i
    elif len(strs[0]) >= 2:
        idx_d = i
assert idx_h is not None and idx_d is not None and idx_h < idx_d, c.pushes
print("C7b OK：225=先片数头 %s → 再数据片 %s" % (idx_h, idx_d))

# ---- C7c 玩家攻击那一手也带 アースグロウ 回复（不再只限移动/待机）----
c = make_conn()
c.state["role_hp"] = [500] * 6
assert cast(c, 0, 120, [0, 1, 2, 3])
c.state["role_hp"][0] = 400
c.pushes.clear()
_efo = B.enemy_first_order(c)
_orig_dmg = B.player_damage
B.player_damage = lambda *a, **kw: (100, False, 0)
try:
    assert B.on_player_attack(
        c, [json.dumps([1]), json.dumps([_efo + 1]),
            json.dumps(8012), json.dumps({"x": 8, "y": 8})])
finally:
    B.player_damage = _orig_dmg
infos = tick_infos(c)
assert any(int(((it.get("attackees_info") or {}).get("0") or {})
               .get("diff_hp") or 0) > 0 for it in infos), infos
assert c.state["role_hp"][0] > 400, c.state["role_hp"]
print("C7c OK：攻击动作的 225 tick 也带 HP+%s"
      % (c.state["role_hp"][0] - 400))

# ---- C8 メルティライズ：行动结束 225 tick 飘 CP+30 ----
# 2026-10-25 用户第 1 条：メルティライズ 是每回合 +30CP（旧版 +10）。
c = make_conn()
c.state["cp"] = {0: 50}
assert cast(c, 0, 202, [0])
c.pushes.clear()
_cp_before_tick = B._cp_get(c, 0)
B._push_end_turn(c, 0)
infos = tick_infos(c)
assert any(int(((it.get("attackees_info") or {}).get("0") or {})
               .get("diff_cp") or 0) == 30 for it in infos), infos
assert int(c.state["cp"][0]) == _cp_before_tick + 30, c.state["cp"]
print("C8 OK：メルティライズ CP+30（225 tick 带 diff_cp，%s→%s）"
      % (_cp_before_tick, c.state["cp"][0]))

# ---- C8b 玩家行动那一手也带 メルティライズ CP+30 ----
# 用无伤害辅助技 164（命中不给 CP），避免普通攻击的「命中 CP+10」混进来。
c = make_conn()
c.state["cp"] = {0: 50}
assert cast(c, 0, 202, [0])
c.pushes.clear()
_cp0 = B._cp_get(c, 0)
_efo = B.enemy_first_order(c)
assert B.on_player_attack(
    c, [json.dumps([1]), json.dumps([_efo + 1]),
        json.dumps(164), json.dumps({"x": 8, "y": 8})])
infos = tick_infos(c)
assert any(int(((it.get("attackees_info") or {}).get("0") or {})
               .get("diff_cp") or 0) == 30 for it in infos), infos
assert B._cp_get(c, 0) == _cp0 + 30, (_cp0, B._cp_get(c, 0))
print("C8b OK：行动 225 tick 带 CP+30（%s→%s）"
      % (_cp0, B._cp_get(c, 0)))

# ---- C9 月曜BOSS 属性有効率：幻 150（其他按用户数据）----
ed = B._element_data()
eff = (ed.get("effects") or {}).get("289")
assert eff == [100, 50, 100, 150, 100, 100, 150], eff
print("C9 OK：element_effect 289 = 地100/水50/火100/風150/時100/空100/幻150")

# ---- C10 属性有効率推给客户端的是**原值**（不是 -100 的增量）----
# 2026-10-25 用户第 1 条：给的数据就是客户端最终显示值，100=普通/
# 150=弱点/50=耐性；UIArtAddCard 直接显示 RoleData.EarthAdd 原值。
c = make_conn(mob=100113)
_efo = B.enemy_first_order(c)
_info = (ed.get("roles") or {}).get("100113") or {}
_eff = (ed.get("effects") or {}).get(str(_info.get("effect") or 0)) or []
c.pushes.clear()
B._push_enemy_element_rates(c)
vals = {}
for _m, u, s32, _strs in c.pushes:
    if u and u[0] == [B.C2_ATTR_UPDATE] and s32 and s32[0] \
            and s32[0][0] == _efo:
        vals[int(s32[0][1])] = int(s32[0][2])
got = [vals.get(50 + e) for e in range(1, 8)]
assert got == [int(x) for x in _eff], (got, _eff)
print("C10 OK：属性有効率推送原值 %s（不是 −100）" % got)

# ---- C11 状态属性同步的基准也含属性有効率原值 ----
base = B._enemy_base_attrs(c, _efo)
assert [int(base.get(50 + e) or -1) for e in range(1, 8)] == \
    [int(x) for x in _eff], base
print("C11 OK：_enemy_base_attrs 含 51-57 基准 %s"
      % [int(base.get(50 + e)) for e in range(1, 8)])

print("ALL OK（wa250）")
