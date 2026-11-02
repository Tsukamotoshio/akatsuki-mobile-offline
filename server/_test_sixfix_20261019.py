# -*- coding: utf-8 -*-
"""2026-10-19 用户六项实报回归。

1) 453 魔獣退治战后剧情太慢（60451 → 1.5s）；455 战后 60452 同批。
2) 10512 巨石の砦・西区画・中級－１ 通关后没完成（未点任务光点直接进本
   → explore_qid 缺失）→ 按通关 section 兜底落账 + 一次性自愈。
3) 战斗训练困难/噩梦左下角宝箱进度不到 100% → 每组用各自 _checkCount。
4) 训练奖励"已领取"= 実績页 一括受取 的共享状态（无代码改动；这里只校验
   进度修好后困难组奖励成就会被补授）。
5) 世界BOSS 打死后面板分数 0 → 10 分钟测试周期恢复为官服每日 06:00，
   并做旧 cycle 值迁移（保留当天 total/best）。
6) 455 行方不明の学芸員：太陽の砦 内剧情链（50063/50065/50067/50109 →
   60452 剧情战 → 145511）由服务器在楼层就绪时按 pending 步驱动。
"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import achv as A
import battle as B
import challenge as CH
import quests as Q

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


HERE = os.path.dirname(os.path.abspath(__file__))
real = json.load(open(os.path.join(HERE, "save_state.json"), encoding="utf-8"))


def find(c, cmd, mod=None):
    for x in reversed(c.pushes):
        if mod is not None and x[0] != mod:
            continue
        if x[1] and x[1][0] and x[1][0][0] == cmd:
            return x
    return None


# ---- 1) 战后剧情延迟 ------------------------------------------------------
assert B._post_battle_delay(60451) == 1.5, "453 战后剧情应 1.5s"
assert B._post_battle_delay(60452) == 1.5, "455 剧情战应 1.5s"
assert B._post_battle_delay(60400) == 5.0, "其它剧情战保持 5s"
assert Q.STORY_BATTLE_CHECK.get(60452) == 455, Q.STORY_BATTLE_CHECK
print("1) 60451/60452 → 1.5s，60452→quest 455 ok")

# ---- 2) 10512 通关兜底落账 -------------------------------------------------
# 用户已要求把 10512 退回"未接之前"（存档里已删除），这里注入一个
# "已接/步1"的合成状态验证兜底逻辑（不依赖实时存档）。
Q10512_ACCEPTED = {"10512": {"id": 10512, "status": 3, "completed_step": 0,
                             "pending_step": 1, "pending_step_data": {}}}


def conn_with_10512():
    c_ = FakeConn(copy.deepcopy(real))
    c_.state.setdefault("quests", {}).update(copy.deepcopy(Q10512_ACCEPTED))
    return c_


c = conn_with_10512()
out = Q.finish_explore_for_section(c, 5136)
assert out == [10512], out
q = c.state["quests"]["10512"]
assert int(q["completed_step"]) == 2 and int(q["pending_step"]) == 0, q
assert find(c, 530) is not None, "应推 530 CompleteStep"
# 不匹配的 section 不动任务
c2 = conn_with_10512()
assert Q.finish_explore_for_section(c2, 9999) == []
assert int(c2.state["quests"]["10512"]["pending_step"]) == 1
print("2) 10512 section 5136 通关兜底落账 ok（等公会報告）")

# ---- 3) 训练困难/噩梦宝箱门槛（各组的 _checkCount） ------------------------
c5 = FakeConn(copy.deepcopy(real))
prog = A.progress_map(c5)
for g, needs in ((1060, (18, 27, 30)), (1160, (19, 29, 33)),
                 (1260, (19, 29, 33)), (1080, (19, 26, 30)),
                 (1180, (21, 29, 33)), (1300, (45, 82, 90))):
    for i, need in enumerate(needs):
        got = prog.get(g * 100 + i + 1)
        assert got and got[1] == need, (g, i, got, need)
# 已满星的困难组：登录自愈补授三个宝箱成就（旧实现写死 45/82/90 → 永不授）
# 注意：实时存档可能已被（用户重启后的）登录自愈补授过，先清掉以验证补授逻辑。
for aid in ("106001", "106002", "106003", "116001", "116002", "116003",
            "126001", "126002", "126003"):
    (c5.state.get("achievements") or {}).pop(aid, None)
added = A.sync_progress(c5, silent=True)
for aid in (106001, 106002, 106003, 116001, 116002, 116003,
            126001, 126002, 126003):
    assert aid in added, (aid, added)
# 未满的噩梦组不授
assert "118001" not in c5.state["achievements"]
# InitData 百分比：已授的困难宝箱=100%
per = {x["id"]: x["per"]
       for x in json.loads(A.init_json(c5))["percentage"]}
assert per[106001] == 100 and per[106003] == 100, per
print("3) 训练组 checkCount + 补授 + 100%% ok")

# ---- 5) 世界BOSS 周期：每日 JST 06:00 + 旧档迁移 ---------------------------
c6 = FakeConn({"challenge": {"cycle": 2987362, "cycle_ver": 1,
                             "total": 30000, "best": 10000000,
                             "boss_hp": 0, "boss_killed": True,
                             "day": "20261019", "free": 0, "pending": []}})
CH._tick(c6)
ch = c6.state["challenge"]
assert ch["cycle_ver"] == 2 and ch["cycle"] < 100000, ch
assert ch["total"] == 30000 and ch["best"] == 10000000, ch
# 新周期跨日 → 清零 + BOSS 回满
c7 = FakeConn({"challenge": {"cycle_ver": 2,
                             "cycle": CH._cycle_index() - 1,
                             "total": 500, "guild_total": 500,
                             "best": 123, "boss_hp": 0, "pending": []}})
CH._tick(c7)
ch7 = c7.state["challenge"]
assert ch7["total"] == 0 and ch7["guild_total"] == 0 and ch7["best"] == 0, ch7
assert ch7["boss_hp"] == CH.BOSS_HP_MAX, ch7
assert 0 < CH._cycle_remain() <= CH.CYCLE_SECONDS
assert CH.CYCLE_SECONDS == 86400
print("5) 每日 06:00 周期 + 旧档迁移 ok")

# ---- 6) quest 455 太阳之砦剧情链 -------------------------------------------
c8 = FakeConn(copy.deepcopy(real))
c8.state["dungeon_instance"] = 19
c8.state["dungeon_section"] = 5072
c8.state["quests"]["455"] = {"id": 455, "status": 3, "completed_step": 2,
                             "pending_step": 3, "pending_step_data": {}}
c8.state.pop("q455_story", None)
c8.state["fired_interact_triggers"] = []
assert Q.on_floor_ready_455(c8) is True, "进太陽の砦应启动步3剧情"
q = c8.state["quests"]["455"]
assert int(q["completed_step"]) == 3 and int(q["pending_step"]) == 0, q
assert 50063 in c8.state["fired_interact_triggers"]
assert 3 in c8.state["q455_story"]["fired"]
# 直接跑后续阶段（正常由 9s 计时器串起来）
assert Q._q455_stage(c8, 4) is True
q = c8.state["quests"]["455"]
assert int(q["completed_step"]) == 4 and int(q["pending_step"]) == 0, q
assert 50065 in c8.state["fired_interact_triggers"]
assert Q._q455_stage(c8, 5) is True
assert 50067 in c8.state["fired_interact_triggers"]
assert Q._q455_stage(c8, 6) is True
q = c8.state["quests"]["455"]
assert int(q["pending_step"]) == 6, q
# 50109 = 步6 进行中场景（Ctype2），由 set_step(6) 自动推
assert 50109 in c8.state["fired_interact_triggers"] or find(c8, 512) is not None
# 重复触发不重播
assert Q._q455_stage(c8, 3) is False
print("6) 455 剧情链（3→4→5→6 + 50109）ok")

print("ALL OK")
