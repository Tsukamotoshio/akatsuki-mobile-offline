# -*- coding: utf-8 -*-
"""关底球 258 应答策略（2026-10-19 用户："探索地摸最后关底球，球不变大了"）。

历史：
  * 2026-10-18（wa94）曾让最终层回 enable=0（"不播 open，直接等 259"），
    依据是"最终层不需要放大"；实机观感是最后一层的球完全不放大。
  * 2026-10-19 用户实报后改回 **恒 1**：所有楼层（含最终层）都播 open/
    放大，随后最终层照常发 259 结算（259 分支与 enable 无关）。
本测试覆盖 _entrance_reply_enable。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dungeon as DU      # noqa: E402


class FakeConn:
    def __init__(self, idx):
        self.state = {"dungeon_floor_idx": idx}


_orig_floors = DU.floors_of
DU.floors_of = lambda conn: ["F1", "F2"]
try:
    # 最终层（idx=1，没有 idx=2）→ 1（放大动画照播）
    assert DU._entrance_reply_enable(FakeConn(1)) == 1
    print("EC1 OK：最终层关底球 258 enable=1（放大动画照播）")

    # 通往下一层（idx=0，有 idx=1）→ 1
    assert DU._entrance_reply_enable(FakeConn(0)) == 1
    print("EC2 OK：通往下一层的球 258 enable=1（播 open 后切层）")

    # 楼层数据缺失/异常 → 仍 1（不靠楼层表判断）
    DU.floors_of = lambda conn: []
    assert DU._entrance_reply_enable(FakeConn(0)) == 1
    print("EC3 OK：楼层数据异常 -> enable=1")
finally:
    DU.floors_of = _orig_floors

print("ALL OK")
