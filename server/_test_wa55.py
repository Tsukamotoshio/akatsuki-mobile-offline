# -*- coding: utf-8 -*-
"""wa55：S_BATTLE 包形修复回归测试（sint32 桶缺失 → 客户端 build 崩溃丢弃整包）。

根因（2026-10-16 晚，客户端日志 + 反编译双实证）：
  PlayerBattleClientCmdRT.build 固定读
      p1 = pop_uint32(r, 0)        ← cmd（uint32 桶[0]）
      p2 = pop_sint32_array(r, 0)  ← **intargs（sint32 桶[0]）**
      p3 = pop_string_array(r, 0)
  —— uint32 桶[1] 客户端根本不读！
  213（RoleStatusFlag 隐身旗标）/ 224（AttrUpdate）此前把 order 塞在
  uint32[1] 且**没有 sint32 桶** → 客户端 pop 时 ArgumentOutOfRangeException
  → 整个包被丢弃（客户端日志 22:11:47 / 22:12:44 / 22:19:13 三次崩点 ==
  三次月光蝶施放的同一秒）→ 隐身旗标从未送达客户端。
本轮全部改为  uint32=[[cmd]], sint32=[[intargs…]], strings=[[…]]。

本测试：
  ① 源码 lint：servers 下所有 conn.push(R.C_BATTLE…) 必须带 sint32=
  ② _sync_role_flags → 213 包形（sint32=[[order]] + 旗标 JSON）
  ③ gm_full_cp → 224 包形（sint32=[[order,5,val]]）
  ④ _status_clear_all → 213 清零包形
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B       # noqa: E402
import rpc_ids as R      # noqa: E402
import quests as Q       # noqa: E402

Q.persist = lambda conn: None

HERE = os.path.dirname(os.path.abspath(__file__))


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


# ① 源码 lint（只扫生产模块；_test/test_ 文件不推送真实包）
bad = []
for fn in sorted(os.listdir(HERE)):
    if not fn.endswith(".py") or fn.startswith("_test") or fn.startswith("test_"):
        continue
    src = open(os.path.join(HERE, fn), encoding="utf-8").read()
    for m in re.finditer(r"conn\.push\(R\.C_BATTLE", src):
        seg = src[m.start():]
        nxt = seg.find("conn.push(", 5)
        window = seg[: nxt if nxt > 0 else 600]
        if "sint32=" not in window:
            bad.append((fn, src.count("\n", 0, m.start()) + 1))
assert not bad, ("C_BATTLE 包缺 sint32 桶（客户端 build 会崩）:", bad)

# ② _sync_role_flags（pstatus 含 case 1049 → 旗标 {"11":1}）
c = FakeConn({"pstatus": {"0": [{"id": 11163, "case": 1049, "left": 6}]}})
c.state.pop("role_flags", None)
B._sync_role_flags(c, 0)
p = c.pushes[-1]
assert p[0] == R.C_BATTLE, p
assert p[1] == [[213]], p[1]
assert p[3] == [[0]], p[3]                     # sint32 桶 = [order]
d = json.loads(p[4][0][0])
assert d.get("11") == 1 and len(d) == 13, d

# ③ gm_full_cp → 224
B.player_starter_roles = lambda conn: [1, 2]   # 两个场上单位
c = FakeConn({})
n = B.gm_full_cp(c, 100)
assert n == 2, n
for i, p in enumerate(c.pushes):
    assert p[0] == R.C_BATTLE and p[1] == [[224]], p[1]
    s32 = p[3][0]
    assert s32[0] == i and s32[1] == 5 and isinstance(s32[2], int), s32

# ④ _status_clear_all → 213 清零
c = FakeConn({"role_flags": {"0": {"11": 1, "1": 0}}})
B._status_clear_all(c)
p = c.pushes[-1]
assert p[1] == [[213]] and p[3] == [[0]], p
assert json.loads(p[4][0][0]).get("11") == 0

print("ALL OK")
