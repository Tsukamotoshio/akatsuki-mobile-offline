# -*- coding: utf-8 -*-
"""PR #23 复审回归：具名 buff 的行动结束 CP 一次行动只结算一次。

旧实现把 `_named_buff_agg(...).action_end_cp` 放在
`for sid in _passive_skill_ids(...)` 循环里；角色有 4 个被动时，
「風の導き」的 +30 会被加 4 次。本测用 4 个假被动 id + 一个具名 buff
直接调 `_passive_text_action_end`，断言 CP 只 +30、224 只推 1 条。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.addr = "test-named-cp"
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


c = FakeConn({
    "role_hp": [1000],
    "role_hp_max": [1000],
    "cp": {0: 100},
    "passive_fx": {
        "roles": {
            "0": {
                "named_buffs": [
                    {"key": "風の導き",
                     "effects": {"action_end_cp": 30}}
                ]
            }
        }
    },
    "passive_status_params": {},
    "pstatus": {},
})

_adds = []
_cur = [100]

_orig = {
    "player_starter_roles": B.player_starter_roles,
    "order_role": B.order_role,
    "_passive_skill_ids": B._passive_skill_ids,
    "_passive_text_effects": B._passive_text_effects,
    "_fx_role": B._fx_role,
    "_fx_party_at": B._fx_party_at,
    "_named_buff_trigger": B._named_buff_trigger,
    "_command_named_signal": B._command_named_signal,
    "_cp_get": B._cp_get,
    "_cp_add": B._cp_add,
    "_status_log": B._status_log,
}

try:
    B.player_starter_roles = lambda conn: [201]
    B.order_role = lambda conn, order: 201
    # 4 个被动 id：旧实现会把具名 buff 的 CP 结算 4 次。
    B._passive_skill_ids = lambda conn, rid: [111, 222, 333, 444]
    B._passive_text_effects = lambda: {}
    B._fx_role = lambda conn, order: (
        (conn.state.get("passive_fx") or {}).get("roles") or {}).get("0") or {}
    B._fx_party_at = lambda conn, order: {}
    B._named_buff_trigger = lambda *a, **kw: None
    B._command_named_signal = lambda *a, **kw: None
    B._cp_get = lambda conn, order: _cur[0]

    def _cp_add(conn, order, n, **kw):
        n = int(n)
        _adds.append(n)
        _cur[0] = max(0, _cur[0] + n)
        return _cur[0]

    B._cp_add = _cp_add
    B._status_log = lambda *a, **kw: None

    B._passive_text_action_end(c, 0)
finally:
    for k, v in _orig.items():
        setattr(B, k, v)

assert _adds == [30], ("具名 buff CP 应只结算一次", _adds)
assert _cur[0] == 130, _cur
_p224 = [p for p in c.pushes if p[1] and p[1][0] and p[1][0][0] == 224]
assert len(_p224) == 1, ("224 应只推 1 条", _p224)
print("OK：4 个被动 + 具名 buff action_end_cp 30 → CP 100→130，224×1")
print("ALL OK")
