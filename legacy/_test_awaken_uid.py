# -*- coding: utf-8 -*-
"""究极觉醒（specialNext == 自己）与複製体觉醒的 UID 回归测试。

2026-11-01 用户实机：对 62112（莉夏）做究极觉醒后客户端日志：
  [PlayerRole] GetRole: role role-local-62106#75 counld not be found
  [PanelCraftUpgrade] ShowUpgradedCrafts: Get null new role data
  Object reference not set to an instance of an object

根因：_transform_role(old_rid == new_rid) 的 `already = new_rid in owned`
在移除旧 rid 前为 True，随后 `owned.remove(old_rid)` 没有再把角色加回 →
role_instances 不再生成该角色 → 客户端 RolePool 里 #75 消失。
另外 `already` 分支还会把同一个 uid 再 add_role_dupe 一次，产生重复 uid。

覆盖：
  A1 再誕生：角色仍在 roles_owned，uid 不重复，等级回 LvMax
  A2 再誕生但基座是本体 uid：同样不丢角色
  A3 普通觉醒：基座是本体 uid（旧行为不变）
  A4 普通觉醒：基座是複製体 → 该複製体成为新形态本体；旧形态本体保留为複製体；
     不产生重复 uid
"""
import copy
import os
import sys

os.environ["AKATSUKI_RULES"] = "online"
os.environ.pop("AKATSUKI_ONLINE", None)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import player_data as PD    # noqa: E402
import rewards as R         # noqa: E402

FAIL = []


def chk(ok, msg):
    print(("PASS " if ok else "FAIL ") + msg)
    if not ok:
        FAIL.append(msg)


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.account_uid = "u-awaken"
        self.username = "tester"
        self.addr = ("test", 0)
        self.real_port = 0
        self.pushes = []

    def push(self, *a, **k):
        pass


def base_state(rid):
    return {
        "roles_owned": [rid],
        "role_uid_override": {},
        "role_dupes": {},
        "role_base_gone": [],
        "role_dupe_serial": 100,
        "role_lv": {},
        "deploy": [rid],
        "team_sub": [],
        "deploy_uids": [],
        "team_sub_uids": [],
    }


# ---- A1 再誕生 + 基座是複製体 --------------------------------------------
st = base_state(62112)
st["role_dupes"]["62112"] = [
    "role-local-62106#75", "role-local-62106#76",
    "role-local-62106#77", "role-local-62106#78",
]
st["team_sub"] = [62112]
st["team_sub_uids"] = ["role-local-62106#75"]
st["role_lv"]["role-local-62106#75"] = {"lv": 79, "xp": 100}
c = FakeConn(st)
R._transform_role(c, 62112, 62112, base_uid="role-local-62106#75")
chk(62112 in (c.state.get("roles_owned") or []), "A1 角色仍在 roles_owned")
dupes = c.state["role_dupes"].get("62112") or []
chk(dupes.count("role-local-62106#75") == 1,
    "A1 #75 只出现一次：%r" % (dupes,))
lv = (c.state.get("role_lv") or {}).get("role-local-62106#75") or {}
curve = R.level_curve((R.role_row(62112) or {}).get("_levelGroup")) or {}
chk(int(lv.get("lv") or 0) == int(curve.get("lv_max") or 0),
    "A1 等级回 LvMax=%s（实际 %s）" % (curve.get("lv_max"), lv.get("lv")))
rows = [(u, rid) for _pid, u, rid in PD.role_instances(c) if int(rid) == 62112]
chk(any(u == "role-local-62106#75" for u, _r in rows),
    "A1 role_instances 仍含 #75：%r" % (rows,))
chk(not ((c.state.get("role_uid_override") or {}).get("62112")),
    "A1 没有给 62112 乱设本体覆写")

# ---- A2 再誕生 + 基座是本体 uid ------------------------------------------
st = base_state(62112)
st["role_dupes"]["62112"] = ["role-local-62112#75"]
st["role_lv"]["role-local-62112"] = {"lv": 50, "xp": 0}
c = FakeConn(st)
R._transform_role(c, 62112, 62112)
chk(62112 in (c.state.get("roles_owned") or []), "A2 角色仍在 roles_owned")
chk((c.state.get("role_dupes").get("62112") or []).count("role-local-62112") == 0,
    "A2 本体 uid 没有被并进複製体")

# ---- A3 普通觉醒（基座本体）---------------------------------------------
st = base_state(62105)
st["role_dupes"]["62105"] = ["role-local-62105#9"]
st["role_lv"]["role-local-62105"] = {"lv": 30, "xp": 0}
c = FakeConn(st)
R._transform_role(c, 62105, 62106, base_uid="role-local-62105")
chk(62106 in (c.state.get("roles_owned") or []) and
    62105 not in (c.state.get("roles_owned") or []),
    "A3 形态 62105 -> 62106")
chk((c.state.get("role_uid_override") or {}).get("62106") == "role-local-62105",
    "A3 新形态继承旧本体 uid")
chk("role-local-62105#9" in (c.state.get("role_dupes").get("62106") or []),
    "A3 複製体移到新 rid")
rows = [(u, rid) for _pid, u, rid in PD.role_instances(c) if int(rid) == 62106]
chk(sum(1 for u, _r in rows if u == "role-local-62105") == 1,
    "A3 本体 uid 只出现一次：%r" % (rows,))

# ---- A4 普通觉醒 + 基座是複製体 ------------------------------------------
st = base_state(2405)
st["role_uid_override"]["2405"] = "role-local-2405#51"
st["role_dupes"]["2405"] = ["role-local-2405#100", "role-local-2405#106"]
st["role_lv"]["role-local-2405#100"] = {"lv": 30, "xp": 2361622}
c = FakeConn(st)
R._transform_role(c, 2405, 2406, base_uid="role-local-2405#100")
chk(2406 in (c.state.get("roles_owned") or []), "A4 新形态归账号所有")
chk((c.state.get("role_uid_override") or {}).get("2406") ==
    "role-local-2405#100", "A4 选中複製体成为新形态本体 uid")
d2406 = c.state.get("role_dupes").get("2406") or []
chk("role-local-2405#100" not in d2406,
    "A4 #100 不在複製体表（避免本体/复制体同 uid）：%r" % (d2406,))
chk("role-local-2405#51" in d2406,
    "A4 旧形态本体 #51 保留为複製体：%r" % (d2406,))
chk("role-local-2405#106" in d2406,
    "A4 其他複製体一并搬走：%r" % (d2406,))
rows = [(u, rid) for _pid, u, rid in PD.role_instances(c) if int(rid) == 2406]
chk(sum(1 for u, _r in rows if u == "role-local-2405#100") == 1,
    "A4 #100 在 RolePool 只出现一次：%r" % (rows,))
chk(sum(1 for u, _r in rows if u == "role-local-2405#51") == 1,
    "A4 #51 在 RolePool 只出现一次：%r" % (rows,))

print("ALL OK" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
