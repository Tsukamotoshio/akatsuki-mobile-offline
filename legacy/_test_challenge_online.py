# -*- coding: utf-8 -*-
"""在线版挑战：全服合计世界目标 + 排行榜剔除机器人 + 参加者才结算。

O1 共享账本：两笔伤害 → 784 totalDamage = 合计（不是个人）；
O2 排行榜：787/788/789 不再出现 c-npc / npc-guild 机器人；
O3 周期结算：参加者按**全服合计**判シェア档位、按个人 guild_total
   判ギルド档位；没参加的人不发。
（离线版冻结行为由既有离线测试覆盖：个人累计 + 机器人榜不变。）
"""
import json
import os
import sys
import tempfile

os.environ["AKATSUKI_RULES"] = "online"

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import challenge as CH  # noqa: E402

FAIL = []


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


class C:
    def __init__(self, state=None):
        self.state = state or {}
        self.pushes = []

    def push(self, m, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((m, uint32, sint32, strings))

    def last(self, cmd):
        for p in reversed(self.pushes):
            if p[1] and int(p[1][0][0]) == int(cmd):
                return p
        return None


# 隔离共享账本（不碰 servers/world/raid_ledger.json）
_tmp = tempfile.mkdtemp(prefix="challenge_test_")
CH._LEDGER_PATH = os.path.join(_tmp, "raid_ledger.json")
CH._LEDGER = None

# ---- O1 全服合计 ----
chk(CH._ledger_add(1200) == 1200, "O1a 账本第一笔 1200")
chk(CH._ledger_add(800) == 2000, "O1b 两笔合计 2000")
c1 = C({"challenge": {"cycle": CH._cycle_index(),
                      "best_cycle": CH._cycle_index()}})
CH.push_784(c1)
p784 = c1.last(784)
chk(p784 is not None and int(p784[2][0][4]) == 2000,
    "O1c 784 totalDamage = 全服合计 2000（实际 %s）"
    % (None if not p784 else p784[2][0][4]))

# ---- O2 排行榜剔除机器人 ----
_c = CH._cycle_index()
c2 = C({"player_name": "Tester",
        "guild": {"uid": "g-local-1", "name": "TestGuild"},
        "challenge": {"cycle": _c, "best_cycle": _c,
                      "best": 500000, "guild_total": 2500}})
CH._rankings(c2)
p787 = c2.last(787)
p788 = c2.last(788)
p789 = c2.last(789)
f787 = [json.loads(x) for x in (p787[3][0] or [])]
chk(len(f787) == 1 and f787[0]["uid"] == "challenge-me",
    "O2a 787 只剩自己（%s）" % f787)
chk(not any("c-npc" in str(x) for x in f787), "O2b 787 无机器人")
t_ints = (p788[2][0] or [])
t_strs = [json.loads(x) for x in (p788[3][0] or [])]
chk(len(t_ints) == 2 and len(t_strs) == 1
    and not any("c-npc" in str(x) for x in t_strs),
    "O2c 788 只剩自己（ints=%s strs=%s）" % (t_ints, t_strs))
g_strs = p789[3][0] or []
chk(len(g_strs) == 1 and not any("npc-guild" in str(x) for x in g_strs),
    "O2d 789 只剩自己公会（%s）" % g_strs)

# ---- O3 周期结算：参加者按全服合计 ----
_cur = 1000
CH._cycle_index = lambda: _cur
CH._ledger_total_for = lambda cyc: 8000 if int(cyc) == 999 else 0
c3 = C({"challenge": {"cycle": 999, "cycle_ver": 2,
                      "total": 50, "guild_total": 450,
                      "participated_cycle": 999,
                      "best": 123, "best_cycle": 999}})
CH._tick(c3)
st3 = c3.state["challenge"]
pend = st3.get("pending") or []
chk(st3.get("cycle") == 1000 and st3.get("total") == 0
    and st3.get("guild_total") == 0, "O3a 跨日清零")
chk(bool(pend) and int(pend[-1].get("total") or 0) == 8000,
    "O3b シェア按全服合计 8000（%s）" % (pend[-1] if pend else None))
chk(bool(pend) and int(pend[-1].get("guild_total") or 0) == 450,
    "O3c ギルド按个人 450")
if pend:
    share_ids = set(int(x) for x in (pend[-1].get("share") or []))
    guild_ids = set(int(x) for x in (pend[-1].get("guild") or []))
    chk(share_ids == {11, 12}, "O3d 8000 分命中シェア档 11/12（%s）"
        % sorted(share_ids))
    chk(guild_ids == {111}, "O3e 450 分命中ギルド档 111（%s）"
        % sorted(guild_ids))

# 没参加的人：不发档位
c4 = C({"challenge": {"cycle": 999, "cycle_ver": 2,
                      "total": 50, "guild_total": 450,
                      "participated_cycle": 998,
                      "best": 0, "best_cycle": 999}})
CH._tick(c4)
chk(not (c4.state["challenge"].get("pending") or []),
    "O3f 未参加者不发シェア/ギルド档")

# 旧档没有 participated_cycle：本周期有个人进度 → 视为参加过
c5 = C({"challenge": {"cycle": 999, "cycle_ver": 2,
                      "total": 500, "guild_total": 450,
                      "best": 0, "best_cycle": 999}})
CH._tick(c5)
pend5 = c5.state["challenge"].get("pending") or []
chk(bool(pend5) and [int(x) for x in (pend5[-1].get("share") or [])]
    == [11, 12] and [int(x) for x in (pend5[-1].get("guild") or [])]
    == [111], "O3g 旧档有进度视为参加（%s）"
    % (pend5[-1] if pend5 else None))

# 旧周期没有共享账本数据（合计 0）→ 不补发旧档位（避免降档后回溯发奖）
CH._ledger_total_for = lambda cyc: 0
c6 = C({"challenge": {"cycle": 999, "cycle_ver": 2,
                      "total": 15881, "guild_total": 15881,
                      "best": 0, "best_cycle": 999}})
CH._tick(c6)
chk(not (c6.state["challenge"].get("pending") or []),
    "O3h 账本上线前的旧周期不补发（%s）"
    % (c6.state["challenge"].get("pending")))

print("ALL OK — challenge online" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
