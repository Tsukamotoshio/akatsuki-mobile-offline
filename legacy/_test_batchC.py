# -*- coding: utf-8 -*-
"""③⁷⁹p（2026-10-18 批次 C）回归测试。

覆盖：
  C1 微笑系改为"使用攻击/战技/魔法时"触发（0 伤害的支援技也算），
     AT UP（status 8057 跳字 60 + fx 6）随攻击包下发，CP+30 只进账本
  C2 AT+15 在**延迟计算完之后**扣（不是先扣再算）
  C3 开场 MASTER ARTS 演出：只有队伍有人装备核心回路才播
  C4 DgnEnd 在**非副本**场景不推 259 结算（防 stale RewardHolder）
  C5 手配魔獣（353）讨伐目标层偏置：抽到含 100227 的 50601_00001
  C6 开场全员面朝敌方（direction = 6 Back）
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B
import design as D
import dungeon as DG
import quests as Q
import rpc_ids as R

Q.persist = lambda conn: None

SWAP = {"6601": {"1322171": 1322172, "1322191": 1322192,
                 "1322201": 1322202}}
ROSTER = [2505, 302, 62112, 62006]


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn(deploy=None):
    c = FakeConn({"deploy": list(deploy or ROSTER), "craft_swap": SWAP})
    spec = {"roles": [100128], "uids": ["t-100128"], "group": 1, "lv": 1,
            "spds": [16.0], "hps": [50000.0], "atk": [9301],
            "atk_list": [9301]}
    B.run_auto_battle(c, spec)
    n = max(4, (max(B.PLAYER_ORDERS) + 1) if B.PLAYER_ORDERS else 1)
    c.state["role_hp"] = [5000] * n
    c.state["role_hp_max"] = [5000] * n
    return c


def c2_pushes(c, cmd):
    out = []
    for mod, u32, s32, strs in c.pushes:
        if mod == R.C_BATTLE and u32 and u32[0] == [cmd]:
            out.append((s32, strs))
    return out


# ---- C1a：0 伤害（被弹开）不触发；C1b：造成伤害触发（飘字/光效） ----------
c0 = make_conn()
efo0 = B.enemy_first_order(c0)
B._quest_arts_only = lambda conn: True      # 普攻被弹开 → 0 伤害
c0.pushes = []
B.on_player_attack(
    c0, [json.dumps([1]), json.dumps([efo0 + 1]),
         json.dumps(B.PLAYER_ATK_SKILL), json.dumps({"x": 7, "y": 4})], False)
for _s32, strs in c2_pushes(c0, 225):
    for blk in (strs or []):
        for s in (blk or []):
            if s and s.startswith("["):
                arr = json.loads(s)
                for it in (arr if isinstance(arr, list) else []):
                    if isinstance(it, dict):
                        # 微笑发动的标记 = 出手者身上的 status 8057
                        # （wa215 起 CP 飘字也走 100000，不能再用
                        #  show_cp_diff 判断；其他被动 CP 变化是合法飘字）
                        _ai = (it.get("attackees_info") or {}).get("0") or {}
                        _ids = [int((x.get("status") or {}).get("id") or 0)
                                for x in (_ai.get("status") or [])]
                        assert 8057 not in _ids, _ids
print("C1a OK：0 伤害（被弹开）不触发微笑（技能原文要求 '敵にダメージ'）")

c = make_conn()
assert B._smile_info(c, 0), "前置：微笑Ⅱ 应已挂到 Order 0"
efo = B.enemy_first_order(c)
atb = c.state.get("atb") or []
u0 = next(u for u in atb if int(u[0]) == 0)
uen = next(u for u in atb if int(u[0]) == efo)
d0_before, spd0 = int(u0[2]), int(u0[1])
den_before = int(uen[2])
cp0 = B._cp_get(c, 0)
skill = B.PLAYER_ATK_SKILL          # 普攻
tarry = float(B.RA.skill_delay(skill)[0])
B._quest_arts_only = lambda conn: False
c.pushes = []
ok = B.on_player_attack(
    c, [json.dumps([1]), json.dumps([efo + 1]), json.dumps(skill),
        json.dumps({"x": 7, "y": 4})], False)
assert ok, "on_player_attack 返回 False"
infos = []
post = None
for s32, strs in c2_pushes(c, 225):
    for blk in (strs or []):
        for s in (blk or []):
            if not s or not s.startswith("["):
                continue
            try:
                arr = json.loads(s)
            except ValueError:
                continue
            if isinstance(arr, list):
                for it in arr:
                    if not isinstance(it, dict):
                        continue
                    if it.get("skill") == skill:
                        infos.append(it)
                    elif it.get("skill") == 100000:   # AT UP 附加演出
                        # wa215 起 100000 也用于 CP 飘字；AT UP 那条带 status
                        _ai = (it.get("attackees_info") or {}).get("0") or {}
                        if _ai.get("status"):
                            post = it
assert infos, "未找到攻击演出包（225）"
info = infos[-1]
# ③⁸⁰ 続3：出手者**不能**进主攻击的 attackees_info（否则自己播受击动作）
assert "0" not in (info.get("attackees_info") or {}), \
    ("主攻击不应包含出手者", (info.get("attackees_info") or {}).keys())
assert post, "未找到 AT UP 附加演出（skill 100000）"
ai = (post.get("attackees_info") or {}).get("0") or {}
# 2026-10-18：is_hit 必须 true —— MissFTHandler 条件是 !IsHit，false 会先
# 飘 MISS；skill 100000 formulaType=1（IsInjured=false）且无 HP diff，
# 所以 true 不会受击/血条，只保留 StatusFTHandler 的 AT UP(60)。
assert ai.get("is_hit") is True, ai
# 2026-10-22 用户："AT UP 以后没有 +CP30 跳字"——恢复 CP 飘字（实际增量）
assert ai.get("show_cp_diff") is True, ai
assert int(ai.get("diff_cp") or 0) > 0, ai
sts = ai.get("status") or []
_ids = [int((x.get("status") or {}).get("id") or 0) for x in sts]
# 8057 = case 263 LoseDelay（AT 提前），fx 6 atbonus，跳字 60 = AT UP
assert 8057 in _ids, sts
assert 905 not in _ids, sts
assert B._cp_get(c, 0) == min(B.CP_MAX, cp0 + B.CP_GAIN_ATTACK + 30), \
    (cp0, B._cp_get(c, 0))
print("C1b OK：造成伤害 → 独立 100000 演出 status 8057 + CP 实际进账")

# C2：AT 延迟算完 --15（用未动的敌人做参照，消除归一化）
ends = c2_pushes(c, 226)
assert ends, "未找到 226 EndTurn"
tl = json.loads((ends[-1][1] or [[]])[0][0])
infos_tl = tl.get("timeline_infos") or {}
nd0 = int(infos_tl["0"]["delay"])
nden = int(infos_tl[str(efo)]["delay"])
expect_rel = (d0_before + B.RA.calc_delay(tarry, spd0) - 15) - den_before
assert nd0 - nden == expect_rel, (nd0, nden, expect_rel, d0_before,
                                  tarry, spd0, den_before)
print("C2 OK：AT+15 在战技延迟计算后扣除（相对延迟 %d → %d）"
      % (d0_before - den_before, nd0 - nden))

# ---- C3：MASTER ARTS 开场演出需要核心回路 --------------------------------
c3a = FakeConn({"orbments": {}})
assert B._party_has_master_quartz(c3a) is False
c3b = FakeConn({"orbments": {"role-local-302": {"master_iid": 91002}}})
c3b.state["deploy"] = [302]
assert B._party_has_master_quartz(c3b) is True
import game_server as GS
assert GS.BSCENE_NO_BATTLE_BGM == {10}
print("C3 OK：无核心回路 → 不播 MASTER ARTS；有则播（scene 10 无战斗BGM）")

# ---- C4：非副本里的 DgnEnd 不推 259 结算 ---------------------------------
c4 = FakeConn({"last_city": 201, "quests": {}})
D.exec_trigger(c4, 59922, fired_by="client")
import time
time.sleep(0.2)          # 旧实现有 0.6s 定时器；这里确认没排定时器
assert not [p for p in c4.pushes if p[0] == R.C_DUNGEON], \
    "非副本 DgnEnd 不应推副本包"
print("C4 OK：城镇里 DgnEnd → 忽略（不推 259）")

# ---- C5：手配魔獣 353 楼层偏置 ------------------------------------------
c5 = FakeConn({
    "dungeon_section": 5058,
    "dungeon_instance": 20,
    "quests": {"353": {"status": 3, "pending_step": 1}},
})
picks = DG.floors_of(c5)
assert picks and picks[0] == "50601_00001", picks
print("C5 OK：353 讨伐中进矿山 5058 → 池层抽到 50601_00001（含 100227）")

# ---- C6：开场全员面朝敌方 ------------------------------------------------
c6 = make_conn()
dep = B.deployment_map(c6)
for o in range(len(B.player_starter_roles(c6))):
    assert int(dep[str(o)]["direction"]) == 6, (o, dep[str(o)])
print("C6 OK：我方所有单位 direction=6（面向低 y 侧敌人）")

# ---- C7：助っ人只在副本内算队伍（城镇/挑战 order 不错位） -----------------
def c7_conn(in_dungeon):
    st = {"deploy": [62112], "helper_rid": 64001}
    if in_dungeon:
        st["dungeon_instance"] = 20
    return FakeConn(st)


assert len(B.player_starter_roles(c7_conn(False))) == 1
assert len(B.player_starter_roles(c7_conn(True))) == 2
assert B.enemy_first_order(c7_conn(False)) == 1
assert B.enemy_first_order(c7_conn(True)) == 2
print("C7 OK：helper 只在副本内计入队伍（城镇/挑战敌方 order 不再后移）")

print("BATCH C ALL OK")
