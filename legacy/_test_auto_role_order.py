# -*- coding: utf-8 -*-
"""自动战斗 Order→role 映射（2026-11-02 媞妲实报）。

自动普攻/战技/S技/アーツ以前都直接 `player_starter_roles(conn)[order]`：
替补或助っ人换上场后 order 越界，普攻回退到第一个先发的 CommonAtk，
用别人的射程/范围走位（媞妲 8026 被当成近战）。改走 order_role 后，
出手者始终使用自己的招式。

T1 先发映射不变
T2 替补 Tita（order 4）取到 1606 / CommonAtk 8026
T3 助っ人 order 也能取到自己的战技池（不再空/IndexError）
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
        self.addr = ("test", 0)
        self.state = {
            "deploy": [4808, 4505, 1106, 6606],
            "team_sub": [1606],
            "roles_owned": [4808, 4505, 1106, 6606, 1606],
            "dungeon_instance": {"id": 1},
            "dungeon_team_order": {"starters": [4808, 4505, 1106, 6606],
                                   "subs": [1606],
                                   "helper_in_team": True},
            "cp": {4: 50},
        }

    def push(self, *a, **k):
        pass


c = C()

# T1/T2：本场映射（battle_order_roles）由先发 + 替补组成
roles = B.battle_order_roles(c)
chk(len(roles) >= 5
    and int(roles[4]) == 1606,
    "T1 battle_order_roles[4] = 媞妲 1606（实际 %r）" % (roles,))
chk(B.order_role(c, 4) == 1606,
    "T2 order_role(4) = 1606")
chk(B._auto_role_for_order(c, 4) == 1606,
    "T2 _auto_role_for_order(4) = 1606（不再回退到先发）")
chk(B._auto_role_for_order(c, 0) == 4808,
    "T2 先发 order0 仍是缇欧 4808")

# T2b：角色对应的 CommonAtk 必须是媞妲自己的 8026，而不是先发缇欧的 8058
rid = B._auto_role_for_order(c, 4)
atk = int((B.role_battle_info().get(str(rid)) or {}).get("atk") or 0)
chk(atk == 8026, "T2b order4 的 CommonAtk = 8026（实际 %s）" % atk)
chk(B._auto_role_for_order(c, 0) != 0
    and int((B.role_battle_info().get(
        str(B._auto_role_for_order(c, 0))) or {}).get("atk") or 0) == 8058,
    "T2b order0 的 CommonAtk = 8058")

# T3：戦技/アーツ池用同一映射，替补也有自己的池，不 IndexError
orig_valid = B._valid_craft_ids
try:
    B._valid_craft_ids = lambda conn, r: {122211, 122231, 122251}
    crafts = B._auto_usable_crafts(c, 4)
    chk(122211 in crafts,
        "T3 替补媞妲自动战技池可用（%r）" % (crafts,))
finally:
    B._valid_craft_ids = orig_valid

try:
    arts = B._auto_usable_arts(c, 4)
    chk(isinstance(arts, list), "T3 替补魔法池调用不抛 IndexError（%r）" % (arts,))
except IndexError:
    chk(False, "T3 替补魔法池调用 IndexError")

print("ALL OK" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
