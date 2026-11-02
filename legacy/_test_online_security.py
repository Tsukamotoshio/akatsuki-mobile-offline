# -*- coding: utf-8 -*-
"""线上安全回归：客户端改包不能直接领奖励/越权抽卡。

覆盖：
  S1 只带奖励的触发器（1000101）客户端发送 -> 拒绝；
  S2 任务完成触发器必须满足 _cQuestCtype3（步骤窗口）；
  S3 讨伐计数触发器必须满足 _cQuestMob 计数；
  S4 抽卡 box 必须在当前开放列表；mtype/次数非法 -> 拒绝。
"""
import os
import sys

# 安全审计只对线上版生效；本测试按线上模式跑。
os.environ["AKATSUKI_ONLINE"] = "1"

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import design as D          # noqa: E402
import handlers as H       # noqa: E402
import rpc_ids as R         # noqa: E402


class FakeConn:
    def __init__(self, state=None):
        self.state = state or {}
        self.pushes = []

    def push(self, index, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((index, uint32, uint64, sint32, strings))


def _q(qid, status=3, completed=0, pending=0, mobs=None):
    return {"quests": {str(qid): {
        "id": qid, "status": status, "completed_step": completed,
        "pending_step": pending,
        "pending_step_data": {"killed_mobs": mobs or {}},
    }}}


# S1：奖励触发器只能由服务器在任务完成时执行
c = FakeConn(_q(101, completed=1))
assert not D.client_trigger_allowed(c, 1000101)
assert not D.exec_trigger(c, 1000101, fired_by="client")
assert "roles_owned" not in c.state and "items" not in c.state
print("S1 OK：客户端直接发 1000101 被拒，未发角色/道具")

# S2：完成触发器必须满足步骤窗口
c2 = FakeConn(_q(101, completed=0, pending=1))
assert not D.client_trigger_allowed(c2, 110128)
c3 = FakeConn(_q(101, completed=1, pending=0))
assert D.client_trigger_allowed(c3, 110128)
print("S2 OK：110128 只在 101 步1完成窗口允许")

# S3：讨伐计数触发器必须达到 _cQuestMob 数量
c4 = FakeConn(_q(102, completed=1, pending=2, mobs={"100101": 1}))
assert not D.client_trigger_allowed(c4, 110206)
c5 = FakeConn(_q(102, completed=1, pending=2, mobs={"100101": 2}))
assert D.client_trigger_allowed(c5, 110206)
print("S3 OK：110206 需要 100101×2，计数不足被拒")

# S4：抽卡开放列表 / 参数校验
c6 = FakeConn({"currencies": {"1": [1000000, 0]}})
H.h_gacha(c6, [[1], [1321, 2, 1]], [], [], [[]])
r = [x for x in c6.pushes if x[0] == R.C_GACHA]
assert r and r[-1][1][0][0] == 2 and r[-1][1][1][1] == 2
print("S4a OK：强制关闭的 box1321 -> errno 2 拒绝")

c7 = FakeConn({"currencies": {"1": [1000000, 0]}})
H.h_gacha(c7, [[1], [1, 3, 1]], [], [], [[]])
r = [x for x in c7.pushes if x[0] == R.C_GACHA]
assert r and r[-1][1][1][1] == 2
print("S4b OK：非法 methodType=3 -> 拒绝")

c8 = FakeConn({"currencies": {"1": [1000000, 0]}})
H.h_gacha(c8, [[1], [1, 1, 999]], [], [], [[]])
r = [x for x in c8.pushes if x[0] == R.C_GACHA]
assert r and r[-1][1][1][1] == 2
print("S4c OK：单抽次数 999 -> 拒绝")

# S5：改包直接进未解锁的普通探索地 section（5002 需 5001 通关）
import dungeon as DG           # noqa: E402
import endless_tower as ET     # noqa: E402

c9 = FakeConn({})
DG.handler(c9, [[DG.S_ENTER], [25, 5002]], [[]])
assert not [p for p in c9.pushes if p[0] == R.C_DUNGEON], \
    "未解锁 section 5002 不应收到进本应答，pushes=%s" % (c9.pushes,)
print("S5 OK：未解锁的普通探索地 section -> 拒绝进本")

# S5b：已通关（grandfather）但 AP 不足 -> 拒绝进本
c10 = FakeConn({"dgn_cleared": [5001], "energies": {"1": 0}})
DG.handler(c10, [[DG.S_ENTER], [25, 5001]], [[]])
assert not [p for p in c10.pushes if p[0] == R.C_DUNGEON]
print("S5b OK：AP 不足（0 < 15）-> 拒绝进本")

# S6：活动副本用鍵解锁的 section 未解锁 -> 拒绝
import event_dungeon as ED     # noqa: E402
c11 = FakeConn({})
_sec101 = ED.sections_of(101)[0]
DG.handler(c11, [[DG.S_ENTER], [101, _sec101]], [[]])
assert not [p for p in c11.pushes if p[0] == R.C_DUNGEON]
print("S6a OK：事件副本 section %s 未付鍵 -> 拒绝进本" % _sec101)
# 记了未过期解锁 -> 放行到进本应答（不真正开战）
import time as _t
c12 = FakeConn({"evt_unlock": {"1": {"0": int(_t.time()) + 600}}})
DG.handler(c12, [[DG.S_ENTER], [101, _sec101]], [[]])
assert [p for p in c12.pushes if p[0] == R.C_DUNGEON], "已解锁应放行"
print("S6b OK：事件副本已付鍵（未过期）-> 放行")
# 谎报 instance（非事件副本）也拦：按 section 反查事件副本
c12b = FakeConn({})
DG.handler(c12b, [[DG.S_ENTER], [1, _sec101]], [[]])
assert not [p for p in c12b.pushes if p[0] == R.C_DUNGEON]
print("S6c OK：谎报 instance=1 进事件 section %s -> 拒绝" % _sec101)

# S7：无限之塔跳层（前一层 quest 未完成）
c13 = FakeConn({"energies": {"4096": 10}})
ET.handle(c13, None, None, [[1], [2, 0]], [[]])
p = [x for x in c13.pushes if x[0] == R.C_ENDLESS_TOWER][-1]
assert p[3] == [[4097], [15]], p
print("S7 OK：无限之塔第 2 层未解锁 -> 4097 [15] 拒绝")

# S8：普通战斗进行中改包发 S_SIMPLE_BATTLE（会直接结算胜利奖励）
c14 = FakeConn({"battle_mobs": {"roles": [21], "hps": [100.0]},
                "in_battle": True})
DG.handler(c14, [[DG.S_SIMPLE_BATTLE], [DG.SB_PLAYER_ATTACK]], [[]])
assert not [p for p in c14.pushes if p[0] == R.C_DUNGEON], c14.pushes
assert not c14.state.get("battle_rewarded")
print("S8 OK：非简易战斗的 cmd19 -> 忽略（不发奖励）")

# S9：115（RolesHpRecord）敌方条目不能给 mob_hp 种初值
import battle as BT           # noqa: E402
c15 = FakeConn({"battle_mobs": {"roles": [21], "hps": [100.0]},
                "role_hp": [900, 0]})
assert BT._mob_hp_ledger(c15) == [100], c15.state.get("mob_hp")
print("S9 OK：客户端 115 报敌人 0 血 -> mob_hp 仍按设计值 100")

print("ALL OK")
