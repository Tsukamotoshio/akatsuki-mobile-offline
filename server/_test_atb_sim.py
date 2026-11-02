# -*- coding: utf-8 -*-
"""对照模拟：服务器 _advance_atb 与客户端 TimeLineCtrl 的本地推进。

客户端（反编译）：
  出手者 Delay += CalcDelay(tarry, Spd)          （克隆体）
  其余保持不变；UpDateDelay 全体减最小值；ID 按排序位次重编号。
本脚本用同一组单位和技能 tarry 跑 20 手，逐手比对顺序/延迟。
"""
import copy
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B          # noqa: E402
import role_attrs as RA     # noqa: E402


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, *a, **k):
        pass


def client_advance(q, order, tarry):
    """q: [[order, spd, delay, id], ...]（id = 当前位次）"""
    # 克隆出手者：Delay += CalcDelay(tarry, spd)，ID += 10000
    clone = None
    for i, u in enumerate(q):
        if u[0] == order:
            clone = [u[0], u[1], u[2] + RA.calc_delay(tarry, u[1]), u[3] + 10000]
            q.pop(i)
            break
    assert clone is not None
    q.append(clone)
    q.sort(key=lambda u: (u[2], u[3]))
    mn = q[0][2]
    for u in q:
        u[2] -= mn
    for i, u in enumerate(q):
        u[3] = i
    return q


# 单位：0=玩家 Spd95；1/2=敌人 Spd15
SPD = {0: 95, 1: 15, 2: 15}
q0 = [[o, SPD[o], 0, i] for i, o in enumerate(sorted(SPD))]
# 初始：玩家先（CalcDelay(20,95)=21 vs 133 → 归一化后 0/112/112）
for u in q0:
    u[2] = RA.calc_delay(20, u[1])
mn = min(u[2] for u in q0)
for u in q0:
    u[2] -= mn
q0.sort(key=lambda u: (u[2], u[3]))
for i, u in enumerate(q0):
    u[3] = i
server = FakeConn({"atb": copy.deepcopy(q0), "at_bonus_queue": [2, 2, 2, 2]})
client = copy.deepcopy(q0)

# 每手由**当前队首**出手；tarry 轮换（30 普攻/战技、20 アーツ、35 大技）
TARRY = [30, 30, 20, 30, 35, 30, 30, 20]
for step in range(1, 31):
    order = client[0][0]
    tarry = TARRY[(step - 1) % len(TARRY)] if order == 0 else 30
    client_advance(client, order, tarry)
    B._advance_atb(server, order, tarry)
    st = server.state["atb"]
    cs = [(u[0], u[2]) for u in client]
    ss = [(u[0], u[2]) for u in sorted(st, key=lambda u: (u[2], B._atb_tie(u)))]
    if cs != ss:
        print("MISMATCH step", step, "order", order, "tarry", tarry)
        print(" client", cs)
        print(" server", ss)
        sys.exit(1)
    ti = B._timeline_infos(st)["timeline_infos"]
    for i, (o, d) in enumerate(cs):
        assert ti[str(o)]["delay"] == d and ti[str(o)]["id"] == i + 1, (step, ti)
print("ATB 模拟 20 手：服务器与客户端逐手一致（顺序/延迟/id）")
print("ALL OK")
