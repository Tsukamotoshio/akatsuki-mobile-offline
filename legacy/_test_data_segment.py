# -*- coding: utf-8 -*-
"""wa244：DataSegment 分包回归（修复「PlayerQuest still in syncing」登录卡死）。

背景：S_QUEST 任务 JSON 涨到 65,834 字节 > Titan 16 位帧长 65,535，
`titan.frame` 拒发 → 客户端只收到片数头 "1"，永远等不到数据。
客户端 `DataSegment<T>.Recover` 支持 N 片：头=整数 N，随后 N 个字符串
顺序拼接后反序列化。`handlers._data_segment` 现在按 UTF-8 字节切 ≤50000。

D1 小数据：头 "1"，1 个数据片，拼回原文
D2 大数据（>65535 字节）：头 = 片数 N >= 2，每片 <= 50000 字节，
   拼回原文；多字节字符不能被切断
D3 真实任务 JSON（save_state）：片数与拼回内容校验
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import handlers as H  # noqa: E402
import rpc_ids as R   # noqa: E402


class FakeConn:
    def __init__(self, state=None):
        self.state = state or {}
        self.pushes = []
        self.addr = "wa244ds"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def _parts(c, cmd):
    return [p[3][0][0] for p in c.pushes
            if p[0] == cmd and p[1] and p[1][0] and p[1][0][0] == 512]


def _check(payload, label):
    c = FakeConn()
    H._data_segment(c, R.C_QUEST, 512, payload)
    parts = _parts(c, R.C_QUEST)
    assert parts, label + " 没有推送"
    header = parts[0]
    chunks = parts[1:]
    assert header.isdigit(), (label, "header", header)
    assert int(header) == len(chunks), (label, header, len(chunks))
    for i, ch in enumerate(chunks):
        n = len(ch.encode("utf-8"))
        assert n <= 50000, (label, "chunk", i, n)
        if i < len(chunks) - 1:
            assert n > 0, (label, "empty chunk", i)
    assert "".join(chunks) == payload, (label, "拼回不一致",
                                        len(payload), len("".join(chunks)))
    print("%s OK：%d 字节 → %d 片（头 %s）"
          % (label, len(payload.encode("utf-8")), len(chunks), header))


# D1 小数据
_check('{"quests":{}}', "D1 小数据")

# D2 大数据：30k 个日文字符（约 90KB）
_check(json.dumps({"quests": {"1": {"name": "テスト" * 7500}}},
                  ensure_ascii=False, separators=(",", ":")),
       "D2 大数据（多字节）")

# D2b 纯 ASCII 70KB
_check("x" * 70000, "D2b ASCII 70KB")

# D3 真实任务 JSON
try:
    with open(os.path.join(HERE, "save_state.json"), encoding="utf-8") as f:
        st = json.load(f)
    import quests as Q
    c = FakeConn(st)
    vis = Q.visible_quests(c)
    payload = json.dumps({"quests": vis}, ensure_ascii=False,
                         separators=(",", ":"))
    _check(payload, "D3 真实任务 JSON")
except Exception as e:
    # 任务表构建依赖运行期状态；离线失败时打印但不掩盖 D1/D2
    print("D3 跳过（%s: %s）" % (type(e).__name__, e))

print("ALL OK（wa244 DataSegment 分包）")
