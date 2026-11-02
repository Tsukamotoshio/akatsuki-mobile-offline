# -*- coding: utf-8 -*-
"""wa190：说明文本可确定效果②——行動終了時 戦闘不能回避。

文本族（add 里只有 case1 marker，数值在説明文里）：
  1204171/1204172/1204173「行動終了時、25/50/75%の確率で味方全体に
        戦闘不能回避3回/3ターン」
  125561/125562/125563「行動終了時、自身が戦闘不能回避3回を獲得」
  123711 等「行動終了時、味方全体に戦闘不能回避3回/1ターン」
解析表 = passive_text_effects.json 的 survive_action_end；
执行端 = battle._passive_text_action_end / _text_survive_tick /
_apply_player_damage 里的 text_survive_left 消费。

本测试用固定随机源验证：概率、目标（自身/全队）、次数、回合回卷、
致死消费、真实 1058 与文本计数互不串账。
"""
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B  # noqa: E402
import passive_stacking_audit as SA  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None

# ---- T1：解析表 ----------------------------------------------------------
tbl = B._passive_text_effects()


def _ae(sid):
    return (tbl.get(str(sid)) or {}).get("survive_action_end") or []


assert _ae(1204171) == [{"chance": 25, "count": 3, "turns": 3,
                         "target": "party", "window": 0}], _ae(1204171)
assert _ae(1204172)[0]["chance"] == 50
assert _ae(1204173)[0]["chance"] == 100
assert _ae(125561) == [{"chance": 100, "count": 3, "turns": 0,
                       "target": "self", "window": 0}], _ae(125561)
# 121749 的 survive 依赖「完全防御・改を発動中」——条件效果不按无条件实现
assert not _ae(121749), _ae(121749)
assert _ae(123711)[0]["count"] == 3 and _ae(123711)[0]["target"] == "party"
# 前 N 回合窗口（1604161：戦闘開始時から3ターンの間）
_1604 = _ae(1604161)
assert any(e.get("window") == 3 for e in _1604), _1604


def _fp(sid):
    return (tbl.get(str(sid)) or {}).get("survive_passive") or []


# 这些技能的 add 里已经有 case 1058（戦闘不能回避），文本不能再生成一遍
# survive_passive，否则同一条效果会双计。
assert not _fp(122155) and not _fp(160525) and not _fp(160157), (
    _fp(122155), _fp(160525), _fp(160157))
# 行动结束/反击/使用触发型不能按无条件实现
assert not _fp(160522) and not _fp(160523), (_fp(160522), _fp(160523))
print("T1 OK：survive_action_end 解析；1058 已存在时不重复生成")

# ---- 公共：固定随机源 ----------------------------------------------------
_orig_random = random.random
_cycle = {"v": 0.0}
random.random = lambda: _cycle["v"]

_orig_sids = B._passive_skill_ids


def _patch_sids(sid):
    B._passive_skill_ids = (
        lambda conn, r: [int(sid)] if int(r) == 201 else [])


def _new_with(sid):
    _patch_sids(sid)
    c = SA._setup(201)
    SA._inject(c)
    return c


def _two_roles(c):
    """把先发扩成 2 人（order 0=201 有被动，order 1=202 无被动）。"""
    c.state["deploy"] = [201, 202]
    c.state["role_hp"] = [10000, 10000]
    c.state["role_hp_max"] = [10000, 10000]


