# -*- coding: utf-8 -*-
"""wa203：具名被动 buff 的战斗状态图标（design_6 status 190001-190070）。

- `passive_named_buffs.json` 每个 buff 带 icon_status / icon_sprite；
- 新获得 buff → S_STATUS 513（图标 status），刷新不重复推；
- 到期 → S_STATUS 514；`named_icon_status` 账本同步清理；
- 战斗结束 `_status_clear_all` 兜底清图标。
"""
import json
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

nb = B._passive_named_buffs()
with open(os.path.join(HERE, "passive_icon_status.json"),
          encoding="utf-8") as _f:
    icons = json.load(_f)

# ---- T1：映射表完整性 ----------------------------------------------------
# wa203 = 70 个被动具名 buff；③⁸⁵ 追加 18 个 Command（其中 17 个有图标，
# 導力遮断 III 只做战斗开始免疫、不产生状态）。
assert len(nb) == 88, len(nb)
seen = set()
_cmd = 0
for key, ent in nb.items():
    if ent.get("command"):
        _cmd += 1
    assert "icon_status" in ent, key
    sid = int(ent.get("icon_status") or 0)
    if not sid:
        assert key == "導力遮断 III", (key, sid)
        continue
    assert 190001 <= sid <= 190087, (key, sid)
    assert sid not in seen, (key, sid)
    seen.add(sid)
    assert key in icons, key
    assert int(icons[key]["status"]) == sid, (key, ent["icon_status"])
    assert ent.get("icon_sprite") == icons[key]["sprite"], key
    assert int(ent.get("icon_sprite_id") or 0) == int(icons[key]["sprite_id"]), key
assert _cmd == 18, _cmd
print("T1 OK：88 个具名 buff（含 18 Command）/ 87 个图标（190001-190087）")

_orig_sids = B._passive_skill_ids


def _push_ids(c, cmd):
    out = []
    for mod, u32, s32, strings in c.pushes:
        if mod != B.R.C_STATUS or not u32:
            continue
        if int((u32[0] or [0])[0]) != cmd:
            continue
        if cmd == 514 and len(u32) > 1 and u32[1]:
            out.append(int(u32[1][0]))
        elif strings and strings[0]:
            try:
                obj = json.loads(strings[0][0])
            except (ValueError, TypeError):
                obj = {}
            if obj.get("status"):
                out.append(int(obj["status"].get("id") or 0))
        elif s32 and s32[0]:
            out.append(int(s32[0][0]))
    return out


try:
    # 清掉被动注入的影响，只测具名 buff
    B._passive_skill_ids = lambda conn, r: []
    c = SA._setup(201)
    SA._inject(c)
    c.pushes[:] = []
    c.state["named_icon_status"] = []

    # ---- T2：新获得 → 513 图标 ----------------------------------------
    B._named_buff_grant(c, 0, "心眼")
    sid = int(nb["心眼"]["icon_status"])
    assert sid in _push_ids(c, 513), (sid, c.pushes[-5:])
    uid = B._unit_uid(c, 0)
    assert (uid, sid) in c.state["named_icon_status"], \
        c.state["named_icon_status"]
    print("T2 OK：心眼 获得 → 513（status %s）" % sid)

    # ---- T3：刷新不重复推 ---------------------------------------------
    n513 = len(_push_ids(c, 513))
    B._named_buff_grant(c, 0, "心眼")
    assert len(_push_ids(c, 513)) == n513, _push_ids(c, 513)
    print("T3 OK：心眼 刷新不重复推 513")

    # ---- T4：到期 → 514 + 账本清理 ------------------------------------
    # 心眼 turns=1 → 一次 tick 到期
    c.pushes[:] = []
    B._named_buff_tick(c, 0)
    assert sid in _push_ids(c, 514), (sid, c.pushes[-5:])
    assert (uid, sid) not in c.state["named_icon_status"]
    pend = c.state.get("pending_status_remove") or []
    assert any(int(x[1]) == sid for x in pend), pend
    print("T4 OK：心眼 到期 → 514，pending_status_remove 已记")

    # ---- T5：全队型（旋風・EX）每人一份 --------------------------------
    c = SA._setup(201)
    c.state["deploy"] = [201, 202]
    c.state["role_hp"] = [10000, 10000]
    c.state["role_hp_max"] = [10000, 10000]
    SA._inject(c)
    c.pushes[:] = []
    c.state["named_icon_status"] = []
    B._named_buff_grant(c, 0, "旋風・EX")
    sid2 = int(nb["旋風・EX"]["icon_status"])
    ids = _push_ids(c, 513)
    assert ids.count(sid2) == 2, ids
    assert len(c.state["named_icon_status"]) == 2
    print("T5 OK：旋風・EX 全队 2 人各推一次 513")

    # ---- T6：战斗结束清场 ---------------------------------------------
    c.pushes[:] = []
    B._status_clear_all(c)
    assert sid2 in _push_ids(c, 514), _push_ids(c, 514)
    assert not c.state.get("named_icon_status")
    print("T6 OK：_status_clear_all 清具名 buff 图标")

    # ---- T7：同图标已由 add 状态显示，仍要推具名 buff 自己的图标 ------
    # 同图标 ≠ 同一个 buff（時之領域A/B 就是同图不同功能）。
    c = SA._setup(201)
    SA._inject(c)
    c.pushes[:] = []
    c.state["named_icon_status"] = []
    uid = B._unit_uid(c, 0)
    # 天声的 add 状态 9888 图标 = heartwand(1207)，具名 buff 天声也是 1207
    c.state["passive_status"] = [(uid, 9888)]
    B._named_buff_grant(c, 0, "天声")
    sid_t = int(nb["天声"]["icon_status"])
    assert sid_t in _push_ids(c, 513), _push_ids(c, 513)
    assert (uid, sid_t) in c.state["named_icon_status"]
    print("T7 OK：天声 即使 add 9888 同图，仍推自己的 190022")

    # ---- T8：两个具名 buff 同款图标 → 两个都推 ------------------------
    c = SA._setup(201)
    SA._inject(c)
    c.pushes[:] = []
    c.state["named_icon_status"] = []
    B._named_buff_grant(c, 0, "改造オーブメント・空")
    B._named_buff_grant(c, 0, "リベレイト・EX")
    ids = _push_ids(c, 513)
    assert ids.count(int(nb["改造オーブメント・空"]["icon_status"])) == 1, ids
    assert ids.count(int(nb["リベレイト・EX"]["icon_status"])) == 1, ids
    assert len(c.state["named_icon_status"]) == 2
    print("T8 OK：同款图标（blackrabbit6）两个 buff 各推一次")

    # ---- T9：同款图标的两个 buff 各自到期各自 514 ----------------------
    c.pushes[:] = []
    B._named_buff_tick(c, 0)   # リベレイト・EX turns=1 → 到期
    assert int(nb["リベレイト・EX"]["icon_status"]) in _push_ids(c, 514), \
        _push_ids(c, 514)
    for _ in range(5):         # 改造オーブメント・空 6 → 0
        B._named_buff_tick(c, 0)
    assert int(nb["改造オーブメント・空"]["icon_status"]) in _push_ids(c, 514), \
        _push_ids(c, 514)
    print("T9 OK：同图两个 buff 各自到期各自推 514")
finally:
    B._passive_skill_ids = _orig_sids

print("ALL OK（wa203）")
