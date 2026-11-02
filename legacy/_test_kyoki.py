# -*- coding: utf-8 -*-
"""③⁸⁸ 狂気（アイリ 142511-4 / 142521-4）特殊机制。

K1 142524 战斗开始 → 全队狂気/2t（dmg_reduce_ignore/domain_pierce=100）
K2 狂気 行動終了 → 全队ステルス（case1049 status 11163）
K3 狂気 到期 → ステルス解除
K4 狂気 E：クラフト使用 → 自身狂気刷新到 2 回合（+ 领域贯通日志旗标）
K5 傀の領域 H：魔法攻击挡下 → 再獲得全回数/3t；物理只 -1 次
K6 傀の領域 G：领域活性时「撃鉄/執念」等具名 buff 无效
K7 142514 回避成功 → 全队狂気（100% 档）+ 自身傀の領域 6 回
K8 敌 AI 选靶跳过ステルス；全队ステルス时放行
K9 ブレードメイデン 使用 → 全队狂気（142511-4 的另一条授予路径）
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B  # noqa: E402
import passive_stacking_audit as SA  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None

orig_sids = B._passive_skill_ids
orig_stype = B._skill_type_of
orig_sname = B._battle_skill_name

_KYOKI_ENT = (B._passive_named_buffs() or {}).get("狂気") or {}
_EFF_142524 = (_KYOKI_ENT.get("source_effects") or {}).get("142524") or {}


def _new(skills, two=True, hp=(1000, 1000)):
    B._passive_skill_ids = lambda conn, r: [int(x) for x in skills]
    c = SA._setup(201)
    if two:
        c.state["deploy"] = [201, 202]
    else:
        c.state["deploy"] = [201]
    n = len(c.state["deploy"])
    c.state["role_hp"] = list(hp[:n])
    c.state["role_hp_max"] = list(hp[:n])
    c.state["role_hp_base_max"] = list(hp[:n])
    c.state["guild_bonus"] = {}
    c.state["in_battle"] = True
    c.state["battle_start_attr_done"] = True
    SA._inject(c)
    # 清掉 setup 期间可能已发放的具名 buff / 状态，保证用例独立
    for o in range(n):
        B._fx_mut(c, o)["named_buffs"] = []
    c.state["pstatus"] = {}
    return c


def _keys(c, o):
    return [b.get("key") for b in
            (B._fx_role(c, o).get("named_buffs") or [])]


def _stealth(c, o):
    return any(int(it.get("id") or 0) == 11163
               for it in ((c.state.get("pstatus") or {}).get(str(o)) or []))


try:
    # ---- K1：142524 战斗开始 → 全队狂気 --------------------------------
    c = _new([142524])
    B._named_buff_battle_start(c)
    for o in (0, 1):
        assert "狂気" in _keys(c, o), (o, _keys(c, o))
        turns = [b.get("turns") for b in
                 (B._fx_role(c, o)["named_buffs"]) if b.get("key") == "狂気"]
        assert turns == [2], turns
    agg = B._named_buff_agg(c, 0)
    assert float(agg["dmg_reduce_ignore"]) == 100, agg
    assert float(agg["domain_pierce"]) == 100, agg
    assert agg["pursuit"] and int(agg["pursuit"][0]["chance"]) == 100, agg
    print("K1 OK：142524 战斗开始 → 全队狂気/2t（无视减伤100/领域贯通100）")

    # ---- K2：狂気 行动结束 → 全队ステルス ------------------------------
    B._passive_text_action_end(c, 0)
    for o in (0, 1):
        assert _stealth(c, o), (o, c.state.get("pstatus"))
    print("K2 OK：狂気 持有者行动结束 → 全队ステルス（11163/case1049）")

    # ---- K3：狂気 到期 → ステルス解除 ----------------------------------
    c = _new([142524])
    B._named_buff_grant_to(c, 0, "狂気", src_skill=142524,
                           effects=_EFF_142524, turns=2)
    B._apply_stealth(c, 0)
    assert _stealth(c, 0)
    B._named_buff_tick(c, 0)          # 2 → 1
    assert _stealth(c, 0), "1 回合时不应解除"
    B._named_buff_tick(c, 0)          # 1 → 0 到期
    assert not _stealth(c, 0), c.state.get("pstatus")
    assert "狂気" not in _keys(c, 0)
    print("K3 OK：狂気 到期 → ステルス自动解除")

    # ---- K4：狂気 E 刷新 + 领域贯通日志旗标 ----------------------------
    c = _new([142524])
    B._named_buff_grant_to(c, 0, "狂気", src_skill=142524,
                           effects=_EFF_142524, turns=1)
    B._skill_type_of = lambda sid: 2
    B._battle_skill_name = lambda sid: "テストクラフト"
    B._text_on_use_post(c, 0, 999999, True)
    turns = [b.get("turns") for b in
             (B._fx_role(c, 0)["named_buffs"]) if b.get("key") == "狂気"]
    assert turns == [2], turns
    assert B._fx_role(c, 0).get("domain_pierce_logged"), B._fx_role(c, 0)
    print("K4 OK：攻击クラフト使用 → 狂気刷新到 2 回合；领域贯通记日志")

    # ---- K5：傀の領域 魔法挡下 → 再獲得 --------------------------------
    c = _new([142514], two=False)
    fx = B._fx_mut(c, 0)
    fx["shields"] = [{"add": 13092, "case": 768, "cap": 6, "left": 2,
                      "turns": 3, "element": 20059}]
    assert B._passive_shield_take(c, 0, magic=False) is True
    assert int(fx["shields"][0]["left"]) == 1, fx["shields"]
    assert int(fx["shields"][0]["turns"]) == 3, fx["shields"]
    assert B._passive_shield_take(c, 0, magic=True) is True
    assert int(fx["shields"][0]["left"]) == 6, fx["shields"]
    assert int(fx["shields"][0]["turns"]) == 3, fx["shields"]
    print("K5 OK：傀の領域 物理 -1 次；魔法挡下 → 再獲得 6 回/3t")

    # ---- K6：傀の領域 G 特殊免疫 ---------------------------------------
    c = _new([142514], two=False)
    fx = B._fx_mut(c, 0)
    fx["shields"] = [{"add": 13092, "case": 768, "cap": 6, "left": 1,
                      "turns": 3, "element": 20059}]
    n = B._named_buff_grant_to(c, 0, "撃鉄", src_skill=1,
                               effects={"survive_clear": True})
    assert n == 0, n
    assert "撃鉄" not in _keys(c, 0), _keys(c, 0)
    n = B._named_buff_grant_to(c, 0, "執念", src_skill=1,
                               effects={"attr_pct": {"6": 50}})
    assert n == 0, n
    fx["shields"][0]["left"] = 0           # 领域失效 → 恢复可被施加
    n = B._named_buff_grant_to(c, 0, "執念", src_skill=1,
                               effects={"attr_pct": {"6": 50}})
    assert n == 1 and "執念" in _keys(c, 0), (n, _keys(c, 0))
    print("K6 OK：傀の領域 活性时 撃鉄/執念 无效；失效后恢复")

    # ---- K7：142514 回避成功 → 全队狂気（100% 档） ----------------------
    c = _new([142514])
    B._passive_on_evade(c, 0, B.enemy_first_order(c))
    for o in (0, 1):
        assert "狂気" in _keys(c, o), (o, _keys(c, o))
    agg = B._named_buff_agg(c, 1)
    assert float(agg["dmg_reduce_ignore"]) == 100, agg
    assert float(agg["domain_pierce"]) == 100, agg
    sh = [x for x in (B._fx_role(c, 0).get("shields") or [])
          if int(x.get("add") or 0) == 13092]
    assert sh and int(sh[0]["left"]) == 6, B._fx_role(c, 0).get("shields")
    print("K7 OK：142514 回避成功 → 全队狂気（100% 档）+ 傀の領域 6 回")

    # ---- K8：敌 AI 选靶跳过ステルス -------------------------------------
    c = _new([142514])
    B._apply_stealth(c, 0)
    picks = {B._pick_player_target(c) for _ in range(40)}
    assert picks == {1}, picks
    B._apply_stealth(c, 1)
    picks = {B._pick_player_target(c) for _ in range(40)}
    assert picks <= {0, 1}, picks
    print("K8 OK：敌 AI 跳过ステルス单位；全队ステルス时放行")

    # ---- K9：ブレードメイデン → 全队狂気 --------------------------------
    c = _new([142514])
    B._skill_type_of = lambda sid: 2
    B._battle_skill_name = lambda sid: "ブレードメイデン"
    B._text_on_use_post(c, 0, 999999, True)
    for o in (0, 1):
        assert "狂気" in _keys(c, o), (o, _keys(c, o))
    agg = B._named_buff_agg(c, 1)
    assert float(agg["domain_pierce"]) == 100, agg
    print("K9 OK：ブレードメイデン 使用 → 全队狂気（142514 100% 档）")
finally:
    B._passive_skill_ids = orig_sids
    B._skill_type_of = orig_stype
    B._battle_skill_name = orig_sname

print("ALL OK（kyoki）")
