# -*- coding: utf-8 -*-
"""③⁶⁷ 莉夏战技效果 + BUFF 图标自测（2026-10-16）。

覆盖：
  S0 数据核：skill_adds.json / status_cases.json（爆雷符 141/即死 1056、
     月光蝶 522/524 + 501/1049 + 709/1080）；
  S1 月光蝶（power=0 支援）：extra_status 三维图标 + pstatus 账本（fresh）；
  S2 爆雷符：141 挂敌方 + 即死发动 → 血清零（概率常量测试期强制 1.0）；
  S3 隐身：敌方 AI 不再选隐身单位（_pick_player_target）；
  S4 回合回卷：fresh 不扣 / 到期推 514（S_STATUS Remove）+ 出账；
  S5 战斗结束清场：全量 514 + 账本清空；
  S6 无附加技能的戰技（龍爪斬）：不产生状态载荷。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rpc_ids as R      # noqa: E402
import battle as B       # noqa: E402
import quests as Q       # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def polls(conn):
    out = []
    for _, u32, s32, strs in conn.pushes:
        if s32 and s32[0] and s32[0][0] == B.POLLING_END and strs and strs[0]:
            slots = strs[0]
            if slots[0] == "1" and len(slots) == 1:
                continue
            out.append(tuple(slots))
    return out


def last_info(conn):
    ps = polls(conn)
    if not ps:
        return {}
    main, tick = ps[-1]
    raw = tick if (main == "[]" and tick != "[]") else main
    try:
        arr = json.loads(raw)
        return arr[-1] if arr else {}
    except ValueError:
        return {}


def status_pushes(conn, cmd):
    out = []
    for mod, u32, s32, strs in conn.pushes:
        if mod == R.C_STATUS and u32 and u32[0] and u32[0][0] == cmd:
            out.append((u32, strs))
    return out


def make_conn(mob_role=100128, hp=7000.0, spd=16.0, atk=9301):
    c = FakeConn({})
    spec = {"roles": [mob_role], "uids": ["t-%s" % mob_role], "group": 1,
            "lv": 1, "spds": [spd], "hps": [hp], "atk": atk, "atk_list": [atk]}
    B.run_auto_battle(c, spec)
    n_pl = max(4, (max(B.PLAYER_ORDERS) + 1) if B.PLAYER_ORDERS else 1)
    c.state["role_hp"] = [5000] * n_pl
    c.state["role_hp_max"] = [5000] * n_pl
    c.pushes.clear()
    return c


def attack(c, caster_order, target_orders, skill_id, point=None):
    # 101 第 4 个串 = 客户端点击的目标格（CurrTile）。默认按目标当前位置，
    # 和真实客户端一致（wa213 起击退/牵引会用它同步 enemy_pos）。
    if point is None:
        point = {"x": 8, "y": 8}
        if target_orders and B._is_enemy(c, target_orders[0]):
            _px, _py = B._enemy_pos(c, target_orders[0])
            point = {"x": int(_px), "y": int(_py)}
    strs = [json.dumps([caster_order + 1]),
            json.dumps([t + 1 for t in target_orders]),
            json.dumps(skill_id), json.dumps(point)]
    return B.on_player_attack(c, strs)


# S0 数据
sa = B._skill_adds()
assert sa.get("132231") == [[141, [0, 0, 0, 0, 0, 0], 1]], sa.get("132231")
assert [x[0] for x in sa.get("132251", [])] == [522, 501, 709], sa.get("132251")
assert not sa.get("132211")
sc = B._status_cases()
assert (sc.get("141"), sc.get("522"), sc.get("501"), sc.get("709")) == \
    (1056, 524, 1049, 1080), sc
print("S0 数据 OK")

# S1 月光蝶（自身支援）
c = make_conn()
assert attack(c, 0, [0], 132251) is True
info = last_info(c)
es = info.get("extra_status") or {}
assert "0" in es, es
assert sorted(x["status"]["id"] for x in es["0"]) == [501, 522, 709], es["0"]
led = c.state.get("pstatus", {}).get("0") or []
assert sorted(x["id"] for x in led) == [501, 522, 709], led
# fresh 已被"挂上那一手自己的收尾 tick"消耗（不扣回合）→ left 仍 = 3
assert all(x["left"] == 3 for x in led), led
# ③⁶⁷续6 双通道：buff 同时进客户端状态池（513 Append）——池里没有的话
# 状态池刷新（UpdateRoleStatusFx）会把不在池里的 doll fx 清掉（特效被吞）。
# ⚠️ 2026-10-17（③⁶⁷续12）：513/213 **随出招即推**（延迟版会把 fx 在包尾
# 重建时清掉）——直接断言，无 sleep。
_p513 = sorted(json.loads(s[0][0])["status"]["id"]
               for _u32, s in status_pushes(c, 513))
assert _p513 == [501, 522, 709], _p513
print("S1 月光蝶 extra_status + 账本 + 513 池（即推）OK")

# S2 爆雷符（测试期强制 100% 即死；③⁹⁰ 同时把敌方即死抗性钉 0）
c = make_conn()
c.state["battle_mobs"]["resist"] = {"200001": 0}
efo = B.enemy_first_order(c)
_old_ch = B.INSTAKILL_CHANCE
B.INSTAKILL_CHANCE = 1.0
try:
    attack(c, 0, [efo], 132231)
finally:
    B.INSTAKILL_CHANCE = _old_ch
assert c.state["mob_hp"][0] == 0, c.state["mob_hp"]
info = last_info(c)
ai = info.get("attackees_info") or {}
assert any(s["status"]["id"] == 141 for s in
           (ai.get(str(efo)) or {}).get("status") or []), ai
print("S2 爆雷符即死 OK")

# S3 隐身不被打（两人场景：0 隐身 / 1 可见 → 敌方只选 1）
c = make_conn()
_ps, _bn = B.player_starter_roles, B.bench_roles
B.player_starter_roles = lambda conn=None: [201, 302]
B.bench_roles = lambda conn=None: []
try:
    c.state["role_hp"] = [5000, 5000]
    c.state["pstatus"] = {"0": [{"id": 501, "case": 1049, "left": 2}]}
    picks = {B._pick_player_target(c) for _ in range(200)}
    assert picks == {1}, picks
finally:
    B.player_starter_roles, B.bench_roles = _ps, _bn
# 兜底：全员隐身时仍放行（防死锁）
c2 = make_conn()
c2.state["pstatus"] = {"0": [{"id": 501, "case": 1049, "left": 2}]}
assert B._pick_player_target(c2) == 0
print("S3 隐身目标过滤 OK")

# S4 回卷 / 到期推 514
c = make_conn()
c.state["pstatus"] = {"0": [{"id": 522, "case": 524, "left": 2, "fresh": True}]}
B._status_tick(c, 0)          # fresh：不扣
assert c.state["pstatus"]["0"][0]["left"] == 2
B._status_tick(c, 0)          # 2 -> 1
assert c.state["pstatus"]["0"][0]["left"] == 1
B._status_tick(c, 0)          # 1 -> 0：出账 + 514
assert "0" not in (c.state.get("pstatus") or {})
assert status_pushes(c, 514), "到期应推 514"
print("S4 回卷/到期 514 OK")

# S5 战斗结束清场（生产档先发仅 1 人 → 同一 Order 名下挂 2 条）
# 注意先排掉"开局被动注入"（push_start_battle 新增的 passive_status）——
# 那是 S8 的领域，不干扰本用例的 514 计数。
c = make_conn()
c.state.pop("passive_status", None)
c.state["pstatus"] = {"0": [{"id": 522, "case": 524, "left": 1},
                            {"id": 501, "case": 1049, "left": 1}]}
B._status_clear_all(c)
assert "pstatus" not in c.state
assert len(status_pushes(c, 514)) == 2
print("S5 清场 OK")

# S6 无附加技能的戰技（龍爪斬）
c = make_conn()
attack(c, 0, [B.enemy_first_order(c)], 132211)
info = last_info(c)
assert not info.get("extra_status"), info.get("extra_status")
print("S6 无附加不产载荷 OK")

# S7 62112 实际在用的 id（2026-10-16 实机日志实证）：月光蝶 = 1322154
#   adds = 522/524 + 11163/1049(隐身！不是 501) + 709/1080 + 514/516 + …
#   —— 按 case 匹配所以 11163 也进账本、隐身过滤生效。
c = make_conn()
assert attack(c, 0, [0], 1322154) is True
info = last_info(c)
es = info.get("extra_status") or {}
ids = sorted(x["status"]["id"] for x in es.get("0") or [])
assert 522 in ids and 11163 in ids and 709 in ids, ids
led = c.state.get("pstatus", {}).get("0") or []
cases = sorted(x["case"] for x in led)
assert 524 in cases and 1049 in cases, led
print("S7 62112 月光蝶(1322154) 图标+隐身账本 OK")

# S8 战斗开始被动注入（battle_battlestart → S_STATUS 513 → 头上图标）
c = make_conn()
_pr, _uu = B.player_starter_roles, B._unit_uid
B.player_starter_roles = lambda conn=None: [62112]
B._unit_uid = lambda conn, order: "role-local-62112"
try:
    pushed = B.passive_inject(c)
finally:
    B.player_starter_roles, B._unit_uid = _pr, _uu
ids0 = sorted(sid for uid, sid in pushed)
# 卡组过滤（62101）：仅本卡的 1322181/1322191/1322201 三个被动族
assert 8244 in ids0 and 12309 in ids0 and 12332 in ids0, ids0
assert 8038 not in ids0, ids0        # 不死蝶=别的卡（旧全组版会误挂 51 条）
# Aura（type=4）：1322172 月光の凶刃・EX Ⅱ（Command，craft_swap 1322171→）——
# adds = 8109(Def+15%) / 8432(暴击+8) / 12308。
assert 8109 in ids0 and 8432 in ids0, ids0
# 2026-10-21：Aura 条件在无战技列表数据时不再一刀切排除（离线自测 conn
# 没有 roles_owned/craft_data），62112 的 Command 三个状态现在会一起注入，
# 上限从 20 放宽到 22。
assert len(ids0) <= 22, ids0
assert len(ids0) == len(set(ids0)), ids0                     # 不重复
assert status_pushes(c, 513), "应推 S_STATUS 513"
# 清场：passive_status 名单也走 514
B._status_clear_all(c)
assert status_pushes(c, 514), "清场应推 514"
assert "passive_status" not in c.state
print("S8 被动注入 + 清场 OK")


# S9 隐身旗标：RoleStatusFlag 213（月光蝶应用 → {"11":1}；清场 → {"11":0}）
# ⚠️ 2026-10-16 晚修包形：213 的 order 必须走 **sint32 桶[0]**（=客户端 intargs），
# uint32[1] 客户端不读；且 S_BATTLE 每包必须带 sint32 桶，否则客户端 build 抛
# ArgumentOutOfRangeException 整包丢弃（实机三次崩在三次月光蝶施放）。
def flag_pushes(conn):
    out = []
    for p in conn.pushes:
        if p[1] and p[1][0] and p[1][0][0] == 213 and p[3] and p[3][0]:
            out.append((p[2], json.loads(p[3][0][0])))
    return out


c = make_conn()
c.state.pop("role_flags", None)
assert attack(c, 0, [0], 1322154) is True
# ③⁶⁷续12：213 旗标随 513 即推——直接断言。
fp = flag_pushes(c)
assert fp and any(d.get("11") == 1 for _, d in fp), fp
assert all(s32 == [[0]] for s32, _ in fp), fp     # sint32=[[order]]
B._status_clear_all(c)
fp = flag_pushes(c)
assert fp and fp[-1][1].get("11") == 0, fp
assert fp[-1][0] == [[0]], fp
print("S9 隐身旗标 213 OK")

# S10 牵引（③⁶⁷续7，用户："莉夏的龙爪应该有牵引的效果"）：
#   132211 龙爪斬 _kbDistance=-3 → attackees_info[].new_position 把敌人
#   沿 施法者→目标 连线拉 3 格；服务器 enemy_pos 账本同步更新。
#   2026-10-25 用户第 3 条：3x3 大怪免疫被动位移 → 用 1x1 的 100204。
c = make_conn(mob_role=100204)
efo = B.enemy_first_order(c)
assert B._kb_distance_of(132211) == -3
assert B._kb_distance_of(132231) == 1            # 正值（击退）暂不发载荷
c.state.setdefault("enemy_pos", {})[str(efo)] = (12, 12)
# 施法者 order0 落在 (8,10)（部署表）→ 连线方向 (-1,-1)。
# 1x1 目标停在中心距离 1 → (9,9)。
assert B._kb_destination(c, 0, efo, -3) == (9, 9), \
    B._kb_destination(c, 0, efo, -3)
assert attack(c, 0, [efo], 132211) is True
info = last_info(c)
ai = info.get("attackees_info") or {}
np_ = (ai.get(str(efo)) or {}).get("new_position")
assert np_ == {"x": 9, "y": 9}, np_
assert c.state["enemy_pos"][str(efo)] == (9, 9)
print("S10 龙爪牽引 new_position OK（1x1）")

print("ALL OK")
