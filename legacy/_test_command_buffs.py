# -*- coding: utf-8 -*-
"""③⁸⁵ Command 具名 buff（敌方 debuff + 自身 arts buff）。

覆盖：
  C1  数据完整性（18 条、sources 全是 type4、图标 190071-190087）
  C2  敌方施加：属性/被伤修正 + 513 图标
  C3  cmd_on_craft 触发（スプリングショット）
  C4  到期 514 + 账本清理
  C5  CP取得无效（スプリングショット・改）
  C6  行动结束 CP-40（執念）
  C7  行動不能（撃鉄）
  C8  クラフト/アーツ使用不可（サマーバケーション）
  C9  行动结束敌全体 断気（flat SPD/DEX + 会心伤害）
  C10 ブラックハロウィン 自身 arts buff
  C11 被ダメージ必暴击（撃鉄）
  C12 伤害实际变高（スプリングショット）
  C13 スプリングショット・改/シークレットコード 队伍必暴击
  C14 煽動 CP 消耗 +30（AI 付得起判定）
"""
import json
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

NB = B._passive_named_buffs()
CMD_KEYS = [k for k, v in NB.items() if v.get("command")]
ICON_KEYS = [k for k in CMD_KEYS if int(NB[k].get("icon_status") or 0)]


def _push_ids(c, cmd):
    out = []
    for mod, u32, s32, strings in c.pushes:
        if mod != B.R.C_STATUS or not u32:
            continue
        if int((u32[0] or [0])[0]) != cmd:
            continue
        if cmd == 514 and len(u32) > 1 and u32[1]:
            out.append(int(u32[1][0]))
        elif strings and strings[0]:
            try:
                obj = json.loads(strings[0][0])
            except (ValueError, TypeError):
                obj = {}
            if obj.get("status"):
                out.append(int(obj["status"].get("id") or 0))
    return out


# ---- C1：数据完整性 -------------------------------------------------------
assert len(CMD_KEYS) == 18, len(CMD_KEYS)
assert len(ICON_KEYS) == 17, len(ICON_KEYS)
_seen = set()
for key in CMD_KEYS:
    ent = NB[key]
    assert ent.get("sources"), key
    for sid in ent["sources"]:
        typ = int((B._skill_passives().get(str(int(sid))) or {})
                  .get("type") or 0)
        assert typ == 4, (key, sid, typ)
    sid_ic = int(ent.get("icon_status") or 0)
    if sid_ic:
        assert 190071 <= sid_ic <= 190087, (key, sid_ic)
        assert sid_ic not in _seen, (key, sid_ic)
        _seen.add(sid_ic)
        assert ent.get("icon_sprite"), key
print("C1 OK：18 个 Command buff / 17 个图标（190071-190087）")

