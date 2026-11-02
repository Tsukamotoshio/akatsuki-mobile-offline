# -*- coding: utf-8 -*-
"""2026-11-01 用户第 6 条：核心回路战斗经验按实例 uid 记账。

X1 抽卡首只/複製体（role-local-<rid>#<serial>）装备的核心回路能涨 XP
X2 结果面板 exps 的第二项（主石英）取到同一个 uid 的增量
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B  # noqa: E402
import handlers as H  # noqa: E402
import items as IT  # noqa: E402


class FakeConn:
    def __init__(self):
        self.state = {
            "role_uid_override": {"201": "role-local-201#77"},
            "orbments": {
                "role-local-201#77": {"master_iid": 91002, "master_sid": 5},
            },
        }
        self.pushes = []

    def push(self, *a, **k):
        self.pushes.append((a, k))


c = FakeConn()
calls = []
_orig = (H._quartz_upgrade_info, IT.get_attr_xp, IT.set_attr_xp,
         B.player_starter_roles, B.bench_roles)
H._quartz_upgrade_info = lambda iid: {"type": 1, "xp_cap": 250}
IT.get_attr_xp = lambda conn, iid, sid=None: 10
IT.set_attr_xp = lambda conn, iid, xp, slot=None: calls.append(
    (int(iid), int(xp), slot))
B.player_starter_roles = lambda conn=None: [201]
B.bench_roles = lambda conn=None: []
try:
    out = H.award_battle_master_xp(c, gain=30)
finally:
    (H._quartz_upgrade_info, IT.get_attr_xp, IT.set_attr_xp,
     B.player_starter_roles, B.bench_roles) = _orig

assert out == {"role-local-201#77": (10, 40)}, out
assert calls == [(91002, 40, 5)], calls
print("X1 OK：实例 uid 的核心回路 XP 10 -> 40", out)

# X2：rewards 里的查找逻辑（直接验证 key 生成）
import player_data as PD  # noqa: E402
assert PD.base_uid_of(c, 201) == "role-local-201#77"
print("X2 OK：结果面板用同一实例 uid 查找石英经验")

print("ALL OK")
