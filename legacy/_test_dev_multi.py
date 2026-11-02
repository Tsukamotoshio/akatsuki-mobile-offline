# -*- coding: utf-8 -*-
"""开发版多账号测试架（2026-10-31）。

localtest 继续用 save_state.json；localtest2 用 saves/dev-localtest2.json。
两个客户端用不同 --token 登录后，好友列表/私人活动邮件能互相看到。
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
import save_store as SS           # noqa: E402
import server_config as SC        # noqa: E402

FAIL = []
TMP = tempfile.mkdtemp(prefix="akatsuki_dev_multi_")


class FakeConn:
    def __init__(self, uid, name):
        self.account_uid = uid
        self.username = name
        self.dev_multi = True
        self.state = {"player_name": name}


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


try:
    SC.LEGACY_SAVE_PATH = os.path.join(TMP, "save_state.json")
    SC.SAVE_DIR = os.path.join(TMP, "saves")
    os.makedirs(SC.SAVE_DIR, exist_ok=True)
    with open(SC.LEGACY_SAVE_PATH, "w", encoding="utf-8") as f:
        json.dump({"player_name": "Host", "deploy": [62112]}, f)
    # 942821c 起 localtest* 属于测试账号，好友/支援/邀请列表统一剔除。
    # 这里用一个普通开发账号（dev-alpha）验证多账号可见性。
    with open(os.path.join(SC.SAVE_DIR, "dev-alpha.json"),
              "w", encoding="utf-8") as f:
        json.dump({"player_name": "Alpha", "deploy": [302]}, f)

    host = FakeConn("dev-localtest", "localtest")
    guest = FakeConn("dev-alpha", "alpha")
    chk(SS.save_path(host) == SC.LEGACY_SAVE_PATH,
        "D1 localtest 仍用 save_state.json")
    chk(SS.save_path(guest) == os.path.join(
        SC.SAVE_DIR, "dev-alpha.json"),
        "D2 普通开发账号用独立档")

    names = [p["name"] for p in HP.list_players(host)]
    chk("Alpha" in names and "Host" not in names,
        "D3 房主好友列表含 Alpha、不含自己：%s" % names)
    names2 = [p["name"] for p in HP.list_players(guest)]
    chk("Host" not in names2 and "Alpha" not in names2,
        "D4 客人列表剔除测试账号 Host、不含自己：%s" % names2)
    info = HP.find_player("dev-alpha")
    chk(info and info["name"] == "Alpha" and int(info["rid"]) == 302,
        "D5 find_player 读到角色/等级：%s" % info)
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print("ALL OK" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
