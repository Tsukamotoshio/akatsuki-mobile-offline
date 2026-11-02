# -*- coding: utf-8 -*-
"""③⁷⁸续 世界BOSS（曜日轮换 / 300 万 HP）自测（2026-10-17，2026-10-28 改）。

覆盖：
  R1 七个曜日 BOSS 齐全：role 唯一、commonAtk 唯一、spd>0；
  R2 _boss_state：跨日重置 / 击杀后重生 / 剩余 HP 保留；
  R3 _start_battle 载荷：client_mob_ids=[]（不克隆）、total_mob_ids=[role]、
     enemy_roles resume=true + attribute HP=剩余/Max=1000万、普攻=该 BOSS
     的 commonAtk、hp_override=True；
  R4 battle.battle_input 透传：mob_ids=[]、enemy_roles 非空、
     total_mob_ids 含 BOSS（PreLoadRoleID 预载模型/技能）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import challenge as C      # noqa: E402
import battle as B         # noqa: E402
import quests as Q         # noqa: E402

Q.persist = lambda conn: None
C.GS.log = lambda *a, **k: None
B.GS = C.GS                # battle.battle_input 不直接 log，防御性


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


# ---- R1 曜日表 ----
assert len(C.WEEKDAY_BOSSES) == 7, C.WEEKDAY_BOSSES
roles = [r for r, _, _, _ in C.WEEKDAY_BOSSES]
atks = [a for _, a, _, _ in C.WEEKDAY_BOSSES]
names = [n for _, _, _, n in C.WEEKDAY_BOSSES]
assert len(set(roles)) == 7, roles
assert len(set(atks)) == 7, atks
assert len(set(names)) == 7, names
assert all(s > 0 for _, _, s, _ in C.WEEKDAY_BOSSES)
print("R1 七曜日 BOSS 表 OK:", list(zip(roles, atks)))

# ---- R2 _boss_state：同周期保留 / 击杀重生 / 跨周期（每日 06:00）回满 ----
c = FakeConn()
role, atk, spd, name, hp = C._boss_state(c)
st = c.state["challenge"]
assert hp == C.BOSS_HP_MAX, hp
assert st.get("cycle") == C._cycle_index(), st
assert -C.CYCLE_SECONDS <= C._reset_seconds() <= 0, C._reset_seconds()
# 打掉一部分 → 保留
st["boss_hp"] = 123456
role2, _, _, _, hp2 = C._boss_state(c)
assert hp2 == 123456, hp2
# 击杀（0）→ 下一只满血
st["boss_hp"] = 0
_, _, _, _, hp3 = C._boss_state(c)
assert hp3 == C.BOSS_HP_MAX, hp3
# 跨周期（每日 JST 06:00）→ 满血 + 进度清零（③⁷⁹e / 2026-10-19 恢复官服模型）
st["cycle"] = C._cycle_index() - 1
st["boss_hp"] = 777
st["total"] = 999
st["guild_total"] = 999
assert C._boss_state(c)[4] == C.BOSS_HP_MAX
assert st["total"] == 0 and st["guild_total"] == 0, st
# 旧存档 1000 万上限 → 自动夹到新上限 300 万
st["boss_hp"] = 10000000
assert C._boss_state(c)[4] == C.BOSS_HP_MAX, st["boss_hp"]
assert st["boss_hp"] == C.BOSS_HP_MAX, st["boss_hp"]
print("R2 _boss_state 保留/重生/每日 06:00 周期重置 + 旧 1000 万夹到 300 万 OK")

# ---- R3 _start_battle 载荷 ----
specs = []
_orig = B.run_auto_battle
B.run_auto_battle = lambda conn, spec=None: specs.append(spec)
try:
    c2 = FakeConn()
    c2.state["challenge"] = {"cycle": C._cycle_index(), "boss_hp": 2654321}
    C._start_battle(c2)
finally:
    B.run_auto_battle = _orig
assert len(specs) == 1
spec = specs[0]
assert c2.state["battle_type"] == 2
assert spec["client_mob_ids"] == [], spec["client_mob_ids"]
er = spec["enemy_roles"][0]
assert er["resume"] is True
assert er["id"] == spec["roles"][0]
assert er["attribute"]["1"] == 2654321.0
assert er["attribute"]["2"] == C.BOSS_HP_MAX
assert er["attribute"]["6"] == 3800.0    # STR（2026-10-28 用户第 9 条）
assert er["attribute"]["8"] == 3800.0    # ATS（同上）
assert er["attribute"]["7"] == 0.0       # DEF
assert er["attribute"]["9"] == 0.0       # ADF
assert er["attribute"]["10"] == 95.0     # SPD
assert er["attribute"]["11"] == 6.0      # MOV
assert er["attribute"]["12"] == 77.0     # DEX
assert er["attribute"]["13"] == 15.0     # AGL
assert er["attribute"]["14"] == 0.0      # RNG
assert "5" in er["attribute"]            # Cp（SetBattleRole += PlusCpEnemy）
assert spec["total_mob_ids"] == [spec["roles"][0]]
assert spec["atk"] == spec["atk_list"][0]
assert spec["hp_override"] is True
assert spec["hps"] == [2654321.0]
assert spec["defs"] == [0.0] and spec["adfs"] == [0.0]
print("R3 _start_battle 载荷 OK:", spec["roles"][0], spec["atk"], spec["hps"])

# ---- R4 battle_input 透传 ----
c3 = FakeConn({"battle_mobs": spec, "battle_type": 2, "cp": {}})
bi = B.battle_input(c3)
assert bi["mob_ids"] == [], bi["mob_ids"]
assert bi["mob_uids"] == []
assert bi["enemy_roles"] and bi["enemy_roles"][0]["resume"] is True
assert spec["roles"][0] in bi["total_mob_ids"]
print("R4 battle_input 透传 OK")

# ---- R5 奖励表（③⁷⁸续2：不再用 61/62/63 分队经验占位）----
cfg = C._reward_cfg()
assert cfg["fight"] == [[403, 1], [242, 1], [261, 1]], cfg["fight"]
assert cfg["share"] and cfg["guild"]
for t in cfg["share"] + cfg["guild"]:
    for iid, _cnt in t["items"]:
        assert iid not in (61, 62, 63), "奖励里不能再用分隊経験値物品 61/62/63"
# ③⁷⁹e：奖励在 10 分钟周期重置时按当时成绩结算（pending 快照）
c4 = FakeConn()
c4.state["challenge"] = {"total": 10_000_000, "guild_total": 10_000_000,
                         "cycle": C._cycle_index() - 1, "cycle_ver": 2}
pend = C._pending(c4)
assert len(pend) == 1, pend
want_share_ids = [int(t["id"]) for t in cfg["share"]
                  if t["lower"] <= 10_000_000]
want_guild_ids = [int(t["id"]) for t in cfg["guild"]
                  if t["lower"] <= 10_000_000]
assert pend[0]["share"] == want_share_ids, pend[0]["share"]
assert pend[0]["guild"] == want_guild_ids, pend[0]["guild"]
# 领取后 pending 清空（不能重复领）
share_items, guild_items, last = C._claim_pending(c4)
assert share_items and guild_items, (share_items, guild_items)
assert last and last["total"] == 10_000_000, last
assert C._pending(c4) == [], C._pending(c4)
print("R5 奖励表/周期快照 OK（fight=%s，达成 share %d / guild %d 档）"
      % (cfg["fight"], len(want_share_ids), len(want_guild_ids)))

# ---- R6 enemy_roles 可自定义 MaxHp（世界BOSS测试战斗 999999）----
er2 = C._enemy_role_data(990302, 999999, 999999)
assert er2["attribute"]["1"] == 999999.0 and er2["attribute"]["2"] == 999999.0
assert er2["resume"] is True and er2["id"] == 990302
print("R6 测试战斗 enemy_roles 999999 血 OK")

# ---- R6b 七只世界BOSS统一基础属性（2026-10-28 用户指定）----
for _role, _atk, _spd, _name in C.WEEKDAY_BOSSES:
    _a = C._enemy_role_data(_role, C.BOSS_HP_MAX)["attribute"]
    assert _a["1"] == 3000000.0 and _a["2"] == 3000000.0, (_role, _a)
    assert _a["6"] == 3800.0 and _a["8"] == 3800.0, (_role, _a)
    assert _a["7"] == 0.0 and _a["9"] == 0.0, (_role, _a)
    assert _a["10"] == 95.0 and _a["11"] == 6.0, (_role, _a)
    assert _a["12"] == 77.0 and _a["13"] == 15.0 and _a["14"] == 0.0, (_role, _a)
    assert float(_spd) == 95.0, (_role, _spd)
print("R6b 七只世界BOSS基础属性 OK（HP300万/STR・ATS3800/DEF・ADF0/SPD95）")

# ---- R7 on_battle_end 跨周期：伤害落新周期、BOSS 从满血扣（③⁷⁹e）----
c7 = FakeConn({})
c7.state["challenge_boss"] = {"name": "test", "hp_before": C.BOSS_HP_MAX,
                              "cycle": C._cycle_index() - 1}
c7.state["challenge_dmg"] = 500000
c7.state["challenge_battle"] = True
c7.state["battle_type"] = 2
C.on_battle_end(c7)
st7 = c7.state["challenge"]
# ③⁷⁹o：进度/排名分数 = 原始伤害/1000（客户端显示时再 ×1000）；
# BOSS 血量仍按原始伤害扣；best（ベストレコード）保留原始单场伤害。
assert st7["total"] == 500 and st7["guild_total"] == 500, st7
assert st7["best"] == 500000, st7
assert st7["boss_hp"] == C.BOSS_HP_MAX - 500000, st7["boss_hp"]
# 旧周期成绩为 0 → 不产生空快照
assert not (st7.get("pending") or []), st7.get("pending")
print("R7 on_battle_end 跨周期 OK（伤害→新周期 / BOSS 从满血扣）")

print("ALL OK")