orig_sids = B._passive_skill_ids
try:
    c = SA._setup(201)
    SA._inject(c)
    efo = B.enemy_first_order(c)
    e0 = efo
    uid_e = B._enemy_uid(c, e0)
    assert uid_e, "enemy uid 缺失"
    assert B._named_order_alive(c, e0)

    # ---- C2：敌方施加 + 图标 -----------------------------------------
    c.pushes[:] = []
    c.state["named_icon_status"] = []
    B._named_buff_grant_to(c, e0, "スプリングショット",
                           src_skill=129953, turns=2)
    flat, pct = B._attr_mods(c, e0)
    assert float(pct.get(7, 0)) == -25, pct
    assert float(pct.get(9, 0)) == -25, pct
    nb = B._named_buff_agg(c, e0)
    assert float(nb["attr_pct"].get(26, 0)) == -25, nb
    sid_ss = int(NB["スプリングショット"]["icon_status"])
    assert sid_ss in _push_ids(c, 513), _push_ids(c, 513)
    assert (uid_e, sid_ss) in c.state["named_icon_status"]
    print("C2 OK：スプリングショット → DEF/ADF -25、被伤 +25、513 图标")

    # ---- C3：cmd_on_craft 触发 ----------------------------------------
    B._passive_skill_ids = lambda conn, r: [129953]
    c.state.pop("_cmd_party_flags", None)
    ent = NB["スプリングショット"]
    old_ch = ent["chance"]
    ent["chance"] = 100
    try:
        _, sc = B._ep_data()
        craft_id = next(int(k) for k, v in sc.items()
                        if int(v.get("expend") or 0) == 1
                        and int(v.get("cost") or 0) > 0)
        B._command_named_signal(c, 0, craft_id, hit_orders=[e0])
    finally:
        ent["chance"] = old_ch
    keys = [b.get("key") for b in
            (B._fx_role(c, e0).get("named_buffs") or [])]
    assert "スプリングショット" in keys, keys
    print("C3 OK：craft 命中 → 敌方获得スプリングショット")

    # ---- C4：到期 ------------------------------------------------------
    c.pushes[:] = []
    B._named_buff_tick(c, e0)
    B._named_buff_tick(c, e0)
    assert sid_ss in _push_ids(c, 514), _push_ids(c, 514)
    assert (uid_e, sid_ss) not in c.state["named_icon_status"]
    assert not any(b.get("key") == "スプリングショット"
                   for b in (B._fx_role(c, e0).get("named_buffs") or []))
    print("C4 OK：到期 → 514 + 账本清理")

    # ---- C5：CP 取得无效 ----------------------------------------------
    B._named_buff_grant_to(c, e0, "スプリングショット・改",
                           src_skill=1298161, turns=2)
    B._cp_add(c, e0, -100)
    c.state["cp"][e0] = 50
    before = B._cp_get(c, e0)
    B._cp_add(c, e0, 10)
    assert B._cp_get(c, e0) == before, (before, B._cp_get(c, e0))
    B._cp_add(c, e0, -20)
    assert B._cp_get(c, e0) == 30, B._cp_get(c, e0)
    print("C5 OK：CP獲得無効（+10 无效，扣减有效）")

    # ---- C6：行动结束 CP-40 -------------------------------------------
    # 清掉 C5 留下的スプリングショット・改（它也有 action_end_cp -20），
    # 本项只测執念的 -40。
    B._fx_mut(c, e0)["named_buffs"] = []
    B._named_buff_grant_to(c, e0, "執念", src_skill=166091, turns=4)
    c.state["cp"][e0] = 100
    B._status_tick(c, e0)
    assert B._cp_get(c, e0) == 60, B._cp_get(c, e0)
    print("C6 OK：執念 行动结束 CP 100 → 60")

    # ---- C7：行動不能 --------------------------------------------------
    B._named_buff_grant_to(c, e0, "撃鉄", src_skill=1340191, turns=2)
    blk = B._action_block_status(c, e0)
    assert blk and int(blk[0]) == 1040, blk
    nb = B._named_buff_agg(c, e0)
    assert nb.get("force_crit_taken") is True
    print("C7 OK：撃鉄 → 行動不能 + 被伤必暴击")

    # ---- C8：クラフト/アーツ使用不可 ----------------------------------
    B._named_buff_grant_to(c, e0, "サマーバケーション",
                           src_skill=165359, turns=2)
    nb = B._named_buff_agg(c, e0)
    assert nb.get("block_craft") and nb.get("block_arts"), nb
    assert float(nb["attr_pct"].get(10, 0)) == -25
    print("C8 OK：サマーバケーション → 封クラフト/アーツ、SPD-25")

    # ---- C9：行动结束敌全体 断気 --------------------------------------
    B._passive_skill_ids = lambda conn, r: [125561]
    c2 = SA._setup(201)
    SA._inject(c2)
    efo2 = B.enemy_first_order(c2)
    c2.state["mob_hp"] = [100000.0, 100000.0]
    c2.state["mob_hp_extra"] = []
    B._command_named_signal(c2, 0, 0, event="action_end", owner_only=True)
    nb2 = B._named_buff_agg(c2, efo2)
    assert float(nb2["attr_flat"].get(10, 0)) == -40, nb2
    assert float(nb2["attr_flat"].get(12, 0)) == -40, nb2
    assert float(nb2["crit_extra_taken"]) == -300, nb2
    print("C9 OK：断気 → 敌 SPD/DEX -40、会心伤害 -300")

    # ---- C10：ブラックハロウィン 自身 arts buff ------------------------
    B._passive_skill_ids = lambda conn, r: [1206191]
    c3 = SA._setup(201)
    SA._inject(c3)
    _, sc = B._ep_data()
    arts_id = next(int(k) for k, v in sc.items()
                   if int(v.get("expend") or 0) == 2)
    ent = NB["ブラックハロウィン"]
    old_ch = ent["chance"]
    ent["chance"] = 100
    try:
        B._command_named_signal(c3, 0, arts_id, hit_orders=[])
    finally:
        ent["chance"] = old_ch
    nb3 = B._named_buff_agg(c3, 0)
    assert float(nb3["dmg_reduce_ignore_arts"]) == 150, nb3
    assert float(nb3["attr_pct"].get(26, 0)) == -50, nb3
    print("C10 OK：ブラックハロウィン → アーツ无视减伤 150%、被伤 -50%")

    # ---- C11：被ダメージ必暴击（伤害路径） ----------------------------
    B._passive_skill_ids = lambda conn, r: []
    c4 = SA._setup(201)
    SA._inject(c4)
    e4 = B.enemy_first_order(c4)
    B._named_buff_grant_to(c4, e4, "撃鉄", src_skill=1340191, turns=2)
    old_rnd = B.PLAYER_DMG_RANDOM
    B.PLAYER_DMG_RANDOM = 0.0
    try:
        d, crit, _ = B.player_damage(c4, 0, craft_id, e4)
    finally:
        B.PLAYER_DMG_RANDOM = old_rnd
    assert d >= 1 and crit is True, (d, crit)
    print("C11 OK：撃鉄目标被击中必定暴击（crit=True）")

    # ---- C12：伤害实际变高 --------------------------------------------
    c5 = SA._setup(201)
    SA._inject(c5)
    e5 = B.enemy_first_order(c5)
    B.PLAYER_DMG_RANDOM = 0.0
    try:
        d1, _, _ = B.player_damage(c5, 0, craft_id, e5)
        B._named_buff_grant_to(c5, e5, "スプリングショット",
                               src_skill=129953, turns=2)
        d2, _, _ = B.player_damage(c5, 0, craft_id, e5)
    finally:
        B.PLAYER_DMG_RANDOM = old_rnd
    assert d2 > d1, (d1, d2)
    print("C12 OK：スプリングショット 后伤害 %d → %d" % (d1, d2))

    # ---- C13：队伍必暴击 ----------------------------------------------
    B._passive_skill_ids = lambda conn, r: [1298161]
    c6 = SA._setup(201)
    SA._inject(c6)
    c6.state.pop("_cmd_party_flags", None)
    flags = B._command_party_flags(c6)
    assert flags.get("force_crit") is True, flags
    print("C13 OK：スプリングショット・改 → 队伍確定クリティカル")

    # ---- C14：煽動 CP 消耗 +30 ---------------------------------------
    B._passive_skill_ids = lambda conn, r: [142331]
    c7 = SA._setup(201)
    SA._inject(c7)
    e7 = B.enemy_first_order(c7)
    base = B._enemy_craft_cost(craft_id, 100, None, None)
    B._named_buff_grant_to(c7, e7, "煽動", src_skill=142331, turns=4)
    raised = B._enemy_craft_cost(craft_id, 100, c7, e7)
    assert raised == base + 30, (base, raised)
    print("C14 OK：煽動 → 敌方战技 CP 消耗 %d → %d" % (base, raised))

    # ---- C15：on_player_attack 实际接线 -------------------------------
    B._passive_skill_ids = lambda conn, r: [129953]
    c8 = SA._setup(201)
    SA._inject(c8)
    e8 = B.enemy_first_order(c8)
    calls = []
    orig_sig = B._command_named_signal

    def _fake_sig(conn, caster, skill, hit_orders=None,
                  guard_orders=None, event=None, owner_only=False):
        calls.append((caster, int(skill), list(hit_orders or []),
                      list(guard_orders or []), event, owner_only))

    B._command_named_signal = _fake_sig
    try:
        B.on_player_attack(c8, [
            json.dumps([1]), json.dumps([e8 + 1]),
            json.dumps(craft_id), json.dumps({"x": 0, "y": 0})])
    finally:
        B._command_named_signal = orig_sig
    assert calls, "on_player_attack 未调用 Command 结算"
    _caster, _skill, _hits, _guards, _ev, _own = calls[0]
    assert int(_caster) == 0 and int(_skill) == craft_id, calls[0]
    assert e8 in _hits or e8 in _guards, calls[0]
    print("C15 OK：on_player_attack → _command_named_signal 接线正常")
finally:
    B._passive_skill_ids = orig_sids

print("ALL OK（command buffs）")
