# -*- coding: utf-8 -*-
"""2026-10-11 批次自测：

A) quest 156 六店铺链：step2 自动接 6 子任务 -> 点店面光点播 AVG+收子任务
   -> 六店齐后 AVG 22115 + 156 进第 3 步（用户报"点任务没有下一个地点"）。
B) 礼盒即时发放 + 老档迁移（用户报"回路/推荐状没进背包"）。
C) 战斗：怪打玩家伤害 = 目标最大血 4%（用户报"血条还是满的"）。
"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B
import design as D
import dungeon as DU
import quests as Q

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def cmd_pushes(conn, head):
    out = []
    for _, u32, s32, strs in conn.pushes:
        for bucket in (u32, s32):
            if bucket and bucket[0] and bucket[0][0] == head:
                out.append((bucket, strs))
    return out


print("================ A) quest 156 六店铺 ================")
# 用户当前档的 156 状态：completed 1 / pending 2
c = FakeConn({"quests": {"156": {"id": 156, "status": 3, "completed_step": 1,
                                 "pending_step": 2, "pending_step_data": {}}}})

# A1 自动接取六个子任务
changed = Q.q156_ensure_shops(c)
assert changed, "应从 0 接取 6 个子任务"
for s in Q.Q156_SHOPS:
    st = c.state["quests"].get(str(s))
    assert st and st.get("status") == 3 and st.get("pending_step") == 1, (s, st)
p513 = cmd_pushes(c, 513)
assert len(p513) == 6, ("应推 6 个 513 Start", len(p513))
print("A1 OK：25101-25106 已接（pending 1），推 513 x6")
# 幂等
assert Q.q156_ensure_shops(c) is False, "重复调用应无变化"

# A2 六个店铺光点逐一点击（district_event 115603..115608）
# ★ 2026-10-26：现在点击只播 AVG，子任务等客户端尾触发器（115646-651）
#   回来才完成（避免 156 提前进 step3 导致 AVG 尾自查失败）。
EVENTS = {25101: 115603, 25102: 115604, 25103: 115605,
          25104: 115606, 25105: 115607, 25106: 115608}
TAILS = {25101: 115646, 25102: 115647, 25103: 115648,
         25104: 115649, 25105: 115650, 25106: 115651}
import quests as Q2
for sq, ev in EVENTS.items():
    ok = Q.on_district_marker(c, ev)
    assert ok, ("光点 %s 应被受理" % ev, sq)
    st = c.state["quests"].get(str(sq))
    assert st.get("status") == 3, ("点击后应等 AVG 尾，不应立刻完成", sq, st)
    fired_tid = Q._q156_shop_avg_trigger(c, sq)
    assert fired_tid and fired_tid in c.state["fired_interact_triggers"], \
        ("该店铺应播过场景", sq, fired_tid)
    assert Q.q156_on_shop_avg_tail(c, TAILS[sq]), ("尾触发器应受理", sq)
    st = c.state["quests"].get(str(sq))
    assert st.get("status") == 4, ("AVG 尾回来后子任务完成", sq, st)
print("A2 OK：六店铺点击各播 AVG，尾触发器回来才收子任务")

# A3 六店齐 -> AVG 22115（115663）+ 156 进第 3 步
q156 = c.state["quests"]["156"]
assert q156.get("pending_step") == 3, ("156 应进第 3 步", q156)
assert 115663 in c.state["fired_interact_triggers"], "应播收尾 AVG 115663"
p528 = cmd_pushes(c, 528)
assert any(s32 == [[528], [156, 3]] for s32, _ in p528), "应推 528 StartStep(156,3)"
print("A3 OK：收尾 AVG 115663 + 156 -> 第 3 步（报告）")

# A4 第 3 步：点警察本部光点 115609（generic 路径）-> AVG 12116（trigger 115659）
c.state["fired_interact_triggers"] = list(c.state["fired_interact_triggers"])
ok = Q.on_district_marker(c, 115609)
assert ok, "115609 应被受理"
q156 = c.state["quests"]["156"]
assert q156.get("completed_step") == 3 and q156.get("pending_step") == 0, q156
assert 115659 in c.state["fired_interact_triggers"], "应播报告场景 115659"
print("A4 OK：第 3 步光点 -> completed=3 窗口 + AVG 115659")

print()
print("================ B) 礼盒发放/迁移 ================")
import rewards as RW

# B1 单发（幂等）
c2 = FakeConn({"items": {}, "currencies": {}, "item_slot_next": 1})
RW.grant_result(c2, RW.resolve_group(1041013), tag="test")
# 直接调 design 的幂等包装
import design as D2
D2._grant_giftbox_now(c2, 99, 1041013)
got = c2.state["granted_giftbox_triggers"]
assert "99:1041013" in got, got
before = copy.deepcopy(c2.state.get("items"))
D2._grant_giftbox_now(c2, 99, 1041013)          # 重复
assert c2.state.get("items") == before, "幂等：不应双发"
print("B1 OK：_grant_giftbox_now 发放 + 幂等")

# B2 老档迁移：31 个礼盒一次补发（固定样本 = 2026-10-11 迁移前真实队列；
# 生产档已于 18:45 迁移完毕、队列清空，不能再依赖实时存档）。
PEND_31 = [1000101, 1000102, 1000160, 1041001, 1041002, 1041003, 1041004,
           1041005, 1041006, 1000152, 1000103, 1000151, 1000104, 1041007,
           1041008, 1041009, 1041010, 1041011, 1041012, 1000105, 1020001,
           1010501, 1000154, 1000106, 1000157, 1000153, 1010502, 1020002,
           1020515, 1020501, 1041013]
c3 = FakeConn({"items": {"131": {"a": 15, "slot": 4, "bp": 2}},
               "currencies": {}, "item_slot_next": 30,
               "pending_giftboxes": list(PEND_31)})
n = RW.settle_pending_giftboxes(c3)
assert n >= 30, ("应补发全部积压礼盒", n)
it = c3.state.get("items") or {}
assert it.get("1014"), "シェラザードの推薦状（1014）应到账"
assert it.get("308001"), "妨害石英（308001）应到账"
assert c3.state.get("pending_giftboxes") == [], "迁移后队列应清空"
assert RW.settle_pending_giftboxes(c3) == 0, "重复调用应 0"
print("B2 OK：补发 %d 个礼盒；1014 x%s / 308001 x%s / 队列清空"
      % (n, (it.get("1014") or {}).get("a"), (it.get("308001") or {}).get("a")))

print()
print("================ C) 战斗挨打伤害 ================")
efo = B.enemy_first_order(None)
c4 = FakeConn({
    "atb": [[efo, 15.0, 0.0], [0, 10.0, 5.0]],   # 怪先手
    "battle_mobs": {"roles": [21], "spds": [15.0]},
    "role_hp": [4756], "role_hp_initial": [4756], "role_hp_max": [4756],
    "cp": {},
})
ok = B.on_action_request(c4)
assert ok, "111 敌方分支应出手"
# 203 在 uint32 桶；攻击数据（diff_hp/role_update）在 225 的 strings
att = [u32 for _, u32, _, _ in c4.pushes if u32 and u32[0] and u32[0][0] == 203]
assert att, ("应推 203 动作包", [(u32 or [None])[:1] for _, u32, _, _ in c4.pushes][:8])
raw = "\n".join(s for _, _, _, strs in c4.pushes if strs
                for row in strs for s in row)
dmg = 4756 - c4.state["role_hp"][0]
# ③⁸⁸：敌方伤害改走属性公式（不再是最大血 4%）；这里只验
# 账本/飘字/role_update 三处一致，且至少 1 点。
assert dmg >= 1, ("敌方攻击应至少造成 1 点伤害", dmg)
assert '"diff_hp":-%d' % dmg in raw, \
    ("225 包里应有 diff_hp=-%d" % dmg, raw[:200])
assert '"hp":%d' % (4756 - dmg) in raw, \
    ("role_update 里应有新血量 %d" % (4756 - dmg), raw[:200])
assert c4.state["cp"].get(efo) == B.CP_INIT + B.CP_GAIN_ATTACK, c4.state["cp"]
print("C OK：怪打我 = -%d（属性公式），余血 %d"
      % (dmg, c4.state["role_hp"][0]))

print()
print("ALL OK")
