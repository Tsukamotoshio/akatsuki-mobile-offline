# -*- coding: utf-8 -*-
"""wa194：文本被动第六批——行动结束 CP 回复。

- 125541-3：行動終了時、自身に CP+10/20/30
- 161129-131 / 161158-160 / 1610151-3 / 1610231-3：行動終了時 CP+20
- 163379-381：行動終了時 CP+20
- 1606161-3 / 1606231-3：行動終了時 CP+3/5/10
- 163311-3 / 163348-50：毎ターン行動終了時、CP 低于 70/60/50 → CP+20

其他：
- 127525/160759/163111 的 CP 行是授予 buff 的内容（・行），跳过；
- 165541 系的 CP 交换是独立字段，不重复计入 action_end_cp。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B  # noqa: E402
import passive_stacking_audit as SA  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None

tbl = B._passive_text_effects()


def _cp(sid):
    return (tbl.get(str(sid)) or {}).get("action_end_cp") or {}


def _low(sid):
    return (tbl.get(str(sid)) or {}).get("action_end_cp_low") or {}


# ---- T1：解析 -----------------------------------------------------------
assert _cp(125541) == {"cp": 10} and _cp(125542) == {"cp": 20}
assert _cp(125543) == {"cp": 30}
assert _cp(161129) == {"cp": 20} and _cp(163379) == {"cp": 20}
assert _cp(1606161) == {"cp": 3} and _cp(1606163) == {"cp": 10}
assert _low(163311) == {"below": 70, "cp": 20}
assert _low(163312) == {"below": 60, "cp": 20}
assert _low(163313) == {"below": 50, "cp": 20}
# 授予 buff 内容 / CP 交换不被误收
for _sid in (127525, 160759, 163111, 165541):
    assert not _cp(_sid) and not _low(_sid), (_sid, _cp(_sid), _low(_sid))
print("T1 OK：action_end_cp / action_end_cp_low 解析")

_orig_sids = B._passive_skill_ids


def _new_with(sid):
    B._passive_skill_ids = (
        lambda conn, r: [int(sid)] if int(r) == 201 else [])
    c = SA._setup(201)
    SA._inject(c)
    c.state["role_hp"] = [100]
    c.state["role_hp_max"] = [100]
    return c


def _has_cp_push(c, val):
    for _m, u32, s32, _s in c.pushes:
        if u32 and u32[0] and u32[0][0] == 224:
            if s32 and s32[0] and len(s32[0]) >= 3 \
                    and s32[0][0] == 0 and s32[0][1] == 5 \
                    and int(s32[0][2]) == int(val):
                return True
    return False


try:
    # ---- T2：125543 CP+30 + 224 推送 --------------------------------
    c = _new_with(125543)
    c.state["cp"] = {0: 100}
    c.pushes.clear()
    B._passive_text_action_end(c, 0)
    assert int(c.state["cp"][0]) == 130, c.state["cp"]
    assert _has_cp_push(c, 130), c.pushes
    print("T2 OK：125543 行动结束 CP+30（100→130，224 推送）")

    # ---- T3：163311 阈值 70 -------------------------------------------
    c = _new_with(163311)
    c.state["cp"] = {0: 100}
    B._passive_text_action_end(c, 0)
    assert int(c.state["cp"][0]) == 100
    c.state["cp"] = {0: 50}
    B._passive_text_action_end(c, 0)
    assert int(c.state["cp"][0]) == 70, c.state["cp"]
    c.state["cp"] = {0: 60}
    B._passive_text_action_end(c, 0)
    assert int(c.state["cp"][0]) == 80, c.state["cp"]
    print("T3 OK：163311 CP<70 → +20（100 不变 / 50→70 / 60→80）")

    # ---- T4：163312 阈值 60（60 不发动） ------------------------------
    c = _new_with(163312)
    c.state["cp"] = {0: 50}
    B._passive_text_action_end(c, 0)
    assert int(c.state["cp"][0]) == 70
    c.state["cp"] = {0: 60}
    B._passive_text_action_end(c, 0)
    assert int(c.state["cp"][0]) == 60, c.state["cp"]
    print("T4 OK：163312 CP<60 → +20；60 不发动")

    # ---- T5：1606161 CP+3 --------------------------------------------
    c = _new_with(1606161)
    c.state["cp"] = {0: 100}
    B._passive_text_action_end(c, 0)
    assert int(c.state["cp"][0]) == 103, c.state["cp"]
    print("T5 OK：1606161 行动结束 CP+3")

    # ---- T6：165541 CP 交换不串到 action_end_cp -----------------------
    c = _new_with(165541)
    c.state["cp"] = {0: 100}
    B._passive_text_action_end(c, 0)
    # 165541 是 味方+10/敌-10，自身从 100→110
    assert int(c.state["cp"][0]) == 110, c.state["cp"]
    print("T6 OK：165541 只走 CP 交换（+10），没有额外 action_end_cp")
finally:
    B._passive_skill_ids = _orig_sids

print("ALL OK（wa194）")
