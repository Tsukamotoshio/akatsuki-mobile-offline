# -*- coding: utf-8 -*-
"""覚醒/究极觉醒迁移装备熟练度（2026-11-01 用户第 1 条）。

旧 `_transform_role` 只搬等级/队伍/实例归属，不搬 equip_lv / equip_ovr：
62105 覚醒成 62106 后，新形态装备熟练度从 0 开始（用户问"觉醒会不会导致
装备熟练度重置"）。本测试锁住：
  A1 覚醒（rid 变化）：equip_lv / equip_ovr 从旧 rid 搬到新 rid，旧键删除
  A2 新形态已有进度：同槽取较高值（两边进度都不丢）
  A3 再誕生（old_rid == new_rid）：形态不变，账本原样保留
  A4 role_def 的 equipment_lv 立即反映迁移后的值
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import player_data as PD  # noqa: E402
import rewards as R  # noqa: E402

FAIL = []


def chk(cond, name, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (" " + str(detail) if detail else ""))
    if not cond:
        FAIL.append(name)


class C:
    def __init__(self, st):
        self.state = st
        self.addr = ("127.0.0.1", 1)

    def push(self, *a, **k):
        pass


def base_state():
    return {
        "roles_owned": [62105],
        "role_lv": {"role-local-62105": {"lv": 30, "xp": 0}},
        "equip_lv": {"62105": [5, 4]},
        "equip_ovr": {"62105": [410000, 0]},
        "deploy": [62105],
    }


# ---- A1 覚醒迁移 ---------------------------------------------------------
c = C(base_state())
R._transform_role(c, 62105, 62106, base_uid="role-local-62105")
chk(c.state["equip_lv"].get("62106") == [5, 4],
    "A1a equip_lv 搬到新 rid", c.state["equip_lv"])
chk("62105" not in c.state["equip_lv"],
    "A1b 旧 rid 的 equip_lv 已删除", c.state["equip_lv"])
chk(c.state["equip_ovr"].get("62106") == [410000, 0],
    "A1c equip_ovr 搬到新 rid", c.state["equip_ovr"])
chk("62105" not in c.state["equip_ovr"],
    "A1d 旧 rid 的 equip_ovr 已删除", c.state["equip_ovr"])

# ---- A2 两边都有进度：同槽取较高值 ---------------------------------------
c2 = C(base_state())
c2.state["roles_owned"] = [62105, 62106]
c2.state["equip_lv"] = {"62105": [5, 4], "62106": [2, 7]}
c2.state["equip_ovr"] = {"62105": [410000, 0]}
R._transform_role(c2, 62105, 62106, base_uid="role-local-62105")
chk(c2.state["equip_lv"].get("62106") == [5, 7],
    "A2a 同槽取较高值", c2.state["equip_lv"])
chk("62105" not in c2.state["equip_lv"],
    "A2b 旧键删除", c2.state["equip_lv"])
chk(c2.state["equip_ovr"].get("62106") == [410000, 0],
    "A2c 新形态无覆盖时继承旧覆盖", c2.state["equip_ovr"])

# ---- A3 再誕生（同 rid）不动 -------------------------------------------
c3 = C(base_state())
R._transform_role(c3, 62105, 62105, base_uid="role-local-62105")
chk(c3.state["equip_lv"].get("62105") == [5, 4],
    "A3a 再誕生 equip_lv 保留", c3.state["equip_lv"])
chk(c3.state["equip_ovr"].get("62105") == [410000, 0],
    "A3b 再誕生 equip_ovr 保留", c3.state["equip_ovr"])

# ---- A4 role_def 立即反映 ------------------------------------------------
d = PD.role_def(62106, c, "role-local-62105")
chk((d.get("equipment_lv") or [])[:2] == [5, 4],
    "A4 role_def.equipment_lv 反映迁移值", d.get("equipment_lv"))

print()
print("ALL OK — awaken equip migrate" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
