# -*- coding: utf-8 -*-
"""S_LEVEL 512 分包回归（2026-10-31）。

角色实例多的账号（咪西/複製体 800+）等级 JSON 会超过 Titan 16 位帧长
65535；旧实现整包 push 会抛 ValueError，客户端 Level 实体停在旧等级，
训练面板出现「44 → 43」的预览下降。现在必须和 h_role 257 一样按
DataSegment 分包。
"""
import json
import os
import sys

os.environ["AKATSUKI_RULES"] = "online"
os.environ.pop("AKATSUKI_ONLINE", None)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import handlers as H          # noqa: E402
import rpc_ids as R           # noqa: E402
import titan as T             # noqa: E402

FAIL = []


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, index, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((index, uint32, uint64, sint32, strings))


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


def _level_pushes(conn):
    return [p for p in conn.pushes if p[0] == R.C_LEVEL]


def _chunks(conn):
    ps = _level_pushes(conn)
    head = ps[0][4][0][0]
    return int(head), [p[4][0][0] for p in ps[1:]]


# L1：800 个複製体 —— 必须分成多片，且每片 <= 60000 UTF-8 字节
uids = ["role-local-65012#%d" % i for i in range(1, 801)]
c1 = FakeConn({"roles_owned": [65012],
               "role_dupes": {"65012": uids}})
H.h_level(c1, [[256]], [], [], [])
n1, chunks1 = _chunks(c1)
chk(n1 == len(chunks1), "L1 片数头 == 实际片数（%s/%s）"
    % (n1, len(chunks1)))
chk(n1 >= 2, "L1 大账号确实分包（%s 片）" % n1)
chk(all(len(x.encode("utf-8")) <= 60000 for x in chunks1),
    "L1 每片 <= 60000 字节")
try:
    for p in _level_pushes(c1):
        rpc = T.encode_rpc(R.C_LEVEL, uint32=p[1], uint64=p[2],
                           sint32=p[3], strings=p[4])
        T.frame(T.MSG_RPC, T.encode_client_rpc(rpc), T.RC4(T.KEY_S2C))
    framed = True
except Exception as e:                      # noqa: BLE001
    framed = False
    print("  frame error:", type(e).__name__, e)
chk(framed, "L1 每个 512 包都能通过 Titan 16 位帧长")
data1 = json.loads("".join(chunks1))
# 玩家 + 游击士 + 65012 本体 + 800 複製体
chk(len(data1.get("levels") or {}) == 803,
    "L1 重组后等级条目完整（%s）" % len(data1.get("levels") or {}))

# L2：小账号仍走 1 片（协议兼容）
c2 = FakeConn({"roles_owned": [65012]})
H.h_level(c2, [[256]], [], [], [])
n2, chunks2 = _chunks(c2)
chk(n2 == 1 and len(chunks2) == 1, "L2 小账号 1 片")
ops2 = json.loads(chunks2[0])
chk(len(ops2.get("levels") or {}) == 3,
    "L2 玩家+游击士+角色 3 条（%s）" % len(ops2.get("levels") or {}))

print("ALL OK" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
