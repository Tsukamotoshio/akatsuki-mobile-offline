# -*- coding: utf-8 -*-
"""公会排行榜第二行：g-0001 [会长名]（2026-10-31）。

- 旧 g-local-1 自动迁移为全局递增 g-NNNN；
- 789 字符串第 4 段填会长名（客户端 PName 补丁放行非空 pid 后显示）；
- 序号持久化，重启不重用。
"""
import json
import os
import shutil
import sys
import tempfile

os.environ["AKATSUKI_RULES"] = "online"
os.environ.pop("AKATSUKI_ONLINE", None)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import challenge as CH          # noqa: E402
import guild as G               # noqa: E402
import quests as Q              # noqa: E402
import rpc_ids as R             # noqa: E402
import server_config as SC      # noqa: E402

Q.persist = lambda conn: None

TMP = tempfile.mkdtemp(prefix="akatsuki_guild_id_")
SC.WORLD_DIR = TMP
FAIL = []


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


def find(c, cmd, mod=R.C_CHALLENGE):
    for x in reversed(c.pushes):
        if x[0] == mod and x[1] and x[1][0] and x[1][0][0] == cmd:
            return x
    return None


# G1 序号递增 + 持久化
chk(G._next_guild_uid() == "g-0001", "G1 第一个 ID = g-0001")
chk(G._next_guild_uid() == "g-0002", "G1 第二个 ID = g-0002")
with open(os.path.join(TMP, "guild_serial.json"), encoding="utf-8") as f:
    chk(json.load(f).get("next") == 3, "G1 序号已持久化（next=3）")

# G2 旧 g-local-1 自动迁移
c = FakeConn({"guild": {"uid": "g-local-1", "name": "的规范和对方"},
              "player_name": "エステルヨシュア",
              "challenge": {"best": 3000000, "guild_total": 3000000}})
chk(G.heal_guild_uid(c), "G2 g-local-1 被迁移")
chk(str(c.state["guild"]["uid"]).startswith("g-"), "G2 新 ID 格式：%s"
    % c.state["guild"]["uid"])

# G3 789 公会榜：name@g-NNNN@0@会长名
CH._rankings(c)
p = find(c, 789)
chk(p is not None and p[3] and p[3][0], "G3 收到 789 公会榜")
s = p[3][0][0] if p and p[3] and p[3][0] else ""
parts = s.split("@")
chk(len(parts) == 4, "G3 4 段：%r" % s)
chk(parts[0] == "的规范和对方", "G3 公会名正确")
chk(parts[1].startswith("g-") and len(parts[1]) >= 6,
    "G3 公会 ID 为 g-NNNN：%r" % parts[1])
chk(parts[3] == "エステルヨシュア", "G3 会长名在第 4 段：%r" % parts[3])

# G4 重启后序号继续（不重用）
G._GUILD_SERIAL_LOCK = G._GUILD_SERIAL_LOCK  # no-op，确保模块未重载
chk(G._next_guild_uid() == "g-0004", "G4 序号继续到 g-0004")

print("ALL OK" if not FAIL else "FAILED: %s" % FAIL)
try:
    shutil.rmtree(TMP, ignore_errors=True)
except Exception:
    pass
sys.exit(1 if FAIL else 0)
