# -*- coding: utf-8 -*-
"""③⁹⁰ 异常状态抗性 / RESIST 飘字 / 战技倾向 自测。

R1 status_resist.json：role 100021 组 200101 对基础状态**有効率 100%**
   （= 抵抗率 0，2026-10-25 修正了旧版的「100=抵抗」方向）；
R2 _status_resist_chance / _status_resisted：100021 不抵抗，62112（0 组）不抵抗；
R3 attack_info 的 is_resistant 能传给客户端（ResistFTHandler）；
R4 _skill_instakill_add 识别爆雷符 132231；
R5 GM spec enemy_craft_rate 进 mobs。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B
import game_server as GS


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


c = FakeConn({"deploy": [100021, 62112]})
B.run_auto_battle(c, {"roles": [100128], "uids": ["t"], "group": 1,
                      "lv": 1, "spds": [15.0], "hps": [1000.0],
                      "atk": 9301, "atk_list": [9301]})
c.state["passive_fx"] = {}
c.state["pstatus"] = {}

# R1/R2
assert B._status_resist_chance(c, 0, 101, 1046) == 0, \
    B._status_resist_chance(c, 0, 101, 1046)
assert B._status_resist_chance(c, 1, 101, 1046) == 0, \
    B._status_resist_chance(c, 1, 101, 1046)
assert B._status_resisted(c, 0, 101, 1046) is False
assert B._status_resisted(c, 1, 101, 1046) is False
# 即死映射：141/case1056 → 200001；100021 组 200101 有効率 100 → 抵抗 0
assert B._status_resist_chance(c, 0, 141, 1056) == 0
assert B._status_resist_chance(c, 0, 200001, 1056) == 0
print("R1/R2 OK：100021 有効率 100%%（抵抗率 0）；62112 无抗性组")

# R3
info = B.attack_info(0, 8012, [4], (0, 0), 10, kill=False,
                     diffs={4: -10}, resist_orders={4})
assert info["attackees_info"]["4"].get("is_resistant") is True, info
print("R3 OK：attackees_info.is_resistant 可下发（ResistFTHandler）")

# R4
ik = B._skill_instakill_add(132231)
assert ik and ik[0] == 141 and ik[1] == 1056, ik
print("R4 OK：132231 即死 add = %s" % (ik,))

# R5
mobs = GS._gm_test_mobs({"role": 7507, "enemy_craft_rate": 1.0,
                         "enemy_art_rate": 0.0})
assert mobs["enemy_craft_rate"] == 1.0 and mobs["enemy_art_rate"] == 0.0
print("R5 OK：enemy_craft_rate / enemy_art_rate 都进 mobs")

# R6 ③⁹¹：测试工具的 enemy_resist 勾选 = 绝对覆盖（勾选100 / 取消0）
c2 = FakeConn({"deploy": [100021]})
B.run_auto_battle(c2, {"roles": [100128], "uids": ["r"], "group": 1,
                       "lv": 1, "spds": [15.0], "hps": [1000.0],
                       "atk": 9301, "atk_list": [9301],
                       "resist": {"101": 0.0, "200001": 100.0}})
c2.state["passive_fx"] = {}
c2.state["pstatus"] = {}
efo = B.enemy_first_order(c2)
assert B._status_resist_chance(c2, efo, 101, 1046) == 0, "勾选取消应绝对 0"
assert B._status_resist_chance(c2, efo, 141, 1056) == 100, "即死勾选应 100"
assert B._status_resisted(c2, efo, 141, 1056) is True
# 未在覆盖表里的状态仍走该 role 的设计组（role 100128 查表）
_gid = (B._status_resist_data().get("roles") or {}).get("100128", 0)
_ch = B._status_resist_chance(c2, efo, 102, 1047)
_eff = max([int(r.get("chance") or 0)
            for r in (B._status_resist_data().get("groups") or {}
                      ).get(str(_gid)) or []
            if int(r.get("id") or 0) == 102] or [0])
_exp = max(0, 100 - _eff)
assert _ch == _exp, (_ch, _exp, _gid)
# GM mobstat 解析：resist 101:100,200001:0
_spec = GS._gm_test_mobs({"role": 7507, "resist": {"101": 100, "200001": 0}})
assert _spec["resist"] == {"101": 100.0, "200001": 0.0}, _spec["resist"]
print("R6 OK：enemy_resist 绝对覆盖（101=0 / 200001=100），未列出走设计组")

# R7 ③⁹²：爆雷符即死率按技能等级成长（基础 50% + 每级 15%）
assert abs(B._instakill_chance(132231) - 0.50) < 1e-9
assert abs(B._instakill_chance(132232) - 0.65) < 1e-9
assert abs(B._instakill_chance(132233) - 0.80) < 1e-9
assert abs(B._instakill_chance(132234) - 0.95) < 1e-9
assert B._instakill_chance(999999) == 0.5      # 未知技能 → LV1
print("R7 OK：爆雷符 132231/232/233/234 = 50/65/80/95%%")

# R8 端到端：测试工具 enemy_resist 200001=100 → 爆雷符即死被抵抗
def _battle(resist):
    c = FakeConn({"deploy": [62112]})
    B.run_auto_battle(c, {"roles": [100128], "uids": ["r"], "group": 1,
                          "lv": 1, "spds": [15.0], "hps": [1000000.0],
                          "atk": 9301, "atk_list": [9301],
                          "resist": resist})
    n_pl = max(4, (max(B.PLAYER_ORDERS) + 1) if B.PLAYER_ORDERS else 1)
    c.state["role_hp"] = [5000] * n_pl
    c.state["role_hp_max"] = [5000] * n_pl
    c.state["mob_hp"] = [1000000.0]
    c.state["passive_fx"] = {}
    c.state["pstatus"] = {}
    return c


def _attack(c, efo):
    import json as _j
    strs = [_j.dumps([1]), _j.dumps([efo + 1]), _j.dumps(132231),
            _j.dumps({"x": 7, "y": 4})]
    assert B.on_player_attack(c, strs)
    info = {}
    for _m, _u, _s, _st in c.pushes:
        if _s and _s[0] and _s[0][0] == B.POLLING_END and _st and _st[0]:
            slots = _st[0]
            if len(slots) == 1:
                continue
            raw = slots[1] if slots[0] == "[]" else slots[0]
            try:
                info = _j.loads(raw)[-1]
            except ValueError:
                pass
    return info


_old = B.INSTAKILL_CHANCE
B.INSTAKILL_CHANCE = 1.0
try:
    c = _battle({"200001": 100.0})
    efo = B.enemy_first_order(c)
    info = _attack(c, efo)
    assert c.state["mob_hp"][0] > 0, c.state["mob_hp"]
    assert (info.get("attackees_info") or {}).get(str(efo), {}).get(
        "is_resistant") is True, info
    # 取消勾选（0%）→ 即死必定发动
    c2 = _battle({"200001": 0.0})
    efo2 = B.enemy_first_order(c2)
    _attack(c2, efo2)
    assert c2.state["mob_hp"][0] == 0, c2.state["mob_hp"]
finally:
    B.INSTAKILL_CHANCE = _old
print("R8 OK：enemy_resist 勾选即死100% 抵抗爆雷符；取消后即死生效")

print("\nALL OK")
