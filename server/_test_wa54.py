# -*- coding: utf-8 -*-
"""wa54 批次测试：登录奖励 active=1（お知らせ面板开关）+ 测试战斗背景表修订。

背景（2026-10-16 晚，用户："お知らせ点了没反应"）：
  PanelBulletin.OpenBulletin 开头 `if (!PlayerLoginBonus.Active) { ClosePanel();
  return; }` → active 必须 =1 面板才会开（唯一来源=LoginBonus SyncRply 的
  "active" 字段）。bulletin 设计表 3 行日期字段全空=恒在显示期内。

背景表修订（用户："b22，b25缺失，b30进不去"）：
  原版可用共 29 张；b22（美术孤儿）/b25（全无）/b30（原版无美术，加载会
  冻结客户端）已剔除。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import handlers as H  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


# ① 登录奖励 SyncReq → 回包 active=1 且 group_data 键存在
c = FakeConn()
H.h_login_bonus(c, [[1], []], [[42]], [], [])
mod, u32, u64, s32, strings = c.pushes[-1]
assert u32 == [[2], [0]], u32
assert u64 == [[42]], u64
d = json.loads(strings[0][0])
assert d["active"] == 1, d
assert "group_data" in d, d
assert d["l_checked"] == 0

# ② 其他 cmd（登录奖励打卡等）不应乱回包（保持空实现）
n = len(c.pushes)
H.h_login_bonus(c, [[9], []], [[42]], [], [])
assert len(c.pushes) == n

# ③ 测试战斗背景表：29 张、b22/b25/b30 剔除、实机确认映射保留
with open(os.path.join(HERE, "battle_bg_scenes.json"), encoding="utf-8") as f:
    bg = json.load(f)
keys = [k for k in bg if k.startswith("b")]
assert len(keys) == 29, keys
for bad in ("b22", "b25", "b30"):
    assert bad not in bg, bad
assert bg["b06"] == 16 and bg["b03"] == 10, bg
assert bg["b19"] == 29 and bg["b21"] == 41, bg
assert bg["b01"] == 1 and bg["b32"] == 50, bg

print("ALL OK")
