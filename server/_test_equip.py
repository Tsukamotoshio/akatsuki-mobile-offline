"""装备三功能离线测试：35/36（+N 训练）、97/98（强化经验）、99/100（錬成）。"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import currency as C
import handlers as H
import items as IT
import quests as Q
import rpc_ids as R

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


HERE = os.path.dirname(os.path.abspath(__file__))
real = json.load(open(os.path.join(HERE, "save_state.json"), encoding="utf-8"))


def find(c, cmd):
    for x in reversed(c.pushes):
        if x[0] == R.C_BACKPACK and x[1] and x[1][0] and x[1][0][0] == cmd:
            return x
    return None


def calld(c, cmd, arg, strs, rid=777):
    H.h_backpack(c, [[cmd], arg], [[rid]], [], [strs])


# ---- 1) 35：武器 +0→+1（花 ミラ）-----------------------------------------
c = FakeConn(copy.deepcopy(real))
C.grant(c, 16, 10000)
m0 = C.get(c, 16)
calld(c, 35, [1], ["role-local-201"])
p = find(c, 36)
assert p is not None, "35 → 36"
assert p[1][1] == [0, 0], "应成功: %s" % (p[1][1],)
lv = (c.state.get("equip_lv") or {}).get("201")
assert lv and lv[0] == 1, "武器 +1：%s" % (lv,)
m1 = C.get(c, 16)
assert m0 - m1 == 200, "费用 200 ミラ：%s -> %s" % (m0, m1)
print("1) 35 训练 +1 ok（-200 ミラ）")

# 再来一次 → +2
calld(c, 35, [1], ["role-local-201"])
lv = (c.state.get("equip_lv") or {}).get("201")
assert lv[0] == 2, "武器 +2：%s" % (lv,)
print("   再训练 → +%d ok" % lv[0])

# 钱不够 → errno 2
c2 = FakeConn(copy.deepcopy(real))
C._set(c2, 16, 0)
calld(c2, 35, [1], ["role-local-201"])
p = find(c2, 36)
assert p[1][1] == [0, 2], "缺钱应 errno=2: %s" % (p[1][1],)
print("2) 缺钱 errno=2 ok")

# ---- 3) 97：強化（素材 → 目标涨经验）--------------------------------------
c = FakeConn(copy.deepcopy(real))
items = c.state.get("items") or {}
tgt_slot = None
for k, r in items.items():
    if str(k).split("@")[0] == "65162":
        tgt_slot = int(r.get("slot"))
        break
mat_slots = []
for k, r in items.items():
    iid = str(k).split("@")[0]
    if iid in ("501", "502") and int(r.get("a") or 0) >= 1:
        mat_slots.append(int(r.get("slot")))
    if len(mat_slots) >= 2:
        break
assert tgt_slot and len(mat_slots) >= 2, "素材/目标不存在 tgt=%s mats=%s" % (tgt_slot, mat_slots)
m_a_before = IT.count(c, 501)
calld(c, 97, [0, 1],
      ["", "item-%d" % tgt_slot, "item-%d" % mat_slots[0], "item-%d" % mat_slots[1]])
p = find(c, 98)
assert p is not None and len(p[1][1]) == 3, "98 恰 3 int: %s" % (p[1][1],)
assert p[1][1][0] == 0, "98 应成功"
m_a_after = IT.count(c, 501)
assert m_a_after <= m_a_before, "素材应减少"
tr = IT._rec_by_slot(c, tgt_slot)[1]
enh = (tr.get("attr") or {}).get("enhancement") or {}
print("3) 97 强化 ok：attr.enhancement=%s（lvUp=%s）" % (enh, p[1][1][2]))
assert enh, "应写入 attr.enhancement"

# ---- 4) 99：錬成（满级 → 新物品）------------------------------------------
# 先把目标填到满级
t = json.load(open(os.path.join(HERE, "equipment_tables.json"), encoding="utf-8"))
tiid = IT._key_iid(IT._rec_by_slot(c, tgt_slot)[0])
tei = str(int(((t.get("items") or {}).get(str(tiid)) or {}).get("ei") or 0))
curve = (t.get("exp") or {}).get(str(int(((t.get("enh") or {}).get(tei) or {}).get("eg") or 0))) or {}
cap = max(int(k) for k in curve)
lv = dict(enh.get("level") or {})
lv["lv"] = cap
enh["level"] = lv
tr["attr"]["enhancement"] = enh
tgt_a_before = int(tr.get("a") or 0)
calld(c, 99, [0, 1, 0], ["", "item-%d" % tgt_slot])
p = find(c, 100)
assert p is not None and len(p[1][1]) == 3, "100 恰 3 int: %s" % (p[1][1],)
assert p[1][1][0] == 0 and p[1][1][2] > 0, "应产出新物品: %s" % (p[1][1],)
rec_after = IT._rec_by_slot(c, tgt_slot)[1]
assert rec_after is None or int(rec_after.get("a") or 0) == tgt_a_before - 1, \
    "目标应消耗 1 个（%s -> %s）" % (tgt_a_before, rec_after)
result_id = p[1][1][2]
print("4) 99 錬成 ok：产出了 item %s（目标 %s -> %s）"
      % (result_id, tgt_a_before, "已删" if rec_after is None else rec_after.get("a")))

# ---- 5) 武器熟练度：equip_ovr 脏 item id 自愈（緋紅丸 410000） ------------
# 用户实报"武器熟练度升级出错、防具没问题"：62112 穿着 item 410000
# （緋紅丸），旧穿脱把 item id 写进 equip_ovr。但 equip_ovr 只应存 +9
# 转生后的 equipment 行——410000 不在设计武器 506301 的 next 链上，
# 客户端 HasRow(410000)=false 回退默认剑 506301（有 +N 链）允许训练，
# 服务器按 410000 查不到 upgrade 行 → errno=9。
# 修：穿脱不再写 equip_ovr；读取/训练时不在链上的值回退设计基准。
import player_data as PD                                    # noqa: E402
c5 = FakeConn({
    "deploy": [62112],
    "equip_items": {"role-local-62112": {
        "1": {"iid": 410000, "slot": 2289, "attr": {}}}},
    "equip_ovr": {"62112": [410000, 406302]},
    "equip_lv": {"62112": [3, 4]},
})
C.grant(c5, 16, 10000)
d5 = PD.role_def(62112, c5)
assert d5["equipment"][0] == 506301, \
    ("equipment[0] 应保持设计基准 506301（不是 item id）", d5["equipment"])
assert (d5.get("equipment_item") or {}).get("1", {}).get("iid") == 410000, d5
m_before = C.get(c5, 16)
calld(c5, 35, [1], ["role-local-62112"], rid=62112)
p = find(c5, 36)
assert p is not None and p[1][1] == [0, 0], \
    ("回退基准 506301 后武器 +3→+4 应成功", p[1][1])
assert (c5.state.get("equip_ovr") or {}).get("62112")[0] == 506301, \
    c5.state.get("equip_ovr")
assert C.get(c5, 16) < m_before, "成功训练应扣费"
print("5) 武器熟练度自愈 ok（脏 ovr 410000 → 基准 506301；+3→+4 成功）")

# 穿上新武器：只写 equip_items，**不动 equip_ovr**（装备物品 ≠ 熟练度转生）
c6 = FakeConn({
    "deploy": [62112],
    "equip_items": {"role-local-62112": {}},
    "items": {"410001": {"a": 1, "slot": 3000, "bp": 8}},
})
calld(c6, 33, [1, 0, 3000, 410001], ["role-local-62112"], rid=62112)
assert not (c6.state.get("equip_ovr") or {}).get("62112"), \
    ("穿装不应写 equip_ovr：%s" % c6.state.get("equip_ovr"))
d6 = PD.role_def(62112, c6)
assert (d6.get("equipment_item") or {}).get("1", {}).get("iid") == 410001, d6
assert d6["equipment"][0] == 506301, d6["equipment"]
print("6) 穿脱不改 equip_ovr ok（物品 410001 只在 equipment_item）")

print()
print("ALL OK — 装备（35/97/99）通过")
