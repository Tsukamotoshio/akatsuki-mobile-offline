# -*- coding: utf-8 -*-
"""2026-10-27 用户第 1 条：火曜BOSS 24611「魔塊烈風」是攻击型战技。

旧 profile 把 24611 放在 arts + self_arts 当フォルテ（自强化）用；
现在必须是 crafts，arts 只剩 24612，且没有 self_arts 条目。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B        # noqa: E402
import world_boss as WB   # noqa: E402

p = WB.PROFILES[990302]
assert 24611 in p["crafts"], p["crafts"]
assert 24611 not in p["arts"], p["arts"]
assert not (p.get("self_arts") or {}), p.get("self_arts")
assert p["arts"] == [24612], p["arts"]
print("F1 OK：990302 crafts=%s arts=%s self_arts=%s"
      % (p["crafts"], p["arts"], p.get("self_arts")))

# 24611 在战斗元数据里必须是伤害技（power>0 / formulaType!=1）
meta = B._battle_meta().get("24611") or []
assert meta and float(meta[0] or 0) > 0, meta
assert len(meta) < 3 or int(meta[2] or 0) != 1, meta
print("F2 OK：24611 battle_meta=%s（伤害技，非回复/辅助）" % (meta,))

print("ALL OK — 火曜BOSS 魔塊烈風 = 攻击型战技")
