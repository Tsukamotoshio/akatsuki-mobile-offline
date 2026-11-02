# -*- coding: utf-8 -*-
"""温泉魔兽 354/356 必须在点光点时先播战前 AVG→战斗，不能直接完成步骤。

2026-10-18 用户实报："温泉魔兽 退治和退治2这两个任务没有跳战斗就完成了"。
数据链路（design trigger / AVG 内嵌 triggerID）：
  354 步2 点温泉光点 135403 → AVG 22209（trigger 50088）
      → 尾 60352 战斗（mob 1606 / scene 221）
      → 胜利后 AVG 22211（trigger 135432）→ 尾 135433 推最后一步。
  356 步1 点紅葉亭光点 135602 → AVG 12222（trigger 135627）
      → 尾 60353 战斗（mob 1624 / scene 221）
      → 胜利后 AVG 12223（trigger 135628）→ 尾 135629 推最后一步。
  （25227 クロスベル遊撃士協会 完成档用 50087/135431 = AVG 22210/22212）

另：20520 步1 点碧苔遺跡 20544 必须播 AVG 24037（trigger 25020），
尾 25420 推进步2——旧通用路径直接跳步（用户："第一步没跳任何东西"）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quests as Q      # noqa: E402
import design as D      # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, quests=None, qstate=None):
        self.state = {"quests": quests or {}}
        if qstate:
            self.state.update(qstate)
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def _q(qid, pending, status=3):
    return {str(qid): {"id": qid, "status": status,
                       "completed_step": max(0, pending - 1),
                       "pending_step": pending, "pending_step_data": {}}}


# ---- 354 / 356：点光点只播战前 AVG，步骤保持 pending --------------------
fired = []
_orig_fire = D.fire_scene
D.fire_scene = lambda conn, tid, force=False: fired.append((int(tid), bool(force)))
_orig_complete = Q.complete_step
Q.complete_step = lambda conn, qid, n: (_ for _ in ()).throw(
    AssertionError("354/356 不能预先 complete_step（会把战斗跳过）"))
try:
    # 354 步2（本档 25227 未完成 → 无条件版 50088）
    c = FakeConn(_q(354, 2), {"q354": {"step": 2}})
    assert Q.on_district_marker(c, 135403) is True
    assert fired == [(50088, True)], fired
    assert Q.pending_of(c, 354) == 2, "354 应保持第 2 步（等战斗）"
    print("T354a OK：光点 135403 -> 只播 AVG 22209（50088），步骤未完成")

    # 战斗胜利 → after_story_battle 补战后 AVG 135432
    fired.clear()
    ret = Q.after_story_battle(c, 60352)
    assert fired == [(135432, True)], fired
    assert ret == [(354, 135432)], ret
    print("T354b OK：战斗 60352 胜利 -> 战后 AVG 22211（135432）")

    # 356 步1 → 战前 AVG 12222（135627）。用户 2026-10-18 16:00 最终口径：
    # 到达任务点**不进城镇**，直接播 AVG → 战斗。所以 last_city 是王都
    # 也要立刻播（不再有 pending/进街等待）。
    fired.clear()
    c2 = FakeConn(_q(356, 1), {"q356": {"step": 1}, "last_city": 201})
    assert Q.on_district_marker(c2, 135602) is True
    assert fired == [(135627, True)], fired
    assert Q.pending_of(c2, 356) == 1, "356 应保持第 1 步（等战斗）"
    print("T356a OK：到达任务点（不进城镇）-> 立刻播 AVG 12222（135627）")

    fired.clear()
    # after_story_battle 现在**合法地**先 complete_step(356,1) 建 Ctype3
    # 窗口（135629 尾触发器的条件），恢复真实函数再跑。
    Q.complete_step = _orig_complete
    ret = Q.after_story_battle(c2, 60353)
    assert fired == [(135628, True)], fired
    assert ret == [(356, 135628)], ret
    assert Q.completed_of(c2, 356) == 1 and Q.pending_of(c2, 356) == 0, \
        (Q.completed_of(c2, 356), Q.pending_of(c2, 356))
    print("T356b OK：胜利 -> 先推完成窗口(步1) + 战后 AVG 12223（135628）")

    # T356c 战后收尾窗口：客户端再寻路/点光点时必须忽略（不能重播战前
    # AVG / 再开一场战斗——用户实机"到地点后又触发第一步循环"）。
    fired.clear()
    c2.state["scene_fire_ts"] = {}          # 清掉 T356a 的 30s 防连点
    assert Q.on_district_marker(c2, 135602) is True
    assert fired == [], ("战后收尾期间不应再播场景", fired)
    assert Q.pending_of(c2, 356) == 0
    # 尾触发器 135629 推进/完成步骤 → 守卫解除
    _orig_complete(c2, 356, 2)
    assert not (c2.state.get("post_battle_guard") or {}).get("356"), \
        c2.state.get("post_battle_guard")
    print("T356c OK：战后收尾窗口内光点被忽略，complete_step 后守卫解除")

    # 25227 完成档：354 用 50087 / 135431（ティオ版）
    fired.clear()
    c3 = FakeConn(_q(354, 2), {"q354": {"step": 2},
                               "quests": {"354": {"id": 354, "status": 3,
                                                  "completed_step": 1,
                                                  "pending_step": 2,
                                                  "pending_step_data": {}},
                                          "25227": {"id": 25227, "status": 4}}})
    assert Q.on_district_marker(c3, 135403) is True
    assert fired == [(50087, True)], fired
    assert Q.pending_of(c3, 354) == 2, "354 步2 不能预完成"
    fired.clear()
    Q.after_story_battle(c3, 60352)
    assert fired == [(135431, True)], fired
    print("T354c OK：25227 完成档 -> 50087 / 135431（ティオ版）")

    # ---- 20520 步1：点碧苔遺跡 20544 → AVG 24037（25020），不跳步 ----
    fired.clear()
    c4 = FakeConn(_q(20520, 1), {"q20520": {"step": 1}})
    assert Q.on_district_marker(c4, 20544) is True
    assert fired == [(25020, True)], fired
    assert Q.pending_of(c4, 20520) == 1, "20520 应保持第 1 步（等 AVG 尾）"
    print("T20520 OK：光点 20544 -> 只播 AVG 24037（25020），步骤未完成")

    # 通用兜底：_auto_marker_scene 也要能从"纯推进触发器（无 Ctype3）"
    # 反查到入场触发器 25020（20520 只是显式表里的特例；其他日替/支线
    # 若同型也能自动找到场景，不用再一个个手修）。
    c5 = FakeConn({"quests": {}})
    got = Q._auto_marker_scene(c5, 20520, 1)
    assert got == 25020, ("_auto_marker_scene 应反查到 25020", got)
    print("T20520b OK：_auto_marker_scene(20520,1) -> 25020（纯推进触发器可反查）")
finally:
    D.fire_scene = _orig_fire
    Q.complete_step = _orig_complete

print("ALL OK")
