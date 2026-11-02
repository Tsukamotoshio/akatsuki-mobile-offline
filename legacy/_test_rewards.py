"""自测：奖励引擎（rewards.py）+ 破坏箱 278 / 采掘 515 / 鉴定 27-28 协议。

用 FakeConn 直调 handler，不碰网络、不落盘（quests.persist 被替换）。
规则见 rewards.py 头注释（giftbox 全发 + drops 挑一池抽 N；itemdrop 抽一格）。
"""
import copy
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import currency as C
import dungeon as DU
import items as IT
import rewards as RW

import quests as Q
Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state or {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def cmds(conn):
    """回调里所有 push 的一级命令字。"""
    out = []
    for _, u32, s32, _ in conn.pushes:
        if u32 and u32[0]:
            out.append(u32[0][0])
        elif s32 and s32[0]:
            out.append(s32[0][0])
    return out


def last_s32(conn, cmd):
    for _, u32, s32, strings in reversed(conn.pushes):
        if s32 and s32[0] and s32[0][0] == cmd:
            return s32, strings
    return None, None


# ---- 1) giftbox 直接项全发：5001 = 7 种耀晶片 ----------------------------
res = RW.resolve_group(5001)
assert res is not None
assert res["currency"] == {32: 3, 33: 3, 34: 3, 35: 3, 36: 2, 37: 2, 38: 2}, res
assert not res["items"] and not res["roles"]
print("1) giftbox 5001 耀晶片 OK:", res["currency"])

# ---- 2) itemdrop 抽一格（权重池）：99 = みっしぃ推荐状 --------------------
random.seed(7)
picks = {}
for _ in range(120):
    r = RW.resolve_group(99)
    assert len(r["items"]) == 1, r          # 一次只出一格
    (iid, amt), = r["items"].items()
    assert iid in (1110, 1111, 1113, 1114, 1116, 1117, 1118), iid
    assert 1 <= amt <= 3, amt
    picks[iid] = picks.get(iid, 0) + 1
assert len(picks) >= 3, picks               # 随机性（不是每次同一格）
print("2) itemdrop 99 抽池 OK，120 次命中", len(picks), "种推荐状")

# ---- 3) giftbox 多池语义（2026-11-02 鉴定审计） --------------------------
# 29101 每日补给盒：说明「以下補給品を獲得」→ 四个池**全部**发放
r = RW.resolve_group(29101, force=1)
assert r["currency"] and r["items"] and r["roles"], r
print("3a) giftbox 29101 全部池 OK:", r["currency"], r["items"], r["roles"])

# 29119 装備パック：说明「緑武器か緑防具を1つ」→ 仍然只从两个池里挑一个
random.seed(3)
seen = set()
for _ in range(60):
    r = RW.resolve_group(29119, force=1)
    got = [i for i, n in r["items"].items() if n]
    assert len(got) == 1, r                 # 只出一件
    seen.add(got[0])
assert len(seen) >= 2, seen                 # 两个池都被抽到过
print("3b) giftbox 29119 择一 OK，命中:", sorted(seen))

# ---- 4) 容器鉴定：75551 琥耀色のキューブⅠ -> itemdrop 20701 --------------
# 2026-10-12 深夜9：itemdrop 改**全条目发放**（用户报"原木破片鉴定产出有点少"）
# —— 一行就是可获内容清单（客户端奖励预览也是全列）。
r = RW.identify_container(75551)
assert r and r["items"], r
assert all(iid in (75601, 75602, 75301, 75451, 75501)
           for iid in r["items"]), r["items"]
assert RW.identify_container(19997) is None          # 非容器（AP 充能）不处理
print("4) 容器 75551 鉴定 OK（全条目）->", r["items"])

# ---- 5) 背包页签：class=8 -> 6（未鉴定袋）--------------------------------
assert IT.bag_for_item(75551) == 6
assert IT.bag_for_item(19997) == 3      # 深夜10：普通获得进倉庫·普通(3)
c = FakeConn({"quests": {}, "currencies": {}})
IT.grant(c, 75551, 2)
assert c.state["items"]["75551"]["bp"] == 6
assert '"6"' in IT.sync_json(c)             # 同步 JSON 按 bp=6 分组
print("5) 容器入未鉴定袋(bp=6) OK，sync:", IT.sync_json(c)[:100])

# ---- 6) 鉴定全流程（IdentifyReq 处理）------------------------------------
c = FakeConn({"quests": {}, "currencies": {}})
c.state["items"] = {"75551": {"a": 2, "slot": 1, "bp": 6},
                    "19997": {"a": 1, "slot": 2, "bp": 2}}
payload, lines = RW.identify_all(c)
assert payload is not None and lines
assert "75551" not in c.state["items"]      # 容器被消耗
assert "19997" in c.state["items"]          # 普通物品不动
ident = payload["identify"]
assert set(ident.keys()) == {"item", "currency", "role"}, ident.keys()
assert ident["item"], ident
pushes = cmds(c)
print("6) 鉴定 OK：payload =", json.dumps(payload, ensure_ascii=False)[:120])
print("   pushes:", pushes)

# 鉴定结果确实入账：itemdrop 20701 抽一格 x2 -> items 或靠角色/货币
gained = c.state["items"]
assert len([k for k in gained if k != "19997"]) >= 1 or c.state["currencies"], gained

# ---- 7) 破坏箱 278 协议：box 5001（耀晶片箱）------------------------------
c = FakeConn({"quests": {}, "currencies": {}})
DU.interact_info = lambda conn, uid: {"kind": 12, "box": 5001}
DU.handler(c, [[2], [112000183, 12, 3, 3]], [["0", "0", "0"]])
s32, strings = last_s32(c, DU.C_BREAK_BOX)
assert s32 and s32[1][0] == 112000183 and s32[1][1] == 12, s32
assert strings[0][0] == "1" and strings[0][1] == "2" and strings[0][2] == "5001", strings
assert C.get(c, 35) == 3                    # 风耀晶片 +3（5001 的 35:3）
assert 258 in cmds(c)
print("7) 破坏箱 278 OK：", strings[0], "| 钱包 35 =", c.state["currencies"]["35"])

# ---- 8) 采掘 515 协议：岩石 51001 -> 鉱石の欠片Ⅰ..Ⅳ 里出一格 -------------
random.seed(11)
c = FakeConn({"quests": {}, "currencies": {}})
DU.interact_info = lambda conn, uid: {"kind": 3, "salvage": 51001}
DU.handler(c, [[2], [103000129, 3, 3, 3]], [["1", "0", "0"]])
s32, strings = last_s32(c, DU.C_SALVAGE)
assert s32 and s32[0][0] == 515
assert strings[0][0] == "51001" and strings[0][1] == "1", strings
info = json.loads(strings[0][2])
assert info["item"], info
(iid_s, amt), = info["item"].items()
assert int(iid_s) in (75002, 75003, 75004, 75005) and amt == 1, info
# 落袋：容器应进未鉴定袋
assert c.state["items"][iid_s]["bp"] == 6, c.state["items"]
print("8) 采掘 515 OK：", iid_s, "x", amt, "-> bp",
      c.state["items"][iid_s]["bp"])

# ---- 9) 采掘失败：salvage 2（_failRate=100）------------------------------
c = FakeConn({"quests": {}, "currencies": {}})
DU.interact_info = lambda conn, uid: {"kind": 3, "salvage": 2}
DU.handler(c, [[2], [103000129, 3, 3, 3]], [["1", "0", "0"]])
s32, strings = last_s32(c, DU.C_SALVAGE)
assert strings[0][1] == "0", strings        # 失败
assert not c.state.get("items"), c.state.get("items")
print("9) 采掘失败路径 OK：", strings[0][:2])

# ---- 10) 战斗奖励：role 100129（exp 20 / 耀晶片 35:18 / 掉落 80039 x1）---
import battle as B
c = FakeConn({"quests": {}, "currencies": {}, "roles_owned": [201],
              "battle_mobs": {"roles": [100129], "uids": ["u1"], "group": 129,
                              "lv": 1, "spds": [15.0]}})
r1 = B.reward_json(c, True)
assert r1["exps"]["0"][0]["exp"] == 20, r1["exps"]
assert len(r1["exps"]["0"]) == 2, r1["exps"]        # 角色 + 主石英两条
assert r1["sepiths"] == {"35": 18}, r1["sepiths"]
# 晚⑮：giftbox 的非货币槽也要发（giftbox129 = itemdrop80039 + item 304001×1）
assert r1["items"] == {"80039": 1, "304001": 1}, r1["items"]
assert C.get(c, 35) == 18
assert c.state["items"]["80039"]["a"] == 1
# 幂等：再调一次不再重复发
r2 = B.reward_json(c, True)
assert r2["sepiths"] == {"35": 18}
assert C.get(c, 35) == 18
print("10) 战斗奖励 OK：", {k: r1[k] for k in ("sepiths", "items")})

# ---- 10b) 关底 BOSS 掉落（下午⑰）：group 3214 → itemdrop 3214 全槽 ----------
# 用户实锤"咪西是关底BOSS直接掉落的"：宝物庫 BOSS 设计表并行编号——
# mob_group 3214 ↔ itemdrop 3214 = ブローチ108/フォト109/マグ110 各×2。
import battle as B2
c = FakeConn({"quests": {}, "currencies": {}, "roles_owned": [201],
              "dungeon_instance": 108, "dungeon_section": 3203,
              "battle_mobs": {"roles": [100252], "uids": ["u1"], "group": 3214,
                              "lv": 1, "spds": [16.0], "cls": 2}})
rb = B2.reward_json(c, True)
assert rb["items"].get("108") == 2 and rb["items"].get("109") == 2 \
    and rb["items"].get("110") == 2, rb["items"]
assert rb["items"].get("80009") == 1, rb["items"]       # ドン様的玄米仍在
assert "112" not in rb["items"], rb["items"]            # BOSS 不掉节钥匙
print("10b) 关底BOSS掉落 OK：", {k: rb["items"][k] for k in ("108", "109", "110", "80009")})
# 同一 BOSS 在非探索地（剧情战）不触发组掉落
c2 = FakeConn({"quests": {}, "currencies": {}, "roles_owned": [201],
               "battle_mobs": {"roles": [100252], "uids": ["u1"], "group": 3214,
                               "lv": 1, "spds": [16.0], "cls": 2}})
rb2 = B2.reward_json(c2, True)
assert not rb2["items"].get("108"), rb2["items"]
print("10b2) 剧情战不触发组掉落 OK：", rb2["items"])

# ---- 11) 角色升级曲线（level 111 / ival 起点 201）------------------------
curve = RW.level_curve(111)
assert curve and curve["lv_max"] >= 30, curve
cap1 = curve["cap"](1)
assert cap1 > 0, cap1
c = FakeConn({"quests": {}})
c.state["role_lv"] = {"201": {"lv": 1, "xp": cap1 - 5}}   # 老档 rid 键（兼容回退）
old, new, ups = RW.add_role_exp(c, 201, 20)
assert old == 1 and new == 2 and ups == 1, (old, new, ups)
# 写入迁移到实例 uid 键（2026-10-12 深夜7）
assert c.state["role_lv"]["role-local-201"]["xp"] == 15, c.state["role_lv"]
assert "201" not in c.state["role_lv"], c.state["role_lv"]
print("11) 升级曲线 OK：lv1(cap %s) +20 -> lv%s xp15" % (cap1, new))

# ---- 12) 鉴定 RPC 27 -> 28（handlers.h_backpack）-------------------------
import handlers as H
random.seed(5)
c = FakeConn({"quests": {}, "currencies": {}})
c.state["items"] = {"75551": {"a": 1, "slot": 4, "bp": 6}}
H.h_backpack(c, [[27], [0]], [[77]], [], [])
# 找到 28 回包
found = None
for _, u32, s32, strings in c.pushes:
    if u32 and u32[0] and u32[0][0] == 28:
        found = (u32, strings)
assert found, c.pushes
u32, strings = found
assert u32[1] == [0, 0], u32           # [主errno, 鉴定errno] 都必须 0
body = json.loads(strings[0][0])
assert set(body["identify"].keys()) == {"item", "currency", "role"}, body
print("12) 鉴定 RPC 27->28 OK：", json.dumps(body, ensure_ascii=False)[:110])

# ---- 13) RoleDefs 等级覆盖（role sync 用）--------------------------------
import player_data as PD
c = FakeConn({"quests": {}})
c.state["role_lv"] = {"201": {"lv": 7, "xp": 0}, "302": {"lv": 5, "xp": 0}}
assert PD.role_def(201, c)["level"] == 7
assert PD.role_def(302, c)["level"] == 5
assert PD.role_def(201)["level"] == 1      # 无 conn -> 默认
stack_ok = all(PD.role_def(r, c) is not PD.ROLE_DEFS[r]
               for r in (201, 302))        # 不能污染原表
assert stack_ok
print("13) role sync 等级覆盖 OK（201->7 / 302->5，原表未被改）")

print("ALL OK")
