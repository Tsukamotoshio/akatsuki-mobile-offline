# -*- coding: utf-8 -*-
"""③⁸⁰（2026-10-18 批次 D）回归测试。

覆盖：
  D1 BUFF 重复施放 = 刷新回合/属性不叠加（月光蝶 1322154）
  D2 微笑 AT+15 的 model 跳字 = AT UP（status 8057，不是 905）
  D3 世界BOSS 周期结算时「ベストレコード」清零
  D4 排行榜只保留前三位固定机器人（900万/500万/200万），工会榜相同
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B
import challenge as CH
import quests as Q
import rpc_ids as R

Q.persist = lambda conn: None

SWAP = {"6601": {"1322171": 1322172, "1322191": 1322192,
                 "1322201": 1322202}}
ROSTER = [2505, 302, 62112, 62006]
MOONLIGHT = 1322154          # 月光蝶・SP（莉夏）
MOON_IDS = {514, 522, 11163, 709}


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn(deploy=None):
    c = FakeConn({"deploy": list(deploy or ROSTER), "craft_swap": SWAP})
    spec = {"roles": [100128], "uids": ["t-100128"], "group": 1, "lv": 1,
            "spds": [16.0], "hps": [50000.0], "atk": [9301],
            "atk_list": [9301]}
    B.run_auto_battle(c, spec)
    n = max(4, (max(B.PLAYER_ORDERS) + 1) if B.PLAYER_ORDERS else 1)
    c.state["role_hp"] = [5000] * n
    c.state["role_hp_max"] = [5000] * n
    return c


def casts(c, caster, skill):
    c.pushes = []
    ok = B.on_player_attack(
        c, [json.dumps([caster + 1]), json.dumps([caster + 1]),
            json.dumps(skill), json.dumps({"x": 3, "y": 4})], False)
    assert ok, "on_player_attack 返回 False（skill %s）" % skill


# ---- D1：月光蝶连放两次 → pstatus 每个 id 只保留一条、属性不叠加 --------
c = make_conn()
caster = 2                    # ROSTER[2] = 62112 莉夏
casts(c, caster, MOONLIGHT)
seq = (c.state.get("pstatus") or {}).get(str(caster)) or []
for sid in MOON_IDS:
    n = sum(1 for it in seq if int(it.get("id") or 0) == sid)
    assert n == 1, ("第一次施放后 %s 应只有 1 条，实得 %d（%s）"
                    % (sid, n, [(x.get("id"), x.get("left")) for x in seq]))
flat1, pct1 = B._attr_mods(c, caster)
spd1, str1 = pct1.get(10, 0), pct1.get(6, 0)
casts(c, caster, MOONLIGHT)
seq = (c.state.get("pstatus") or {}).get(str(caster)) or []
for sid in MOON_IDS:
    n = sum(1 for it in seq if int(it.get("id") or 0) == sid)
    assert n == 1, ("第二次施放后 %s 变成 %d 条（叠加了）" % (sid, n))
flat2, pct2 = B._attr_mods(c, caster)
assert pct2.get(10, 0) == spd1, ("SPD%% 叠加了：%s → %s"
                                 % (spd1, pct2.get(10, 0)))
assert pct2.get(6, 0) == str1, ("STR%% 叠加了：%s → %s"
                                % (str1, pct2.get(6, 0)))
# 第二次施放必须对每个状态先推 514 Remove（客户端计数才会归零）
removed = set()
for mod, u32, s32, strs in c.pushes:
    if (mod == R.C_STATUS and u32 and u32[0] == [514]
            and len(u32) > 1 and u32[1]):
        removed.add(int(u32[1][0]))
missing = MOON_IDS - removed
assert not missing, ("刷新时缺少 514 Remove：%s" % sorted(missing))
print("D1 OK：月光蝶重放 → 刷新回合（514+513），属性不叠加")


# ---- D2：微笑 AT+15 的 status = 8057（AT UP），不是 905 ----------------
c2 = make_conn()
efo = B.enemy_first_order(c2)
B._quest_arts_only = lambda conn: False
c2.pushes = []
B.on_player_attack(
    c2, [json.dumps([1]), json.dumps([efo + 1]),
         json.dumps(B.PLAYER_ATK_SKILL), json.dumps({"x": 7, "y": 4})], False)
found = None
post = None
for mod, u32, s32, strs in c2.pushes:
    if mod != R.C_BATTLE or not u32 or u32[0] != [225]:
        continue
    for blk in (strs or []):
        for s in (blk or []):
            if not s or not s.startswith("["):
                continue
            try:
                arr = json.loads(s)
            except ValueError:
                continue
            for it in (arr if isinstance(arr, list) else []):
                if not isinstance(it, dict):
                    continue
                if it.get("skill") == B.PLAYER_ATK_SKILL:
                    found = it
                elif it.get("skill") == 100000:      # battle_at：AT UP 附加演出
                    # wa215 起 100000 也用于 CP 飘字；AT UP 那条带 status
                    _ai = (it.get("attackees_info") or {}).get("0") or {}
                    if _ai.get("status"):
                        post = it
assert found, "未找到攻击演出包（225）"
# 主攻击的 attackees_info 只能有真正的目标（不能把出手者卷进来，否则
# 客户端让出手者播受击动作、飞道具会朝自己演 —— 爆雷符实机症状）
assert "0" not in (found.get("attackees_info") or {}), \
    ("主攻击不应包含出手者：%s" % (found.get("attackees_info") or {}).keys())
assert post, "未找到 AT UP 附加演出（skill 100000）"
ai = (post.get("attackees_info") or {}).get("0") or {}
ids = [int((x.get("status") or {}).get("id") or 0)
       for x in (ai.get("status") or [])]
assert 8057 in ids, ("AT UP status 8057 未随附加演出下发：%s" % ids)
assert 905 not in ids, ("不应再挂 CP 状态的 905：%s" % ids)
# 2026-10-18 用户实报"AT UP 之前还跳 MISS"：MissFTHandler 的条件是
# `!DamageArgs.IsHit`，is_hit=false 必然先飘 MISS。skill 100000 的
# _formulaType=1 → IsInjured=false，且没有 HP diff，所以把 is_hit 设为
# true 不会播放受击/血条，只会让 StatusFTHandler 正常飘 AT UP(60)。
assert ai.get("is_hit") is True, ("AT UP 演出必须 is_hit=true 以防 MISS：%s" % ai)
# 2026-10-22 用户："AT UP 以后没有 +CP30 跳字"——恢复 CP 飘字（实际增量）
assert ai.get("show_cp_diff") is True, ("应发 CP 飘字：%s" % ai)
assert int(ai.get("diff_cp") or 0) > 0, ("CP 飘字应为正增量：%s" % ai)
print("D2 OK：微笑 AT+15 → 独立 100000 演出 status 8057 + CP 飘字（is_hit=true）")


# ---- D3：周期结算 → best（ベストレコード）清零 -----------------------------
c3 = FakeConn({"challenge": {
    "cycle": CH._cycle_index() - 1, "cycle_ver": 2, "best": 1234567,
    "total": 4000000, "guild_total": 30000,
    "boss_hp": 0, "boss_killed": True, "day": CH._game_day(),
    "free": 3, "paid": 0, "pending": [], "rank": 3}})
CH._tick(c3)
st = c3.state["challenge"]
assert int(st.get("best") or 0) == 0, ("best 未清零：%s" % st.get("best"))
assert int(st.get("total") or 0) == 0
assert int(st.get("guild_total") or 0) == 0
assert int(st.get("boss_hp") or 0) == CH.BOSS_HP_MAX
assert st.get("pending"), "周期结算应生成 pending 奖励快照"
print("D3 OK：周期结算 → total/guild/best 清零，奖励快照已生成")


# ---- D4：排行榜只留前三位机器人；没打不上榜；打过按伤害排序 ----------
# 个人/好友榜的「ベストレコード」列直接显示原始 hs → 机器人 900万/500万/200万
for r, hs in enumerate((9_000_000, 5_000_000, 2_000_000)):
    ro = CH._robot(r)
    assert int(ro["hs"]) == hs, ("机器人 %d 伤害应为 %s，实得 %s"
                                 % (r, hs, ro["hs"]))


def _rank_payloads(c):
    got = {}
    for mod, u32, s32, strs in c.pushes:
        if mod == R.C_CHALLENGE and u32:
            got[int(u32[0][0])] = (s32, strs)
    return got


# (a) 没打（best=0）→ 只发 3 个机器人，玩家不上榜
c4a = FakeConn({"challenge": {"total": 0, "guild_total": 0, "rank": 0,
                              "best": 0, "cycle": CH._cycle_index()},
                "guild": {"name": "テストギルド", "uid": "g-local-1"},
                "player_name": "エステルヨシュア"})
CH._rankings(c4a)
g0 = _rank_payloads(c4a)
f0 = [json.loads(x) for x in ((g0[787][1] or [[]])[0] or [])]
assert len(f0) == 3, ("没打时好友榜应只有 3 条机器人，实得 %d：%s"
                      % (len(f0), f0))
assert [x["hs"] for x in f0] == [9_000_000, 5_000_000, 2_000_000], f0
t0 = (g0[788][0] or [[]])[0]
assert len(t0) == 6, ("没打时总榜应只有 3 条，实得 %d" % (len(t0) // 2))
assert [t0[1], t0[3], t0[5]] == [9_000_000, 5_000_000, 2_000_000], t0
gs0 = (g0[789][1] or [[]])[0]
assert len(gs0) == 3, ("没打时公会榜应只有 3 条机器人公会：%s" % gs0)

# (b) best=5,000,000（与第 2 名机器人同分）→ 玩家排 rank 2，名字取 player_name
c4 = FakeConn({"challenge": {"total": 3000, "guild_total": 2500,
                             "rank": 3, "best": 5_000_000,
                             "cycle": CH._cycle_index()},
               "guild": {"name": "テストギルド", "uid": "g-local-1"},
               "player_name": "エステルヨシュア"})
CH._rankings(c4)
got = _rank_payloads(c4)
# 787 好友榜：3 机器人 + 自己 = 4 条，按 hs 降序（同分机器人在前）
f = [json.loads(x) for x in ((got[787][1] or [[]])[0] or [])]
assert len(f) == 4, ("好友榜应 4 条，实得 %d：%s" % (len(f), f))
assert [x["hs"] for x in f] == [9_000_000, 5_000_000, 5_000_000, 2_000_000], f
assert f[2]["uid"] == "challenge-me" and f[2]["rank"] == 2, f[2]
# 788 总榜：ints = 4×2，名次按排序动态分配
t_ints = (got[788][0] or [[]])[0]
t_strs = [json.loads(x) for x in ((got[788][1] or [[]])[0] or [])]
assert len(t_ints) == 8, ("总榜应 4 条，实得 %d" % (len(t_ints) // 2))
assert [t_ints[1], t_ints[3], t_ints[5], t_ints[7]] == \
    [9_000_000, 5_000_000, 5_000_000, 2_000_000], t_ints
assert t_strs[2]["playername"] == "エステルヨシュア", t_strs[2]
assert [x["rank"] for x in f] == [0, 1, 2, 3], f
# 789 公会榜：机器人 9000/5000/2000 + 自己 2500 → 排序后 9000,5000,2500,2000
g_ints = (got[789][0] or [[]])[0]
g_strs = (got[789][1] or [[]])[0]
assert len(g_ints) == 8 and len(g_strs) == 4, (g_ints, g_strs)
assert [g_ints[1], g_ints[3], g_ints[5], g_ints[7]] == [9000, 5000, 2500, 2000], \
    g_ints
assert [g_ints[0], g_ints[2], g_ints[4], g_ints[6]] == [0, 1, 2, 3], g_ints
assert g_strs[2].startswith("テストギルド@"), g_strs
print("D4 OK：没打不上榜；打过按ベストレコード排序；名字取 player_name")

print("BATCH D ALL OK")
