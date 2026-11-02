"""一次性功能测试：城市地图商店（用户报"地图上的商店都打不开"）。

① shops.py 映射：名字规则（10003 ゲンテン→12、10004 タリーズ→13、
   10005 ナインヴァリ→14）+ 覆盖表（10008→15、10011→17、10013→16）；
② h_exploration cmd32 [eventId] → 回 [4][1] + 推 C_TRIGGER [1, 开店铺触发器]；
③ h_shop OpenShop(256) → 回 512 [shopId, part=1] + {"products":{}}；
   BuyItem(257) 未实装 → 回 Error(65535)[BuyItemError=2]。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rpc_ids as R
import shops as SH
import handlers as H
import quests as Q


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


Q.persist = lambda conn: None     # 不碰真实存档

# ---- ① 映射 ----------------------------------------------------------------
assert SH.shop_for_event(10003) == 12, SH.shop_for_event(10003)
assert SH.trigger_for_shop(12) == 27012
assert SH.shop_for_event(10004) == 13
assert SH.shop_for_event(10005) == 14
assert SH.shop_for_event(10008) == 15
assert SH.shop_for_event(10011) == 17
assert SH.shop_for_event(10013) == 16
assert SH.event_shop_trigger(10003) == 27012
assert SH.event_shop_trigger(10013) == 27045, SH.event_shop_trigger(10013)
assert SH.event_shop_trigger(20003) == 0, "非商店事件不应有映射"
# ⑮⁸（2026-10-15）全城市商店补全（用户："柏斯的工房商店打不开，其他城市一起修"）：
assert SH.shop_for_event(13002) == 32 and SH.trigger_for_shop(32) == 27032, \
    "ボース工房 13002 -> 32 -> 27032"
assert SH.shop_for_event(15002) == 52 and SH.trigger_for_shop(52) == 27052, "5252"
assert SH.shop_for_event(16003) == 62 and SH.trigger_for_shop(62) == 27062, "6262"
assert SH.shop_for_event(17002) == 72 and SH.trigger_for_shop(72) == 27072, "7272"
assert SH.shop_for_event(12002) == 21 and SH.shop_for_event(12003) == 22
assert SH.shop_for_event(12004) == 23, "王都 エーデル百貨店 -> 雑貨 23"
assert SH.shop_for_event(14002) == 41 and SH.shop_for_event(14003) == 42
assert SH.shop_for_event(14004) == 43, "公都《商店》应是雑貨 43（旧规则错配 41 的修正）"
assert SH.shop_for_event(13003) == 15 and SH.shop_for_event(14007) == 15, "特販->15"
print("mapping OK: 10003->12/27012 10004->13 10005->14 10008->15 10011->17 10013->16/27045")
print("mapping2 OK: 13002->32/27032 15002->52 16003->62 17002->72 12004->23 14004->43")

# ---- ② cmd32 分发（商店事件 → 回 [4][1] + 推 OpenShop 触发器）---------------
c = FakeConn()
H.h_exploration(c, [[32], [10003]], [], [], [])
assert any(p[0] == R.C_EXPLORATION and p[1] == [[4], [1]] for p in c.pushes), c.pushes
assert any(p[0] == R.C_TRIGGER and p[1] == [[512], [1, 27012]] for p in c.pushes), c.pushes
c = FakeConn()
H.h_exploration(c, [[32], [10013]], [], [], [])
assert any(p[0] == R.C_TRIGGER and p[1] == [[512], [1, 27045]] for p in c.pushes), c.pushes
print("cmd32 OK（10003→27012 推送，10013→27045）")

# ---- ③ panel_shop 同步 ------------------------------------------------------
c = FakeConn()
H.h_shop(c, [[256], [12]], [], [], [])
assert c.pushes[-1][0] == R.C_SHOP
assert c.pushes[-1][1] == [[512], [12, 1]], c.pushes[-1]
assert '"products"' in c.pushes[-1][4][0][0], c.pushes[-1]
print("shop sync OK（OpenShop→512）")

# ---- ④ 购买实装：扣钱 + 进背包 + 回 513 ------------------------------------
import currency as CUR
import items as IT
# 测试桩自带钱包（2026-10-10 起 Mira 初值是 0，不能再靠 _INIT 白拿）
c = FakeConn({"currencies": {"16": [1000, 0], "32": [0, 0]}})
before = CUR.get(c, 16)
n0 = IT.count(c, 32)                       # shop 行 1011 = 七曜石(32) x1，花费 20 Mira
H.h_shop(c, [[257], [1011]], [], [], [["1"]])
assert any(p[1] == [[513], [1011]] for p in c.pushes), c.pushes
assert CUR.get(c, 16) == before - 20, (before, CUR.get(c, 16))
assert IT.count(c, 32) == n0 + 1, IT.count(c, 32)
assert any(p[0] == R.C_CURRENCY and p[1] == [[513]] for p in c.pushes), "缺货币 Update"
assert any(p[0] == R.C_BACKPACK and p[1] == [[145], [0, 1]] for p in c.pushes), "缺背包 Change"
# ⚠️ u64 桶不能少（PlayerBackpackClientCmdRT.build 无条件 pop_uint64 → 少了
# 客户端 poll 直接 ArgumentOutOfRangeException，消息被吞；2026-10-10 战斗
# 结算发物品时实机踩到）
assert any(p[0] == R.C_BACKPACK and p[1] == [[145], [0, 1]] and p[2] is not None
           for p in c.pushes), "背包 Change 缺 u64 桶"
print("buy OK（七曜石+1 / Mira-20 / 回 513）")

# 钱不够 -> Error(2)，东西不发
import copy as _copy
c2 = FakeConn(_copy.deepcopy(c.state))
c2.state["currencies"]["16"] = [5, 0]
n1 = IT.count(c2, 32)
H.h_shop(c2, [[257], [1011]], [], [], [["1"]])
assert c2.pushes[-1][1] == [[65535], [2]], c2.pushes[-1]
assert IT.count(c2, 32) == n1
print("buy-reject OK（Mira 不足 → Error2，未发货）")

# ---- ⑤ 出击准备面板：instance list 用当前 section（不再永远 51 考试场）------
import dungeon as DU
c3 = FakeConn({"dungeon_instance": 12, "dungeon_section": 5031})
DU.push_instance_list(c3, 12)
sec = c3.pushes[-1][4][0][0]
assert '"1":"5031"' in sec or '"1": "5031"' in sec or '5031' in sec, sec
assert '51' not in sec.split("5031")[0][-6:], sec
print("instance-list OK（section 5031）")

print("ALL OK")
