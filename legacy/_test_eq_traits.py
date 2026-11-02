# -*- coding: utf-8 -*-
"""改造特殊词条（eq_traits）：灼熱叠层/延焼增伤/清状态 + 会心加成。"""
import io
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")
import battle as B
import equip_affix as EA
import player_data as PD

FAIL = []


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


class C:
    def __init__(self):
        self.state = {
            "equip_items": {"role-local-62112": {
                "1": {"iid": 410000, "attr": {
                    "eq_traits": {"0": "burn_blade",
                                  "1": "burn_spread"}}},
            }},
            "pstatus": {},
            "mob_hp": [1000],
        }
        self.addr = "test"
        self.pushes = []

    def push(self, *a, **k):
        self.pushes.append((a, k))


# ---- 固定环境：订单 0 = 我方莉夏，订单 10 = 敌人 ----
B._battle_role_of = lambda conn, order: 62112
PD.base_uid_of = lambda conn, rid: "role-local-62112"
B.enemy_first_order = lambda conn: 10
B._enemy_uid = lambda conn, order: "enemy-%s" % int(order)
B._is_enemy = lambda conn, order: int(order) >= 10
B._mob_hp_ledger = lambda conn: conn.state.setdefault("mob_hp", [1000])
B._enemy_base_attrs = lambda conn, order: {2: 1000}
B._push_attr = lambda *a, **k: None
B._enemy_pos = lambda conn, order: (0, 0)
B._raid_score = lambda conn: 0
B.attack_info = lambda *a, **k: {"attackees_info": {}}
B._status_log = lambda *a, **k: None
B.BLOG.damage = lambda *a, **k: None
B.BLOG.status = lambda *a, **k: None

# ---- T1 会心加成 ----
conn = C()
b = B._eq_trait_bonus(conn, 0)
chk(b["burn_chance"] == 25 and b["burn_spread"], "T1a 灼熱词条汇总")
chk(b["crit_rate"] == 0 and b["crit_dmg"] == 0, "T1b 无会心词条")

conn.state["equip_items"]["role-local-62112"]["2"] = {
    "iid": 420000, "attr": {"eq_traits": {"0": "crit_blade",
                                          "1": "crit_boost"}}}
conn.state.pop("eq_trait_cache", None)
b2 = B._eq_trait_bonus(conn, 0)
chk(b2["crit_rate"] == 8 and b2["crit_dmg"] == 20, "T1c 会心の刃/強化")

# ---- T2 灼熱叠层 ----
conn.state["pstatus"] = {}
n1 = B._eq_burn_apply(conn, 0, 10)
n2 = B._eq_burn_apply(conn, 0, 10)
n3 = B._eq_burn_apply(conn, 0, 10)
n4 = B._eq_burn_apply(conn, 0, 10)       # 上限 3 层
chk((n1, n2, n3, n4) == (1, 2, 3, 3), "T2 灼熱叠层上限 3")
entries = [x for x in conn.state["pstatus"]["10"]
           if x.get("case") == 1047 and x.get("eq_burn")]
chk(len(entries) == 1 and entries[0]["eq_stacks"] == 3, "T2 同状态只保留一条")

# ---- T3 每回合伤害：3 层 + 延焼 = 8+8=16% ×1.5 = 24% ----
conn.state["mob_hp"] = [1000]
conn.state.pop("dot_end_applied", None)
B._dot_end_turn(conn, 10)
chk(conn.state["mob_hp"][0] == 760, "T3 灼熱3层+延焼 24%%伤害（1000→760）")

# ---- T4 无延焼时 3 层 = 16% ----
conn.state["equip_items"]["role-local-62112"]["1"]["attr"]["eq_traits"] = {
    "0": "burn_blade"}
conn.state.pop("eq_trait_cache", None)
conn.state["mob_hp"] = [1000]
conn.state.pop("dot_end_applied", None)
B._dot_end_turn(conn, 10)
chk(conn.state["mob_hp"][0] == 840, "T4 灼熱3层 16%%伤害（1000→840）")

# ---- T5 清除灼熱会登记 Remove FX ----
conn.state.pop("pending_status_remove", None)
ok = B._eq_burn_clear(conn, 10)
chk(ok and not [x for x in conn.state["pstatus"].get("10", [])
                if x.get("eq_burn")], "T5 灼熱从 pstatus 移除")
chk(bool(conn.state.get("pending_status_remove")), "T5 登记头顶 FX 清除")

print("ALL OK — 改造特殊词条" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
