# -*- coding: utf-8 -*-
"""新获得角色不继承旧进度 + 历史残留自愈（2026-10-22）。

G1 grant_role 清掉同 uid 的 role_lv/潜在力/回路/装备/複製体/锁定/旧队伍
G2 heal_stale_role_state：role_lv 超过等级组 lv_max 的旧记录重置为 lv_min
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import player_data as PD  # noqa: E402


class C:
    def __init__(self, state):
        self.state = state
        self.addr = "test"
        self.pushes = []

    def push(self, *a, **k):
        self.pushes.append((a, k))


# G1 新获得 62105：同 uid 的旧进度全部清掉
st = {
    "roles_owned": [62112],
    "role_lv": {"role-local-62105": {"lv": 41, "xp": 569701}},
    "role_attr_bonus": {"role-local-62105": {"2": 3, "9": 2}},
    "orbments": {"role-local-62105": {"master_iid": 91002}},
    "equip_items": {"role-local-62105": {1: {"iid": 123}}},
    "equip_lv": {"62105": [3, 2]},
    "equip_ovr": {"62105": [1, 2]},
    "role_dupes": {"62105": ["role-local-62105#9"]},
    "role_locked": ["role-local-62105"],
    "deploy": [62112, 62105],
    "team_sub": [62105],
}
c = C(st)
assert PD.grant_role(c, 62105) is True
assert 62105 in st["roles_owned"], st["roles_owned"]
for key in ("role_lv", "role_attr_bonus", "orbments", "equip_items"):
    assert "role-local-62105" not in (st.get(key) or {}), (key, st.get(key))
assert "62105" not in (st.get("equip_lv") or {})
assert "62105" not in (st.get("equip_ovr") or {})
assert "62105" not in (st.get("role_dupes") or {})
assert "role-local-62105" not in st.get("role_locked", [])
assert 62105 not in st.get("deploy", []) and 62105 not in st.get("team_sub", [])
print("G1 OK：新获得角色清空旧等级/潜在力/回路/装备/複製体/队伍残留")

# G2 历史残留：lv41 > 62105 等级组 lv_max(30) → 回到 lv_min(1)
st2 = {
    "roles_owned": [62105],
    "role_lv": {"role-local-62105": {"lv": 41, "xp": 569701}},
    "role_attr_bonus": {"role-local-62105": {"2": 3}},
    "orbments": {"role-local-62105": {"master_iid": 91002}},
}
c2 = C(st2)
n = PD.heal_stale_role_state(c2)
assert n == 1, n
rec = st2["role_lv"]["role-local-62105"]
assert rec["lv"] == 1 and rec["xp"] == 0, rec
assert "role-local-62105" not in st2.get("role_attr_bonus", {})
assert "role-local-62105" not in st2.get("orbments", {})
assert st2.get("role_state_heal_v1") == 1
print("G2 OK：超上限旧等级重置为 Lv1、xp0，并清潜在力/回路")
print("ALL OK（G1-G2）")