try:
    # ---- T2：1204171 25% 全队 3 回/3 回合 -------------------------------
    c = _new_with(1204171)
    _two_roles(c)
    fx0 = B._fx_role(c, 0)
    assert int(fx0.get("text_survive_left") or 0) == 0

    # 25% 未命中（roll=0.9 → 90 >= 25）
    _cycle["v"] = 0.9
    B._passive_text_action_end(c, 0)
    assert int(B._fx_role(c, 0).get("text_survive_left") or 0) == 0
    assert int(B._fx_role(c, 1).get("text_survive_left") or 0) == 0
    print("T2a OK：1204171 概率未命中 → 不授予")

    # 命中（roll=0.0）
    _cycle["v"] = 0.0
    B._passive_text_action_end(c, 0)
    for o in (0, 1):
        f = B._fx_role(c, o)
        assert int(f.get("text_survive_left") or 0) == 3, (o, f)
        assert int(f.get("text_survive_turns") or 0) == 3, (o, f)
    print("T2b OK：1204171 命中 → 全队 3 回/3 回合")

    # 死亡队员不授予
    c.state["role_hp"][1] = 0
    c.state["passive_fx"]["roles"]["1"]["text_survive_left"] = 0
    B._passive_text_action_end(c, 0)
    assert int(B._fx_role(c, 1).get("text_survive_left") or 0) == 0
    print("T2c OK：死亡队员不授予")

    # ---- T3：致死消费 text_survive_left ---------------------------------
    B._fx_role(c, 0)["text_survive_left"] = 3
    c.state["role_hp"][0] = 100
    dealt, procd = B._apply_player_damage(c, 0, 999)
    assert c.state["role_hp"][0] == 1, c.state["role_hp"]
    assert dealt == 99, dealt
    assert procd is True
    assert int(B._fx_role(c, 0)["text_survive_left"]) == 2
    print("T3a OK：致死 → HP 1，文本回避 -1（3→2）")

    # 真实 1058 优先：两套计数都有时只消耗真实计数
    fx0 = B._fx_role(c, 0)
    fx0["survive_left"] = 1
    fx0["survive_cap"] = 1
    fx0["survive_add"] = 0
    fx0["text_survive_left"] = 2
    c.state["role_hp"][0] = 50
    B._apply_player_damage(c, 0, 999)
    assert c.state["role_hp"][0] == 1
    assert int(fx0["survive_left"]) == 0, fx0
    assert int(fx0["text_survive_left"]) == 2, fx0
    print("T3b OK：真实 1058 优先，文本计数不消耗")

    # ---- T4：文本 survive 回合回卷 --------------------------------------
    # order 1 无被动；给它挂 1 回/2 回合，自己行动两次后到期。
    _grant = B._grant_text_survive
    _grant(c, 1, 1, 2)
    assert int(B._fx_role(c, 1)["text_survive_left"]) == 1
    B._status_tick(c, 1)
    assert int(B._fx_role(c, 1)["text_survive_turns"]) == 1
    assert int(B._fx_role(c, 1)["text_survive_left"]) == 1
    B._status_tick(c, 1)
    assert int(B._fx_role(c, 1)["text_survive_left"]) == 0, B._fx_role(c, 1)
    print("T4 OK：text survive 2 回合后到期解除")

    # ---- T5：125561 自身 3 回（永续，无 /Mターン） ---------------------
    c = _new_with(125561)
    _two_roles(c)
    _cycle["v"] = 0.0
    B._status_tick(c, 0)          # 行动结束 → 自身授予
    assert int(B._fx_role(c, 0)["text_survive_left"]) == 3
    assert int(B._fx_role(c, 0)["text_survive_turns"]) == 0
    assert int(B._fx_role(c, 1).get("text_survive_left") or 0) == 0
    # 永续：再行动一次也不到期
    B._status_tick(c, 0)
    assert int(B._fx_role(c, 0)["text_survive_left"]) >= 3
    assert int(B._fx_role(c, 0)["text_survive_turns"]) == 0
    print("T5 OK：125561 只授予自身 3 回（永续）")

    # ---- T6：123711 全队 3 回/1 回合 -----------------------------------
    c = _new_with(123711)
    _two_roles(c)
    _cycle["v"] = 0.0
    B._passive_text_action_end(c, 0)
    assert int(B._fx_role(c, 0)["text_survive_left"]) == 3
    assert int(B._fx_role(c, 1)["text_survive_left"]) == 3
    assert int(B._fx_role(c, 1)["text_survive_turns"]) == 1
    B._status_tick(c, 1)
    assert int(B._fx_role(c, 1)["text_survive_left"]) == 0
    print("T6 OK：123711 全队 3 回/1 回合，友军行动结束即到期")

    # ---- T7：窗口效果（1604161 前 3 回合）-----------------------------
    # 直接验证窗口判定：window=3 时第 4 次行动结束不再授予。
    c = _new_with(1204171)
    _fx = B._fx_mut(c, 0)
    _fx["text_action_count"] = 3
    _fx["text_survive_left"] = 0
    # 临时改成带窗口的合成条目，避免依赖 1604161 的实际角色
    _orig_tbl = B._PASSIVE_TEXT_EFFECTS
    B._PASSIVE_TEXT_EFFECTS = {
        "1204171": {"survive_action_end": [
            {"chance": 100, "count": 1, "turns": 1,
             "target": "self", "window": 3}]}}
    try:
        B._passive_text_action_end(c, 0)      # count=4 > window 3 → 跳过
        assert int(B._fx_role(c, 0)["text_survive_left"]) == 0
        _fx["text_action_count"] = 2
        B._passive_text_action_end(c, 0)      # count=3 ≤ 3 → 授予
        assert int(B._fx_role(c, 0)["text_survive_left"]) == 1
    finally:
        B._PASSIVE_TEXT_EFFECTS = _orig_tbl
    print("T7 OK：window=3 时第 4 次行动结束不再触发")

    # ---- T8：survive_passive 机制（合成条目） -------------------------
    # 真实数据里带 survive_passive 文本的技能 add 都有 1058，已被过滤；
    # 这里用没有 1058 的 123711（add 只有 case1）+ 合成表验证代码路径。
    c = _new_with(123711)
    _two_roles(c)
    _orig_tbl = B._PASSIVE_TEXT_EFFECTS
    B._PASSIVE_TEXT_EFFECTS = {
        "123711": {"survive_passive": [
            {"count": 1, "turns": 3, "target": "party"}]}}
    try:
        c.state["passive_fx"] = B._passive_fx_build(c)
        for o in (0, 1):
            f = B._fx_role(c, o)
            assert int(f.get("text_survive_left") or 0) == 1, (o, f)
            assert int(f.get("text_survive_turns") or 0) == 3, (o, f)
        # 致死 → 只有被击者消耗
        B._apply_player_damage(c, 0, 99999)
        assert c.state["role_hp"][0] == 1
        assert int(B._fx_role(c, 0)["text_survive_left"]) == 0
        assert int(B._fx_role(c, 1)["text_survive_left"]) == 1
        # order1 3 回合后到期（202 无被动，不会重新授予）
        for _ in range(3):
            B._status_tick(c, 1)
        assert int(B._fx_role(c, 1)["text_survive_left"]) == 0
    finally:
        B._PASSIVE_TEXT_EFFECTS = _orig_tbl
    print("T8 OK：survive_passive 全队授予/致死消耗/到期（合成条目）")

    # ---- T9：survive_passive 自身・永续 --------------------------------
    c = _new_with(123711)
    _two_roles(c)
    B._PASSIVE_TEXT_EFFECTS = {
        "123711": {"survive_passive": [
            {"count": 1, "turns": 0, "target": "self"}]}}
    try:
        c.state["passive_fx"] = B._passive_fx_build(c)
        assert int(B._fx_role(c, 0)["text_survive_left"]) == 1
        assert int(B._fx_role(c, 0)["text_survive_turns"]) == 0
        assert int(B._fx_role(c, 1).get("text_survive_left") or 0) == 0
        for _ in range(5):
            B._status_tick(c, 0)
        assert int(B._fx_role(c, 0)["text_survive_left"]) == 1
    finally:
        B._PASSIVE_TEXT_EFFECTS = _orig_tbl
    print("T9 OK：survive_passive 自身 1 回（永续，行动结束不扣）")
finally:
    random.random = _orig_random
    B._passive_skill_ids = _orig_sids

print("ALL OK（wa190）")
