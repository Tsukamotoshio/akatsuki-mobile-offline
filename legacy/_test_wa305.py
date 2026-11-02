# -*- coding: utf-8 -*-
"""2026-10-27 用户 wa305 批次离线测试。

覆盖：
  C1 取消开场 100CP：CP_INIT=25，_cp_get 兜底 25
  A1 老档覚醒自愈：role_uid_override 里的 next/special_next 目标 → cum_awaken
     补计量，sync_progress 授予 9548（新人訓練 48）
  A2 覚醒成功事件点：advance_role(type=1) 成功 → cum_awaken +1，
     达到 2 时自动授予 9548
  L1 加载遮罩补丁（DLL 侧）反编译核对另见 README；这里只校验数据面
"""
import copy
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import quests as Q          # noqa: E402
Q.persist = lambda conn: None
import battle as B          # noqa: E402
import achv as A            # noqa: E402
import rewards as RW        # noqa: E402
import player_data as PD    # noqa: E402


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


# ---- C1 原版 CP 起步 25 ----
assert B.CP_INIT == 25, B.CP_INIT
c0 = FakeConn({"cp": {}})
assert B._cp_get(c0, 0) == 25, B._cp_get(c0, 0)
assert B.CP_MAX == 200, B.CP_MAX
print("C1 OK：CP_INIT=25（原版 dgn_section_info._defalutCP），上限 200")

# ---- A1 老档覚醒自愈 ----
# 2306 / 61406 / 5004 都是 role_advance 里某个角色的 next 目标；
# 999999 不是，不能计数。
s1 = {"role_uid_override": {"2306": "role-local-2305",
                            "61406": "role-local-61405",
                            "5004": "role-local-5004#467",
                            "999999": "role-local-1"},
      "achv_cum": {}, "achievements": {}}
c1 = FakeConn(s1)
added = A.heal_awaken(c1)
assert int(s1["achv_cum"]["cum_awaken"]) == 3, s1["achv_cum"]
A.sync_progress(c1)
assert "9548" in (s1.get("achievements") or {}), s1.get("achievements")
assert added == 3, added
print("A1 OK：3 只已有覚醒 → cum_awaken=3，9548 授予（新人訓練 48）")

# 已达标时不再改
s1b = {"role_uid_override": {"2306": "role-local-2305"},
       "achv_cum": {"cum_awaken": 2}, "achievements": {"9548": 1}}
assert A.heal_awaken(FakeConn(s1b)) == 0
assert int(s1b["achv_cum"]["cum_awaken"]) == 2
print("A1b OK：cum_awaken 已 ≥2 时自愈不重复累加")

# ---- A2 覚醒成功 → cum_awaken +1 → 9548 ----
_ADV = {"items": {"90501": {"a": 1, "slot": 30, "bp": 8},
                  "308006": {"a": 1, "slot": 31, "bp": 8}},
        "item_slot_next": 40,
        "roles_owned": [62105, 55], "deploy": [62105, 55],
        "role_dupes": {"55": ["role-local-55#%d" % i for i in range(1, 6)]},
        "role_dupe_serial": 5,
        "role_lv": {"62105": {"lv": 30, "xp": 0}},
        "orbments": {"role-local-62105": {"master_iid": 90501,
                                          "master_sid": 30,
                                          "iids": {"3": 308006},
                                          "slots": {"3": 25}}},
        "currencies": {"16": [5000000, 0]},
        "achv_cum": {"cum_awaken": 1},
        "achievements": {}}
c2 = FakeConn(copy.deepcopy(_ADV))
ok, info = RW.advance_role(c2, "role-local-62105",
                           ["role-local-55#%d" % i for i in range(1, 6)],
                           atype=1, roll=1)
assert ok, info
assert int(c2.state["achv_cum"]["cum_awaken"]) == 2, c2.state["achv_cum"]
assert "9548" in (c2.state.get("achievements") or {}), c2.state.get("achievements")
print("A2 OK：覚醒成功 → cum_awaken 1→2，9548 授予")

# 衣装強化（type=3）不算覚醒：计数保持不变
c3 = FakeConn({"achv_cum": {"cum_awaken": 1}, "achievements": {}})
# 直接验证事件点只在 type1/2 成功分支：调用一个必然失败的空请求
ok3, _ = RW.advance_role(c3, "", [], atype=3, roll=1)
assert not ok3 and int(c3.state["achv_cum"]["cum_awaken"]) == 1
print("A2b OK：衣装強化/失败请求不增加 cum_awaken")

print("ALL OK — wa305")
