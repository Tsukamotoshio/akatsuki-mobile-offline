# -*- coding: utf-8 -*-
"""七曜日世界BOSS 追加机制自测 X1-X9（2026-10-26 docx 第二轮）。

X1 水曜 复活一次（15% 最大HP）
X2 火曜 フォルテ/ラ・フォルテ → BOSS 伤害 +10%/层（上限 50%）
X3 火曜 STR/ATS 降低 100% 吃（其余能力低下 50%）+ 叠层重置
X4 火曜 阶段全队 DEBUFF 在复活时补挂
X5 土曜 抗性 = 全异常 100% 有效（抵抗率 0）
X6 土曜 异常≥2种 → ダークマター 反应队列（50% 最大HP）
X7 土曜 ダークマター 无视封魔强制释放 + 行动结束解锁
X8 金曜 doom 归零 → 无视复活（复活道具无效）
X9 月曜 即死只能将 HP 削减至 20%
X10 水曜 复活图标 2602（开战挂上 / 复活后消失）
X11 金曜 7 种能力低下的解除条件（BUFF / 攻击导力魔法）
X12 金曜 doom 7 层倒计时图标 + 无视护盾
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"
import battle as B       # noqa: E402
import items as IT       # noqa: E402
import quests as Q       # noqa: E402

Q.persist = lambda conn: None

fails = []


def chk(name, cond, detail=""):
    print("%-4s %-58s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


class C:
    def __init__(self, deploy=None):
        self.state = {"deploy": list(deploy or [2505]), "team_sub": []}
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn(role, hp=500.0, hpmax=1000.0, deploy=None):
    c = C(deploy)
    spec = {
        "roles": [role], "uids": ["wb-%d" % role], "group": 1, "lv": 1,
        "spds": [100.0], "hps": [float(hp)], "hp_override": True,
        "atk": 24601, "atk_list": [24601], "scrafts": [0],
        "client_mob_ids": [], "total_mob_ids": [role],
        "enemy_roles": [{}], "world_boss_role": role,
        "world_boss_hp_max": float(hpmax),
    }
    B.run_auto_battle(c, spec)
    c.state["role_hp"] = [1000]
    c.state["role_hp_max"] = [1000]
    c.state["mob_hp"] = [float(hp)]
    c.pushes.clear()
    return c, B.enemy_first_order(c)


# ---- X1 水曜复活一次 ----
c1, e1 = make_conn(990301)
hps1 = B._mob_hp_ledger(c1)
hps1[0] = 0.0
hp_after1 = {e1: 0}
ru1 = {}
chk("X1 revive fires", B._wb_try_revive(c1, hps1, hp_after1, ru1) is True)
chk("X1 hp 15%", int(hps1[0]) == 150 and hp_after1[e1] == 150
    and ru1[e1]["hp"] == 150, (hps1, hp_after1, ru1))
chk("X1 once", B._wb_try_revive(c1, hps1, hp_after1, ru1) is False)

# ---- X2 火曜 フォルテ叠层 / 伤害 +10%/层 ----
c2, e2 = make_conn(990302)
st2 = B._wb_state(c2)
_orig_name = B._battle_skill_name
B._battle_skill_name = lambda sid: {200: "フォルテ", 201: "ラ・フォルテ",
                                    24610: "ダークブレス"}.get(
                                        int(sid), "")
_orig_def = B._wb_is_defensive
B._wb_is_defensive = lambda conn, order: False
try:
    B._wb_on_player_buff_skill(c2, 0, 200)
    B._wb_on_player_buff_skill(c2, 0, 201)
    chk("X2 stack 2", st2.get("forte_stack") == 2, st2.get("forte_stack"))
    _ids2 = [int(x.get("id") or 0)
             for x in (c2.state.get("pstatus") or {}).get(str(e2), [])]
    chk("X2 icon 2366", 2366 in _ids2, _ids2)
    for _ in range(10):
        B._wb_on_player_buff_skill(c2, 0, 200)
    chk("X2 stack cap 5", st2.get("forte_stack") == 5,
        st2.get("forte_stack"))
    _ids5 = [int(x.get("id") or 0)
             for x in (c2.state.get("pstatus") or {}).get(str(e2), [])]
    chk("X2 icon max 2144", 2144 in _ids5 and 2366 not in _ids5, _ids5)
    d2 = B._wb_modify_boss_hit_damage(c2, e2, 0, 24610, 1000,
                                      is_craft=True, magic=False)
    chk("X2 damage x1.5", d2 == 1500, d2)
    d2a = B._wb_modify_boss_hit_damage(c2, e2, 0, 24612, 1000,
                                       is_art=True, magic=True)
    chk("X2 art damage x1.5", d2a == 1500, d2a)
    # STR 降低 → 叠层归零 + 图标消失
    B._wb_on_boss_status(c2, e2, 117, 517)
    chk("X2 reset by STR down", st2.get("forte_stack") == 0,
        st2.get("forte_stack"))
    _ids0 = [int(x.get("id") or 0)
             for x in (c2.state.get("pstatus") or {}).get(str(e2), [])]
    chk("X2 icons cleared", 2366 not in _ids0 and 2144 not in _ids0, _ids0)
    # 抗性：STR/ATS 降低 100% 吃（0 抵抗），DEF 降低仍 50%
    chk("X2 STR down resist 0",
        B._monday_boss_resist(c2, e2, 117, 517) == 0.0)
    chk("X2 ATS down resist 0",
        B._monday_boss_resist(c2, e2, 121, 521) == 0.0)
    chk("X2 DEF down resist 50",
        B._monday_boss_resist(c2, e2, 119, 519) == 50.0)
    # 强制回合数：STR 降低按正常（不吃 2 回合）
    _p2 = B._monday_boss_adjust_params(c2, e2, 117, 517, [7, 2, 80])
    chk("X2 STR down normal turns", _p2[0] == 7, _p2)
finally:
    B._battle_skill_name = _orig_name
    B._wb_is_defensive = _orig_def

# ---- X3 火曜 阶段 DEBUFF 复活补挂 ----
c3, e3 = make_conn(990302)
st3 = B._wb_state(c3)
st3["phase"] = 2
st3["phase_done"] = True
c3.state["pstatus"] = {}
n3 = B._wb_reapply_party_status(c3, [0])
seq3 = c3.state["pstatus"].get("0") or []
chk("X3 reapply", n3 == 1 and any(int(x.get("id") or 0) == 207
                                 for x in seq3), seq3)

# ---- X4 土曜 抗性：异常全 0 抵抗，但即死免疫（2026-10-26 用户裁定）----
c4, e4 = make_conn(990305)
chk("X4 sat poison resist 0",
    B._monday_boss_resist(c4, e4, 101, 1046) == 0.0)
chk("X4 sat instant resist 100",
    B._monday_boss_resist(c4, e4, 141, 1056) == 100.0)
chk("X4 sat statdown resist 0",
    B._monday_boss_resist(c4, e4, 117, 517) == 0.0)

# ---- X5 土曜 ダークマター反应 ----
c5, e5 = make_conn(990305)
st5 = B._wb_state(c5)
c5.state["pstatus"] = {}
B._wb_apply_status(c5, e5, 101, 1046, 3, [3, 0, 0, 0, 0, 0], force=True)
B._wb_apply_status(c5, e5, 102, 1047, 3, [3, 0, 0, 0, 0, 0], force=True)
rq5 = st5.get("reactive_queue") or []
chk("X5 darkmatter queued", bool(rq5) and int(rq5[0]["skill"]) == 24622
    and int(rq5[0]["fixed_pct"]) == 50, rq5)
chk("X5 queued flag", st5.get("darkmatter_queued") is True)

# ---- X6 土曜 封魔中仍强制放 + 行动结束解锁 ----
c6, e6 = make_conn(990305)
st6 = B._wb_state(c6)
c6.state["pstatus"] = {}
B._wb_apply_status(c6, e6, 101, 1046, 3, [3, 0, 0, 0, 0, 0], force=True)
B._wb_apply_status(c6, e6, 102, 1047, 3, [3, 0, 0, 0, 0, 0], force=True)
# 封魔（case 1025）挂在 BOSS 身上
B._wb_apply_status(c6, e6, 105, 1025, 9, [9, 0, 0, 0, 0, 0], force=True)
for u in c6.state.get("atb") or []:
    if int(u[0]) == e6:
        u[2] = 0
    else:
        u[2] = 9999
B._normalize_atb(c6.state["atb"])
ok6 = B.on_action_request(c6)
sid6 = (B._spelling_get(c6, e6) or {}).get("skill")
# 2026-10-28 用户第 5 条：阶段/被动强制技能改为**跳过咏唱直接发动**——
# 不再写 205/待发动账本，而是直接 push 203+225（skill 24622），
# _wb_fixed_pct 也在 _enemy_art_fire 里被消费掉。
sk6 = ""
for _p in c6.pushes:
    for _bucket in (_p[3] or []):
        for _s in (_bucket if isinstance(_bucket, list) else [_bucket]):
            sk6 += str(_s)
chk("X6 forced darkmatter instant",
    ok6 and sid6 is None and "24622" in sk6, (sid6, sk6[:80]))
chk("X6 fixed 50% consumed",
    not (c6.state.get("_wb_fixed_pct") or {}).get(str(e6)),
    c6.state.get("_wb_fixed_pct"))
B._wb_after_boss_action(c6, e6)
chk("X6 unlock after action", st6.get("darkmatter_queued") is False)

# ---- X7 金曜 doom 归零 → 无视复活 ----
c7, e7 = make_conn(990304, deploy=[2505, 302])
st7 = B._wb_state(c7)
st7["phase"] = 2
st7["doom"] = {"0": 1}
c7.state["role_hp"][0] = 500
c7.state["pstatus"] = {"0": [{"id": 117, "case": 517, "left": 99,
                              "params": [99, 2, 80], "src": e7,
                              "src_skill": 24620, "fresh": False}]}
B._wb_after_player_action(c7, 0)
chk("X7 doom KO", c7.state["role_hp"][0] == 0, c7.state["role_hp"])
chk("X7 no-revive mark", (c7.state.get("wb_no_revive") or {}).get("0")
    is True, c7.state.get("wb_no_revive"))
# 复活道具无效
_orig_take = IT.take
_orig_meta = B._item_battle_meta
IT.take = lambda conn, item_id, n: n
B._item_battle_meta = lambda: {"30007": {
    "kind": "revive", "value": 300, "mode": 1, "skill": 40006,
    "params": [1, 300, 0, 0, 0, 0]}}
try:
    B.on_player_use(c7, [0, 30007],
                    [json.dumps([1]), json.dumps([1]),
                     json.dumps({"x": 8, "y": 8})])
finally:
    IT.take = _orig_take
    B._item_battle_meta = _orig_meta
chk("X7 revive ignored", c7.state["role_hp"][0] == 0, c7.state["role_hp"])

# ---- X8 复活道具正常时仍可复活（对照组） ----
c8, e8 = make_conn(990304, deploy=[2505, 302])
c8.state["role_hp"][0] = 0
c8.state["pstatus"] = {}
IT.take = lambda conn, item_id, n: n
B._item_battle_meta = lambda: {"30007": {
    "kind": "revive", "value": 300, "mode": 1, "skill": 40006,
    "params": [1, 300, 0, 0, 0, 0]}}
try:
    B.on_player_use(c8, [0, 30007],
                    [json.dumps([1]), json.dumps([1]),
                     json.dumps({"x": 8, "y": 8})])
finally:
    IT.take = _orig_take
    B._item_battle_meta = _orig_meta
chk("X8 revive works", c8.state["role_hp"][0] == 300, c8.state["role_hp"])

# ---- X9 月曜 即死只到 20% ----
c9, e9 = make_conn(990300)
hps9 = B._mob_hp_ledger(c9)
hps9[0] = 800.0
cap9 = B._wb_instant_death_cap(c9, e9, 800)
chk("X9 cap to 20%", cap9 == 600, cap9)
hps9[0] = 150.0
cap9b = B._wb_instant_death_cap(c9, e9, 150)
chk("X9 below 20% no kill", cap9b == 0, cap9b)

# ---- X10 水曜 复活图标（2602）挂上/复活后消失 ----
c10, e10 = make_conn(990301)
c10.state["pstatus"] = {}
chk("X10 icon applied", B._wb_apply_boss_passive_icons(c10) >= 1
    and any(int(x.get("id") or 0) == 2602
            for x in (c10.state["pstatus"].get(str(e10)) or [])),
    c10.state["pstatus"].get(str(e10)))
hps10 = B._mob_hp_ledger(c10)
hps10[0] = 0.0
B._wb_try_revive(c10, hps10, {e10: 0}, {})
chk("X10 icon gone after revive",
    not any(int(x.get("id") or 0) == 2602
            for x in (c10.state["pstatus"].get(str(e10)) or [])),
    c10.state["pstatus"].get(str(e10)))

# ---- X11 金曜 能力低下的解除条件 ----
c11, e11 = make_conn(990304, deploy=[2505, 302])
c11.state["pstatus"] = {"0": [
    {"id": 117, "case": 517, "left": 99, "params": [99, 2, 80],
     "src": e11, "src_skill": 24620, "fresh": False},
    {"id": 119, "case": 519, "left": 99, "params": [99, 2, 80],
     "src": e11, "src_skill": 24620, "fresh": False},
    {"id": 121, "case": 521, "left": 99, "params": [99, 2, 80],
     "src": e11, "src_skill": 24620, "fresh": False},
    {"id": 123, "case": 523, "left": 99, "params": [99, 2, 80],
     "src": e11, "src_skill": 24620, "fresh": False},
    {"id": 125, "case": 525, "left": 99, "params": [99, 2, 20],
     "src": e11, "src_skill": 24620, "fresh": False},
    {"id": 127, "case": 527, "left": 99, "params": [99, 1, 3],
     "src": e11, "src_skill": 24620, "fresh": False},
    {"id": 129, "case": 529, "left": 99, "params": [99, 2, 80],
     "src": e11, "src_skill": 24620, "fresh": False},
]}
_orig_name11 = B._battle_skill_name
B._battle_skill_name = lambda sid: {
    900: "フォルテ", 901: "ラ・フォルテ", 902: "クレスト",
    903: "セイント", 904: "フォルトゥナ", 905: "クロノドライブ",
    906: "シルフィード", 180: "アイシクルエッジ"}.get(int(sid), "")


def _ids11():
    return {int(x.get("id") or 0) for x in
            (c11.state["pstatus"].get("0") or [])}


try:
    B._wb_friday_cleanse_on_skill(c11, 0, 900, [0])
    chk("X11 forte removes STR", 117 not in _ids11(), _ids11())
    B._wb_friday_cleanse_on_skill(c11, 0, 902, [0])
    chk("X11 crest removes DEF", 119 not in _ids11(), _ids11())
    B._wb_friday_cleanse_on_skill(c11, 0, 904, [0])
    chk("X11 fortuna removes ATS/ADF",
        121 not in _ids11() and 123 not in _ids11(), _ids11())
    B._wb_friday_cleanse_on_skill(c11, 0, 905, [0])
    chk("X11 chrono removes SPD", 125 not in _ids11(), _ids11())
    B._wb_friday_cleanse_on_skill(c11, 0, 906, [0])
    chk("X11 sylph removes MOV", 127 not in _ids11(), _ids11())
    _orig_meta11 = B._battle_meta
    B._battle_meta = lambda: {"180": [105.0, 1, 0, 0, 0, 0, 2]}
    try:
        B._wb_friday_cleanse_on_skill(c11, 0, 180, [e11])
    finally:
        B._battle_meta = _orig_meta11
    chk("X11 magic attack removes DEX", 129 not in _ids11(), _ids11())
finally:
    B._battle_skill_name = _orig_name11

# ---- X12 金曜 doom 7层图标 2469 + 无视护盾 ----
c12, e12 = make_conn(990304, deploy=[2505, 302])
st12 = B._wb_state(c12)
st12["phase"] = 2
st12["phase_done"] = True
c12.state["pstatus"] = {}
B._wb_apply_doom(c12, st12)
seq12 = c12.state["pstatus"].get("0") or []
cnt12 = [x for x in seq12 if int(x.get("id") or 0) == 2469]
chk("X12 doom icon 2469", bool(cnt12) and int(cnt12[0]["params"][0]) == 7,
    cnt12)
# 护盾状态 + 具名护盾
B._wb_apply_status(c12, 0, 91, 769, 3, [3, 0, 0, 0, 0, 0], force=True)
fx12 = B._fx_role(c12, 0)
if isinstance(fx12, dict):
    fx12.setdefault("shields", []).append({"name": "test", "left": 3,
                                           "uses": 0})
B._wb_strip_shields(c12, 0)
ids12 = {int(x.get("id") or 0) for x in
         (c12.state["pstatus"].get("0") or [])}
chk("X12 shield status removed", 91 not in ids12, ids12)
chk("X12 named shield cleared", not (fx12 or {}).get("shields"),
    (fx12 or {}).get("shields"))

print("")
if fails:
    print("FAIL:", fails)
    sys.exit(1)
print("ALL OK (X1-X12)")
