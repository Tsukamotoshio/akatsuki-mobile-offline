# -*- coding: utf-8 -*-
"""quest 857 故事层入口（section 1010 → floor 65068_00000）自测（2026-10-20）。

用户实报"退治任务还是卡住了"：857 的步3-5 在故事层 65068_00000，但公都
（instance 22）的探索地列表只有 5175-5195，玩家没有入口。
数据实锤：
  * dgn_section_info 1010 =「公都地下水道」（_secNameId 600012，与 instance
    22 同名；无难度后缀的故事入口行）；
  * section_floors / floor_mobs / floor_interacts 有 65068_00000；
  * quest_floor_rev: 857 → 65068_00000；层内压力板 185728/185730。

覆盖：
  E1 857 步3/4（或步3完的 between）→ GetList(22) 顶部追加 section 1010；
  E2 步5（回城报告）/其它城市 → 不追加；
  E3 floors_of(1010) = ["65068_00000"]；
  E4 handler S_GET_LIST(22) 的 payload 第一条就是 1010（enable=true）。
"""
import os
import sys
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D
import dungeon as DG


class FakeConn:
    def __init__(self, quest):
        self.state = {"quests": {"857": quest}}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


def q(pend, comp):
    return {"id": 857, "status": 3, "completed_step": comp,
            "pending_step": pend}


# 数据前提
assert D.section(1010) and D.section(1010).get("_secNameId") == 600012
assert D.text(600012) == "公都地下水道"
_qfr = json.load(open(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "quest_floor_rev.json"),
    encoding="utf-8"))
assert _qfr.get("857") == ["65068_00000"]

# E1 步3/4 与 between 3/4 → 追加 1010（between-4 = 补播 12725 的入口）
for pend, comp in ((3, 2), (4, 3), (0, 3), (0, 4)):
    c = FakeConn(q(pend, comp))
    assert DG._story_sections_for_list(c, 22) == [1010], (pend, comp)
print("E1 OK：857 步3/4（及 between 3/4）→ 公都列表追加 section 1010")

# E2 步5 报告阶段 / 其它城市 → 不追加
assert DG._story_sections_for_list(FakeConn(q(5, 4)), 22) == []
assert DG._story_sections_for_list(FakeConn(q(3, 2)), 20) == []
print("E2 OK：报告阶段/其它城市不追加剧情入口")

# E3 floors_of(1010) → 故事层 65068_00000
c = FakeConn(q(3, 2))
c.state["dungeon_section"] = 1010
assert DG.floors_of(c) == ["65068_00000"], DG.floors_of(c)
print("E3 OK：section 1010 -> floor 65068_00000")

# E4 handler S_GET_LIST(22) payload：1010 在第一条且 enable=true
c = FakeConn(q(3, 2))
DG.handler(c, [[DG.S_GET_LIST], [22]], [])
payload = None
for _m, _u32, _u64, _s32, _strs in c.pushes:
    if _s32 and _s32[0] == [DG.C_LIST]:
        payload = json.loads(_strs[0][0])
assert payload is not None, c.pushes
assert payload[0]["1"] == 1010 and payload[0]["8"] is True, payload[:3]
assert 1010 not in [row["1"] for row in payload[1:]], "1010 重复"
print("E4 OK：GetList(22) 首条 = 1010（enable），普通探索地后续照旧")

print("ALL OK")
