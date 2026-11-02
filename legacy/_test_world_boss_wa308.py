# -*- coding: utf-8 -*-
"""wa308 世界BOSS 9 条实机问题修（2026-10-28 用户）。

W1 水曜：行动结束回复 2% + 图标；毒/炎伤时停回复且图标消失，异常结束后恢复
W2 木曜：A/B 层数图标切换 + 物理闪避记 MISS 标记
W3 土曜：三个被动图标（固定15%/ダークマター/魔法免疫）+ jail 图标不判封技
W4 日曜：A/B 模式图标（5 层）切换 + 物理免疫图标
W5 金曜 doom：玩家行动结束倒计时 -1（_wb_after_player_action 在出招路径也会调）
"""
import json
import os
import random as _random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"
import battle as B       # noqa: E402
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


def make_conn(role, hp=500.0, hpmax=1000.0):
    c = C()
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


def boss_icons(c, e):
    return [int(x.get("id") or 0)
            for x in (c.state.get("pstatus") or {}).get(str(e)) or []]


def icon_params(c, e, sid):
    for x in (c.state.get("pstatus") or {}).get(str(e)) or []:
        if int(x.get("id") or 0) == int(sid):
            return [int(v) for v in (x.get("params") or [])]
    return None


# ---- W1 水曜 回合回复 + 图标 ----
c1, e1 = make_conn(990301)
hps1 = B._mob_hp_ledger(c1)
B._wb_apply_boss_passive_icons(c1)
chk("W1 heal icon", 2256 in boss_icons(c1, e1), boss_icons(c1, e1))
B._wb_after_boss_action(c1, e1)
chk("W1 heal fires on boss action", int(hps1[0]) == 520, hps1[0])
B._wb_apply_status(c1, e1, 101, 1046, 3, [3, 0, 0, 0, 0, 0], force=True)
hps1[0] = 500.0
B._wb_after_boss_action(c1, e1)
chk("W1 no heal with poison", int(hps1[0]) == 500, hps1[0])
chk("W1 heal icon gone", 2256 not in boss_icons(c1, e1),
    boss_icons(c1, e1))
B._wb_remove_status_from_order(c1, e1, 101, "test clear poison")
B._wb_after_boss_action(c1, e1)
chk("W1 heal resumes", int(hps1[0]) == 520, hps1[0])
chk("W1 icon back", 2256 in boss_icons(c1, e1), boss_icons(c1, e1))

# ---- W2 木曜 A/B 层数图标 + 闪避标记 ----
c2, e2 = make_conn(990303)
st2 = B._wb_state(c2)
B._wb_apply_boss_passive_icons(c2)
chk("W2 A icon 2 layers",
    icon_params(c2, e2, 90018) is not None
    and icon_params(c2, e2, 90018)[0] == 2, boss_icons(c2, e2))
B._wb_damage_block(c2, 0, e2, 24601, True)       # 魔法命中 1 次
chk("W2 A icon 1 layer", icon_params(c2, e2, 90018)[0] == 1,
    icon_params(c2, e2, 90018))
B._wb_damage_block(c2, 0, e2, 24601, True)       # 第 2 次 → B
chk("W2 switched B",
    st2.get("evade_phase") == "B"
    and icon_params(c2, e2, 90071) is not None
    and icon_params(c2, e2, 90071)[0] == 3, boss_icons(c2, e2))
B._wb_after_boss_action(c2, e2)                  # B 3→2
chk("W2 B icon 2", icon_params(c2, e2, 90071)[0] == 2,
    icon_params(c2, e2, 90071))
B._wb_after_boss_action(c2, e2)
B._wb_after_boss_action(c2, e2)                  # 0 → A
chk("W2 back to A",
    st2.get("evade_phase") == "A"
    and icon_params(c2, e2, 90018) is not None
    and icon_params(c2, e2, 90018)[0] == 2, boss_icons(c2, e2))
_orig_random = _random.random
_random.random = lambda: 0.0                     # 必闪
try:
    c2.state.pop("_wb_evade_orders", None)
    blocked = B._wb_damage_block(c2, 0, e2, 24601, False)
finally:
    _random.random = _orig_random
chk("W2 evade marks MISS",
    blocked is True
    and int(e2) in (c2.state.get("_wb_evade_orders") or set()),
    c2.state.get("_wb_evade_orders"))

# ---- W3 土曜 三个图标 + jail 不判封技 ----
c3, e3 = make_conn(990305)
B._wb_apply_boss_passive_icons(c3)
ids3 = set(boss_icons(c3, e3))
chk("W3 three icons", {90059, 5069, 12} <= ids3, ids3)
chk("W3 jail not silence", B._status_has_case(c3, e3, 1024) is False,
    boss_icons(c3, e3))
chk("W3 jail icon_only flag",
    all(x.get("icon_only") for x in
        (c3.state["pstatus"].get(str(e3)) or [])
        if int(x.get("id") or 0) == 5069))
# 行动结束清异常不能把 jail 图标清掉
c3.state["pstatus"].setdefault(str(e3), []).append(
    {"id": 101, "case": 1046, "left": 3, "params": [3, 0, 0, 0, 0, 0]})
B._wb_after_boss_action(c3, e3)
chk("W3 clear keeps icons", {90059, 5069, 12} <= set(boss_icons(c3, e3)),
    boss_icons(c3, e3))

# ---- W4 日曜 A/B 图标 + 物理免疫 ----
c4, e4 = make_conn(990306)
st4 = B._wb_state(c4)
B._wb_apply_boss_passive_icons(c4)
chk("W4 A icon 5 + phys", {27, 100001} <= set(boss_icons(c4, e4)),
    boss_icons(c4, e4))
chk("W4 A icon layers", icon_params(c4, e4, 27)[0] == 5,
    icon_params(c4, e4, 27))
for _ in range(5):
    B._wb_after_boss_action(c4, e4)
chk("W4 switched B icon",
    st4.get("mode") == "B"
    and icon_params(c4, e4, 28) is not None
    and icon_params(c4, e4, 28)[0] == 5, boss_icons(c4, e4))

# ---- W5 金曜 doom 层数（_wb_after_player_action 本身）----
c5, e5 = make_conn(990304)
st5 = B._wb_state(c5)
st5["phase"] = 2
st5["doom"] = {"0": 7}
c5.state["pstatus"] = {"0": [
    {"id": 117, "case": 517, "left": 99, "params": [99, 2, 80],
     "src": e5, "fresh": False}]}
B._wb_after_player_action(c5, 0)
chk("W5 doom 7→6", st5["doom"]["0"] == 6, st5["doom"])
B._wb_after_player_action(c5, 0)
chk("W5 doom 6→5", st5["doom"]["0"] == 5, st5["doom"])

if fails:
    print("FAIL:", fails)
    sys.exit(1)
print("ALL OK（world boss wa308）")
