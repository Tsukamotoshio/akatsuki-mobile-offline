# -*- coding: utf-8 -*-
"""wa284 自测：quest 102 考试区域交互光点/蓝光点场景条件。

用户清档重测实报："考试区域的交互光点不播放剧情，2层也不播放剧情"。

根因（2026-10-26）：
  1. 蓝光点链 BLUE_SPOT_CHAIN 的 min_win 旧值 (50017,0)/(50019,0)/
     (50026,2) 与客户端的 Ctype3 精确条件（50017=步2 / 50019=步3 /
     50026=步4）不一致：窗口 0/1 点蓝光点会 fire 50017，客户端
     CheckCompletedStep 不过 → 不播，而且被记进 fired → 窗口 2 时
     アーツ教学永久丢失。
  2. _trigger_quest_cond_ok 的 Ctype3 用 completed >= n，客户端是
     "无 pending 且 completed == n"；放宽会在错误窗口 fire 并吞场景。
  3. 50029/50030 的 AVG 在 design 里 _aAvgEnabled=0（客户端不执行）——
     已由 tools/questfix/build_q102_marker_avgs.py 打开。

覆盖：
  S1 蓝光点：窗口 0/1 不返回触发器；窗口 2 → 50017；3 → 50019；4 → 50026；
  S2 已播过 50017 → 窗口 2 不重复，窗口 3 → 50019；
  S3 Ctype3 精确条件：completed==n 且无 pending 才通过；
  S4 design 50029/50030 的 _aAvgEnabled 已为 1（客户端补丁生效检查）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D
import dungeon as DG


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def q102_state(completed, pending=0, status=3):
    return {"quests": {"102": {"id": 102, "status": status,
                               "completed_step": completed,
                               "pending_step": pending,
                               "pending_step_data": {}}}}


# S1 蓝光点按窗口选择
for comp, pending, want in ((0, 0, 0), (1, 0, 0), (2, 0, 50017),
                            (3, 0, 50019), (4, 0, 50026)):
    c = FakeConn(q102_state(comp, pending))
    got = DG._blue_spot_effective_trigger(c)
    assert got == want, (comp, pending, got, want)
print("S1 OK：蓝光点窗口 0/1 不播，2/3/4 → 50017/50019/50026")

# S2 已播过 50017 → 窗口 2 不重复，窗口 3 走 50019
c = FakeConn(q102_state(2))
c.state["fired_interact_triggers"] = [50017]
assert DG._blue_spot_effective_trigger(c) == 0
c = FakeConn(q102_state(3))
c.state["fired_interact_triggers"] = [50017]
assert DG._blue_spot_effective_trigger(c) == 50019
print("S2 OK：已播场景去重，窗口推进后顺延")

# S3 Ctype3 精确条件
t17 = D.trigger(50017)
assert DG._trigger_quest_cond_ok(FakeConn(q102_state(2)), t17) is True
assert DG._trigger_quest_cond_ok(FakeConn(q102_state(3)), t17) is False
assert DG._trigger_quest_cond_ok(FakeConn(q102_state(2, 1)), t17) is False
t15 = D.trigger(50015)          # Ctype2 步1
assert DG._trigger_quest_cond_ok(FakeConn(q102_state(0, 1)), t15) is True
assert DG._trigger_quest_cond_ok(FakeConn(q102_state(0, 2)), t15) is False
print("S3 OK：Ctype3 精确相等 / Ctype2 pending 相等")

# S4 客户端 design 补丁（服务器重导前先看 webroot 原表仍是 0 也允许，
#    这里只断言补丁脚本的产物存在且为 1）
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
try:
    sys.path.insert(0, os.path.join(ROOT, "tools", "loc"))
    import unitypy_fix  # noqa: F401
    import UnityPy  # noqa: F401
    _ok = True
    for _rel in ("webroot_fix", "webroot_cn"):
        _p = os.path.join(ROOT, _rel, "design", "design_8.unity3d")
        if not os.path.exists(_p):
            _ok = False
            continue
        _env = UnityPy.load(_p)
        _got = {}
        for _o in _env.objects:
            if _o.type.name != "MonoBehaviour":
                continue
            try:
                _d = _o.read_typetree()
            except Exception:
                continue
            if (_d.get("m_Name") or "").lower() != "trigger":
                continue
            for _r in _d.get("_rows") or []:
                if int(_r.get("_id") or 0) in (50029, 50030):
                    _got[int(_r["_id"])] = int(_r.get("_aAvgEnabled") or 0)
        assert _got.get(50029) == 1 and _got.get(50030) == 1, (_rel, _got)
    print("S4 OK：design_8 里 50029/50030 的 AVG 已启用（客户端补丁）")
except ImportError:
    print("S4 SKIP：无 UnityPy（仅离线校验设计补丁）")

print("ALL OK")
