# -*- coding: utf-8 -*-
"""七曜日世界BOSS（2026-10-26 docx）自测 W1-W7。

只验服务器机制层：profile 读取、阶段触发/排队、抵抗/强制回合、
元素表、AI 权重、日曜随机元素。实机演出/图标另测。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"
import battle as B       # noqa: E402
import quests as Q       # noqa: E402
import world_boss as WB  # noqa: E402

Q.persist = lambda conn: None


class C:
    def __init__(self):
        self.state = {"deploy": [2505], "team_sub": []}
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn(role, hp=None, hpmax=1000.0):
    c = C()
    hp = hpmax * 0.5 if hp is None else hp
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


fails = []


def chk(name, cond, detail=""):
    print("%-4s %-60s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


for role in WB.ROLE_ORDER:
    prof = WB.profile_for_role(role)
    c, efo = make_conn(role)
    st = B._wb_state(c) or {}
    chk("W%s state" % role, bool(st) and st.get("role") == role
        and st.get("weekday") == prof["weekday"], st.get("name"))
    # 抵抗：取 profile 的第一个类别
    cat = next(iter(prof["resist"]))
    sid_case = {
        "poison": (101, 1046), "petrify": (110, 1041),
        "burn": (102, 1047), "freeze": (103, 1048),
        "silence": (104, 1024), "seal_art": (105, 1025),
        "dark": (107, 1045), "sleep": (106, 1043),
        "confuse": (108, 1040), "stun": (109, 1042),
        "provoke": (224, 1088), "delay": (143, 262),
        "stat_down": (117, 517), "instant_death": (141, 1056),
    }[cat]
    want = prof["resist"][cat][0]
    got = B._status_resist_chance(c, efo, sid_case[0], sid_case[1])
    chk("W%s resist %s" % (role, cat), got == want, (got, want))
    # 元素
    vals = [B._element_multiplier(role, e, c)[0] * 100 for e in range(1, 8)]
    if prof.get("elements"):
        chk("W%s elements" % role,
            [int(x) for x in vals] == list(prof["elements"]), vals)
    else:
        chk("W%s elements random" % role,
            sum(1 for x in vals if x in (200, 300, 400)) == 3
            and all(x in (0, 200, 300, 400) for x in vals), vals)
    # 阶段：打到 10%
    c.state["mob_hp"] = [100.0]
    B._wb_check_phase(c)
    chk("W%s phase" % role, B._wb_state(c).get("phase") == 2
        and B._wb_state(c).get("phase_done"), B._wb_state(c).get("phase"))
    # AI 权重（普攻/战技/アーツ/待机/移动）
    chk("W%s weights" % role, WB.weights(prof) == (10.0, 40.0, 40.0, 5.0, 5.0))
    # 至少一个阶段排队/阶段全队状态（周一/周二/…）
    st2 = B._wb_state(c)
    chk("W%s phase effect" % role,
        bool(st2.get("phase_queue")) or bool(st2.get("guard_hits"))
        or bool(st2.get("doom")) or bool(st2.get("mode_layers")),
        {"q": st2.get("phase_queue"), "guard": st2.get("guard_hits"),
         "doom": bool(st2.get("doom"))})

# 日曜随机 3 个属性且只允许 200/300/400
c, efo = make_conn(990306)
st = B._wb_state(c)
vals = st.get("elements") or []
chk("Wsun random3", sum(1 for x in vals if x in (200, 300, 400)) == 3
    and all(x in (0, 200, 300, 400) for x in vals), vals)

# 土曜魔法免疫 / 日曜 A/B / 木曜物理闪避 / 月曜 guard
c, efo = make_conn(990305)
chk("Wsat magic immune", B._wb_damage_block(c, 0, efo, 180, True) is True)
c, efo = make_conn(990306)
st = B._wb_state(c)
st["mode"] = "A"
chk("Wsun A normal blocked", B._wb_damage_block(c, 0, efo, 8012, False) is True)
chk("Wsun A craft allowed", B._wb_damage_block(c, 0, efo, 120211, False) is False)
st["mode"] = "B"
chk("Wsun B craft blocked", B._wb_damage_block(c, 0, efo, 120211, False) is True)
chk("Wsun B arts allowed", B._wb_damage_block(c, 0, efo, 180, True) is False)
c, efo = make_conn(990300)
st = B._wb_state(c)
st["guard_hits"] = 5
chk("Wmon guard block", B._wb_damage_block(c, 0, efo, 8012, False) is True
    and st["guard_hits"] == 4)

print("")
if fails:
    print("FAIL:", fails)
    sys.exit(1)
print("ALL OK")
