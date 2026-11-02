# -*- coding: utf-8 -*-
"""③⁹⁷ 百烈撃击退方向：用 101 的 target point 修正敌人实际位置。

K1 旧账本错误（BOSS 账本在 (12,4)，Cassius 在 (7,9)）→ 击退往东偏
K2 101 point=(7,4) 同步后 → 沿南北连线向北推（x 不变）
K3 多目标技能不同步（点只是点击位置，不能把目标叠在一起）
K4 点越界 / 非数字时安全忽略
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)

import battle as B  # noqa: E402


class C:
    def __init__(self, state):
        self.state = state
        self.pushes = []
        self.addr = "kbdir-test"

    def push(self, *a, **k):
        self.pushes.append(a)


def _make():
    return C({
        "deploy": [201, 202, 203, 204], "team_sub": [],
        "player_pos_by_order": {"0": (7, 9)},
        "enemy_pos": {"4": (12, 4)},
        "battle_mobs": {
            "roles": [990304], "uids": ["boss"], "group": 1, "lv": 1,
            "spds": [100.0], "hps": [10000000.0],
        },
    })


def main():
    # ---- K1 旧账本：往东偏（x 变大） --------------------------------
    c = _make()
    before = B._kb_destination(c, 0, 4, 5, 4)
    assert before == (15, 1), before
    print("K1 OK：错误账本 (12,4) → 击退到", before, "（往东偏）")

    # ---- K2 101 点同步：向北推，x 保持 7 ----------------------------
    ok = B._sync_kb_target_point(c, [4], {"x": 7, "y": 4})
    assert ok is True
    assert c.state["enemy_pos"]["4"] == (7, 4)
    after = B._kb_destination(c, 0, 4, 5, 4)
    assert after == (7, 1), after
    print("K2 OK：同步 (7,4) → 击退到", after, "（沿南北连线向北）")

    # ---- K3 多目标不同步 --------------------------------------------
    c = _make()
    assert B._sync_kb_target_point(c, [4, 5], {"x": 7, "y": 4}) is False
    assert c.state["enemy_pos"]["4"] == (12, 4)
    print("K3 OK：多目标技能不同步点坐标")

    # ---- K4 越界/坏点忽略 -------------------------------------------
    c = _make()
    assert B._sync_kb_target_point(c, [4], {"x": 99, "y": 4}) is False
    assert B._sync_kb_target_point(c, [4], {"x": "a"}) is False
    assert c.state["enemy_pos"]["4"] == (12, 4)
    print("K4 OK：越界/坏点安全忽略")


if __name__ == "__main__":
    main()
    print("ALL OK（kb direction）")
