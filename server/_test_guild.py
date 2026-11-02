# -*- coding: utf-8 -*-
"""ギルド（guild.py）离线测试：sync / 检索 / 创建 / 申请 / 退出 / 成员 / 编辑。

防回归要点（2026-10-16 实机：检索 304 / 创建 273 无响应）：
  * 560 search：strings 每条一个 GuildSimpleInfo JSON；
  * 529 create：GuildInfo JSON 的 build["1"] 必须存在（Level=>builds[1].level）、
    build keys ⊆ guild_level 表（15 个）、装备设施 4 类 key；创建后必须补推 562
    （SelfGuildRank 依赖 Members[自己]）；
  * 528 sync：有会 → [1]+GuildInfo；有申请 → [2]+SimpleInfo；无 → [0]；
  * 包形 = uint32[[cmd],[ints]] + strings[[strs]]（无 sint32 桶）。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import guild as G        # noqa: E402
import quests as Q       # noqa: E402
import rpc_ids as R      # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state or {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def find(c, cmd, mod=None):
    mod = R.C_GUILD if mod is None else mod
    for x in reversed(c.pushes):
        if x[0] == mod and x[1] and x[1][0] and x[1][0][0] == cmd:
            return x
    return None


# ---- T1 空状态 272 → 528 [0] ------------------------------------------------
c = FakeConn()
G.handle(c, [[272]], [], [], [])
p = find(c, 528)
assert p and p[1][1] == [0], p
print("T1 空 sync [0] OK")

# ---- T2 检索（空关键词 = 全部）→ 560 ---------------------------------------
G.handle(c, [[304]], [], [], [[""]])
p = find(c, 560)
assert p and p[3][0], "应回 560 且非空"
rows = [json.loads(s) for s in p[3][0]]
assert len(rows) == len(G._NPCS), len(rows)
assert all(r["uid"].startswith("npc-guild-") and r["name"] for r in rows)
# 关键词过滤
c.pushes.clear()
G.handle(c, [[304]], [], [], [["月光"]])
p = find(c, 560)
assert len(p[3][0]) == 1 and json.loads(p[3][0][0])["name"] == "月光の剣"
print("T2 检索 560 OK（%d 件，含过滤）" % len(rows))

# ---- T3 创建 273 → 529 GuildInfo + 562 members ------------------------------
c.pushes.clear()
G.handle(c, [[273]], [], [], [["aaaaa", "fdgdgdfgdfg"]])
p = find(c, 529)
assert p, "应回 529"
info = json.loads(p[3][0][0])
assert info["name"] == "aaaaa" and info["ad_text"] == "fdgdgdfgdfg"
assert info["owner_uid"] == G.PLAYER_UID and info["member_count"] == 1
assert info["build"]["1"]["lv"] == 1, "build 1 必须存在且 lv=1"
assert set(int(k) for k in info["build"]) == set(G.BUILD_LOCK_LV), "build key 必须只含 guild_level 真实 key"
# lockLV<=1 的设施（2/3）自动开放
assert info["build"]["2"]["lv"] == 1 and info["build"]["3"]["lv"] == 1
assert info["build"]["13"]["lv"] == 0, "lockLV=2 不应打开"
assert set(int(k) for k in info["build_weapon"]) == {101, 102, 103}
assert set(int(k) for k in info["build_armor"]) == {201, 202, 203}
assert set(int(k) for k in info["build_quartz"]) == {301, 302}
assert info["log"] == {}
m = find(c, 562)
assert m, "创建后必须补推 562（SelfGuildRank 依赖 Members）"
assert m[1][1] == [1, 0]
fill, lst = json.loads(m[3][0][0]), json.loads(m[3][0][1])
assert fill[G.PLAYER_UID]["rank"] == 5
assert lst[G.PLAYER_UID]["uid"] == G.PLAYER_UID
assert c.state["guild"]["name"] == "aaaaa"
print("T3 创建 529+562 OK")

# ---- T4 会后 272 → 528 [1] + GuildInfo + 562 --------------------------------
c.pushes.clear()
G.handle(c, [[272]], [], [], [])
p = find(c, 528)
assert p and p[1][1] == [1], p
assert json.loads(p[3][0][0])["name"] == "aaaaa"
assert find(c, 562)
print("T4 会员 sync [1] OK")

# ---- T5 306 → 562 -----------------------------------------------------------
c.pushes.clear()
G.handle(c, [[306]], [], [], [])
assert find(c, 562)
print("T5 成员列表 562 OK")

# ---- T6 编辑 308（type=2 公告 / type=3 评论）→ 563 ---------------------------
c.pushes.clear()
G.handle(c, [[308], [2]], [], [], [["新しいお知らせ"]])
p = find(c, 563)
assert p and p[1][1] == [2, 0] and p[3][0][0] == "新しいお知らせ", p
assert c.state["guild"]["ad_text"] == "新しいお知らせ"
c.pushes.clear()
G.handle(c, [[308], [3]], [], [], [["コメントです"]])
p = find(c, 563)
assert p and p[1][1][0] == 3 and p[1][1][1] > 0 and p[3][0][0] == "コメントです"
assert c.state["guild"]["comment"] == "コメントです"
print("T6 编辑 563 OK")

# ---- T7 退出 278 → 534 → 再 sync [0] ----------------------------------------
c.pushes.clear()
G.handle(c, [[278]], [], [], [])
assert find(c, 534)
assert "guild" not in c.state
G.handle(c, [[272]], [], [], [])
assert find(c, 528)[1][1] == [0]
print("T7 退出 534 OK")

# ---- T8 申请 274 → 530 → 272 回 [2] + SimpleInfo ----------------------------
c.pushes.clear()
G.handle(c, [[274]], [[1]], [], [["npc-guild-1", "遊撃士協会応援団"]])
p = find(c, 530)
assert p and p[1][1] == [1] and p[3][0][0] == "npc-guild-1"
c.pushes.clear()
G.handle(c, [[272]], [], [], [])
p = find(c, 528)
assert p and p[1][1] == [2], p
assert json.loads(p[3][0][0])["uid"] == "npc-guild-1"
assert "guild_apply" in c.state
print("T8 申请 530 OK")

# ---- T9 创建非法长度 → 65535 [607] ------------------------------------------
c2 = FakeConn()
G.handle(c2, [[273]], [], [], [[""]])
p = find(c2, 65535)
assert p and p[1][1] == [607], p
print("T9 名字校验 607 OK")

# ============ v2（③⁷⁸ 2026-10-17）：捐獻/発動/申請列表 ============
import currency as _CUR  # noqa: E402

# ---- T10 捐獻 281（セピス→施設経験）→ 537 + 持久（sync 里带 xp）------------
c = FakeConn()
G.handle(c, [[273]], [], [], [["测试公会", "ad"]])
c.pushes.clear()
_CUR._set(c, 32, 5000)
# key2 lv1 行 xp: [1,10,1,1,2,2,2] → セピス32 每颗 1 点
G.handle(c, [[281], [0, 2, 32, 300]], [], [], [])
p = find(c, 537)
assert p, "281 应回 537（此前未处理=按钮没反应）"
t, key, lv, xp, gained = p[1][1]
assert (t, key) == (0, 2) and gained == 300 and lv == 1 and xp == 300, p[1][1]
assert p[3][0][0] == G.PLAYER_UID, "537 要带捐赠者 uid（客户端弹 621/622）"
assert _CUR.get(c, 32) == 4700, "应扣 300 セピス"
c.pushes.clear()
G.handle(c, [[272]], [], [], [])
info = json.loads(find(c, 528)[3][0][0])
assert info["build"]["2"]["xp"] == 300, info["build"]["2"]
print("T10 捐獻 537 OK（+300exp / 扣 300 セピス / sync 持久）")

# ---- T11 捐獻不足 → 65535 [606] --------------------------------------------
c.pushes.clear()
_CUR._set(c, 32, 1)
G.handle(c, [[281], [0, 2, 32, 100]], [], [], [])
p = find(c, 65535)
assert p and p[1][1] == [606], p
print("T11 捐獻不足 606 OK")

# ---- T12 公會本部（key1）升 Lv2 → 公会等级 + 新设施解锁 ---------------------
b1 = c.state["guild"]["builds"]["1"]
assert b1["lv"] == 1
b1["xp"] = 3_000_000 - 100                     # key1 lv1 needXP=3,000,000
_CUR._set(c, 32, 100)
c.pushes.clear()
G.handle(c, [[281], [0, 1, 32, 100]], [], [], [])
p = find(c, 537)
assert p[1][1][2] == 2, "应升到 Lv2：%s" % p[1][1]
assert p[1][1][3] == 100, "升级结余 xp=100：%s" % p[1][1]
assert c.state["guild"]["lv"] == 2, c.state["guild"]["lv"]
assert c.state["guild"]["builds"]["13"]["lv"] == 1, "lockLV=2 设施应随公会等级开放"
print("T12 公会本部升 Lv2 OK（解锁 13）")

# ---- T13 発動/停止 288 → 544（2 int=开 / 1 int=关）+ 未解锁拒绝 -------------
c.pushes.clear()
G.handle(c, [[288], [2, 1]], [], [], [])
p = find(c, 544)
assert p and p[1][1] == [2, 1], p
assert c.state["guild"]["builds"]["2"]["active"] is True
c.pushes.clear()
G.handle(c, [[288], [2]], [], [], [])
p = find(c, 544)
assert p and p[1][1] == [2], p
assert c.state["guild"]["builds"]["2"]["active"] is False
c.pushes.clear()
G.handle(c, [[288], [4, 1]], [], [], [])       # key4 lockLV=4 尚未解锁
p = find(c, 65535)
assert p and p[1][1] == [606], p
print("T13 発動/停止 544 OK（开=2int 关=1int / 未解锁 606）")

# ---- T14 申請列表 307 → 562 [0,0] + 空账 -----------------------------------
c.pushes.clear()
G.handle(c, [[307]], [], [], [])
p = find(c, 562)
assert p and p[1][1] == [0, 0] and p[3][0] == ["[]", "[]"], p
print("T14 申請列表 562 OK")

print("ALL OK — ギルド（guild.py）通过")
