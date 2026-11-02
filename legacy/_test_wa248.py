# -*- coding: utf-8 -*-
"""wa248：+属性% アーツ叠层（最多 1 层 / 红图标 / 回合重置）+ AT EP 回复不扣 EP。

2026-10-25 用户两条：
  1. クレスト / ラ・クレスト / フォルテ / ラ・フォルテ / クロノドライブ /
     フォルトゥナ / セイント 可叠最多 1 次；未到期前再放 → 回合数立刻回满，
     图标变红色版本（客户端 IncreaseOrDecreaseAttr.CapReached →
     status._iconIdOnCap）。
  2. 有时吃到 AT 奖励的 EP 回复反而扣 EP。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B          # noqa: E402
import quests as Q          # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []
        self.addr = "wa248"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn(mob=100113, hp=5000):
    c = FakeConn({})
    c.state["deploy"] = [401]
    c.state["team_sub"] = []
    c.state["battle_mobs"] = {
        "roles": [mob], "uids": ["e0"], "group": 1, "lv": 1,
        "spds": [10.0], "hps": [hp], "atk": 9001, "atk_list": [9001],
    }
    c.state["role_hp"] = [5000, 5000]
    c.state["role_hp_max"] = [5000, 5000]
    c.state["mob_hp"] = [hp]
    c.state["passive_fx"] = {}
    c.state["passive_status_params"] = {}
    c.state["pstatus"] = {}
    c.state["at_bonus_queue"] = []
    c.state["atb"] = [[0, 100, 0, 0], [1, 90, 10, 1]]
    c.state["player_pos_by_order"] = {"0": (8, 10)}
    c.state["player_pos"] = (8, 10)
    c.state["role_ep"] = {0: 500}
    c.pushes.clear()
    return c


def cast_buff(c, skill_id, target=1, point=None):
    pt = point or {"x": 8, "y": 10}
    assert B.on_player_spell(c, [target, skill_id], [json.dumps(pt)])
    assert B.on_player_attack(
        c, [json.dumps([target]), json.dumps([target]),
            json.dumps(skill_id), json.dumps(pt)])


def statuses(c, order=0):
    return [x for x in (c.state["pstatus"].get(str(order)) or [])
            if int(x.get("id") or 0) in (514, 516, 518, 520, 522)
            and "case" in x]


def one_status(c, sid, order=0):
    rows = [x for x in statuses(c, order) if int(x["id"]) == sid]
    assert len(rows) == 1, rows
    return rows[0]


# ---- B1 フォルテ → ラ・フォルテ：25 + 25 = 50，单条，回合回满 ----
c = make_conn()
cast_buff(c, 200)
st = one_status(c, 514)
assert int(st["params"][2]) == 25, st
assert int(st["left"]) == 5, st
st["left"] = 1                     # 模拟第一层只剩 1 回合
cast_buff(c, 201)
st = one_status(c, 514)
assert int(st["params"][2]) == 50, st
assert int(st["left"]) == 5, st
# 攻击包/状态池都带 50
blob = json.dumps(c.pushes, ensure_ascii=False)
assert "[5,2,50" in blob, blob[-500:]
print("B1 OK：フォルテ+ラ・フォルテ → 514 = 50%、回合重置 5")

# ---- B2 第三次仍 50（最多叠 1 次）----
cast_buff(c, 200)
st = one_status(c, 514)
assert int(st["params"][2]) == 50, st
print("B2 OK：第三次仍为 50%（上限封顶）")

# ---- B3 クレスト + ラ・クレスト → DEF 50 ----
c = make_conn()
cast_buff(c, 121)
cast_buff(c, 122)
st = one_status(c, 516)
assert int(st["params"][2]) == 50, st
print("B3 OK：クレスト+ラ・クレスト → 516 = 50%")

# ---- B4 フォルトゥナ：ATS/ADF 各 50 ----
c = make_conn()
cast_buff(c, 320)
cast_buff(c, 320)
assert int(one_status(c, 518)["params"][2]) == 50
assert int(one_status(c, 520)["params"][2]) == 50
print("B4 OK：フォルトゥナ → 518/520 各 50%")

# ---- B5 セイント：STR/DEF 各 50 ----
c = make_conn()
cast_buff(c, 361)
cast_buff(c, 361)
assert int(one_status(c, 514)["params"][2]) == 50
assert int(one_status(c, 516)["params"][2]) == 50
print("B5 OK：セイント → 514/516 各 50%")

# ---- B6 非可叠来源（src_skill 不在列表）只刷新，不叠加 ----
c = make_conn()
cast_buff(c, 200)
st = one_status(c, 514)
st["src_skill"] = 999999          # 假装是别的来源（被动等）
st["left"] = 1
cast_buff(c, 200)
st = one_status(c, 514)
assert int(st["params"][2]) == 25, st
assert int(st["left"]) == 5, st
print("B6 OK：非可叠技能来源 → 只刷新回合，不叠加")

# ---- B7 敌方辅助アーツ クレスト 也叠（50%）----
c = make_conn(mob=990300, hp=1000000)
efo = B.enemy_first_order(c)
B._enemy_support_art_fire(c, efo, 121, [efo], {"x": 7, "y": 4})
B._enemy_support_art_fire(c, efo, 121, [efo], {"x": 7, "y": 4})
st = one_status(c, 516, efo)
assert int(st["params"][2]) == 50, st
print("B7 OK：敌方クレスト 二次施放 → 50%")

# ---- E1 AT EP 回复：账本高于上限时不得扣回 ----
c = make_conn()
B._max_ep = lambda conn, order: 130
c.state["at_bonus_queue"] = [6]     # EP +50%
c.state["at_bonus_turn_seq"] = 0
c.state["role_ep"] = {0: 300}
c.pushes.clear()
B._at_bonus_begin(c, 0)
assert c.state["role_ep"][0] == 300, c.state["role_ep"]
assert not any(s32 and s32[0] and len(s32[0]) >= 3
               and s32[0][0] == 0 and s32[0][1] == 3 and s32[0][2] < 300
               for _m, _u, s32, _s in c.pushes), c.pushes
print("E1 OK：EP 300 > 上限 130 → AT 回复不扣 EP")

# ---- E2 正常 AT EP 回复 ----
c = make_conn()
B._max_ep = lambda conn, order: 130
c.state["at_bonus_queue"] = [6]
c.state["at_bonus_turn_seq"] = 0
c.state["role_ep"] = {0: 10}
c.pushes.clear()
B._at_bonus_begin(c, 0)
assert c.state["role_ep"][0] == 75, c.state["role_ep"]
print("E2 OK：EP 10 + 50%%(65) → 75")

# ---- E3 109 演出路径：超上限时 diff 0 / 无 role_update ----
c = make_conn()
B._max_ep = lambda conn, order: 130
c.state["at_bonus_queue"] = [6]
c.state["at_bonus_turn_seq"] = 0
c.state["role_ep"] = {0: 300}
c.state["at_bonus_applied"] = None
infos = B._at_bonus_turn_start(c)
assert c.state["role_ep"][0] == 300, c.state["role_ep"]
assert infos and infos[0]["attackees_info"]["0"]["diff_ep"] == 0, infos
assert infos[0]["roles_data_update"]["role_update"] == {}, infos[0]
print("E3 OK：109 路径 EP 超上限 → 飘 0，不写 absolute EP")

print("ALL OK（wa248）")
