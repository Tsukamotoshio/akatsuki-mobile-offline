# -*- coding: utf-8 -*-
"""K1-K3：怪盗 デンジャラストリック（case772）味方全体魔免。

2026-11-01 用户第 6 条：「怪盗的被动魔免盾有点问题，队伍里4个人只有2个人
生效」→ 数值层按 type3 + 文本「味方全体」复制给全队，各自独立回数。

K1 fx：全队 4 人 magic_null_cap/left=3（status 8038 eventCounterCap=3）
K2 图标：passive_inject 给 4 人挂同一 status
K3 实战：每个 Order 受到魔法伤害都被无效（各扣自己的次数）
"""
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import battle as B  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None

ROSTER = [4501, 2505, 302, 62006]
_SID = 128091
_orig = B._passive_skill_ids


def _fake_sids(conn, rid):
    lst = list(_orig(conn, rid))
    if int(rid) == 4501 and _SID not in lst:
        lst.append(_SID)
    return lst


B._passive_skill_ids = _fake_sids


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make():
    c = FakeConn({"deploy": list(ROSTER)})
    spec = {"roles": [100128], "uids": ["t-100128"], "group": 1, "lv": 1,
            "spds": [16.0], "hps": [50000.0], "atk": [9301],
            "atk_list": [9301]}
    B.run_auto_battle(c, spec)
    n = max(4, (max(B.PLAYER_ORDERS) + 1) if B.PLAYER_ORDERS else 1)
    c.state["role_hp"] = [5000] * n
    c.state["role_hp_max"] = [5000] * n
    return c


c = make()
fx = c.state.get("passive_fx") or {}
roles = fx.get("roles") or {}
n_pl = len(B.player_starter_roles(c))
ok = 0
for o in range(n_pl):
    p = roles.get(str(o)) or {}
    if int(p.get("magic_null_cap") or 0) == 3 \
            and int(p.get("magic_null_left") or 0) == 3:
        ok += 1
print("K1 roles=%d magic_null=%d" % (n_pl, ok))
assert ok == n_pl, (ok, n_pl, roles)

# K2 图标：战斗开始 513 把 status 8038 挂到全队每个 uid
_uids = set()
for p in c.pushes:
    for group in (p[3] or []):
        for s in (group if isinstance(group, list) else [group]):
            if "8038" not in str(s):
                continue
            try:
                body = json.loads(s)
            except Exception:
                continue
            if body.get("uid"):
                _uids.add(str(body.get("uid")))
n_icon = len(_uids)
print("K2 icon uids=%d/%d %s" % (n_icon, n_pl, sorted(_uids)))
assert n_icon == n_pl, sorted(_uids)

# K3 每人都被魔免（各扣 1 次）
for o in range(n_pl):
    _rh_n = max(n_pl, (max(B.PLAYER_ORDERS) + 1) if B.PLAYER_ORDERS else 1)
    c.state["role_hp"] = [5000] * _rh_n
    _p0 = (c.state["passive_fx"]["roles"].get(str(o)) or {})
    print("K3 pre o=%d left=%s turns=%s add=%s" % (
        o, _p0.get("magic_null_left"), _p0.get("magic_null_turns"),
        _p0.get("magic_null_add")))
    d, _s = B._apply_player_damage(c, o, 999, magic=True)
    assert d == 0, (o, d, _p0)
    p = (c.state["passive_fx"]["roles"].get(str(o)) or {})
    assert int(p.get("magic_null_left") or 0) == 2, (o, p)
print("K3 全队魔免各自递减 OK")
print("ALL OK")
