# -*- coding: utf-8 -*-
"""队伍编成必须保留**实例 uid**（2026-11-01 用户实机）。

问题：玩家把 Lv30 的レン `role-local-2405#100` 编进队伍，点确定后变成
另一个 Lv1 的レン `role-local-2405#51`（本体）。根因是 258 EditTeam 保存时
只把 uid 映射成 role id，514/role sync 再用 `base_uid_of` 还原成本体 uid。

覆盖：
  T1 save_team_order 保存 deploy_uids/team_sub_uids
  T2 team_order_json 回发选中的複製体 uid
  T3 base_uid_of / role_level / achv._role_lv 按选中实例取等级
  T4 消耗选中的複製体后回退到本体，不残留失效 uid
  T5 旧档（没有 uid 账）继续按本体 uid 工作
  T6 本体被解雇、只剩複製体时按複製体回退
"""
import json
import os
import sys

os.environ["AKATSUKI_RULES"] = "online"
os.environ.pop("AKATSUKI_ONLINE", None)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import achv as A            # noqa: E402
import player_data as PD    # noqa: E402
import rewards as R         # noqa: E402

FAIL = []


def chk(ok, msg):
    print(("PASS " if ok else "FAIL ") + msg)
    if not ok:
        FAIL.append(msg)


class FakeConn:
    def __init__(self):
        self.account_uid = "u-test"
        self.username = "tester"
        self.addr = ("test", 0)
        self.real_port = 0
        self.state = {
            "roles_owned": [2405, 7405],
            "role_uid_override": {
                "2405": "role-local-2405#51",
                "7405": "role-local-7405#437",
            },
            "role_dupes": {
                "2405": ["role-local-2405#100", "role-local-2405#106"],
            },
            "role_base_gone": [],
            "role_dupe_serial": 439,
            "role_lv": {
                "role-local-2405#100": {"lv": 30, "xp": 2361622},
                "role-local-2405#106": {"lv": 1, "xp": 0},
                "role-local-7405#437": {"lv": 16, "xp": 749},
            },
            "deploy": [7405],
            "team_sub": [2405],
        }

    def push(self, *a, **k):
        pass


def team_json(conn):
    return json.loads(PD.team_order_json(conn))


c = FakeConn()

# T1/T2 複製体实例保存 + 回发
raw = ('[["role-local-7405#437"],'
       '["role-local-2405#100"]]')
chk(PD.save_team_order(c, raw) is True, "T1 save_team_order 成功")
chk(c.state.get("deploy_uids") == ["role-local-7405#437"],
    "T1 deploy_uids=%r" % (c.state.get("deploy_uids"),))
chk(c.state.get("team_sub_uids") == ["role-local-2405#100"],
    "T1 team_sub_uids=%r" % (c.state.get("team_sub_uids"),))
chk(c.state.get("deploy") == [7405] and c.state.get("team_sub") == [2405],
    "T1 role id 账保持不变")
tj = team_json(c)
chk(tj[0][0] == "role-local-7405#437", "T2 先发 uid 原样回发：%s" % (tj[0],))
chk(tj[1][0] == "role-local-2405#100", "T2 替补保留 #100（不是 #51）：%s" % (tj[1],))

# T3 等级口径
chk(PD.base_uid_of(c, 2405) == "role-local-2405#100",
    "T3 base_uid_of 选中实例：%s" % PD.base_uid_of(c, 2405))
lv, xp = R.role_level(c, 2405)
chk(lv == 30 and xp == 2361622, "T3 role_level=(%s,%s)" % (lv, xp))
chk(A._role_lv(c, 2405) == 30, "T3 achv._role_lv=30（实际 %s）" % A._role_lv(c, 2405))

# T4 消耗选中的複製体 -> 回退本体，失效 uid 不留账
chk(PD.consume_role_instance(c, 2405, "role-local-2405#100") is True,
    "T4 消耗 #100")
chk("role-local-2405#100" not in (c.state.get("team_sub_uids") or []),
    "T4 team_sub_uids 已清理")
chk(PD.base_uid_of(c, 2405) == "role-local-2405#51",
    "T4 回退本体 #51：%s" % PD.base_uid_of(c, 2405))
tj = team_json(c)
chk(tj[1][0] == "role-local-2405#51", "T4 队伍回发 #51：%s" % (tj[1],))

# T5 旧档（没有 *_uids）继续用本体
c2 = FakeConn()
c2.state.pop("deploy_uids", None)
c2.state.pop("team_sub_uids", None)
chk(PD.base_uid_of(c2, 2405) == "role-local-2405#51", "T5 旧档回退本体")
tj = team_json(c2)
chk(tj[1][0] == "role-local-2405#51", "T5 旧档队伍 uid：%s" % (tj[1],))

# T6 本体被解雇、只剩複製体 -> 用複製体
c3 = FakeConn()
PD.consume_role_instance(c3, 2405, "role-local-2405#51")
chk("2405" in [str(x) for x in c3.state.get("role_base_gone") or []],
    "T6 本体进入 base_gone")
chk(PD.base_uid_of(c3, 2405) == "role-local-2405#100",
    "T6 回退第一只複製体：%s" % PD.base_uid_of(c3, 2405))

# T7 同角色两只同时在队（先发 Lv30 #100 + 替补 Lv1 #106）——各槽回各自的
# uid。旧实现逐 rid 调 base_uid_of，两槽都会回成同一只（用户第 7 条：
# Lv80 换上后保存变回 Lv64）。
c4 = FakeConn()
c4.state["deploy"] = [2405]
c4.state["deploy_uids"] = ["role-local-2405#100"]
c4.state["team_sub"] = [2405]
c4.state["team_sub_uids"] = ["role-local-2405#106"]
tj = team_json(c4)
chk(tj[0][0] == "role-local-2405#100",
    "T7 先发保留 #100：%s" % (tj[0],))
chk(tj[1][0] == "role-local-2405#106",
    "T7 替补保留 #106（不再是同一只）：%s" % (tj[1],))
# T7b 保存后再发一次仍然各归各
raw4 = json.dumps([["role-local-2405#100"],
                   ["role-local-2405#106"]])
chk(PD.save_team_order(c4, raw4) is True, "T7b save 成功")
tj = team_json(c4)
chk(tj[0][0] == "role-local-2405#100"
    and tj[1][0] == "role-local-2405#106",
    "T7b 保存后往返不变：%s" % (tj,))

print("ALL OK" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
