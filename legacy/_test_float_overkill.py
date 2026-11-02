# -*- coding: utf-8 -*-
"""wa217 伤害飘字不被敌方剩余 HP 截断（用户 2026-10-24 第 1 条）。

用户实报：战斗训练里击杀对手时，对手剩多少血伤害就飘多少（例：剩 100
血、实际伤害 5000 → 只飘 100）。正确口径：**击杀那一下飘完整伤害**，
HP 账本/积分仍只记实际扣血。

O1 手动攻击击杀 → 主攻击 info 的 diff_hp = 完整伤害
O2 自动战斗击杀 → diff_hp = 完整伤害
O3 非击杀（HP 充足）→ diff_hp 仍等于实际伤害
O4 戦闘不能回避挡下（HP 停 1）→ 仍按实际扣血飘（不是击杀）
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"   # 关掉 AT 奖励随机（Critical/即死）

import battle as B  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None

MOB = 100128
SKILL = 132211          # 龍爪斬（62112 实际在用，单目标）


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn(hp=100.0):
    c = FakeConn({"deploy": [62112], "team_sub": []})
    spec = {"roles": [MOB], "uids": ["t-%s" % MOB], "group": 1, "lv": 1,
            "spds": [16.0], "hps": [float(hp)], "atk": [9301],
            "atk_list": [9301], "hp_override": True}
    B.run_auto_battle(c, spec)
    c.state["role_hp"] = [5000]
    c.state["role_hp_max"] = [5000]
    c.state["role_hp_base_max"] = [5000]
    c.state["team_sub"] = []
    c.state["mob_hp"] = [float(hp)]
    return c


def infos_since(c, n):
    """解析 pushes[n:] 里 225 包的全部 BattleAttackInfo。"""
    out = []
    for _m, u32, s32, strs in c.pushes[n:]:
        if not (u32 and u32[0] and int(u32[0][0]) == 225 and strs and strs[0]):
            continue
        for raw in strs[0]:
            try:
                arr = json.loads(raw)
            except (ValueError, TypeError):
                continue
            if isinstance(arr, list):
                out.extend(x for x in arr if isinstance(x, dict))
    return out


def main_info(c, n, skill, target):
    for info in reversed(infos_since(c, n)):
        if int(info.get("skill") or 0) != int(skill):
            continue
        it = (info.get("attackees_info") or {}).get(str(int(target)))
        if it is not None:
            return info, it
    return None, None


_orig_pd = B.player_damage
try:
    # ---- O1 手动攻击击杀：剩 100 血，伤害 5000 → 飘 -5000 ----
    c = make_conn(100.0)
    B.player_damage = lambda conn, caster, sid, t: (5000, False, 0)
    n = len(c.pushes)
    strs = [json.dumps([1]), json.dumps([2]), json.dumps(SKILL),
            json.dumps({"x": 7, "y": 4})]
    assert B.on_player_attack(c, strs), "on_player_attack 应成功"
    efo = B.enemy_first_order(c)
    info, it = main_info(c, n, SKILL, efo)
    assert info is not None, "没找到主攻击 info"
    assert int(it.get("diff_hp") or 0) == -5000, it
    assert int(c.state.get("mob_hp")[0]) == 0, c.state.get("mob_hp")
    _rdu = (info.get("roles_data_update") or {}).get("role_update") or {}
    assert int((_rdu.get(str(efo)) or {}).get("hp", -1)) == 0, _rdu
    print("O1 OK：手动击杀飘完整伤害 -5000（HP 0，不再按剩余血量截断）")

    # ---- O2 自动战斗击杀：剩 1 血，伤害 5000 → 飘 -5000 ----
    c = make_conn(1.0)
    # 2026-10-26 起自动战斗"移动后仍超出射程 → 只走位"（防原地空挥）。
    # 本用例要验的是击杀飘字，先把玩家放到敌人相邻格（射程内）。
    _ep = B._enemy_pos(c, B.enemy_first_order(c))
    _pp = (int(_ep[0]) - 1, int(_ep[1]))
    c.state["player_pos_by_order"] = {"0": _pp}
    c.state["player_pos"] = _pp
    B.player_damage = lambda conn, caster, sid, t: (5000, False, 0)
    n = len(c.pushes)
    assert B.on_action_request(c, [1]), "自动战斗应出手"
    efo = B.enemy_first_order(c)
    # 自动战斗用角色自己的 _commonAtk：按“带负数 diff_hp 的 info”找主攻击
    cand = [x for x in infos_since(c, n)
            if any(int((y or {}).get("diff_hp") or 0) < 0
                   for y in (x.get("attackees_info") or {}).values())]
    info = cand[-1] if cand else None
    it = (info.get("attackees_info") or {}).get(str(efo)) if info else None
    assert info is not None, "自动战斗没找到攻击 info"
    assert int(it.get("diff_hp") or 0) == -5000, it
    assert int(c.state.get("mob_hp")[0]) == 0, c.state.get("mob_hp")
    print("O2 OK：自动战斗击杀飘完整伤害 -5000")

    # ---- O3 非击杀：HP 50000，伤害 5000 → -5000，HP 45000 ----
    c = make_conn(50000.0)
    B.player_damage = lambda conn, caster, sid, t: (5000, False, 0)
    n = len(c.pushes)
    strings = [json.dumps([1]), json.dumps([2]), json.dumps(SKILL),
               json.dumps({"x": 7, "y": 4})]
    assert B.on_player_attack(c, strings)
    info, it = main_info(c, n, SKILL, B.enemy_first_order(c))
    assert info is not None
    assert int(it.get("diff_hp") or 0) == -5000, it
    assert int(c.state.get("mob_hp")[0]) == 45000, c.state.get("mob_hp")
    print("O3 OK：非击杀也按实际伤害飘 -5000（HP 50000→45000）")

    # ---- O4 戦闘不能回避挡下：HP 2000、伤害 5000 → HP 停 1，飘 -1999 ----
    c = make_conn(2000.0)
    # 62112 自带「護るべき絆」連撃：触发戦闘不能回避后会把目标真正打死，
    # 这里只想验证"被挡下的那一下"的飘字，先关掉連撃。
    _r0 = ((c.state.get("passive_fx") or {}).get("roles") or {}).get("0") or {}
    _r0["rengeki"] = False
    c.state["enemy_survive"] = {
        "1": {"left": 3, "cap": 3, "add": 0, "params": [3, 0, 0, 0, 0, 0]}}
    B.player_damage = lambda conn, caster, sid, t: (5000, False, 0)
    n = len(c.pushes)
    strings = [json.dumps([1]), json.dumps([2]), json.dumps(SKILL),
               json.dumps({"x": 7, "y": 4})]
    assert B.on_player_attack(c, strings)
    info, it = main_info(c, n, SKILL, B.enemy_first_order(c))
    assert info is not None
    assert int(c.state.get("mob_hp")[0]) == 1, c.state.get("mob_hp")
    assert int(it.get("diff_hp") or 0) == -1999, it
    print("O4 OK：被戦闘不能回避挡下（HP 停 1）仍按实扣血 -1999")
finally:
    B.player_damage = _orig_pd

print("ALL OK（float overkill）")
