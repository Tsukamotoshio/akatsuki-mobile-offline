# -*- coding: utf-8 -*-
"""quests.persist/restore 的线上/离线分流。"""
import io
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quests as Q
import save_store as SS
import server_config as SC

FAIL = []
TMP = tempfile.mkdtemp(prefix="akatsuki_qsave_")


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


class C:
    def __init__(self, uid=None, state=None):
        self.addr = ("test", 1)
        self.account_uid = uid
        self.state = state or {}


SC.ONLINE = True
SC.DATA_DIR = TMP
SC.SAVE_DIR = os.path.join(TMP, "saves")
SC.BACKUP_DIR = os.path.join(TMP, "backups")
SC.TEMPLATE_PATH = os.path.join(TMP, "template.json")
with io.open(SC.TEMPLATE_PATH, "w", encoding="utf-8") as f:
    json.dump({"quests": {}}, f)

uid = "u1234567890abcdef"
c = C(uid, {"account_uid": uid, "quests": {}, "_account_ready": True,
            "player_name": "Alice", "player_lv": 1})
SS.ensure(c)
Q.persist(c)
p = SS.save_path(c)
with io.open(p, encoding="utf-8") as f:
    d = json.load(f)
chk(os.path.exists(p) and d.get("player_name") == "Alice",
    "T1 线上新账号 quests 为空也能落盘")

c2 = C(uid, {"account_uid": uid})
Q.restore(c2)
chk(c2.state.get("player_name") == "Alice", "T2 线上 restore 读到独立存档")

# 离线：空 quests 且无 _account_ready 时仍然拒绝写
SC.ONLINE = False
Q.SAVE_PATH = os.path.join(TMP, "legacy.json")
c3 = C(None, {"quests": {}, "player_name": "Offline"})
Q.persist(c3)
chk(not os.path.exists(Q.SAVE_PATH), "T3 离线空 quests 守卫不变")

# 离线：有 quests 时写旧路径
c4 = C(None, {"quests": {"100": {"status": 3}}, "player_name": "Offline"})
Q.persist(c4)
with io.open(Q.SAVE_PATH, encoding="utf-8") as f:
    d4 = json.load(f)
chk(d4.get("player_name") == "Offline" and d4.get("quests"),
    "T4 离线仍写 SAVE_PATH")

print("ALL OK — quests 存档分流" if not FAIL else "FAILED: %s" % FAIL)
try:
    shutil.rmtree(TMP, ignore_errors=True)
except Exception:
    pass
sys.exit(1 if FAIL else 0)
