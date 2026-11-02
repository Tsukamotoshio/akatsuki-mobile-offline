# -*- coding: utf-8 -*-
"""异常状态阻止行动自测（wa160）。

B1 敌方中了气绝（108/case1040）→ on_action_request 回 207 待機，
   不攻击玩家、状态剩余回合 -1
B2 敌方中了炎伤（102/case1047）→ 不阻止行动（仍会出手）
B3 玩家中了气绝但客户端仍发 101 → 兜底回 207，不出伤害
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"
import battle as B  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None
ROSTER = [2505, 302, 62112, 62006]


class C:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn():
    c = C()
    c.state["deploy"] = list(ROSTER)
    spec = {"roles": [100128], "uids": ["t-100128"], "group": 1,
            "lv": 1, "spds": [16.0], "hps": [50000.0],
            "atk": 9301, "atk_list": [9301]}
    B.run_auto_battle(c, spec)
    c.state["role_hp"] = [5000] * 4
    c.state["role_hp_max"] = [5000] * 4
    c.state["mob_hp"] = [50000.0]
    efo = B.enemy_first_order(c)
    # 把敌人放到 ATB 队首
    for u in c.state.get("atb") or []:
        u[2] = -100 if int(u[0]) == efo else 100 + int(u[0])
    c.pushes.clear()
    return c, efo


def has_wait(c):
    return any(u and u[0] == [B.C2_WAIT] for _, u, _, _ in c.pushes)


# ---- B1：敌方气绝 → 待機 ----
c, efo = make_conn()
c.state.setdefault("pstatus", {})[str(efo)] = [
    {"id": 108, "case": 1040, "params": [3, 0, 0, 0, 0, 0], "left": 3}]
rh0 = list(c.state["role_hp"])
hp0 = list(c.state["mob_hp"])
assert B.on_action_request(c), "on_action_request 应返回 True"
assert has_wait(c), "没有 207 待機包"
assert c.state["role_hp"] == rh0, ("气绝的敌人不应攻击玩家", rh0,
                                  c.state["role_hp"])
assert c.state["mob_hp"] == hp0, ("敌人血量不应变化", hp0,
                                  c.state["mob_hp"])
left = c.state["pstatus"][str(efo)][0]["left"]
assert left == 2, ("气绝剩余回合应 -1", left)
print("B1 OK：敌方气绝 → 207 待機，玩家未受伤，气绝 3→2 回合")


# ---- B2：敌方炎伤（不阻止行动）→ 仍会攻击 ----
c, efo = make_conn()
c.state.setdefault("pstatus", {})[str(efo)] = [
    {"id": 102, "case": 1047, "params": [3, 0, 0, 0, 0, 0], "left": 3}]
rh0 = list(c.state["role_hp"])
assert B.on_action_request(c), "on_action_request 应返回 True"
assert not has_wait(c), "炎伤不应阻止行动"
assert any(int(x) < int(y) for x, y in zip(c.state["role_hp"], rh0)), \
    ("炎伤的敌人应正常出手", rh0, c.state["role_hp"])
print("B2 OK：敌方炎伤仍正常行动（玩家 HP 有变化）")


# ---- B3：玩家气绝 + 101 → 兜底待機 ----
c, efo = make_conn()
c.state.setdefault("pstatus", {})["0"] = [
    {"id": 108, "case": 1040, "params": [3, 0, 0, 0, 0, 0], "left": 3}]
hp0 = list(c.state["mob_hp"])
strs = [json.dumps([1]), json.dumps([efo + 1]), json.dumps(8012),
        json.dumps({"x": 7, "y": 4})]
assert B.on_player_attack(c, strs, is_spell=False)
assert has_wait(c), "玩家气绝应回 207"
assert c.state["mob_hp"] == hp0, ("玩家气绝不应造成伤害", hp0,
                                  c.state["mob_hp"])
print("B3 OK：玩家气绝时 101 也被兜底为 207，未造成伤害")
print("ALL OK（B1-B3）")
