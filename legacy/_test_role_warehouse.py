# -*- coding: utf-8 -*-
"""wa239：角色仓库批量删除（计算器「从仓库删除阵容」后端）W1-W3。

W1 revoke_roles_bulk：从 roles_owned + deploy/team_sub 移除
W2 不存在的 role / role<=0 忽略，不误删
W3 删除后再 grant_roles_bulk：重新入账并按新获得清旧进度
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


fails = []


def chk(name, cond, detail=""):
    print("%-4s %-52s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


st = {
    "roles_owned": [201, 302, 62112, 2505],
    "deploy": [62112, 2505],
    "team_sub": [2505, 302],
    "role_lv": {"role-local-2505": {"lv": 55, "xp": 123}},
}
c = C(st)
removed = PD.revoke_roles_bulk(c, [62112, 2505, 999999, 0, -5])
chk("W1 removed", removed == [2505, 62112], removed)
chk("W1 owned", st["roles_owned"] == [201, 302], st["roles_owned"])
chk("W1 deploy", st["deploy"] == [], st["deploy"])
chk("W1 team_sub", st["team_sub"] == [302], st["team_sub"])

removed2 = PD.revoke_roles_bulk(c, [201, 201, 302])
chk("W2 removed2", removed2 == [201, 302], removed2)
chk("W2 owned empty", st["roles_owned"] == [], st["roles_owned"])
chk("W2 again no-op", PD.revoke_roles_bulk(c, [201]) == [])

added = PD.grant_roles_bulk(c, [2505])
chk("W3 re-grant", added == [2505] and 2505 in st["roles_owned"], added)
chk("W3 stale progress cleared",
    "role-local-2505" not in (st.get("role_lv") or {}),
    st.get("role_lv"))

print("")
if fails:
    print("FAIL:", fails)
    sys.exit(1)
print("ALL OK (W1-W3)")
