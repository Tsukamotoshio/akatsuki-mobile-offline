# -*- coding: utf-8 -*-
"""PR #23 复审：equip_test_master_quartz 只能拿 a==1 的独立实例。

旧实现取 a>0，会把 a>1 的堆叠标成 master_sid，制造
“已装备回路 amount>1”；本测确认从堆叠拆 1 个到新槽。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import items as IT          # noqa: E402
import player_data as PD    # noqa: E402
import quests as Q          # noqa: E402

Q.persist = lambda conn: None


class C:
    def __init__(self, state):
        self.state = state
        self.addr = "mq-test"
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


c = C({
    "items": {"92016": {"a": 3, "slot": 100, "bp": 8, "loc": 3}},
    "orbments": {"role-local-201": {"master_iid": 91002,
                                    "master_sid": 50}},
})
mi, ms = PD.equip_test_master_quartz(c, 201)
assert mi == 92016, (mi, ms)
assert ms and ms != 100, (mi, ms)
recs = dict(IT._recs(c, 92016))
assert int(recs["92016"]["a"]) == 2, recs
new = next((r for k, r in recs.items() if int(r.get("slot") or 0) == ms),
           None)
assert new is not None and int(new.get("a") or 0) == 1, recs
assert int(c.state["orbments"]["role-local-201"]["master_iid"]) == 92016
assert int(c.state["orbments"]["role-local-201"]["master_sid"]) == ms
print("OK：a=3 堆叠拆出 1 个独立实例，master_sid 指向 a=1 的新槽")
print("ALL OK")
