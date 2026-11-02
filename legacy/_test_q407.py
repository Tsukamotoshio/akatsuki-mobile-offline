# -*- coding: utf-8 -*-
"""407 麻薬密売調査(2) 步3：目标 105033 ×5 在レミフェリアロッジ第二层。

用户 2026-10-20 实报：步3要求击杀魔兽；目标 role 105033 不在普通楼层
刷怪表里（wiki：レミフェリアロッジ・第二層-2 = スードルードミラージュ ×5）。
这里锁住：点 54703 直接打开 lodge 备战面板（2015，params [18,5196,0]），
第二层地图怪替换成 5 只目标。

⚠️ 不能用 6015（panel_dungeon_select）：客户端
ShowPanelAction 会用 LastCityID 的 DungeonID 覆盖参数，站在森林里
永远只会开森林列表（反编译 L358109-358113）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D      # noqa: E402
import dungeon as DU    # noqa: E402
import quests as Q      # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self):
        self.state = {
            "quests": {"407": {"id": 407, "status": 3,
                               "completed_step": 2, "pending_step": 3,
                               "pending_step_data": {}}},
            "dungeon_section": 5196,
            "dungeon_floor_idx": 1,
            "dungeon_floor_names": ["51401_00001", "51451_00000"],
        }
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


c = FakeConn()
fired = []
orig = D.fire_trigger
D.fire_trigger = lambda conn, tid, *a, **k: fired.append(int(tid))
try:
    assert Q.on_district_marker(c, 54703) is True
    assert fired == [2015], fired
    assert c.state.get("dungeon_instance") == 18, c.state.get("dungeon_instance")
    assert c.state.get("dungeon_section") == 5196, c.state.get("dungeon_section")
    print("Q407a OK：光点 54703 -> 直接打开 lodge 备战（2015 [18,5196,0]）")

    spec = DU.mob_spec_for(c, "101000122")
    assert spec and spec["roles"] == [105033] * 5, spec
    assert len(spec["uids"]) == 5 and len(set(spec["uids"])) == 5, spec
    print("Q407b OK：第二层 BOSS 怪 -> スードルードミラージュ ×5")
finally:
    D.fire_trigger = orig

print("ALL OK")
