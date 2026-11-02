# -*- coding: utf-8 -*-
"""世界BOSS overkill 不计分自测（2026-10-26 用户实报）。

正式挑战日志：BOSS 1000 万 HP，一场打出 1200 万伤害 → 挑战分数 12000
（客户端 ×1000 显示 1200 万）。有效伤害必须夹到开战时的剩余 HP。
"""
import io
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import challenge as CH  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None
CH._grant_fight = lambda conn: []
_logs = []
CH.GS.log = lambda msg: _logs.append(msg)

fails = []


def chk(name, cond, detail=""):
    print("%-4s %-58s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


class C:
    def __init__(self, dmg, hp_before):
        cur = CH._cycle_index()
        self.state = {
            "challenge": {
                "cycle": cur, "cycle_ver": 2, "best_cycle": cur,
                "total": 0, "guild_total": 0, "best": 0, "rank": 50,
                "boss_hp": hp_before, "boss_killed": False,
            },
            "challenge_dmg": dmg,
            "challenge_boss": {"role": 990300, "name": "test",
                               "hp_before": hp_before,
                               "hp_max": hp_before, "cycle": cur},
            "challenge_battle": True,
            "battle_type": 2,
        }
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


# 1) overkill：10M HP，12M 伤害 → 分数 10000 / best 10M / BOSS 0
c = C(12_000_000, 10_000_000)
CH.on_battle_end(c)
st = c.state["challenge"]
chk("1 score capped", st["total"] == 10_000 and st["guild_total"] == 10_000,
    (st["total"], st["guild_total"]))
chk("1 best capped", st["best"] == 10_000_000, st["best"])
chk("1 boss hp 0", st["boss_hp"] == 0 and st["boss_killed"], st)
chk("1 log overkill", any("有效 10000000" in x and "overkill 2000000" in x
                          for x in _logs), _logs[-1:])
chk("1 battle flags cleared",
    "challenge_dmg" not in c.state and "challenge_boss" not in c.state
    and "battle_type" not in c.state)

# 2) 未 overkill：剩余 20M，12M 伤害 → 分数 12000 / best 12M / BOSS 8M
c2 = C(12_000_000, 20_000_000)
CH.on_battle_end(c2)
st2 = c2.state["challenge"]
chk("2 score full", st2["total"] == 12_000, st2["total"])
chk("2 best full", st2["best"] == 12_000_000, st2["best"])
chk("2 boss hp 8M", st2["boss_hp"] == 8_000_000, st2["boss_hp"])
chk("2 log no overkill", all("overkill" not in x for x in _logs[-1:]),
    _logs[-1:])

# 3) 没有 challenge_boss（老测试/异常路径）→ 不夹，保持旧行为
c3 = C(120_000, 0)
c3.state.pop("challenge_boss")
CH.on_battle_end(c3)
chk("3 no boss no cap", c3.state["challenge"]["total"] == 120,
    c3.state["challenge"]["total"])

print()
print("ALL OK" if not fails else "FAILS: %s" % fails)
sys.exit(0 if not fails else 1)
