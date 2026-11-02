"""2026-10-16 批次：装备穿脱 33/34、装备不堆叠、+9 转生、饰品页签、迁移拆件。"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import currency as C
import handlers as H
import items as IT
import player_data as PD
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
UID = "role-local-201"   # 测试用角色（与 _test_equip 同）


def find(c, cmd, module=None):
    module = module if module is not None else R.C_BACKPACK
    for x in reversed(c.pushes):
        if x[0] == module and x[1] and x[1][0] and x[1][0][0] == cmd:
            return x
    return None


def find_slot(c, iid):
    for k, r in (c.state.get("items") or {}).items():
        if str(k).split("@", 1)[0] == str(iid):
            return int(r.get("slot")), k
    return None, None


def wipe(c, *iids):
    """清掉背包里指定 id 的记录（用户存档会变，测试要确定性）。"""
    ids = {str(int(i)) for i in iids}
    st = c.state.get("items") or {}
    for k in [k for k in list(st.keys())
              if str(k).split("@", 1)[0] in ids]:
        del st[k]


def bag_uids(c, iid):
    st = c.state.get("items") or {}
    return ["item-%s" % r["slot"] for k, r in st.items()
            if str(k).split("@", 1)[0] == str(int(iid))]


def c33(c, eqt, bp, slot, eqid, uid=UID, rid=888):
    H.h_backpack(c, [[33], [eqt, bp, slot, eqid]], [[rid]], [], [[uid]])


# ---- T1 装备类不堆叠（每件独立一格） -------------------------------------
c = FakeConn(copy.deepcopy(real))
n0 = IT.count(c, 401500)
IT.grant(c, 401500, 2)
n1 = IT.count(c, 401500)
recs = IT._recs(c, 401500)
assert n1 == n0 + 2, "数量应 +2：%s -> %s" % (n0, n1)
assert all(int(r.get("a") or 0) == 1 for _k, r in recs[-2:]), \
    "新发装备应各自单件记录：%s" % [(k, r.get("a")) for k, r in recs[-2:]]
print("T1 OK：装备独立发放（共 %d 条记录，新 2 条 a=1）" % len(recs))

# ---- T2 饰品页签 = 倉庫·装备(4)（不再放不可见的 7） ------------------------
assert IT.bag_for_item(65162) == 4, "class4（饰品）应进页签 4"
print("T2 OK：饰品 bag_for_item -> 4")

# ---- T3 穿装（武器）-------------------------------------------------------
c = FakeConn(copy.deepcopy(real))
slot, _k = find_slot(c, 401500)      # cls12 武器
assert slot, "401500 不在背包"
a_before = IT.count(c, 401500)
c33(c, 1, 2, slot, 401500)
p = find(c, 34)
assert p is not None, "33 → 34 必须回包"
assert p[1][1] == [0], "34 应成功：%s" % (p[1][1],)
ei = (c.state.get("equip_items") or {}).get(UID) or {}
assert (ei.get("1") or {}).get("iid") == 401500, "equip_items 应记上：%s" % ei
assert IT.count(c, 401500) == a_before - 1, "背包应少 1 件"
# ③⁸⁰ 続：穿装备**不改 equip_ovr**（它只记 +9 转生）；物品进
# equipment_item，RoleData.equipment[0] 保持设计基准 500001。
assert not (c.state.get("equip_ovr") or {}).get("201"), \
    "穿装不应写 equip_ovr：%s" % c.state.get("equip_ovr")
assert find(c, 561, module=R.C_ROLE) or any(
    x[0] == R.C_ROLE for x in c.pushes), "应推角色同步"
d = PD.role_def(201, c, uid=UID)
assert (d.get("equipment_item") or {}).get("1", {}).get("iid") == 401500, \
    "role_def.equipment_item 应含武器：%s" % d.get("equipment_item")
assert (d.get("equipment") or [0])[0] == 500001, \
    "equipment[0] 应保持设计基准：%s" % d.get("equipment")
print("T3 OK：穿武器（背包-1、equipment_item/equipment 已更新）")

# ---- T4 脱装 --------------------------------------------------------------
c33(c, 1, 1, 0, 0)
p = find(c, 34)
assert p[1][1] == [0]
assert IT.count(c, 401500) == a_before, "脱下应回背包"
ei = (c.state.get("equip_items") or {}).get(UID) or {}
assert not (ei.get("1") or {}).get("iid"), "equip_items 应清空槽 1"
d = PD.role_def(201, c, uid=UID)
assert not (d.get("equipment_item") or {}).get("1"), "role_def 应无武器"
print("T4 OK：脱装（回背包、界面字段清除）")

# ---- T5 换件（旧件自动回背包） --------------------------------------------
c33(c, 1, 2, find_slot(c, 401500)[0], 401500)
a_mid = IT.count(c, 401500)
wipe(c, 410000)                      # 自备第二把（他的存档随时在变）
IT.grant(c, 410000, 1)
s2, _k = find_slot(c, 410000)        # cls12 另一把
c33(c, 1, 2, s2, 410000)
ei = (c.state.get("equip_items") or {}).get(UID) or {}
assert (ei.get("1") or {}).get("iid") == 410000, "应换上 410000"
assert IT.count(c, 401500) == a_mid + 1, "旧武器应回背包"
print("T5 OK：换件（旧件自动归还）")

# ---- T6 类别不匹配 → 34 errno=1 且不改账 ----------------------------------
c = FakeConn(copy.deepcopy(real))
slot4, _k = find_slot(c, 65162)      # cls4 饰品
c33(c, 1, 2, slot4, 65162)           # 当武器装 → 应拒
p = find(c, 34)
assert p is not None and p[1][1] == [1], "应回 34 errno=1：%s" % (p[1][1],)
assert not ((c.state.get("equip_items") or {}).get(UID) or {}).get("1"), \
    "拒绝时不应改账"
print("T6 OK：类别不匹配拒绝（且必回包不卡 UI）")

# ---- T7 +9 转生：1+9 → 2+0（ovr=next、+值归零、收 up+9 成本） ---------------
c = FakeConn(copy.deepcopy(real))
C.grant(c, 16, 100000)
m0 = C.get(c, 16)
IT.grant(c, 75051, 5)
i0 = IT.count(c, 75051)
# ovr 必须是设计武器 500001 的 next 链成员（③⁸⁰ 続：穿脱的 item id 不再
# 写进这里；这里直接用基准行模拟"当前 1 阶"）
c.state.setdefault("equip_ovr", {})["201"] = [500001, 400001]
c.state.setdefault("equip_lv", {})["201"] = [9, 0]
H.h_backpack(c, [[35], [1]], [[777]], [], [["role-local-201"]])
p = find(c, 36)
assert p[1][1] == [0, 0], "应成功：%s" % (p[1][1],)
assert ((c.state.get("equip_ovr") or {}).get("201") or [0])[0] == 500002, \
    "应转生到 next（500002）：%s" % c.state.get("equip_ovr")
assert (c.state.get("equip_lv") or {}).get("201")[0] == 0, "+值应归零"
assert m0 - C.get(c, 16) == 2000, "应扣 up+9 成本 2000 米拉"
assert i0 - IT.count(c, 75051) == 5, "应扣素材 75051 x5"
print("T7 OK：+9 转生 → next 装备 + 归零（成本已收）")

# ---- T8 迁移：旧堆积拆件 + bp7→4 ------------------------------------------
c = FakeConn(copy.deepcopy(real))
wipe(c, 65162, 999999)                            # 用户又玩出的新记录先清掉
st = c.state.setdefault("items", {})
st["65162"] = {"a": 6, "slot": 99901, "bp": 7}
st["999999"] = {"a": 3, "slot": 99902, "bp": 7}   # 不存在 id？兜底 class0→正常留
n = IT.migrate_bags(c)
recs = IT._recs(c, 65162)
assert len(recs) == 6 and all(int(r.get("a") or 0) == 1 for _k, r in recs), \
    "65162 应拆成 6 条单件：%s" % [(k, r.get("a")) for k, r in recs]
assert all(int(r.get("bp") or 0) == 4 for _k, r in recs), \
    "bp 应迁到 4"
print("T8 OK：迁移拆件（6 条 a=1 / bp=4，改动 %s）" % n)


def c97(c, ttype, role_uid, target, mats, rid=777):
    H.h_backpack(c, [[97], [ttype]], [[rid]], [],
                 [[role_uid, target] + list(mats)])


def c99(c, ttype, eqt, keep, role_uid, target, mats, rid=778):
    H.h_backpack(c, [[99], [ttype, eqt, keep]], [[rid]], [],
                 [[role_uid, target] + list(mats)])


# ---- T9 强化：经验累计 + 升级 + level.id=LevelGroup（2026-10-16 修复） ------
#   410000：level_ival 每级 500；素材 401500（eg=0，lv0 → 每件 +250）
c = FakeConn(copy.deepcopy(real))
wipe(c, 410000, 401500)
IT.grant(c, 410000, 1)
tslot, _ = find_slot(c, 410000)
IT.grant(c, 401500, 4)
c97(c, 0, "", "item-%s" % tslot, bag_uids(c, 401500))    # 4×250=1000
p = find(c, 98)
assert p is not None and p[1][1][:2] == [0, 0], "98 应成功：%s" % (p,)
assert p[1][1][2] == 1, "应升级（1000/每级500 → Lv2）：%s" % (p[1][1],)
_k, rec = IT._rec_by_slot(c, tslot)
lvl = ((rec.get("attr") or {}).get("enhancement") or {}).get("level") or {}
assert lvl.get("id") == 1002 and lvl.get("lv") == 2 and lvl.get("xp") == 0, \
    "level 应为 {id:1002,lv:2,xp:0}：%s" % lvl
pk = find(c, 145)
assert pk and '"id":1002' in (pk[3][0][0] if pk[3] and pk[3][0] else ""), \
    "145 推送里 level 必须带 id=1002"
assert IT.count(c, 401500) == 0, "4 个素材应被消耗"
print("T9 OK：强化 1000exp→Lv2（每级500）+ level.id=1002 + 145 推送")

# ---- T10 穿着中装备强化（97 带 roleUid；目标在原背包槽） --------------------
c = FakeConn(copy.deepcopy(real))
wipe(c, 410000, 401500)
IT.grant(c, 410000, 1)
tslot, _ = find_slot(c, 410000)
c33(c, 1, 2, tslot, 410000)              # 穿上
ei_rec = ((c.state.get("equip_items") or {}).get(UID) or {}).get("1") or {}
assert int(ei_rec.get("slot") or 0) == tslot
wipe(c, 401500)                          # 穿装可能把旧武器还回背包，再清一次
IT.grant(c, 401500, 2)
c97(c, 0, UID, "item-%s" % tslot, bag_uids(c, 401500))   # 穿着中直接强化
ei_rec = ((c.state.get("equip_items") or {}).get(UID) or {}).get("1") or {}
lvl = ((ei_rec.get("attr") or {}).get("enhancement") or {}).get("level") or {}
assert lvl.get("id") == 1002 and lvl.get("lv") == 1 and lvl.get("xp") == 0, \
    "穿着中强化 +500=每级500 → Lv1(xp0)：%s" % lvl
assert any(x[0] == R.C_ROLE for x in c.pushes), "应推 561（role sync）"
d = PD.role_def(201, c, uid=UID)
lvl2 = ((((d.get("equipment_item") or {}).get("1") or {}).get("attrs")
         or {}).get("enhancement") or {}).get("level") or {}
assert lvl2.get("id") == 1002 and lvl2.get("lv") == 1 and lvl2.get("xp") == 0, \
    "equipment_item 的 level 应带 id 且同步 lv/xp：%s" % lvl2
print("T10 OK：穿着中强化（+500→Lv1 + 561 推送 + equipment_item.level.id）")

# ---- T11 炼成（满级）：产出上位稀有度 + 目标消耗 -----------------------------
c = FakeConn(copy.deepcopy(real))
wipe(c, 410000, 401500)
IT.grant(c, 410000, 1,
         attr={"enhancement": {"equipped_times": -1,
                               "max_equipped_times": -1,
                               "level": {"id": 1002, "lv": 5, "xp": 0}}})
tslot, _ = find_slot(c, 410000)
IT.grant(c, 401500, 1)
c99(c, 0, 1, 0, "", "item-%s" % tslot, bag_uids(c, 401500)[:1])
p = find(c, 100)
assert p is not None and p[1][1][:2] == [0, 0], "100 应回 [0,0,result]：%s" % (p,)
result = p[1][1][2] if len(p[1][1]) > 2 else 0
assert result, "应产出新装备 id"
assert IT.count(c, result) >= 1, "产物应入包"
assert IT._rec_by_slot(c, tslot)[1] is None, "目标本体应被消耗"
print("T11 OK：炼成 满级 410000 → %s（已入包、本体消耗）" % result)

# ---- T12 炼成拒绝也必须回包 + 日志（未满级） --------------------------------
c = FakeConn(copy.deepcopy(real))
wipe(c, 410000)
IT.grant(c, 410000, 1)
tslot, _ = find_slot(c, 410000)
c99(c, 0, 1, 0, "", "item-%s" % tslot, [])
p = find(c, 100)
assert p is not None and p[1][1] == [0, 1], "未满级应回 100 [0,1]：%s" % (p,)
print("T12 OK：炼成未满级拒绝（必回包）")

# ---- T13 迁移：旧 level 缺 id 自动补 LevelGroup ------------------------------
c = FakeConn(copy.deepcopy(real))
st = c.state.setdefault("items", {})
st["410000@t13"] = {"a": 1, "slot": 99991, "bp": 4,
                    "attr": {"enhancement": {"level": {"lv": 0, "xp": 500}}}}
c.state.setdefault("equip_items", {})["role-local-201"] = {
    "1": {"iid": 410000, "slot": 99992,
          "attr": {"enhancement": {"level": {"lv": 2, "xp": 10}}}}}
IT.migrate_bags(c)
l1 = st["410000@t13"]["attr"]["enhancement"]["level"]
l2 = c.state["equip_items"]["role-local-201"]["1"]["attr"]["enhancement"]["level"]
# ①c 补 id + ①d 归位（Lv0 攒了 500 = 每级 500 → Lv1 xp0）
assert l1.get("id") == 1002 and l1.get("lv") == 1 and l1.get("xp") == 0, \
    "背包记录应补 id 并归位：%s" % l1
assert l2.get("id") == 1002 and l2.get("lv") == 2, "穿着记录应补 id：%s" % l2
print("T13 OK：迁移补 level.id + 归位（背包 Lv1 / 穿着 Lv2）")

# ---- T14 複製体 uid 归属纠正（2026-10-16 实机：点"穿着中装备"被拒） ----------
#   客户端 _rolesItem 对複製体有"借用本体装备"回退 → 发来的 role 是
#   "role-local-201#99" 这种複製体 uid（ei 键其实在 "role-local-201"）。
c = FakeConn(copy.deepcopy(real))
wipe(c, 410000, 401500)
IT.grant(c, 410000, 1)
tslot, _ = find_slot(c, 410000)
c33(c, 1, 2, tslot, 410000)              # 穿上（ei 键 = role-local-201）
wipe(c, 401500)
IT.grant(c, 401500, 2)
n_role0 = sum(1 for x in c.pushes if x[0] == R.C_ROLE)
c97(c, 0, UID + "#99", "item-%s" % tslot, bag_uids(c, 401500))  # 複製体式 uid
p = find(c, 98)
assert p is not None and p[1][1][:2] == [0, 0], "98 应成功：%s" % (p,)
assert p[1][1][2] == 1, "2 素材=+500 → Lv1（每级500）：%s" % (p[1][1],)
ei_rec = ((c.state.get("equip_items") or {}).get(UID) or {}).get("1") or {}
lvl = ((ei_rec.get("attr") or {}).get("enhancement") or {}).get("level") or {}
assert lvl.get("id") == 1002 and lvl.get("lv") == 1 and lvl.get("xp") == 0, \
    "归属纠正后应落在本体记录（Lv1 xp0）：%s" % lvl
assert sum(1 for x in c.pushes if x[0] == R.C_ROLE) > n_role0, \
    "应按 owner 补推 561（複製体 uid 推不出角色，必须用 owner）"
print("T14 OK：複製体 uid → 本体记录归属纠正（Lv1 落账 + 561）")

# ---- T15 存档自愈：强化经验按 level_ival 模型归位（③⁷⁶c） --------------------
c = FakeConn(copy.deepcopy(real))
stt = c.state.setdefault("items", {})
stt["401500@t15"] = {"a": 1, "slot": 99981, "bp": 4,
                     "attr": {"enhancement": {"level": {"id": 1001, "lv": 3,
                                                        "xp": 750}}}}
stt["410000@t15"] = {"a": 1, "slot": 99982, "bp": 4,
                     "attr": {"enhancement": {"level": {"id": 1002, "lv": 0,
                                                        "xp": 500}}}}
IT.migrate_bags(c)
l1 = stt["401500@t15"]["attr"]["enhancement"]["level"]
l2 = stt["410000@t15"]["attr"]["enhancement"]["level"]
# 緋紅丸（每级100、上限5）：3级已花300 + 750 = 1050 → Lv5 xp550
assert l1.get("lv") == 5 and l1.get("xp") == 550, \
    "緋紅丸 Lv3(750) 应归位 Lv5(550)：%s" % l1
# 410000（每级500）：0级 + 500 → Lv1 xp0
assert l2.get("lv") == 1 and l2.get("xp") == 0, \
    "410000 Lv0(500) 应归位 Lv1(0)：%s" % l2
IT.migrate_bags(c)                      # 幂等
assert l1.get("lv") == 5 and l1.get("xp") == 550, "重跑不变：%s" % l1
print("T15 OK：强化经验归位（750%%→Lv5(550)、Lv0+500→Lv1；幂等）")

# ---- T16 装备回数 ∞（-1）：发放即带 enhancement 块 + 迁移自愈（10-16 实报） ----
c = FakeConn(copy.deepcopy(real))
wipe(c, 65162)
IT.grant(c, 65162, 1)
_k, r = IT._recs(c, 65162)[0]
e = (r.get("attr") or {}).get("enhancement") or {}
assert e.get("equipped_times") == -1 and e.get("max_equipped_times") == -1, \
    "饰品发放应带 ∞ 回数（-1）：%s" % e
assert (e.get("level") or {}).get("id") == 1000, "level.id 应为 1000：%s" % e
stt = c.state.setdefault("items", {})
stt["65482@t16"] = {"a": 1, "slot": 99971, "bp": 4}      # 旧记录：无 attr
IT.migrate_bags(c)
e2 = (stt["65482@t16"].get("attr") or {}).get("enhancement") or {}
assert e2.get("equipped_times") == -1, "迁移应补 ∞ 回数：%s" % e2
assert (e2.get("level") or {}).get("id") == 1000, "迁移应补 level.id：%s" % e2
print("T16 OK：饰品装备回数=∞（发放 + 迁移自愈）")

print()
print("ALL OK — 穿脱/不堆叠/转生/强化id/炼成/迁移/複製体/归位/回数∞ 通过")
