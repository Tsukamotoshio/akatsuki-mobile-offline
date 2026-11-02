"""レイドバトル（challenge.py）离线测试：272→784+榜单 / 528→开战 /
结算→786 / BC 付费 / 529→785。"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import challenge as CH
import currency as C
import handlers as H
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


def find(c, cmd, mod=R.C_CHALLENGE):
    for x in reversed(c.pushes):
        if x[0] == mod and x[1] and x[1][0] and x[1][0][0] == cmd:
            return x
    return None


# ---- 1) 272 sync：784（8 int + 1 str）+ 787/788/789 ------------------------
c = FakeConn(copy.deepcopy(real))
c.state.pop("challenge", None)
H.h_challenge(c, [[272]], [], [], [])
p = find(c, 784)
assert p is not None, "272 → 784"
assert len(p[2][0]) == 8, "784 恰 8 int: %d" % len(p[2][0])
assert len(p[3]) == 1 and len(p[3][0]) == 1, "784 恰 1 str"
assert p[2][0][2] == 3, "剩余免费=3"
assert find(c, 787) is not None and find(c, 788) is not None and find(c, 789) is not None, "应推三个榜单"
p788 = find(c, 788)
assert len(p788[2][0]) == len(p788[3][0]) * 2, "788 ints==strs*2"
print("1) 272 同步+榜单 ok（784/787/788/789）")

# ---- 2) 528 免费出击：StartBattle(type=2) + 免费-1 -------------------------
H.h_challenge(c, [[528]], [], [[0]], [])
p = find(c, 201, R.C_BATTLE)
assert p is not None, "应推 StartBattle(201)"
assert c.state["challenge"]["free"] == 2, "免费 3→2"
assert c.state.get("battle_type") == 2, "battle_type=2"
# ✅ 防回归（2026-10-16 实机根因）：mob_group_id 必须真实存在于客户端
# mob_group 设计表（自造 999001 → SetBattleRole row=null → NullRef → 不进战斗）。
import battle as _B2
_wire_group = json.loads(p[3][0][0])["mob_group_id"]
assert _wire_group == _B2.MOB_GROUP_ID, _wire_group
assert c.state["battle_mobs"]["group"] == _B2.MOB_GROUP_ID
print("2) 528 免费出击 ok（type=2 开战）")

# ---- 3) 结算：伤害落账 + 786 + 名次推进 + 奖励 -----------------------------
c.state["challenge_dmg"] = 120000
H.h_challenge(c, [[272]], [], [], [])     # 再同步一次（无害）
st_before = c.state["challenge"]["rank"]
_before_total = int(c.state["challenge"].get("total") or 0)
_before_best = int(c.state["challenge"].get("best") or 0)
CH.on_battle_end(c)
st = c.state["challenge"]
# ③⁷⁹o：挑战分数 = 原始伤害/1000（客户端按 ×1000 显示）
assert st["total"] == _before_total + 120, st
assert st["guild_total"] == _before_total + 120, st
assert st["best"] >= max(_before_best, 120000), st
# ③⁸⁰：前三名固定机器人（900/500/200万），玩家名次固定第 4（rank=3）
assert st["rank"] == 3, ("前三名固定机器人，玩家应 rank=3（4位），实得 %s"
                         % st["rank"])
p = find(c, 786)
assert p is not None and len(p[3][0]) == 1, "786 应推奖励 JSON"
granted = json.loads(p[3][0][0])
# ③⁷⁸续2：786 = 参加賞（design rewardType4：403 鍛冶職人バッジ箱 / 242 ミラ /
# 261 強化箱）。旧的 61/62/63 是「分隊経験値」占位，已废弃。
assert [g["id"] for g in granted] == [403, 242, 261], "参加賞应为 403/242/261: %s" % granted
print("3) 结算 ok：total=+120（原始 120000/1000）rank=%s 参加賞=%s"
      % (st["rank"], granted))

# ---- 4) 2026-10-27 用户第 3 条：世界BOSS **不允许 BC 追加** --------------
# 每天只有 3 次免费；即使客户端发 paid=1 也不扣 BC、不开战，回 text 155。
c2 = FakeConn(copy.deepcopy(real))
c2.state.pop("challenge", None)
C._set(c2, 1, 500)
H.h_challenge(c2, [[528]], [], [[1]], [])
p = find(c2, 65535)
assert p is not None and p[2][0][0] == 155, "付费挑战应回 65535[155]: %s" % (p,)
assert C.get(c2, 1) == 500, "BC 不允许被扣（现 %s）" % C.get(c2, 1)
assert int(c2.state["challenge"].get("paid") or 0) == 0
# 免费次数用尽后也不能付费：free=0 + paid=1 → 仍然拒绝
c2.state["challenge"]["free"] = 0
H.h_challenge(c2, [[528]], [], [[1]], [])
assert C.get(c2, 1) == 500
# 784 的 cashCount 恒 0（不再显示 BC 追加花费）
H.h_challenge(c2, [[272]], [], [], [])
p784 = find(c2, 784)
assert p784[2][0][5] == 0, "cashCount 应为 0: %s" % (p784[2][0],)
print("4) 世界BOSS 仅免费 3 次：BC 追加被拒（65535[155]，cashCount=0）")

# ---- 5) 529 reward_get → 785（2 int + **1 个字符串桶里 2 个字符串**）------
# ③⁷⁹（2026-10-17 用户："世界BOSS的报酬领取点了没反应"）：客户端
# PlayerChallengeClientCmdRT.build 只 pop strings[0]；ChallengeRewardGetReply
# 要求 strargs.Count==2 才处理。发成两个桶 → 只收到 1 个字符串 → 直接 return。
# ③⁷⁹e：奖励改成"10 分钟周期重置时结算"——未重置点没有 pending，只能拿 786
# 参加賞；重置后 529 一次性领取已结算的 share/guild。
# ⑤-a 未到重置点
H.h_challenge(c, [[529]], [], [], [])
p = find(c, 785)
assert p is not None and len(p[2][0]) == 2, "785 布局"
assert len(p[3]) == 1 and len(p[3][0]) == 2, "785 必须是 1 桶 2 字符串: %s" % (p[3],)
assert p[3][0][0] == "[]" and p[3][0][1] == "[]", \
    "未重置时不该有 share/guild 奖励: %s" % (p[3][0],)
assert p[2][0] == [0, 0], p[2][0]
print("5a) 未重置 → 529 只能拿空（参加賞走 786）")

# ⑤-b 模拟周期边界：cycle 退一格，529 先 _tick 结算上一周期
st5 = c.state["challenge"]
st5["cycle"] = 0               # 远早于当前周期 → 保证 _tick 会结算
st5["total"] = 2999            # 上一周期成绩（新シェア最低档 3000，未达成）
st5["guild_total"] = 120000
H.h_challenge(c, [[529]], [], [], [])
p = find(c, 785)
assert p is not None and len(p[2][0]) == 2, "785 布局"
assert len(p[3]) == 1 and len(p[3][0]) == 2, "785 必须是 1 桶 2 字符串: %s" % (p[3],)
# 2999 分：シェア最低档 3000 未达成 → "[]"；ギルド档 300…8000 全达成
# ⚠️ ③⁷⁹b：必须是 Lua 表式**数组**（[[…]]）——对象形式会被客户端
# LuaTableConverter 的嵌套 List 分支 throw（实机 "decode json error"）。
assert p[3][0][0] == "[]", "2999 分不该有シェア奖励: %s" % p[3][0][0]
guild_tables = json.loads(p[3][0][1])
assert isinstance(guild_tables, list) and guild_tables, guild_tables
guild_granted = guild_tables[0]
assert guild_granted and all(g["id"] not in (61, 62, 63)
                             for g in guild_granted), guild_granted
# 785 的两个 int = 上一周期的成绩（不是清零后的本周期）
assert [int(x) for x in p[2][0]] == [2999, 120000], p[2][0]
# 2026-11-02：领取奖励必须即时推 145（BackpackChange），否则客户端背包/
# 鉴定栏要重启后才显示（世界BOSS 玩家实报）。
assert any(x[0] == R.C_BACKPACK and x[1] and x[1][0] and x[1][0][0] == 145
           for x in c.pushes), "529 领取必须推 145 刷新背包/鉴定栏"
# ③⁷⁹o：领取后必须立刻重推 784（rewardsGot=0），否则客户端按钮状态
# （報酬受取灰 / 出撃可点）要退出面板再进才更新。
p784b = find(c, 784)
assert p784b is not None and p784b[2][0][3] == 0, \
    "领完奖励应立刻推 784 rewardsGot=0: %s" % (p784b[2][0] if p784b else None)
# 周期重置：进度清零 / BOSS 回满 / 快照领完即清
st5b = c.state["challenge"]
assert st5b["total"] == 0 and st5b["guild_total"] == 0, st5b
assert st5b["boss_hp"] == CH.BOSS_HP_MAX, st5b
assert not st5b.get("pending"), st5b
# ⑤-c 同一周期再点 529 → 不能再领
H.h_challenge(c, [[529]], [], [], [])
p = find(c, 785)
assert p[3][0][0] == "[]" and p[3][0][1] == "[]", \
    "不能重复领取: %s" % (p[3][0],)
print("5) 529 周期奖励 ok（未重置空 / 重置后 guild %s / 不能重复领）"
      % guild_granted)

# ---- 6) 世界BOSS 曜日对位（③⁷⁹ 用户实图标注） ----------------------------
# 图标文件 servers/_worldboss7_icons/<曜日>_<role>_bmXXX.png 实锤。
_want = [
    (990300, "ダークレジェンド・アルファ"),   # 月
    (990302, "レッドヴィラージ"),             # 火
    (990301, "デスムーン・アルファ"),         # 水
    (990303, "ルジョウ"),                     # 木
    (990304, "アークデーモン"),               # 金
    (990305, "ゴールデンスターク"),           # 土
    (990306, "ブランバット"),                 # 日
]
_got = [(r, nm) for r, _atk, _spd, nm in CH.WEEKDAY_BOSSES]
assert _got == _want, "曜日对位不符: %s" % (_got,)
print("6) 世界BOSS 曜日对位 ok")

# ---- 7) ③⁷⁹e 10 分钟周期：进度清零 / BOSS 回满 / 奖励按周期快照 ----------
c7 = FakeConn(copy.deepcopy(real))
c7.state.pop("challenge", None)
H.h_challenge(c7, [[272]], [], [], [])
st7 = c7.state["challenge"]
assert st7.get("cycle") is not None, st7
base7 = CH._cycle_index()
# 同一周期内：伤害累计、不产生 pending
st7["total"] = 5000000
st7["guild_total"] = 5000000
st7["boss_hp"] = 123
assert CH._pending(c7) == [], "未到重置点不该有可领奖励"
# 模拟跨周期（没有新的战斗）→ tick 结算一次
st7["cycle"] = base7 - 1
CH._tick(c7)
pend = st7.get("pending") or []
assert len(pend) == 1, pend
snap = pend[0]
assert snap["cycle"] == base7 - 1, snap
assert snap["total"] == 5000000 and snap["guild_total"] == 5000000, snap
assert snap["share"] and snap["guild"], snap
assert st7["total"] == 0 and st7["guild_total"] == 0, st7
assert st7["boss_hp"] == CH.BOSS_HP_MAX, st7
# 再跨一个空周期：不会产生空快照、旧快照还在
st7["cycle"] = base7 - 2
CH._tick(c7)
assert len(st7.get("pending") or []) == 1, st7.get("pending")
# 784：rewardsGot=1（已有结算好的奖励）
H.h_challenge(c7, [[272]], [], [], [])
p = find(c7, 784)
assert p[2][0][3] == 1, "有 pending 时 rewardsGot 应为 1: %s" % (p[2][0],)
# 529 一次性领取 → 两个 tab 都有奖励；领完不能再领
H.h_challenge(c7, [[529]], [], [], [])
p = find(c7, 785)
share_tables = json.loads(p[3][0][0])
guild_tables7 = json.loads(p[3][0][1])
assert share_tables and guild_tables7, (share_tables, guild_tables7)
assert not (st7.get("pending") or []), st7.get("pending")
print("7) 10 分钟周期 ok（500 万 → share %d 档 / guild %d 档，领完即清）"
      % (len(snap["share"]), len(snap["guild"])))

# ---- 8) 工会个人排名：562 的 contribution = 挑战分数（③⁷⁹o） ---------------
import guild as G
c8 = FakeConn(copy.deepcopy(real))
c8.state.pop("challenge", None)
c8.state["guild"] = {"name": "TestGuild", "uid": "g-local-1"}
CH._st(c8)["total"] = 12345
G.push_members(c8)
p = find(c8, 562, R.C_GUILD)
assert p is not None, "应推 562 members"
fill = json.loads(p[3][0][0])
assert list(fill.values())[0].get("contribution") == 12345, fill
print("8) 工会个人排名 contribution=12345 ok")

print()
print("ALL OK — レイドバトル（Challenge）通过")
