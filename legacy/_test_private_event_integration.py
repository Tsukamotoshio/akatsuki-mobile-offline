# -*- coding: utf-8 -*-
"""好友共斗真实道具/真实存档链路（2026-10-31）。

不 monkeypatch items/helpers：挑戦状 135 真入包、create 真扣、邀请邮件
真写到 dev-localtest2 的独立档。
"""
import json
import os
import shutil
import sys
import tempfile

os.environ["AKATSUKI_RULES"] = "online"
os.environ["AKATSUKI_DEV_MULTI"] = "1"
os.environ.pop("AKATSUKI_ONLINE", None)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import helpers as HP              # noqa: E402
import items as IT                # noqa: E402
import private_event as PE        # noqa: E402
import quests as Q                # noqa: E402
import save_store as SS           # noqa: E402
import server_config as SC        # noqa: E402

TMP = tempfile.mkdtemp(prefix="akatsuki_priv_int_")
SC.LEGACY_SAVE_PATH = os.path.join(TMP, "save_state.json")
SC.SAVE_DIR = os.path.join(TMP, "saves")
SC.WORLD_DIR = os.path.join(TMP, "world")
os.makedirs(SC.SAVE_DIR, exist_ok=True)
os.makedirs(SC.WORLD_DIR, exist_ok=True)
with open(SC.LEGACY_SAVE_PATH, "w", encoding="utf-8") as f:
    json.dump({"player_name": "Host", "deploy": [62112]}, f)
# 942821c 起 localtest* 属于测试账号，find_player/邀请列表会剔除；
# 这里改用普通开发账号 dev-guest2（对应真实客户端 --token guest2）。
with open(os.path.join(SC.SAVE_DIR, "dev-guest2.json"),
          "w", encoding="utf-8") as f:
    json.dump({"player_name": "Guest2", "deploy": [302]}, f)
PE.reset_for_test(os.path.join(SC.WORLD_DIR, "private_events.json"))
Q.persist = lambda conn: None

FAIL = []


class FakeConn:
    def __init__(self, uid, name):
        self.account_uid = uid
        self.username = name
        self.dev_multi = True
        self.state = {"player_name": name, "deploy": [62112],
                      "items": {}, "item_slot_next": 1}
        self.addr = ("test", 0)
        self.pushes = []

    def push(self, *args, **kwargs):
        self.pushes.append((args, kwargs))


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


host = FakeConn("dev-localtest", "localtest")
IT.grant(host, 135, 1)
chk(IT.count(host, 135) == 1, "I1 挑戦状 135 已入包")
errno, key = PE.create(host, 135, ["dev-guest2"])
chk(errno == 0 and key == "dev-localtest_10", "I2 create %s %s" % (errno, key))
chk(IT.count(host, 135) == 0, "I3 create 真扣 1 张")
guest_path = os.path.join(SC.SAVE_DIR, "dev-guest2.json")
with open(guest_path, encoding="utf-8") as f:
    g = json.load(f)
mails = g.get("mails") or []
chk(len(mails) == 1 and mails[0].get("format") == 31,
    "I4 邀请邮件写进 guest 独立档")
chk(mails[0].get("subject") == key, "I5 邮件 subject=eventKey")
chk(HP.find_player("dev-guest2")["name"] == "Guest2",
    "I6 helpers 能读到 guest")

print("ALL OK" if not FAIL else "FAILED: %s" % FAIL)
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if FAIL else 0)
