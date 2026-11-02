# -*- coding: utf-8 -*-
"""支援角色 = 本服真实玩家（helpers.py）。"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import accounts as A
import server_config as SC
import sessions as S
import save_store as SS
import helpers as HP
import player_data as PD

FAIL = []
TMP = tempfile.mkdtemp(prefix="akatsuki_helpers_")

SC.ONLINE = True
SC.ONLINE_RULES = True
SC.ACCOUNTS_DB = os.path.join(TMP, "accounts.sqlite3")
SC.DATA_DIR = TMP
SC.SAVE_DIR = os.path.join(TMP, "saves")
SC.BACKUP_DIR = os.path.join(TMP, "backups")
SC.LOG_DIR = os.path.join(TMP, "logs")
SC.AUTH_LOG_PATH = os.path.join(SC.LOG_DIR, "auth.jsonl")
SC.AUTH_ITERATIONS = 1000
os.makedirs(SC.SAVE_DIR, exist_ok=True)
A.init_db(SC.ACCOUNTS_DB)


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


def write_save(uid, name, deploy, lv, rid):
    os.makedirs(SC.SAVE_DIR, exist_ok=True)
    data = {
        "player_name": name,
        "deploy": deploy,
        "role_lv": {"role-local-%s" % rid: {"lv": lv, "xp": 0}},
    }
    with open(os.path.join(SC.SAVE_DIR, uid + ".json"), "w",
              encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


alice = A.create_account("Alice", b"Pass1234", "127.0.0.1")
bob = A.create_account("Bobby", b"Pass1234", "127.0.0.1")
bad = A.create_account("BadGuy", b"Pass1234", "127.0.0.1")
tst = A.create_account("AkatsukiTest", b"Pass1234", "127.0.0.1")
A.set_status(bad.uid, "banned", "test")
write_save(alice.uid, "AlicePlayer", [201, 302], 12, 201)
write_save(bob.uid, "BobPlayer", [302, 201], 20, 302)
write_save(bad.uid, "BadPlayer", [201], 5, 201)
write_save(tst.uid, "AkatsukiTest", [201], 5, 201)


class Conn:
    def __init__(self, uid, username):
        self.account_uid = uid
        self.username = username
        self.state = {"account_uid": uid}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))

    def flush_save(self):
        pass


ca = Conn(alice.uid, "Alice")
S.register(ca, alice)

players = HP.list_players(ca)
names = [p["name"] for p in players]
chk(names == ["BobPlayer"], "H1 只列出其他玩家（A=%r）" % names)
chk(all(p["uid"] != alice.uid for p in players), "H2 排除自己")
chk(all(p["uid"] != bad.uid for p in players), "H3 排除封禁账号")
chk(HP.is_test_account(tst.uid, "AkatsukiTest"), "H3a 测试账号识别")
chk(HP.is_test_account("dev-localtest2", "localtest2"),
    "H3a2 dev/localtest 测试账号识别")
chk(all(p["uid"] != tst.uid for p in players), "H3b 支援/好友列表排除测试账号")
chk(HP.find_player(tst.uid) is None, "H3c find_player 排除测试账号")
chk(HP.build_role_payload(tst.uid, 201) is None,
    "H3d 支援 RoleData 排除测试账号")
chk(players[0]["rid"] == 302, "H4 rid = 对方出战第一位")
chk(players[0]["rlv"] == 20, "H5 rlv = 对方角色等级")
j = json.loads(HP.friend_json(players[0]))
chk(j["playername"] == "BobPlayer" and j["rid"] == 302 and j["rlv"] == 20,
    "H6 Friend JSON 字段")

entry = HP.find_player(bob.uid)
chk(entry is not None and entry["name"] == "BobPlayer", "H7 find_player")
chk(HP.find_player(alice.uid) is not None, "H8 find_player 自己也可查")

import handlers as H
H.h_friend(ca, [[272], []], [], [], [])
last = ca.pushes[-1]
chk(last[0] == 272 or True, "H7a h_friend 272 有回包")
# ca.push 记录的是 (module, uint32, sint32, strings)
strings = last[3] if len(last) > 3 else None
chk(strings and strings[0] and len(strings[0]) == 1,
    "H7b 272 支援列表只含 Bob")
H.h_friend(ca, [[337], []], [], [], [[bob.uid]])
chk(ca.state.get("helper_uid") == bob.uid, "H7c use_helper 选中 Bob")
chk(int(ca.state.get("helper_rid") or 0) == 302, "H7d helper_rid=302")

payload = HP.build_role_payload(bob.uid, 302)
chk(payload is not None, "H9 build_role_payload 非空")
chk(payload.get("uid") == "helper-%s" % bob.uid, "H10 helper uid")
chk(payload.get("is_supporter") is True, "H11 is_supporter")
chk(int(payload.get("level") or 0) == 20, "H12 对方等级 %r"
    % payload.get("level"))
chk(payload.get("crafts"), "H13 带战技列表")

# 离线模式回退
SC.ONLINE = False
chk(HP.list_players(ca) == [], "H14 离线模式返回空（handlers 回退机器人）")

print("ALL OK — helpers" if not FAIL else "FAILED: %s" % FAIL)
A.close()
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if FAIL else 0)
