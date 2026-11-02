# -*- coding: utf-8 -*-
"""范围普攻在自动战斗里按面积展开（2026-11-01 用户第 6 条）。

提欧普攻 8058 的 skill_target.area=2（Circle0）；旧实现：
  1) 自动/半自动普攻强制只选 1 个目标；
  2) _pick_area 把 area 1/2 都当单体。
两处都修：Circle0 半径 1；自动战斗 area!=1 时按锚点展开。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import battle as B  # noqa: E402

FAIL = []


def chk(ok, msg):
    print(("PASS " if ok else "FAIL ") + msg)
    if not ok:
        FAIL.append(msg)


class C:
    def __init__(self):
        self.state = {}
        self.addr = ("test", 0)

    def push(self, *a, **k):
        pass


c = C()
chk(int(B._skill_target_info(8058).get("area") or 0) == 2,
    "A1 提欧普攻 8058 area=2（Circle0）")
chk(B._area_radius(2) == 2, "A2 Circle0 半径 2（客户端 Size，实际 %s）"
    % B._area_radius(2))
chk(B._area_radius(1) == 0 and B._area_radius(3) == 3,
    "A3 Single=0 / Circle1=3（客户端 Size）")

pos = {8: (0, 0), 9: (1, 0), 10: (3, 0)}
orig = B._order_battle_pos
try:
    B._order_battle_pos = lambda conn, o: pos[int(o)]
    got2 = B._pick_area(c, [8, 9, 10], (0, 0), 2)
    chk(sorted(got2) == [8, 9], "A4 area=2 命中半径 1 内 2 个（%r）" % (got2,))
    got1 = B._pick_area(c, [8, 9, 10], (0, 0), 1)
    chk(got1 == [8], "A5 area=1 仍只命中最近 1 个（%r）" % (got1,))
finally:
    B._order_battle_pos = orig

# ---- A6 客户端同款 Circle0 欧几里得范围 --------------------------------
pos2 = {8: (0, 0), 9: (2, 0), 10: (1, 2), 11: (2, 2), 12: (3, 0)}
orig2 = B._order_battle_pos
try:
    B._order_battle_pos = lambda conn, o: pos2[int(o)]
    got = B._pick_area(c, [8, 9, 10, 11, 12], (0, 0), 2)
    chk(sorted(got) == [8, 9, 10],
        "A6 Circle0 欧几里得半径 2.5：含 (2,0)/(1,2)，不含 (2,2)/(3,0)（%r）"
        % (got,))
finally:
    B._order_battle_pos = orig2

# ---- A7 射程判定用欧几里得（缇欧 RNG=3） ------------------------------
chk(B._in_attack_range((0, 0), (2, 2), 3) is True,
    "A7 斜角 (2,2) 距离 2.83 <= 3 → 在射程内")
chk(B._in_attack_range((0, 0), (3, 0), 3) is True,
    "A7 (3,0) 距离 3 <= 3 → 在射程内")
chk(B._in_attack_range((0, 0), (3, 3), 3) is False,
    "A7 (3,3) 距离 4.24 > 3 → 超射程")
chk(B._in_attack_range((0, 0), (2, 2), 2.7) is False,
    "A7 斜角 (2,2) 距离 2.83 > 2.7 → 超射程")

# ---- A8 缇欧普攻 8058 数据核对 ---------------------------------------
chk(int(B._skill_target_info(8058).get("area") or 0) == 2,
    "A8 8058 area=2 Circle0")
_rng = B._skill_range_table().get("8058") or []
chk(len(_rng) > 3 and int(_rng[3] or 0) == 1,
    "A8 8058 _plusRoleRng=1（有效射程 = 0 + 角色 RNG）")

# ---- A9 媞妲普攻 8026：与缇欧同型（Circle0 / _rng 0 + RNG） -----------
chk(int(B._skill_target_info(8026).get("area") or 0) == 2,
    "A9 8026 area=2 Circle0（媞妲）")
_rng_t = B._skill_range_table().get("8026") or []
chk(len(_rng_t) > 3 and int(_rng_t[3] or 0) == 1,
    "A9 8026 _plusRoleRng=1（有效射程 = 0 + 媞妲 RNG=5）")
_ti26 = B._skill_target_info(8026)
_ti58 = B._skill_target_info(8058)
chk(all(_ti26[k] == _ti58[k]
        for k in ("select", "cast", "area", "smaps", "group")),
    "A9 8026 target flags/area 与 8058 完全一致")

print("ALL OK" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
