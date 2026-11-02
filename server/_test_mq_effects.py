# -*- coding: utf-8 -*-
"""核心回路「戦闘開始時 ATTR+X%」通用驱动自测（2026-10-18）。

背景：quartz 文本没有 skill/status 连线（扫描 0 命中），但 build_mq_effects
把 106 个核心回路的文本解析成 mq_effects.json。battle.passive_inject 现在
按 start+stat 组件自动挂 status：
  STR→1(case516) / DEF→516(case518) / ATS→2027(case520) /
  ADF→520(case522) / SPD→522(case524)
覆盖：
  MQ1 91002 フォース（quartz 1102）→ STR+15%/2回合
  MQ2 91011 シュバリエ（quartz 1121）→ STR・ATS+5%/1回合
  MQ3 91501（quartz 2101）→ SPD+7%/1回合
  MQ4 90507 イージス（quartz 112）→ 轻减族暂未接线（不产生属性 status）
  MQ5 quartz_id_of 映射
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B      # noqa: E402
import mq_effects as MQ  # noqa: E402
import quests as Q      # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make(master_iid):
    c = FakeConn({"deploy": [302],
                  "orbments": {"role-local-302": {"master_iid": master_iid}}})
    spec = {"roles": [100128], "uids": ["t-100128"], "group": 1, "lv": 1,
            "spds": [16.0], "hps": [50000.0], "atk": [9301],
            "atk_list": [9301]}
    B.run_auto_battle(c, spec)
    return c


def mq_statuses(c, sid):
    return [it for it in ((c.state.get("pstatus") or {}).get("0") or [])
            if int(it.get("id") or 0) == sid]


# MQ1 フォース 91002 → quartz 1102 → STR+15% / 2 回合
c = make(91002)
assert MQ.quartz_id_of(c, "role-local-302") == 1102
st = mq_statuses(c, 1)
assert st and st[0]["params"] == [2, 2, 15, 0, 0, 0] and st[0]["left"] == 2, st
flat, pct = B._attr_mods(c, 0, include_passive=False)
assert pct.get(6) == 15.0, (flat, pct)
print("MQ1 OK：91002 フォース → STR+15%%/2回合（status 1/case 516）")

# MQ2 シュバリエ 91011 → quartz 1121 → STR・ATS+5% / 1 回合
c = make(91011)
s1 = mq_statuses(c, 1)
s2 = mq_statuses(c, 2027)
assert s1 and s1[0]["params"] == [1, 2, 5, 0, 0, 0], s1
assert s2 and s2[0]["params"] == [1, 2, 5, 0, 0, 0], s2
flat, pct = B._attr_mods(c, 0, include_passive=False)
assert pct.get(6) == 5.0 and pct.get(8) == 5.0, (flat, pct)
print("MQ2 OK：91011 シュバリエ → STR・ATS+5%%/1回合")

# MQ3 91501 → quartz 2101 → SPD+7% / 1 回合
c = make(91501)
s = mq_statuses(c, 522)
assert s and s[0]["params"] == [1, 2, 7, 0, 0, 0], s
flat, pct = B._attr_mods(c, 0, include_passive=False)
assert pct.get(10) == 7.0, (flat, pct)
print("MQ3 OK：91501 → SPD+7%%/1回合（status 522/case 524）")

# MQ4 イージス 90507（quartz 112）：解析出 damage_reduce，但本批未接线
c = make(90507)
effs = MQ.effects_of(c, "role-local-302")
assert any(e.get("trigger") == "start" and
           any(x.get("kind") == "damage_reduce" for x in e["components"])
           for e in effs), effs
for sid in (1, 516, 2027, 520, 522):
    assert not mq_statuses(c, sid), (sid, c.state.get("pstatus"))
print("MQ4 OK：90507 イージス 轻减族已解析但未接线（无属性 status）")

# MQ5 没有 M 石英 → 无效果
c = FakeConn({"deploy": [302]})
assert MQ.quartz_id_of(c, "role-local-302") == 0
assert MQ.effects_of(c, "role-local-302") == []
print("MQ5 OK：未装备核心回路 → 无效果")

print("ALL OK")
