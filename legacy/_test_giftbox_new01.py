# -*- coding: utf-8 -*-
"""wa276 自测：礼物盒 new01（990001）经邮件领取 → 货币 + 角色数量正确。

覆盖：box_overrides 覆盖 → _mail_grant → grant_result 的角色複製体逻辑。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"
import box_overrides as BO  # noqa: E402
import currency as CUR  # noqa: E402
import handlers as H  # noqa: E402
import player_data as PD  # noqa: E402
import quests as Q  # noqa: E402
import rewards as R  # noqa: E402

Q.persist = lambda conn: None
BO.reset_cache()
fails = []


def chk(name, cond, detail=""):
    print("%-4s %-58s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


class C:
    def __init__(self, state):
        self.state = state
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, strings))


# ---- 1) 覆盖解析：8 槽，货币/角色数量正确 ------------------------------
res = R.resolve_group(990001)
chk("1 mira 80,000,000", res["currency"].get(16) == 80000000, res)
chk("1 BC 200,000", res["currency"].get(1) == 200000, res)
want = {11: 1, 63: 20, 86: 5, 55: 4, 75: 1, 91: 10}
chk("1 role counts", res["roles"] == want, res["roles"])

# ---- 2) 邮件领取 → 实际入账（含複製体）--------------------------------
c = C({
    "mails": [{
        "uid": "gm-box-990001", "format": 1, "read": False, "ts": 1,
        "subject": "2026復活記念", "sender": "運営チーム",
        "content": "ギフトボックスをお届けします。受取ボタンで開封できます。",
        "giftbox": 990001,
    }],
    "currencies": {"1": [0, 0], "16": [0, 0]},
})
H.h_mail(c, [[5]], [[1]], [], [["gm-box-990001"]])
chk("2 mail read", c.state["mails"][0].get("read") is True,
    c.state["mails"][0])
chk("2 mira granted", CUR.get(c, 16) == 80000000, CUR.get(c, 16))
chk("2 BC granted", CUR.get(c, 1) == 200000, CUR.get(c, 1))

owned = set(int(x) for x in PD.roles_owned(c))
chk("2 all six roles owned", set(want).issubset(owned), sorted(owned))
dupes = PD.role_dupes(c)
expect_dupes = {11: 0, 63: 19, 86: 4, 55: 3, 75: 0, 91: 9}
got_dupes = {rid: len(dupes.get(str(rid)) or []) for rid in want}
chk("2 dupe counts", got_dupes == expect_dupes, got_dupes)
chk("2 total instances",
    all(1 + got_dupes[r] == want[r] for r in want), got_dupes)

print()
print("ALL OK" if not fails else "FAILS: %s" % fails)
sys.exit(0 if not fails else 1)
