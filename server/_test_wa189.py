# -*- coding: utf-8 -*-
"""wa189：说明文本可确定效果①——報復（反击会心）。

12278/123241/123242/123243 的说明文本：
  「カウンター発動時のクリティカル率+5/10/15%」
add 数据里只有 case1 marker，没有 538/678，因此按文本规则实现：
  - 注入时记录 fx["counter_crit"]；
  - 只在反击伤害计算时临时加到 fx.crit，普通攻击/观察面板不变。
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

# 文本表
tbl = B._passive_text_effects()
for sid, val in (("12278", 5), ("123241", 5),
                 ("123242", 10), ("123243", 15)):
    assert int(tbl.get(sid, {}).get("counter_crit") or 0) == val, (sid, tbl)
print("T1 OK：4 条報復文本 → counter_crit 5/5/10/15")

# 注入 123243（報復Ⅲ）
orig = B._passive_skill_ids
B._passive_skill_ids = lambda conn, r: [123243] if int(r) == 201 else []
try:
    c = SA._setup(201)
    SA._inject(c)
finally:
    B._passive_skill_ids = orig
fx = B._fx_role(c, 0)
assert int(fx.get("counter_crit") or 0) == 15, fx
base_crit = float(fx.get("crit") or 0)
print("T2 OK：123243 注入 → counter_crit=15，普通会心不增加")

# 反击时临时 +15，调用后还原
seen = {}
orig_pd = B.player_damage


def _fake(conn, caster, skill, target):
    _f = B._fx_role(conn, int(caster))
    seen["crit"] = float(_f.get("crit") or 0)
    seen["ce"] = float(_f.get("crit_extra") or 0)
    return 100, False, 0


B.player_damage = _fake
try:
    efo = B.enemy_first_order(c)
    d, crit, elem = B._counter_player_damage(c, 0, efo, 12345)
finally:
    B.player_damage = orig_pd
assert d == 100 and not crit
assert int(seen["crit"]) == int(base_crit) + 15, (base_crit, seen)
assert float(fx.get("crit") or 0) == base_crit, fx
print("T3 OK：反击伤害计算临时会心 %d → %d，结束后还原"
      % (int(base_crit), int(seen["crit"])))

print("ALL OK（wa189）")
