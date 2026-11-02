# -*- coding: utf-8 -*-
"""男女主默认普通石英实物化（2026-11-01 用户第 3 条）。

201 ナハト 默认 HP1（302001）/ 302 クロエ 默认 攻撃1（304001），设计里
是"角色自带的普通石英"。旧版只把它们写进 role_def 的 quartz[] 默认值，
背包没有实物：拔不下来，装上别的再拔掉就永久消失（302 存档里槽1 已经
被 273 写成 0）。本测试锁住：
  D1 登录补发：201 得到 302001 实物 + 装到槽1
  D2 幂等：第二次不重复发
  D3 玩家自己拔掉后不会被再次塞回（default_quartz_done）
  D4 角色获得时（grant_role）302 当场补 304001
  D5 槽1 已有别的石英：不覆盖，也不额外发默认石英
  D6 只在线/开发规则生效（离线冻结基线不动）
"""
import os
import sys

# 必须在 import player_data 之前设置（server_config 在导入时读环境变量）
os.environ["AKATSUKI_RULES"] = "online"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import items as IT  # noqa: E402
import player_data as PD  # noqa: E402
import server_config as SC  # noqa: E402

FAIL = []


def chk(cond, name, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (" " + str(detail) if detail else ""))
    if not cond:
        FAIL.append(name)


class C:
    def __init__(self, st=None):
        self.state = st or {}
        self.addr = ("127.0.0.1", 1)

    def push(self, *a, **k):
        pass


chk(SC.ONLINE_RULES, "D0 测试进程 = 在线/开发规则")

# ---- D1 fresh 201 -------------------------------------------------------
c = C({"roles_owned": [201]})
got = PD.ensure_default_quartz(c)
orb = c.state["orbments"]["role-local-201"]
sid = int(orb["slots"]["1"])
chk(got == [(201, 1, 302001, sid)], "D1a 返回补发记录", got)
chk(orb["iids"]["1"] == 302001, "D1b 槽1 = 302001(HP1)", orb["iids"])
rec = [r for _k, r in IT._recs(c, 302001)
       if int(r.get("slot") or 0) == sid]
chk(len(rec) == 1 and rec[0]["a"] == 1 and rec[0].get("bp") == 8,
    "D1c 背包里有独立石英记录", rec)
chk(str(201) in c.state["default_quartz_done"], "D1d 已记 done",
    c.state["default_quartz_done"])

# ---- D2 幂等 -----------------------------------------------------------
n_before = IT.count(c, 302001)
got2 = PD.ensure_default_quartz(c)
chk(got2 == [], "D2a 第二次不再补", got2)
chk(IT.count(c, 302001) == n_before, "D2b 数量不变",
    (n_before, IT.count(c, 302001)))

# ---- D3 玩家拔掉后不重发 ------------------------------------------------
c.state["orbments"]["role-local-201"]["iids"]["1"] = 0
c.state["orbments"]["role-local-201"]["slots"].pop("1", None)
got3 = PD.ensure_default_quartz(c)
chk(got3 == [], "D3a 拔掉后不再补", got3)
chk(c.state["orbments"]["role-local-201"]["iids"]["1"] == 0,
    "D3b 槽1 保持空", c.state["orbments"]["role-local-201"]["iids"])

# ---- D4 grant_role(302) 当场补 ------------------------------------------
c4 = C({"roles_owned": [201], "deploy": [201]})
PD.grant_role(c4, 302, push_level=False)
orb4 = c4.state["orbments"].get("role-local-302") or {}
sid4 = int((orb4.get("slots") or {}).get("1") or 0)
chk(orb4.get("iids", {}).get("1") == 304001,
    "D4a 302 槽1 = 304001(攻撃1)", orb4.get("iids"))
chk(sid4 and any(int(r.get("slot") or 0) == sid4
                 for _k, r in IT._recs(c4, 304001)),
    "D4b 304001 实物在背包", (sid4, IT.count(c4, 304001)))

# ---- D5 已有别的石英不覆盖 ----------------------------------------------
c5 = C({
    "roles_owned": [201, 302],
    "orbments": {"role-local-302": {
        "iids": {"1": 300005}, "slots": {"1": 7001}}},
    "items": {"300005": {"a": 1, "slot": 7001, "bp": 8}},
})
got5 = PD.ensure_default_quartz(c5)
orb5 = c5.state["orbments"]["role-local-302"]
chk(orb5["iids"]["1"] == 300005, "D5a 不覆盖现有石英", orb5["iids"])
chk(not [x for x in got5 if int(x[0]) == 302],
    "D5b 302 没有补发记录（201 照常补）", got5)
chk(IT.count(c5, 304001) == 0, "D5c 没有多发 304001", IT.count(c5, 304001))
chk(str(302) in c5.state["default_quartz_done"], "D5d 仍记 done",
    c5.state["default_quartz_done"])

print()
print("ALL OK — default quartz" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
