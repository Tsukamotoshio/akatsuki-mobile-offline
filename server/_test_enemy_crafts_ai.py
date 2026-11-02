# -*- coding: utf-8 -*-
"""wa163 测试战斗：敌方莉夏的战技组接入 AI（2026-10-22 用户第 2 条）。

T1 spec 的 enemy_crafts 进入 battle_mobs（供 AI 使用）
T2 AI 战技池只保留真战技：排除普攻、S技、被动/Command/Aura、无 CP 消耗项
T3 战技 CP 消耗值来自 skill_cost.json（132231=20 / 1322162=100）
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"
import battle as B  # noqa: E402
import game_server as GS  # noqa: E402

SPEC = {
    "role": 62112, "hp": 2000000.0, "count": 1, "lv": 40,
    "spd": 144.0, "str": 5000.0, "ats": 1500.0, "def": 2000.0,
    "adf": 1500.0, "ep": 500.0, "max_ep": 500.0,
    "enemy_cp": 100, "scene": 1, "enemy_role_data": True,
    "enemy_passives": [200001, 200021, 200041,
                       1322173, 1322183, 1322193, 1322203],
    "enemy_crafts": [8076, 132211, 132231, 132251, 132262, 132281,
                     132291, 132301, 132311, 132321, 132331, 132342,
                     132351, 132361, 132371, 132375, 132378, 132383,
                     132386, 132390, 132394, 132399, 1322111, 1322121,
                     1322134, 1322144, 1322154, 1322162, 1322173,
                     1322183, 1322193, 1322203, 1322211, 1322221,
                     1322232, 1322241, 1322251, 1322261, 1322272,
                     1322281, 232211, 200001, 200021, 200041],
    "enemy_scraft": 1322162,
    "enemy_craft_rate": 0.5,
}

# ---------------------------------------------------------------------------
# T1：spec → mobs["enemy_crafts"]
# ---------------------------------------------------------------------------
m = GS._gm_test_mobs(dict(SPEC))
assert m.get("enemy_crafts") == SPEC["enemy_crafts"], m.get("enemy_crafts")
print("T1 OK：enemy_crafts %d 条进入 battle_mobs" % len(m["enemy_crafts"]))

# T1b：count=4 时每只敌人都要一份 RoleData（uid 唯一），STR 覆盖生效
SPEC4 = dict(SPEC)
SPEC4.update({"count": 4, "str": 1500.0})
m4 = GS._gm_test_mobs(SPEC4)
assert len(m4.get("enemy_roles") or []) == 4, m4.get("enemy_roles")
_uids = [x.get("uid") for x in m4["enemy_roles"]]
assert len(set(_uids)) == 4, _uids
assert all(x["attribute"]["6"] == 1500.0 for x in m4["enemy_roles"])
print("T1b OK：count=4 → 4 份 RoleData（uid 唯一），STR=1500")

# ---------------------------------------------------------------------------
# T2：AI 战技池过滤
# ---------------------------------------------------------------------------
SWAP6601 = {
    "1322141": 1322144, "132261": 132262, "1322271": 1322272,
    "132397": 132399, "132341": 132342, "1322231": 1322232,
    "132382": 132383, "1322151": 1322154, "1322161": 1322162,
    "1322191": 1322193, "1322131": 1322134, "1322201": 1322203,
    "1322171": 1322173, "1322181": 1322183,
}


class _C:
    state = {"craft_swap": {"6601": SWAP6601}, "roles_owned": [62112]}


pool = B._enemy_ai_crafts(_C(), m, B.mob_skill_info(62112))
assert 1322134 in pool, pool              # 玩家当前 龍爪斬・SP Ⅳ
assert 1322144 in pool, pool              # 爆雷符・SP Ⅳ
assert 132251 not in pool, pool           # 别的装扮，BSC 未预载
assert 132342 not in pool, pool           # 别的装扮的 BSC 未预载（实机卡死）
assert 1322162 not in pool, pool          # S技（defaultScraft）
assert 8076 not in pool, pool             # 普攻
for sid in (1322183, 1322193, 1322203, 1322173, 200001, 200021,
            200041, 232211):
    assert sid not in pool, (sid, pool)   # 被动 / Command / Aura
assert all(B._cp_skill_cost(x) > 0 for x in pool), pool
print("T2 OK：AI 战技池 %d 条（1322134/1322144 在内，未预载/S技/普攻/被动全排除）"
      % len(pool))

# ---------------------------------------------------------------------------
# T3：消耗值
# ---------------------------------------------------------------------------
assert B._enemy_craft_cost(132231) == 20, B._enemy_craft_cost(132231)
# S技 cost_type=1（当前值%）：按 cp_before 换算
assert B._enemy_craft_cost(1322162, 100) == 100
assert B._enemy_craft_cost(1322162, 154) == 154
print("T3 OK：132231 固定 20 / 1322162 S技=当前 CP 全消耗")


# ---------------------------------------------------------------------------
# T4：端到端——敌方回合（on_action_request）真的会放战技
# ---------------------------------------------------------------------------
import json  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None


class FC:
    def __init__(self):
        self.state = {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def last_infos(conn):
    for _, _u, s32, strs in reversed(conn.pushes):
        if not (s32 and s32[0] and s32[0][0] == B.POLLING_END
                and strs and strs[0]):
            continue
        slots = strs[0]
        if slots[0] == "1" and len(slots) == 1:
            continue
        main, tick = (list(slots) + ["[]", "[]"])[:2]
        raw = tick if (main == "[]" and tick != "[]") else main
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        if isinstance(data, dict):
            data = [data]
        if any(isinstance(x, dict) and x.get("skill") for x in data):
            return data
    return []


c = FC()
c.state["deploy"] = [2505, 302, 62112, 62006]
c.state["team_sub"] = []
c.state["craft_swap"] = {"6601": SWAP6601}
c.state["roles_owned"] = [2505, 302, 62112, 62006]
mobs = GS._gm_test_mobs(dict(SPEC))
mobs["enemy_craft_rate"] = 1.0
mobs["enemy_art_rate"] = 0.0
B.run_auto_battle(c, mobs)
efo = B.enemy_first_order(c)
assert efo == 4, efo
# 62006 的撃鉄（敌方眩晕）会阻止敌方出手；本测试只测敌方 AI 选战技。
for _k in list(c.state.get("pstatus") or {}):
    if int(_k) >= efo:
        c.state["pstatus"].pop(_k)
c.state["role_hp"] = [5000] * 4
c.state["role_hp_max"] = [5000] * 4
c.state["mob_hp"] = [2000000.0]
for u in c.state.get("atb") or []:
    u[2] = -100 if int(u[0]) == efo else 100 + int(u[0])
c.pushes.clear()
assert B.on_action_request(c), "敌方回合应正常出手"
infos = last_infos(c)
assert infos, c.pushes
skill = int(infos[0].get("skill") or 0)
assert skill in pool, (skill, pool)
assert skill not in (8076, 1322162), skill
print("T4 OK：敌方莉夏 AI 释放战技 %s（%s）"
      % (skill, B._battle_skill_name(skill)))

print("ALL OK（enemy crafts ai）")
