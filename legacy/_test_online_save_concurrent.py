# -*- coding: utf-8 -*-
"""同账号多线程写档：不能出现半截 JSON/互相覆盖损坏。"""
import io
import json
import os
import shutil
import sys
import tempfile
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import save_store as SS
import server_config as SC

TMP = tempfile.mkdtemp(prefix="akatsuki_conc_")
SC.ONLINE = True
SC.DATA_DIR = TMP
SC.SAVE_DIR = os.path.join(TMP, "saves")
SC.BACKUP_DIR = os.path.join(TMP, "backups")
SC.TEMPLATE_PATH = os.path.join(TMP, "template.json")
with io.open(SC.TEMPLATE_PATH, "w", encoding="utf-8") as f:
    json.dump({"quests": {}}, f)

FAIL = []


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


class C:
    def __init__(self, uid):
        self.account_uid = uid
        self.addr = ("test", 0)
        self.state = {"account_uid": uid}


c = C("uCONCURRENT000001")
SS.ensure(c)
errors = []


def writer(tid):
    try:
        for i in range(20):
            data = {"quests": {"t%d" % tid: i}, "player_name": "T%d" % tid,
                    "items": {"%d" % (tid * 100 + i): i}}
            if not SS.save(c, data):
                errors.append("save false t%d i%d" % (tid, i))
    except Exception as e:
        errors.append("t%d %s %s" % (tid, type(e).__name__, e))


threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
for t in threads:
    t.start()
for t in threads:
    t.join()

chk(not errors, "T1 4 线程写档无异常：%s" % errors[:3])
path = SS.save_path(c)
with io.open(path, encoding="utf-8") as f:
    d = json.load(f)
chk(isinstance(d, dict) and d.get("player_name") in
    ("T0", "T1", "T2", "T3"), "T2 主档最终可解析且是完整写入")
try:
    with io.open(path + ".bak", encoding="utf-8") as f:
        b = json.load(f)
    chk(isinstance(b, dict), "T3 .bak 可解析")
except OSError:
    chk(False, "T3 .bak 存在")

print("ALL OK — 并发写档" if not FAIL else "FAILED: %s" % FAIL)
try:
    shutil.rmtree(TMP, ignore_errors=True)
except Exception:
    pass
sys.exit(1 if FAIL else 0)
