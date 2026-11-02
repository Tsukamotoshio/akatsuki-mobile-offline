"""邮件系统测试：列表 / 领取 / 未读数 / 物品·货币附件（GM 邮件发放）。

2026-10-12 扩展：附件现在支持 物品("9")/货币("8")/礼盒("7")/角色("13")，
领取时服务器实际发奖（原来只发角色）。
"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import currency as CUR
import handlers as H
import items as IT
import quests as Q

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, strings))


# 自带夹具（2026-10-10：现场存档换成新档后不再依赖它）：
# 一封未读的角色礼包邮件（richard-2505-1 → 角色 2505）
real = {"mails": [{"uid": "richard-2505-1", "format": 1, "read": False,
                   "ts": 0, "subject": "プレゼント", "sender": "運営チーム",
                   "role": {"2505": 1}}]}

c = FakeConn(copy.deepcopy(real))
H.h_mail(c, [[1]], [[77]], [], [[]])
arr = json.loads(c.pushes[-1][2][0][0])
print("mail list count:", len(arr))
m = arr[0]
print("K1:", m["1"], "| K2:", m["2"], "| K3:", m["3"], "| K10:", m["10"])
print("K4:", m["4"])
inner = json.loads(m["6"])
print("K6: 7=%s 8=%s 13=%s" % (inner.get("7"), inner.get("8"), inner.get("13")))

H.h_mail(c, [[5]], [[88]], [], [["richard-2505-1"]])
print("receive reply u32:", c.pushes[-1][1], "str:", c.pushes[-1][2])
print("roles_owned after receive:", c.state.get("roles_owned"))

H.h_mail(c, [[3]], [[99]], [], [[]])
print("unread reply:", c.pushes[-1][1])

# 领取后再读一遍列表：read 应变成 True
c2 = FakeConn(copy.deepcopy(c.state))
H.h_mail(c2, [[1]], [[100]], [], [[]])
arr2 = json.loads(c2.pushes[-1][2][0][0])
print("after receive K3(read):", arr2[0]["3"])

# ---- 2026-10-12：物品/货币附件（GM 邮件发放） --------------------------------
print()
print("== 物品/货币邮件 ==")
c3 = FakeConn({
    "mails": [
        {"uid": "gm-1-304001", "format": 1, "read": False, "ts": 1,
         "subject": "プレゼント", "sender": "運営チーム",
         "content": "GM からのプレゼントです。",
         "items": {"304001": 1, "75601": 200}},
        {"uid": "gm-2-1", "format": 1, "read": False, "ts": 2,
         "subject": "プレゼント", "sender": "運営チーム",
         "currencies": {"1": 5000}},
    ],
    "items": {}, "item_slot_next": 1,
    "currencies": {"1": [0, 0]},      # 显式 0 基数（不然 _INIT 会给 100 万 BC）
})
# 列表：附件字段应带出物品/货币
H.h_mail(c3, [[1]], [[1]], [], [[]])
lst = json.loads(c3.pushes[-1][2][0][0])
inner9 = json.loads(json.loads(lst[0]["6"])["9"])
inner8 = json.loads(json.loads(lst[1]["6"])["8"])
assert inner9.get("304001") == 1 and inner9.get("75601") == 200, inner9
assert inner8.get("1") == 5000, inner8
print("列表附件 OK：9=%s 8=%s" % (inner9, inner8))

# 单领：物品入包（304001 攻撃1 / 75601 強化石×200）
H.h_mail(c3, [[5]], [[3]], [], [["gm-1-304001"]])
assert IT.count(c3, 304001) == 1 and IT.count(c3, 75601) == 200, \
    (IT.count(c3, 304001), IT.count(c3, 75601))
assert c3.state["items"]["304001"]["bp"] == 8, \
    ("攻撃1 是石英应进类型 8", c3.state["items"]["304001"])
assert c3.state["items"]["75601"]["bp"] == 5, \
    ("強化石是素材进倉庫·素材页(5)（深夜10：获得进仓库）",
     c3.state["items"]["75601"])
p145 = [s for _, _, strs in c3.pushes if strs for row in strs for s in row
        if isinstance(s, str) and 'backpack_type' in s]
assert p145, "应推 145 背包变更"
print("单领 OK：304001 x%d（bp8）/ 75601 x%d（bp5），145 已推"
      % (IT.count(c3, 304001), IT.count(c3, 75601)))

# 全领：货币到账 + 未读清零
H.h_mail(c3, [[7]], [[4]], [], [[]])
assert CUR.get(c3, 1) == 5000, CUR.get(c3, 1)
H.h_mail(c3, [[3]], [[5]], [], [[]])
assert c3.pushes[-1][1][1] == [0, 0], ("领完全部未读应为 0", c3.pushes[-1][1])
print("全领 OK：BC +5000，未读数归零")

print()
print("ALL OK")
