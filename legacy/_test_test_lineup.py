# -*- coding: utf-8 -*-
"""wa241：计算器「发送测试阵容」临时覆盖 T1-T14。

覆盖：
  * role_def：Lv80 / resume / 完整 attribute 键集 / 满技能 crafts
  * role_attrs.player_attrs：服务器属性按填写值
  * battle：会心/暴伤/增伤/受击减伤覆盖
  * testlineupoff（移除 state）后恢复，且不写 role_lv / 设计表
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import player_data as PD  # noqa: E402
import role_attrs as RA  # noqa: E402
import battle as B  # noqa: E402

fails = []


def chk(name, cond, detail=""):
    print("%-6s %-52s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


class C:
    def __init__(self, state):
        self.state = state
        self.addr = "test"
        self.pushes = []

    def push(self, *a, **k):
        self.pushes.append((a, k))


ATTRS = {"1": 123456, "2": 123456, "6": 9999, "7": 888, "8": 7777,
         "9": 666, "10": 55, "19": 33, "21": 44, "24": 110,
         "26": 10, "27": 5}
SKILLS = [132211, 1322134]
st = {
    "roles_owned": [62112],
    "deploy": [62112], "team_sub": [],
    "test_lineup": {"active": True, "members": {"62112": {
        "level": 80, "attrs": ATTRS, "skills": SKILLS,
        "crit": 33, "crit_extra": 44, "dmg_pct": 10,
        "receive_pct": 10, "receive_point": 5,
    }}},
}
c = C(st)
d = PD.role_def(62112, c, "role-local-62112")
chk("T1 level80", d.get("level") == 80, d.get("level"))
chk("T2 resume", d.get("resume") is True)
at = d.get("attribute") or {}
chk("T3 full keys", len(at) >= 45, len(at))
chk("T4 custom attrs", at.get("1") == 123456 and at.get("6") == 9999
    and at.get("24") == 110, {k: at.get(k) for k in
                              ("1", "2", "4", "6", "24", "26")})
chk("T5 EP kept", float(at.get("4") or 0) > 0, at.get("4"))
# wa242b：只放满级 id。132211 根 id 的链末端是 132214；根 id 不能再出现
# （客户端 GetLearningSkill 按列表顺序取同组第一项，根在前会被选成 Lv1）。
chk("T6 crafts", 132214 in (d.get("crafts") or [])
    and 132211 not in (d.get("crafts") or []), d.get("crafts"))

pa = RA.player_attrs(c, 62112, "role-local-62112") or {}
chk("T7 server attrs", pa.get(1) == 123456 and pa.get(6) == 9999
    and pa.get(10) == 55, {k: pa.get(k) for k in (1, 6, 7, 10)})

cm = B._combat_status_mods(c, 0)
chk("T8 combat mods", cm.get("crit_rate") == 33
    and cm.get("crit_extra") == 44 and cm.get("dmg_rate") == 10,
    {k: cm.get(k) for k in ("crit_rate", "crit_extra", "dmg_rate")})
fl, pc = B._attr_mods(c, 0)
chk("T9 receive mods", pc.get(26) == 10 and fl.get(27) == 5, (fl, pc))

# T13 craft_data 也必须给满级（客户端 CheckAndSetCraft 会用它覆盖
# RoleData.crafts；只改 RoleData.crafts 不够）
_finals = [1322134, 1322144, 1322154, 1322162]
_cd = PD.craft_data(c)
_cdl = (_cd.get("6601") or {}).get("crafts") or []
chk("T13 craft_data max", all(x in _cdl for x in _finals),
    _cd.get("6601"))
# wa242b：模拟客户端 GetLearningSkill（同 SkillGroup 取**列表第一项**）——
# 每个根 id 都必须命中链末端，不能命中根 id 本身。
import rewards as RW  # noqa: E402
_ch = RW._skill_chains()


def _first_same_group(skills, root):
    g = (int((_ch.get(str(root)) or {}).get("grp") or 0))
    for s in skills:
        sg = int((_ch.get(str(s)) or {}).get("grp") or 0)
        if g and sg == g:
            return int(s)
    return None


_root6601 = [int(x) for x in
             ((PD._role_json().get("crafts") or {}).get("6601") or [])]
_bad = []
for _r in _root6601:
    _nxt = int((_ch.get(str(_r)) or {}).get("next") or 0)
    if not _nxt:
        continue
    _pick = _first_same_group(_cdl, _r)
    if _pick is None or int((_ch.get(str(_pick)) or {}).get("next") or 0):
        _bad.append((_r, _pick))
chk("T13b client picks max", not _bad, _bad)
chk("T13c root gone", not any(x in _cdl for x in (132211, 132231,
                                                  132251, 132261)), _cdl)

# 关闭后恢复（testlineupoff 只 pop state，不写 role_lv / 设计表）
st.pop("test_lineup")
d2 = PD.role_def(62112, c, "role-local-62112")
pa2 = RA.player_attrs(c, 62112, "role-local-62112") or {}
chk("T10 off level", d2.get("level") != 80 and not d2.get("resume"),
    (d2.get("level"), d2.get("resume")))
chk("T11 off attrs", pa2.get(6) != 9999, pa2.get(6))
chk("T12 no role_lv write", "role_lv" not in st, st.get("role_lv"))
_cd2 = PD.craft_data(c)
chk("T14 craft_data off", not any(
    x in ((_cd2.get("6601") or {}).get("crafts") or []) for x in _finals),
    _cd2.get("6601"))

print("")
if fails:
    print("FAIL:", fails)
    sys.exit(1)
print("ALL OK (T1-T14)")
