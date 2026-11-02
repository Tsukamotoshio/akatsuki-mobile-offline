# -*- coding: utf-8 -*-
"""wa183：被动/指挥技数值审计回归。

覆盖本次修掉的服务器实现问题：
  1. StatusCase 538/539（Increase/DecreaseCritical）要算会心率；
  2. 负向属性（ATS-25%）对应 Decrease case（521）；
  3. EP 消耗率（消費EP-20%）不是最大 EP，走 680-693/1060-1061；
  4. 「次の効果…を付与」后紧跟的列表是授予状态，不是常驻效果；
  5. context=2 也可能是战斗开始时授予的限时 buff（不能一律排除）；
  6. 1058 次数在 eventCounterCap=0 时用 params[0]（1202151→3 次）。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B  # noqa: E402
import passive_numeric_audit as P  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None


def _kinds(parsed, kind):
    return [p for p in parsed if p["kind"] == kind]


# --- 1. 538 会计入会心率 ------------------------------------------------
parsed, _ = P.parse_text("1.クリティカル率+5%")
assert _kinds(parsed, "crit_rate"), parsed
assert not P._static_check(parsed, [(8435, [0, 2, 5])]), \
    P._static_check(parsed, [(8435, [0, 2, 5])])
print("P1 538 会心率静态匹配 OK")

# --- 2. 负向属性对应 Decrease case --------------------------------------
parsed, _ = P.parse_text("2.STR/ATS-25%")
ats = [p for p in parsed if p["kind"] == "attr" and p["attr"] == 8]
assert ats and ats[0]["sign"] == -1, parsed
assert not P._static_check(parsed, [(9612, [1, 2, 25])]), \
    "ATS-25% 应匹配 case 521"
print("P2 负向属性 case+1 OK")

# --- 3. 消費EP 走 EP 消耗率 case ----------------------------------------
parsed, _ = P.parse_text("1.時属性魔法の消費EP-20%")
ep = _kinds(parsed, "ep_cost")
assert ep and ep[0]["neg"] == 689 and ep[0]["value"] == 20, parsed
assert not P._static_check(parsed, [(8020, [0, 2, 20])]), \
    P._static_check(parsed, [(8020, [0, 2, 20])])
assert P._static_check(parsed, [(8008, [0, 2, 20])]), \
    "不应把 534 命中率当成 EP 消耗"
print("P3 EP 消耗率 case 689 OK")

# --- 4. 「次の効果」列表是授予状态，不是常驻 ----------------------------
text = P._text_of(123121)
parsed, _ = P.parse_text(text)
uncond_crit30 = [p for p in parsed
                 if p["kind"] == "crit_rate" and not p["cond"]
                 and p["value"] == 30]
assert not uncond_crit30, uncond_crit30
granted = [p for p in parsed
           if p["kind"] == "crit_rate" and p["cond"] == "効果付与"
           and p["value"] == 30]
assert granted, parsed
print("P4 授予状态列表按条件处理 OK")

# --- 5. 战斗开始时授予的限时 buff 要入场 --------------------------------
# 120177 黒の闘気・EX：基础暴伤 +100% + 闘気Ⅱ/Ⅲ 各 +200%
# （item 1：戦闘開始時「闘気Ⅰ/Ⅱ/Ⅲ」を獲得）
c, _ = P._setup(201)
P._inject(c, 201, 120177)
fx = B._fx_role(c, 0) or {}
# wa226：味方全体の case1080 记在 aura（持有者自己也算 aura）
_pt = B._fx_party_at(c, 0) or {}
assert int((fx.get("crit_extra") or 0)
           + (_pt.get("crit_extra") or 0)) == 500, (fx, _pt)
print("P5 120177 暴伤 = 500（100+200+200）OK")

# 1238271 クロノスガーデン・SP：自身 -20% + 仔猫の領域 -100%
c, _ = P._setup(2405)
P._inject(c, 2405, 1238271)
_flat, pct = B._attr_mods(c, 0)
assert int(pct.get(45) or 0) == -120, pct
print("P6 1238271 EP 消耗 = -120%（含仔猫领域）OK")

# --- 6. 1058 次数：eventCounterCap=0 时用 params[0] ---------------------
c, _ = P._setup(302)
P._inject(c, 302, 1202151)
fx = B._fx_role(c, 0) or {}
assert int(fx.get("survive_cap") or 0) == 3, fx
print("P7 1202151 戦闘不能回避 = 3 次 OK")

# 120180 仍从 eventCounterCap 取 3 次
c, _ = P._setup(201)
P._inject(c, 201, 120180)
fx = B._fx_role(c, 0) or {}
assert int(fx.get("survive_cap") or 0) == 3, fx
print("P8 120180 戦闘不能回避 = 3 次 OK")

print("ALL OK（wa183）")
