# -*- coding: utf-8 -*-
"""wa193：文本被动第五批——行动结束具名护盾。

文本族（add 里没有 event23 盾）：
  161110/161111 行動終了時「アリスシールド」2回/3ターン
  161137-9     30/50/100%「ブロッサムシールド」2回/3ターン
  161166-8     30/50/100%「ステラシールド」2回/3ターン
  1610181-3    30/50/100%「トゥインクルシールド」2回/3ターン
  1610261-3    30/50/100%「トゥインクルシールド・改」2回/3ターン
  1286201-3    25/50/100%「フォースシールド」1回/1-3ターン

承载：fx["shields"] 追加 case 769（全伤害无效），add=0 无图标；
持有者行动结束回卷 turns，到期 left=0。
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

tbl = B._passive_text_effects()


def _sh(sid):
    return (tbl.get(str(sid)) or {}).get("action_end_shield") or {}


# ---- T1：解析 -----------------------------------------------------------
assert _sh(161110) == {"name": "アリスシールド", "uses": 2, "turns": 3,
                       "chance": 100, "target": "self"}, _sh(161110)
assert _sh(161137)["chance"] == 30 and _sh(161137)["uses"] == 2
assert _sh(161138)["chance"] == 50 and _sh(161139)["chance"] == 100
assert _sh(161166)["name"] == "ステラシールド"
assert _sh(1610181)["name"] == "トゥインクルシールド"
assert _sh(1610263)["name"] == "トゥインクルシールド・改"
assert _sh(1286201) == {"name": "フォースシールド", "uses": 1, "turns": 1,
                        "chance": 25, "target": "self"}, _sh(1286201)
# add 里已有 event23 盾的技能不再生成文本条
assert not _sh(142511) and not _sh(161271), (_sh(142511), _sh(161271))
print("T1 OK：action_end_shield 解析与 768-773 过滤")

# ---- 公共 ---------------------------------------------------------------
_orig_sids = B._passive_skill_ids


def _new_with(sid):
    B._passive_skill_ids = (
        lambda conn, r: [int(sid)] if int(r) == 201 else [])
    c = SA._setup(201)
    SA._inject(c)
    return c


_orig_random = random.random
_cycle = {"v": 0.0}
random.random = lambda: _cycle["v"]

try:
    # ---- T2：161110 亚里斯盾 2回/3回合，挡两次伤害 ---------------------
    c = _new_with(161110)
    c.state["role_hp"] = [100]
    c.state["role_hp_max"] = [100]
    _cycle["v"] = 0.0
    B._passive_text_action_end(c, 0)
    shs = B._fx_role(c, 0).get("shields") or []
    sh = next(x for x in shs if x.get("text") == "アリスシールド")
    assert int(sh["left"]) == 2 and int(sh["turns"]) == 3, sh
    assert int(sh["case"]) == 769 and int(sh["add"]) == 0, sh
    # 第一次、第二次挡下，第三次没有盾
    assert B._passive_shield_take(c, 0) is True
    assert int(sh["left"]) == 1
    assert B._passive_shield_take(c, 0) is True
    assert int(sh["left"]) == 0
    assert B._passive_shield_take(c, 0) is False
    print("T2 OK：アリスシールド 2 回全伤害无效")

    # ---- T3：护盾挡伤害（HP 不变） -------------------------------------
    c = _new_with(161110)
    c.state["role_hp"] = [100]
    c.state["role_hp_max"] = [100]
    B._grant_text_shield(c, 0, 2, 3, "アリスシールド")
    dealt, procd = B._apply_player_damage(c, 0, 50)
    assert dealt == 0 and procd is False, (dealt, procd)
    assert int(c.state["role_hp"][0]) == 100, c.state["role_hp"]
    print("T3 OK：文本护盾在 _apply_player_damage 里挡下伤害")

    # ---- T4：30% 概率 ---------------------------------------------------
    c = _new_with(161137)
    c.state["role_hp"] = [100]
    c.state["role_hp_max"] = [100]
    _cycle["v"] = 0.9         # 90 >= 30 → 不发动
    B._passive_text_action_end(c, 0)
    assert not [x for x in (B._fx_role(c, 0).get("shields") or [])
                if x.get("text") == "ブロッサムシールド"]
    _cycle["v"] = 0.0
    B._passive_text_action_end(c, 0)
    assert [x for x in (B._fx_role(c, 0).get("shields") or [])
            if x.get("text") == "ブロッサムシールド"]
    print("T4 OK：161137 30% 概率未命中/命中")

    # ---- T5：同名护盾刷新，不叠加条目 -----------------------------------
    c = _new_with(161110)
    c.state["role_hp"] = [100]
    c.state["role_hp_max"] = [100]
    B._grant_text_shield(c, 0, 2, 3, "アリスシールド")
    B._grant_text_shield(c, 0, 2, 3, "アリスシールド")
    n = sum(1 for x in (B._fx_role(c, 0).get("shields") or [])
            if x.get("text") == "アリスシールド")
    assert n == 1, n
    print("T5 OK：同名护盾刷新为 1 条")

    # ---- T6：回合回卷到期 -----------------------------------------------
    c = _new_with(161110)
    c.state["role_hp"] = [100]
    c.state["role_hp_max"] = [100]
    B._grant_text_shield(c, 0, 2, 3, "アリスシールド")
    sh = next(x for x in (B._fx_role(c, 0).get("shields") or [])
              if x.get("text") == "アリスシールド")
    B._text_shield_tick(c, 0)
    assert int(sh["turns"]) == 2 and int(sh["left"]) == 2, sh
    B._text_shield_tick(c, 0)
    B._text_shield_tick(c, 0)
    assert int(sh["left"]) == 0 and int(sh["turns"]) == 0, sh
    print("T6 OK：文本护盾 3 回合后到期")
finally:
    random.random = _orig_random
    B._passive_skill_ids = _orig_sids

print("ALL OK（wa193）")
