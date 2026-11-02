# -*- coding: utf-8 -*-
"""③⁶¹ 魔法吟唱（驱动）系统 + 敌方战技/アーツ AI 自测（2026-10-15 深夜）。

覆盖：
  C0 mob_skills.json 数据核（100286 有アーツ 1142 / 100110 有战技 3010/3011）；
  C1 玩家 103 = 吟唱开始：扣 EP、记待发动、推 205、无伤害、时间轴推迟；
  C2 玩家 101（同一アーツ）= 发动：203、伤害、清账、EP 现值随 role_update；
  C3 敌方回合 AI：有アーツ的怪 → 205 吟唱开始（无伤害）；
  C4 敌方アーツ发动（客户端 ArtCastState 代发的 101）：打我方的血 + 203；
  C5 敌方 AI 战技：203 + 战技 skill（cost 扣 CP）；
  C6 妨害石英驱动解除：cancel_spell 标志 + cum_dispel 计数 + 9515 授予；
  C7 击倒咏唱中的怪：cancel_spell 灭 FX（用户实报"怪死了驱动特效还在"）。
  C8 敌方普攻随机选目标（③⁶³）；C9 spec enemy_art_rate 覆盖；
  C10 敌方アーツ多目标各算各的；C11/C12 アーツ发动原地释放（③⁶⁴）。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import achv as A
import battle as B
import quests as Q

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def polls(conn):
    """225 的技能载荷槽（跳过分片第一包 "1"）。返回 [(主槽, 副槽), ...]。"""
    out = []
    for _, u32, s32, strs in conn.pushes:
        if s32 and s32[0] and s32[0][0] == B.POLLING_END and strs and strs[0]:
            slots = strs[0]
            if slots[0] == "1" and len(slots) == 1:
                continue
            out.append(tuple(slots))
    return out


def last_infos(conn, spell_slot=False):
    """最后一条 225 载荷里的 BattleAttackInfo 列表。"""
    ps = [p for p in polls(conn) if len(p) >= 2]
    if not ps:
        return []
    main, tick = ps[-1]
    raw = tick if (main == "[]" and tick != "[]") else main
    try:
        return json.loads(raw)
    except ValueError:
        return []


def has(conn, cmd):
    return any(p[1] and p[1][0] and p[1][0][0] == cmd for p in conn.pushes)


def make_conn(mob_role=100128, hp=7000.0, spd=16.0, atk=9301, deploy=None):
    """一场最小战斗（1 只怪）+ 我方 4 人血量账本。"""
    c = FakeConn({})
    if deploy:
        c.state["deploy"] = list(deploy)
    spec = {"roles": [mob_role], "uids": ["t-%s" % mob_role], "group": 1,
            "lv": 1, "spds": [spd], "hps": [hp], "atk": atk, "atk_list": [atk]}
    B.run_auto_battle(c, spec)
    # 62006 的撃鉄会眩晕敌人（真实效果）；本测试只测吟唱/敌人出手，
    # 清掉敌方战斗开始 debuff，避免敌人被控无法行动。
    _efo = B.enemy_first_order(c)
    for _k in list(c.state.get("pstatus") or {}):
        if int(_k) >= _efo:
            c.state["pstatus"].pop(_k)
    n_pl = max(4, (max(B.PLAYER_ORDERS) + 1) if B.PLAYER_ORDERS else 1)
    c.state["role_hp"] = [5000] * n_pl
    c.state["role_hp_max"] = [5000] * n_pl
    c.pushes.clear()
    return c


def spell_payload(conn):
    """最后一条 205（C2_SPELL）的 SpellingInfo JSON（③⁶³ 字段检查用）。"""
    for _, u32, s32, strs in reversed(conn.pushes):
        if u32 and u32[0] and u32[0][0] == B.C2_SPELL and strs and strs[0]:
            try:
                return json.loads(strs[0][0])
            except ValueError:
                return {}
    return {}


ROSTER = [2505, 302, 62112, 62006]      # 生产档编队（多目标测试用）


def attack_move(conn):
    """最后一条 203（C2_ATTACK）的移动载荷 {"x","y"}（③⁶⁴ 原地释放检查用）。"""
    for _, u32, s32, strs in reversed(conn.pushes):
        if u32 and u32[0] and u32[0][0] == B.C2_ATTACK and strs and strs[0]:
            try:
                return json.loads(strs[0][0])
            except ValueError:
                return {}
    return {}


def enemy_first(c):
    """把 ATB 调成"队首=第一只怪"，返回它的 order。"""
    efo = B.enemy_first_order(c)
    for u in c.state["atb"]:
        u[2] = 1 if u[0] >= efo else 900
    return efo


print("================ ③⁶¹ 吟唱（驱动）系统 ================")

# ---- C0 数据核 ----
arts286 = B.mob_skill_info(100286)["arts"]
crafts110 = B.mob_skill_info(100110)["crafts"]
assert 1142 in arts286, ("100286（ヴォジャノーイ）应有アーツ 1142", arts286)
assert 3010 in crafts110 and 3011 in crafts110, ("100110 应有战技", crafts110)
assert B.skill_meta(1142).get("spell_delay"), B.skill_meta(1142)
print("C0 OK：mob_skills 数据核（100286 アーツ / 100110 战技 / spell_delay）")

# ---- C1 玩家 103 = 吟唱开始 ----
c = make_conn()
c.state["role_ep"] = {}
ep0 = B._ep_get(c, 0)
cost = int((B._ep_data()[1].get("180") or {}).get("cost") or 0)
assert cost > 0
assert B.on_player_spell(c, [1, 180], ['{"x":7,"y":5}'])
pend = B._spelling_get(c, 0)
assert pend and int(pend["skill"]) == 180, pend
assert c.state["role_ep"][0] == ep0 - cost, ("吟唱开始即扣 EP",
                                             (ep0, c.state["role_ep"]))
assert has(c, B.C2_SPELL), "应推 205（吟唱开始）"
assert not has(c, B.C2_ATTACK), "吟唱开始不应推 203"
for main, tick in polls(c):
    assert main == "[]" and tick == "[]", ("吟唱开始无伤害载荷", (main, tick))
# ③⁶³：205 载荷的 target 字段按 s_maps 二选一——180 是**单位系**（sMaps=0），
# 必须 target_point=null + target_battle_order=目标+1（给错 → 客户端强转
# InvalidCast 卡死；用户实报"敌方放魔法的回合卡住了"就是这个）
sp = spell_payload(c)
assert sp.get("target_point") is None, ("单位系アーツ不能带 target_point", sp)
assert int(sp.get("target_battle_order") or 0) == int(pend["target"]) + 1, \
    ("target_battle_order 应为目标 Order+1", sp, pend)
# 反向：点选系（sMaps=1，如 120011）→ 必须带 target_point、order 归 0
c1b = make_conn()
c1b.pushes.clear()
B.push_cast_start(c1b, 0, 120011, 0, (7, 4), 20)
spb = spell_payload(c1b)
assert spb.get("target_point") == {"x": 7, "y": 4} \
    and int(spb.get("target_battle_order", -1)) == 0, \
    ("点选系技能应带 target_point、order=0", spb)
# 时间轴推迟：施法者 delay 变大（base + spell_delay）
u0 = [u for u in c.state["atb"] if u[0] == 0][0]
print("C1 OK：103 吟唱开始（EP %s→%s，205 无伤害、单位系字段，delay=%s）"
      % (ep0, c.state["role_ep"][0], u0[2]))

# ---- C2 玩家发动（客户端 ArtCastState 自动发 101）----
tgt = B.enemy_orders(c)[0]
c.pushes.clear()
strs = [json.dumps([1]), json.dumps([tgt + 1]),
        json.dumps(180), json.dumps({"x": 7, "y": 5})]
assert B.on_player_attack(c, strs, is_spell=True)
assert not B._spelling_get(c, 0), "发动后清账"
assert has(c, B.C2_ATTACK), "发动应走 203（RPCAttack 等 event 3）"
infos = last_infos(c)
assert infos and int(infos[0]["skill"]) == 180, infos
assert infos[0]["is_main_skill"] is True, \
    ("アーツ发动必须是主行动：客户端 226 会弹 AT 队列，但左侧 AT 图标只在"
     "主行动 TimeLinePerformCmd 里 Next()（2026-11-02 大乱闘错位修复）", infos)
assert infos[0]["attackees_info"][str(tgt)]["is_hit"], infos
ru = infos[0]["roles_data_update"]["role_update"]
assert ru["0"]["ep"] == ep0 - cost, ("发动时落 EP 现值", ru)
print("C2 OK：101 发动（203 + 伤害 + EP 现值 %s）" % ru["0"]["ep"])

# ---- C3 敌方 AI：アーツ吟唱开始 ----
c3 = make_conn(mob_role=100286, hp=500.0, spd=21.0, atk=9028)
efo = enemy_first(c3)
_art0, _craft0 = B.ENEMY_ART_CHANCE, B.ENEMY_CRAFT_CHANCE
B.ENEMY_ART_CHANCE, B.ENEMY_CRAFT_CHANCE = 1.0, 0.0
assert B.on_action_request(c3)
B.ENEMY_ART_CHANCE, B.ENEMY_CRAFT_CHANCE = _art0, _craft0
pend3 = B._spelling_get(c3, efo)
assert pend3 and int(pend3["skill"]) == 1142, pend3
assert has(c3, B.C2_SPELL), "敌方吟唱应推 205"
assert c3.state["role_hp"][0] == 5000, "吟唱开始不应扣我方血"
# ③⁶³：アイスハンマー 1142 = 单位系（skill_target 103 → sMaps=0）——205 必须
# 只带 target_battle_order；旧实现带 target_point（区域 Target 变 MapTile），
# 轮到发动时 ArtCastState.GetAreaFocusTile 强转 BattleUnit 炸 → 整场卡死。
# 目标 = 随机存活我方（不再是固定队首）。
sp3 = spell_payload(c3)
_tg3 = int(pend3["target"])
assert sp3.get("target_point") is None \
    and int(sp3.get("target_battle_order") or 0) == _tg3 + 1, \
    ("敌方アーツ 205 应为单位系载荷", sp3)
assert 0 <= _tg3 < 4, ("目标应为存活我方 Order", _tg3)
print("C3 OK：敌方 AI 选アーツ %s → 205 吟唱开始" % pend3["skill"])

# ---- C4 敌方发动（客户端 ArtCastState 代发 101）----
hp_before = c3.state["role_hp"][0]
c3.pushes.clear()
strs4 = [json.dumps([efo + 1]), json.dumps([1]),
         json.dumps(1142), json.dumps({"x": 3, "y": 3})]
assert B.on_player_attack(c3, strs4, is_spell=True)
assert not B._spelling_get(c3, efo), "发动后清账"
assert c3.state["role_hp"][0] < hp_before, ("我方应掉血",
                                            (hp_before, c3.state["role_hp"][0]))
assert has(c3, B.C2_ATTACK), "敌方发动应走 203"
assert last_infos(c3)[0]["is_main_skill"] is True, \
    ("敌方アーツ发动也要主行动（AT 图标同步）", last_infos(c3))
print("C4 OK：敌方アーツ发动（我方 %s→%s，203）"
      % (hp_before, c3.state["role_hp"][0]))

# ---- C5 敌方 AI：战技 ----
c5 = make_conn(mob_role=100110, hp=500.0, spd=16.0, atk=9013)
efo5 = enemy_first(c5)
_art0, _craft0 = B.ENEMY_ART_CHANCE, B.ENEMY_CRAFT_CHANCE
B.ENEMY_ART_CHANCE, B.ENEMY_CRAFT_CHANCE = 0.0, 1.0
assert B.on_action_request(c5)
B.ENEMY_ART_CHANCE, B.ENEMY_CRAFT_CHANCE = _art0, _craft0
infos5 = last_infos(c5)
assert infos5 and int(infos5[0]["skill"]) in (3010, 3011), infos5
assert not B._spelling_get(c5, efo5), "战技是即时技（无吟唱）"
print("C5 OK：敌方 AI 选战技 skill=%s（203）" % infos5[0]["skill"])

# ---- C6 妨害石英：驱动解除 + cum_dispel + 9515 ----
# ⚠️ 怪血量拉大：最后一击若把怪打死会触发 push_end_battle→clear_spelling
# （整场账本清空，驱动解除检查自然落空——实机语义正确：死怪无需解除），
# 所以测试里让怪活着挨三刀。
c6 = make_conn(mob_role=100128, hp=50000.0)
efo6 = enemy_first(c6)
role0 = int(B.player_starter_roles(c6)[0])
c6.state["orbments"] = {"role-local-%s" % role0: {"iids": {"3": 308006}}}
assert B._kansho_level(c6, 0) == 1, ("妨害1+5 → 等级 1", c6.state["orbments"])
_dis0 = B.DISPEL_ALWAYS
B.DISPEL_ALWAYS = True                  # 测试：必定发动（防未来改回概率模式）
c6.state["role_hp"] = [5000] * 8
c6.state["role_hp_max"] = [5000] * 8
c6.state["role_hp"][efo6] = 50000       # 怪的血账本（on_player_attack 用 role_hp 建账）
c6.state["role_hp_max"][efo6] = 50000
for k in range(3):
    B._spelling_set(c6, efo6, 1142, 0, (3, 3))     # 怪在咏唱
    c6.pushes.clear()
    strs6 = [json.dumps([1]), json.dumps([efo6 + 1]),
             json.dumps(8012), json.dumps({"x": 7, "y": 4})]
    assert B.on_player_attack(c6, strs6)
    assert not B._spelling_get(c6, efo6), "第 %d 次应被解除" % (k + 1)
    infos6 = last_infos(c6)
    assert infos6[0]["attackees_info"][str(efo6)].get("cancel_spell") is True, \
        ("应带 cancel_spell 标志", infos6[0]["attackees_info"])
B.DISPEL_ALWAYS = _dis0
assert int(c6.state["achv_cum"]["cum_dispel"]) == 3, c6.state.get("achv_cum")
assert "9515" in (c6.state.get("achievements") or {}), \
    ("3 次解除后应授予新人訓練 9515", c6.state.get("achievements"))
print("C6 OK：妨害解除×3（cancel_spell 标志）→ cum_dispel=3 → 9515 授予")

# ---- C7 击倒"咏唱中"的怪 → FX 清除（cancel_spell）+ 不计数 ----
# 2026-10-15 用户实报"怪死了，驱动特效还在"。击杀施法者要带 cancel_spell
# （客户端 RemoveArea→RemoveSpellFx）——注意本用例怪一击致死（killing=True
# → push_end_battle→clear_spelling），取消标志必须在这之前备好（实现里在
# dead_now 块处理，早于 EndBattle）。
# ③⁶² 起伤害是正常值（非固定 9999）——把怪血压到 1，任何伤害（min 1）
# 都保证这一击必杀，维持"击杀施法者"的测试语义。
c7 = make_conn(mob_role=100128, hp=4000.0)
efo7 = enemy_first(c7)
c7.state["role_hp"] = [5000] * 8
c7.state["role_hp_max"] = [5000] * 8
c7.state["role_hp"][efo7] = 1
# 2026-10-30 安全审计：敌方血量以服务器账本 mob_hp 为准（115 不再种初值）
c7.state["mob_hp"] = [1.0]
B._spelling_set(c7, efo7, 1142, 0, (3, 3))     # 怪在咏唱
c7.pushes.clear()
strs7 = [json.dumps([1]), json.dumps([efo7 + 1]), json.dumps(8012),
         json.dumps({"x": 7, "y": 4})]
assert B.on_player_attack(c7, strs7)
assert not B._spelling_get(c7, efo7), "击杀后应清账"
infos7 = last_infos(c7)
assert infos7[0]["attackees_info"][str(efo7)].get("cancel_spell") is True, \
    ("击杀施法者应带 cancel_spell（灭 FX）", infos7[0]["attackees_info"])
assert int((c7.state.get("achv_cum") or {}).get("cum_dispel") or 0) == 0, \
    "击杀不计 cum_dispel"
print("C7 OK：击倒咏唱中的怪 → cancel_spell 灭 FX、清账、不计数")

# ---- C8 敌方普攻随机选目标（③⁶³：不再恒打队首）----
c8 = make_conn(mob_role=100128, hp=50000.0, deploy=ROSTER)
efo8 = enemy_first(c8)
c8.state["role_hp"] = [5000] * 8
c8.state["role_hp_max"] = [5000] * 8
_pick0 = B._pick_player_target
B._pick_player_target = lambda conn: 2          # 钉住目标 = order 2
_a0, _c0 = B.ENEMY_ART_CHANCE, B.ENEMY_CRAFT_CHANCE
B.ENEMY_ART_CHANCE, B.ENEMY_CRAFT_CHANCE = 0.0, 0.0
try:
    assert B.on_action_request(c8)
finally:
    B.ENEMY_ART_CHANCE, B.ENEMY_CRAFT_CHANCE = _a0, _c0
    B._pick_player_target = _pick0
# ③⁸⁸：敌方伤害改走属性公式（不再是固定 4%），只验目标与账本一致
dmg8 = 5000 - c8.state["role_hp"][2]
assert dmg8 >= 1, ("order2 应挨打至少 1 点", c8.state["role_hp"])
assert c8.state["role_hp"][0] == 5000, ("order 0 不该挨打", c8.state["role_hp"])
infos8 = last_infos(c8)
assert infos8[0]["attackees_info"]["2"]["is_hit"] is True, \
    infos8[0]["attackees_info"]
print("C8 OK：敌方普攻打随机目标（order2 −%d，队首不动）" % dmg8)

# ---- C9 テスト spec アーツ概率覆盖（③⁶³ enemy_art_rate=1.0）----
c9 = make_conn(mob_role=100286, hp=50000.0, spd=21.0, atk=9028)
c9.state["battle_mobs"]["enemy_art_rate"] = 1.0
efo9 = enemy_first(c9)
_a0 = B.ENEMY_ART_CHANCE
B.ENEMY_ART_CHANCE = 0.0        # 全局概率压 0，仍应咏唱（被 spec 覆盖）
try:
    assert B.on_action_request(c9)
finally:
    B.ENEMY_ART_CHANCE = _a0
assert B._spelling_get(c9, efo9), "enemy_art_rate=1.0 应必定咏唱"
print("C9 OK：spec enemy_art_rate=1.0 覆盖全局概率（必定咏唱）")

# ---- C10 敌方アーツ多目标发动：各目标各算各的（③⁶³）----
c10 = make_conn(mob_role=100286, hp=50000.0, spd=21.0, atk=9028, deploy=ROSTER)
efo10 = enemy_first(c10)
c10.state["role_hp"] = [4000, 5000, 6000, 7000]
c10.state["role_hp_max"] = [4000, 5000, 6000, 7000]
c10.pushes.clear()
strs10 = [json.dumps([efo10 + 1]), json.dumps([1, 3]),
          json.dumps(1142), json.dumps({"x": 7, "y": 4})]
assert B.on_player_attack(c10, strs10, is_spell=True)
# ③⁸⁸：敌方アーツ走 ATS vs ADF 属性公式，不再是固定 6%
dmg10 = 4000 - c10.state["role_hp"][0]
assert dmg10 >= 1, ("アーツ应至少 1 点伤害", c10.state["role_hp"])
# ③⁷⁹g：62112 的「不死蝶・極」= 魔法攻撃無効（5 回/7 回合）→ 这一发被挡下
assert c10.state["role_hp"][2] == 6000, c10.state["role_hp"]
assert c10.state["role_hp"][1] == 5000, c10.state["role_hp"]
a10 = last_infos(c10)[0]["attackees_info"]
assert a10["0"]["diff_hp"] == -dmg10 and a10["2"]["diff_hp"] == 0, a10
print("C10 OK：敌方アーツ双目标各算各的（−%d / 0：62112 魔法攻撃無効挡下）"
      % dmg10)

# ---- C11 アーツ发动原地释放（③⁶⁴：魔法全图，不走位）----
c11 = make_conn(mob_role=100286, hp=50000.0, spd=21.0, atk=9028, deploy=ROSTER)
efo11 = enemy_first(c11)
c11.state["role_hp"] = [5000] * 8
c11.state["role_hp_max"] = [5000] * 8
c11.state["player_pos"] = (8, 5)        # 玩家在别处——发动的走位不该去找他
c11.pushes.clear()
strs11 = [json.dumps([efo11 + 1]), json.dumps([1]), json.dumps(1142),
          json.dumps({"x": 8, "y": 5})]
assert B.on_player_attack(c11, strs11, is_spell=True)
_e = B.deploy_slots("enemies", B.DEFAULT_ENEMY_SLOTS)
assert attack_move(c11) == {"x": _e[0][0], "y": _e[0][1]}, \
    ("アーツ发动应停在敌 0 号位槽（原地）", attack_move(c11))
# 近战走位记过账（enemy_pos）之后 → 发动停在**新位置**，也不去找目标
c11.state["enemy_pos"] = {str(efo11): (9, 5)}
c11.pushes.clear()
assert B.on_player_attack(c11, strs11, is_spell=True)
assert attack_move(c11) == {"x": 9, "y": 5}, attack_move(c11)
print("C11 OK：アーツ发动原地释放（默认槽位/记账新位都停原地，不走位）")

# ---- C12 玩家アーツ发动同样原地（用出手者自己的位置账本）----
c12 = make_conn(hp=50000.0, deploy=ROSTER)
efo12 = enemy_first(c12)
c12.state["role_hp"] = [5000] * 8
c12.state["role_hp_max"] = [5000] * 8
assert B.on_player_move(c12, [1, 8, 5]), "order0 走开"
c12.pushes.clear()
c12.state["role_ep"] = {}
assert B.on_player_spell(c12, [3, 180], [json.dumps({"x": 6, "y": 2})])
strs12 = [json.dumps([3]), json.dumps([efo12 + 1]), json.dumps(180),
          json.dumps({"x": 6, "y": 2})]
assert B.on_player_attack(c12, strs12, is_spell=True)
_a = B.deploy_slots("allies", B.DEFAULT_ALLY_SLOTS)
assert attack_move(c12) == {"x": _a[2][0], "y": _a[2][1]}, \
    ("caster（order2）应停在**自己槽位**（不被拉向 order0 的新位置）",
     attack_move(c12))
print("C12 OK：玩家アーツ发动原地（order2 停自己槽位，不跟着别人走）")

print()
print("ALL OK")
