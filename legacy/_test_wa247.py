# -*- coding: utf-8 -*-
"""wa247：情报卡属性有効率 / 辅助魔法目标侧 / 暗物质吸引 / 测试阵容 EP9999。

2026-10-25 用户四条：
  1. 解析出来的属性有効率全 0、状态变化有効率方向不对；
  2. 对己方的魔法施加到敌方身上；敌方辅助魔法目标变成我方；
  3. 暗物质吸引方向不对、不够强力；
  4. 计算器下发角色 EP 9999。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B          # noqa: E402
import player_data as PD    # noqa: E402
import quests as Q          # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []
        self.addr = "wa247"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def has(c, cmd):
    return any(p[1] and p[1][0] and p[1][0][0] == cmd for p in c.pushes)


def make_conn(mob=100113, hp=5000, second=False):
    c = FakeConn({})
    c.state["deploy"] = [401]
    c.state["team_sub"] = []
    roles = [mob] + ([100113] if second else [])
    c.state["battle_mobs"] = {
        "roles": roles, "uids": ["e%d" % i for i in range(len(roles))],
        "group": 1, "lv": 1, "spds": [10.0] * len(roles),
        "hps": [hp] * len(roles), "atk": 9001,
        "atk_list": [9001] * len(roles),
    }
    c.state["role_hp"] = [5000, 5000]
    c.state["role_hp_max"] = [5000, 5000]
    c.state["mob_hp"] = [hp] * len(roles)
    c.state["passive_fx"] = {}
    c.state["passive_status_params"] = {}
    c.state["pstatus"] = {}
    c.state["at_bonus_queue"] = []
    c.state["atb"] = [[0, 100, 0, 0], [1, 90, 10, 1]]
    c.pushes.clear()
    return c


# ---- T1 skill_target 数据核 -------------------------------------------
assert B._skill_target_info(121)["select"] == 7      # 自己/队友
assert B._skill_target_info(201)["select"] == 7
assert B._skill_target_info(360)["select"] == 64     # 敌方单体
assert B._skill_target_info(301)["select"] == 0      # 地点范围（敌方）
assert B._skill_target_info(301)["area"] == 5        # Circle3
print("T1 OK：skill_target 目标侧/范围（121/201=我方，360=敌方，301=地点）")

# ---- T2 属性有効率 224（2026-10-25 改为推送客户端最终显示原值）----
c = make_conn(990300)
efo = B.enemy_first_order(c)
c.pushes.clear()
B._push_enemy_element_rates(c)
vals = {}
for _m, _u, s32, _st in c.pushes:
    if s32 and s32[0] and len(s32[0]) >= 3 and s32[0][0] == efo:
        vals[int(s32[0][1])] = int(s32[0][2])
# 2026-10-28：月曜 BOSS 的 docx 元素表（时/空/幻 120）已生效，更新断言。
assert vals == {51: 100, 52: 50, 53: 100, 54: 150, 55: 120, 56: 120,
                57: 120}, vals
print("T2 OK：990300 属性有効率 地100/水50/火100/風150/時120/空120/幻120")

# ---- T3 玩家辅助魔法 201（ラ・フォルテ）→ 我方 ----------------------
c = make_conn(100113)
c.state["player_pos_by_order"] = {"0": (8, 10)}
c.state["player_pos"] = (8, 10)
c.state["role_ep"] = {0: 500}
c.pushes.clear()
assert B.on_player_spell(c, [1, 201], ['{"x":8,"y":10}'])
# 101 发动（客户端对辅助技通常 attackees=[]）
B.on_player_attack(c, [json.dumps([1]), json.dumps([]),
                       json.dumps(201), json.dumps({"x": 8, "y": 10})])
assert c.state["pstatus"].get("0"), c.state["pstatus"]
assert any(int(x.get("id") or 0) == 514
           for x in c.state["pstatus"].get("0") or []), c.state["pstatus"]
assert not (c.state["pstatus"].get("1") or []), c.state["pstatus"]
assert c.state["mob_hp"] == [5000], c.state["mob_hp"]
print("T3 OK：ラ・フォルテ 514 挂在我方 Order0，敌方无状态/无伤")

# ---- T4 敌方辅助魔法 121（クレスト）→ 敌方自己 ----------------------
c = make_conn(990300, hp=1000000)
efo = B.enemy_first_order(c)
c.state["role_hp"] = [5000, 5000]
c.pushes.clear()
assert B._enemy_art_fire(c, efo, 121, [efo], {"x": 7, "y": 4})
assert c.state["role_hp"][0] == 5000, c.state["role_hp"]
assert any(int(x.get("id") or 0) == 516
           for x in c.state["pstatus"].get(str(efo)) or []), c.state["pstatus"]
print("T4 OK：敌方クレスト 516 挂在敌方自己，玩家 HP 不变")

# ---- T5 暗物质吸引：3x3 大怪停在施法者旁边 --------------------------
c = make_conn(100128)
efo = B.enemy_first_order(c)
c.state["player_pos_by_order"] = {"0": (8, 10)}
c.state["player_pos"] = (8, 10)
c.state["enemy_pos"] = {str(efo): (12, 12)}
# 301: _kbDistance=-10 / _kbDirection=5（FromTargetToOpponent）
assert B._kb_destination(c, 0, efo, -10, 5) == (10, 10), \
    B._kb_destination(c, 0, efo, -10, 5)
print("T5 OK：ダークマター 吸引停在 (10,10)（3x3 足迹贴住施法者）")

# ---- T6 测试阵容 EP 9999 ---------------------------------------------
c = make_conn(100113)
c.state["test_lineup"] = {"active": True, "members": {"401": {}}}
c.state["role_ep"] = {}
assert B._max_ep(c, 0) == 9999, B._max_ep(c, 0)
assert B._ep_get(c, 0) == 9999, B._ep_get(c, 0)
c.state["roles_owned"] = [401]
rd = PD.role_def(401, c)
assert rd.get("resume") is True, rd.keys()
assert float((rd.get("attribute") or {}).get("3")) == 9999.0, rd.get("attribute")
assert float((rd.get("attribute") or {}).get("4")) == 9999.0, rd.get("attribute")
print("T6 OK：测试阵容 _max_ep/_ep_get/RoleData attribute = 9999")

print("ALL OK（wa247）")
