# -*- coding: utf-8 -*-
"""wa163 連撃逐 Hit 消耗「戦闘不能回避」+ 516 图标推进（2026-10-22 用户第 3 条）。

R1 連撃每 Hit 打空且仍有回避层数 → 消耗 1 层、HP 停 1，继续下一 Hit；
   层数耗尽的那一 Hit 才真正打倒。
R2 打空时向客户端推 516 Event（图标数字 -1），归零时再推 514 Remove。
R3 没有图标（pstatus 里没有该 status）时只改账本，不推 516。
R4 层数多于剩余 Hit 时，連撃打完目标停在 1 HP（次数先耗尽）。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"
import battle as B  # noqa: E402


class C:
    def __init__(self, state):
        self.state = state
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn(left, cap=4, with_icon=True):
    rec = {"cap": cap, "left": left, "add": 12311}
    st = {
        "deploy": [62112], "team_sub": [],
        "passive_fx": {"roles": {"0": {
            "rengeki": True, "rengeki_chance": 100, "rengeki_hits": 6,
            "rengeki_mult": 5, "rengeki_cp": 10,
            "rengeki_src": 1322193}}},
        "battle_mobs": {"roles": [62112], "uids": ["test-enemy-62112"]},
        "enemy_survive": {"1": rec},
        "cp": {},
    }
    if with_icon:
        st["pstatus"] = {"1": [{"id": 12311, "case": 1058,
                                "params": [4, 0, 0, 0, 0, 0],
                                "left": left}]}
    return C(st)


def count(c, code):
    return sum(1 for p in c.pushes if p[1] and p[1][0] == [code])


def st_of(info, sid):
    """attackees_info 里指定 status 的**最后一条**（可能有多个 Update/Remove，
    也可能夹着 102/120 等附加状态）。"""
    hits = [s for s in (info.get("status") or [])
            if int((s.get("status") or {}).get("id") or 0) == int(sid)]
    return hits[-1]


# 固定 STR=100 → 每 Hit 500 伤害，便于手算
B._player_combat_attr = lambda conn, order, attr: 100.0

# ---------------------------------------------------------------------------
# R1/R2：2 层回避 + 6 Hit，HP 2000
#   3 个普通 Hit（1500）→ 两次打空各消耗 1 层（HP 停 1）→ 第 6 Hit 真正打倒。
# ---------------------------------------------------------------------------
c = make_conn(2)
# 2026-10-27 wa305：連撃按 Hit 扣**目标** CP；原版 CP_INIT 已回到 25，
# 先把目标（Order 1）CP 给足 100，验证 6×10 的消耗本身。
c.state["cp"][1] = 100
hps, hp_after = [2000], {1: 2000}
dmg_float, role_upd = {1: 0}, {}
total = B._apply_rengeki(c, 0, 1, hps, hp_after, dmg_float, role_upd)
assert total == 2000, total
assert hps[0] == 0 and hp_after[1] == 0, (hps, hp_after)
assert dmg_float[1] == -2000, dmg_float
assert role_upd[1]["hp"] == 0, role_upd
assert role_upd[1]["cp"] == 100 - 6 * 10, role_upd
assert c.state["enemy_survive"]["1"]["left"] == 0
assert count(c, 516) == 2, count(c, 516)
assert count(c, 514) == 1, count(c, 514)
print("R1/R2 OK：6 Hit 中 2 次回避 → 层数 2→0，最终 HP 0；"
      "516×2 / 514×1")

# ---------------------------------------------------------------------------
# R3：层数多于 Hit（5 层 / 6 Hit）→ 最后一次打空仍回避，目标停在 1 HP
# ---------------------------------------------------------------------------
c2 = make_conn(5)
hps2, hp_after2 = [2000], {1: 2000}
dmg2, upd2 = {1: 0}, {}
total2 = B._apply_rengeki(c2, 0, 1, hps2, hp_after2, dmg2, upd2)
assert total2 == 1999, total2
assert hps2[0] == 1 and hp_after2[1] == 1, (hps2, hp_after2)
assert c2.state["enemy_survive"]["1"]["left"] == 2
assert count(c2, 516) == 3, count(c2, 516)
assert count(c2, 514) == 0, count(c2, 514)
print("R3 OK：5 层 / 6 Hit → 停在 1 HP（剩余 2 层），516×3 不 Remove")

# ---------------------------------------------------------------------------
# R4：没有图标 → 只改账本，不推 516
# ---------------------------------------------------------------------------
c3 = make_conn(2, with_icon=False)
ok = B._enemy_survive_take(c3, 1)
assert ok is True
assert c3.state["enemy_survive"]["1"]["left"] == 1
assert count(c3, 516) == 0, count(c3, 516)
print("R4 OK：无图标时不推 516（只改服务器账本）")


# ---------------------------------------------------------------------------
# R5：端到端演出拆分——主攻击 + 第1轮 + 第2轮 + 剩余总结 = 4 个攻击 info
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


def polls(conn):
    out = []
    for _, u32, s32, strs in conn.pushes:
        if s32 and s32[0] and s32[0][0] == B.POLLING_END and strs and strs[0]:
            slots = strs[0]
            if slots[0] == "1" and len(slots) == 1:
                continue
            out.append(tuple(slots))
    return out


def last_infos(conn):
    ps = polls(conn)
    if not ps:
        return []
    main, tick = ps[-1]
    raw = tick if (main == "[]" and tick != "[]") else main
    return json.loads(raw)


c5 = FC()
spec = {"roles": [62112], "uids": ["test-enemy-62112"], "group": 1,
        "lv": 40, "spds": [144.0], "hps": [2000.0], "atk": 8076,
        "atk_list": [8076], "enemy_passives": [1322183]}
c5.state["deploy"] = [62112]
c5.state["team_sub"] = []
B.run_auto_battle(c5, spec)
assert B.enemy_first_order(c5) == 1
c5.state["mob_hp"] = [2000.0]
c5.state["battle_mobs"]["rengeki_rounds"] = 2   # 这个用例专门验证预算式
c5.state["passive_fx"] = {"roles": {"0": {
    "rengeki": True, "rengeki_chance": 100, "rengeki_hits": 6,
    "rengeki_mult": 5, "rengeki_cp": 10, "rengeki_src": 1322193}}}
_orig_pd = B.player_damage
try:
    B.player_damage = lambda conn, c, s, t: (9999, False, 0)
    c5.pushes.clear()
    strs = [json.dumps([1]), json.dumps([2]), json.dumps(132211),
            json.dumps({"x": 7, "y": 4})]
    assert B.on_player_attack(c5, strs), "on_player_attack 应成功"
    infos = last_infos(c5)
finally:
    B.player_damage = _orig_pd
# 主攻击仍是原战技 132211；追加 Hit 改用普通攻击 8076（短动作，不重播战技）
main5 = [x for x in infos if int(x.get("skill") or 0) == 132211]
rg = [x for x in infos if int(x.get("skill") or 0) == 8076]
assert len(main5) == 1, (len(infos), infos)
assert len(rg) == 3, (len(infos), infos)
# 主攻击：戦闘不能回避发动，HP 停 1，图标 6→5（event_counter=1）
it0 = main5[0]["attackees_info"]["1"]
assert it0["diff_hp"] == -1999, it0
_st0 = st_of(it0, 12311)
assert _st0["status_change"] == 3, it0
assert _st0["status"]["event_counter"] == 1, it0
# 第 1/2 轮：0 伤害飘字，图标继续 -1
for _idx, _cnt in ((0, 2), (1, 3)):
    it = rg[_idx]["attackees_info"]["1"]
    assert it["diff_hp"] == 0, (_idx, it)
    _st = st_of(it, 12311)
    assert _st["status_change"] == 3, (_idx, it)
    assert _st["status"]["event_counter"] == _cnt, (_idx, it)
# 总结：最后一次回避后层数归零（Remove），随后真正打倒。
# 2026-10-24 用户口径：击杀那一下飘**完整伤害**（per=500），不再按剩余
# 1 HP 截成 -1。
it3 = rg[2]["attackees_info"]["1"]
assert st_of(it3, 12311)["status_change"] == 2, it3
assert it3["diff_hp"] == -500, it3
assert c5.state["enemy_survive"]["1"]["left"] == 0
assert c5.state["enemy_survive"]["1"]["add"] == 12311
print("R5 OK：主攻击(132211)+2 轮短攻击(8076)+总结=3 个追加 info；"
      "图标 6→5→4→3→0，总结后目标 HP=0")


# ---------------------------------------------------------------------------
# R6：**默认（不写 rengeki_rounds）** → 6 Hit 全部逐击，追加 info 用普通攻击
#     8076（短动作）。每一段都带 0 伤害飘字 + 图标 -1，玩家能看清回避被逐层
#     打破，而不是重复播放爆雷符战技动画。
# ---------------------------------------------------------------------------
c6 = FC()
c6.state["deploy"] = [62112]
c6.state["team_sub"] = []
_spec6 = dict(spec)
_spec6.pop("rengeki_rounds", None)   # R5 把 2 写进了共享 spec，这里要清掉
B.run_auto_battle(c6, _spec6)
c6.state["mob_hp"] = [2000.0]
c6.state["passive_fx"] = {"roles": {"0": {
    "rengeki": True, "rengeki_chance": 100, "rengeki_hits": 6,
    "rengeki_mult": 5, "rengeki_cp": 10, "rengeki_src": 1322193}}}
_orig_pd = B.player_damage
try:
    B.player_damage = lambda conn, c, s, t: (9999, False, 0)
    c6.pushes.clear()
    strs = [json.dumps([1]), json.dumps([2]), json.dumps(132211),
            json.dumps({"x": 7, "y": 4})]
    assert B.on_player_attack(c6, strs), "on_player_attack 应成功"
    infos6 = last_infos(c6)
finally:
    B.player_damage = _orig_pd
main6 = [x for x in infos6 if int(x.get("skill") or 0) == 132211]
rg6 = [x for x in infos6 if int(x.get("skill") or 0) == 8076]
assert len(main6) == 1, (len(infos6), infos6)
assert len(rg6) == 6, (len(infos6), infos6)
# 主攻击先把回避打到剩 5 层
it6 = main6[0]["attackees_info"]["1"]
assert it6["diff_hp"] == -1999, it6
assert st_of(it6, 12311)["status"]["event_counter"] == 1, it6
# 前 4 段：HP 停 1，0 伤害飘字，图标数字 4/3/2/1
for _idx, _cnt in ((0, 2), (1, 3), (2, 4), (3, 5)):
    _it = rg6[_idx]["attackees_info"]["1"]
    assert _it["diff_hp"] == 0, (_idx, _it)
    _st = st_of(_it, 12311)
    assert _st["status_change"] == 3, (_idx, _it)
    assert _st["status"]["event_counter"] == _cnt, (_idx, _it)
# 第 5 段：层数归零（Remove）；第 6 段：真正打倒（飘完整 500，无状态）
assert st_of(rg6[4]["attackees_info"]["1"], 12311)["status_change"] == 2
assert rg6[5]["attackees_info"]["1"]["diff_hp"] == -500
assert "status" not in rg6[5]["attackees_info"]["1"]
assert c6.state["enemy_survive"]["1"]["left"] == 0
print("R6 OK：默认全部 6 Hit 逐击（追加用普通攻击 8076）；"
      "图标 6→5→4→3→2→1→0，最后一段打倒")


# ---------------------------------------------------------------------------
# R6b：显式 rengeki_rounds=0 → 仍可切回"全部并入主攻击"的调试模式。
# ---------------------------------------------------------------------------
c6b = FC()
c6b.state["deploy"] = [62112]
c6b.state["team_sub"] = []
_spec6b = dict(spec)
_spec6b["rengeki_rounds"] = 0
B.run_auto_battle(c6b, _spec6b)
c6b.state["mob_hp"] = [2000.0]
c6b.state["passive_fx"] = {"roles": {"0": {
    "rengeki": True, "rengeki_chance": 100, "rengeki_hits": 6,
    "rengeki_mult": 5, "rengeki_cp": 10, "rengeki_src": 1322193}}}
_orig_pd = B.player_damage
try:
    B.player_damage = lambda conn, c, s, t: (9999, False, 0)
    c6b.pushes.clear()
    strs = [json.dumps([1]), json.dumps([2]), json.dumps(132211),
            json.dumps({"x": 7, "y": 4})]
    assert B.on_player_attack(c6b, strs), "on_player_attack 应成功"
    infos6b = last_infos(c6b)
finally:
    B.player_damage = _orig_pd
rg6b = [x for x in infos6b if int(x.get("skill") or 0) == 132211]
assert len(rg6b) == 1, (len(infos6b), infos6b)
it6b = rg6b[0]["attackees_info"]["1"]
assert it6b["diff_hp"] == -2000, it6b
assert st_of(it6b, 12311)["status_change"] == 2, it6b
assert c6b.state["enemy_survive"]["1"]["left"] == 0
print("R6b OK：显式 0 轮 → 只有主攻击 1 个 info（全部合并）")


# ---------------------------------------------------------------------------
# R7：S技也属于战技 → 1322162 触发連撃（完全还原模式可看到多段）
# ---------------------------------------------------------------------------
c7 = FC()
c7.state["deploy"] = [62112]
c7.state["team_sub"] = []
_spec7 = dict(spec)
_spec7["rengeki_rounds"] = -1
B.run_auto_battle(c7, _spec7)
c7.state["mob_hp"] = [2000.0]
c7.state["passive_fx"] = {"roles": {"0": {
    "rengeki": True, "rengeki_chance": 100, "rengeki_hits": 6,
    "rengeki_mult": 5, "rengeki_cp": 10, "rengeki_src": 1322193}}}
_orig_pd = B.player_damage
try:
    B.player_damage = lambda conn, c, s, t: (9999, False, 0)
    c7.pushes.clear()
    strs = [json.dumps([1]), json.dumps([2]), json.dumps(1322162),
            json.dumps({"x": 7, "y": 4})]
    assert B.on_player_attack(c7, strs), "S技 on_player_attack 应成功"
    infos7 = last_infos(c7)
finally:
    B.player_damage = _orig_pd
main7 = [x for x in infos7 if int(x.get("skill") or 0) == 1322162]
rg7 = [x for x in infos7 if int(x.get("skill") or 0) == 8076]
assert len(main7) == 1, (len(infos7), infos7)
assert len(rg7) >= 2, ("S技应触发連撃（多段）", len(rg7))
assert c7.state["enemy_survive"]["1"]["left"] == 0
assert c7.state["cp"][0] == 40, ("S技全CP→命中+10→微笑+30", c7.state["cp"])
print("R7 OK：S技 1322162 触发連撃（%d 段短攻击），"
      "CP 全消耗→命中+10→微笑+30 → 40" % len(rg7))

print("ALL OK（rengeki layers）")
