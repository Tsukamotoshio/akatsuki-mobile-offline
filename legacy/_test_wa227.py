# -*- coding: utf-8 -*-
"""wa227 自测：成就 InitData 分包（超过 Titan 16 位帧长不再卡登录）。

用户："新增了个卡池进不去游戏了"——实际是客户端
`PlayerAchievement still in syncing`。服务器 InitData 的
achieved+percentage 到 65739 字节 > 65535，titan 拒发 → 客户端永远
等不到 IsReady。客户端支持 InitDataFlag.More(0x20) 逐包累加
（反编译 310084/310132），这里按 <=45000 字节切包。

  A1 6500 条成就 → 多包，每包 JSON < 60000 字节。
  A2 除最后一包外都带 More=0x20；最后一包不带。
  A3 第一包带 HasPoint(1)；所有 achieved/percentage 条目无遗漏。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
sys.path.insert(0, HERE)
import achv
import rpc_ids as R


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.addr = "test-wa227"
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


N = 6500
c = FakeConn({"achievements": {str(300000 + i): i + 1 for i in range(N)}})
achv.push_init(c, 7)

pk = [p for p in c.pushes
      if p[0] == R.C_ACHIEVEMENT and p[1] and p[1][0] == [33]]
assert len(pk) >= 2, len(pk)
achieved, percentage = [], []
for i, p in enumerate(pk):
    payload = p[4][0][0]
    assert len(payload.encode("utf-8")) < 60000, (i, len(payload))
    obj = json.loads(payload)
    flag = int(obj.get("flag") or 0)
    assert bool(flag & 0x20) == (i < len(pk) - 1), (i, flag)
    if i == 0:
        assert flag & 1, flag          # HasPoint
    achieved.extend(obj.get("achieved") or [])
    percentage.extend(obj.get("percentage") or [])
assert pk[-1][1] and int(pk[-1][1][0][0]) == 33
ids = [int(x["id"]) for x in achieved]
assert len(ids) == N and len(set(ids)) == N, (len(ids), len(set(ids)))
pids = [int(x["id"]) for x in percentage]
assert set(ids) <= set(pids), (len(ids), len(pids))
print("A1/A2/A3 OK：%s 条成就 → %s 包（每包 <60000B，More 只在中间包）"
      % (N, len(pk)))
print("ALL OK")

