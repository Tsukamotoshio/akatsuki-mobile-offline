# -*- coding: utf-8 -*-
"""线上每账号存档：隔离、原子写、.bak 恢复、备份。"""
import io
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import save_store as SS
import server_config as SC

FAIL = []
TMP = tempfile.mkdtemp(prefix="akatsuki_save_")


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


class C:
    def __init__(self, uid):
        self.account_uid = uid
        self.addr = ("test", 1)
        self.state = {"account_uid": uid, "quests": {}}


SC.ONLINE = True
SC.DATA_DIR = TMP
SC.SAVE_DIR = os.path.join(TMP, "saves")
SC.BACKUP_DIR = os.path.join(TMP, "backups")
SC.TEMPLATE_PATH = os.path.join(TMP, "template.json")
with io.open(SC.TEMPLATE_PATH, "w", encoding="utf-8") as f:
    json.dump({"quests": {}, "roles_owned": [201]}, f)

c1 = C("u1111111111111111")
c2 = C("u2222222222222222")

# T1 新账号模板
p1 = SS.ensure(c1)
with io.open(p1, encoding="utf-8") as f:
    d1 = json.load(f)
chk(os.path.exists(p1) and d1.get("roles_owned") == [201], "T1 新账号复制模板")
chk(SS.ensure(c1) == p1, "T1 ensure 幂等")

# T2 两账号隔离
chk(SS.save(c1, {"quests": {"q": 1}, "player_name": "A"}), "T2 账号 A 写档")
chk(SS.save(c2, {"quests": {"q": 2}, "player_name": "B"}), "T2 账号 B 写档")
da = SS.load(c1)
db = SS.load(c2)
chk(da.get("player_name") == "A" and db.get("player_name") == "B",
    "T2 两账号互不覆盖")
chk(SS.save_path(c1) != SS.save_path(c2), "T2 路径不同")

# T3 .bak 是上一版
chk(SS.save(c1, {"quests": {"q": 3}, "player_name": "A2"}), "T3 账号 A 二次写档")
with io.open(p1 + ".bak", encoding="utf-8") as f:
    bak = json.load(f)
chk(bak.get("player_name") == "A", "T3 .bak 保留上一版")

# T4 序列化失败不破坏主档
before = SS.load(c1)
bad = SS.save(c1, {"quests": {"x": object()}})
after = SS.load(c1)
chk(bad is False and after == before, "T4 序列化失败保持旧档")

# T5 主档损坏回退 .bak
with io.open(p1, "w", encoding="utf-8") as f:
    f.write("{ broken")
rec = SS.load(c1)
chk(rec.get("player_name") == "A", "T5 主档损坏 -> 读 .bak")

# T6 手动备份
bp = SS.backup(c2, "test")
chk(bp and os.path.exists(bp), "T6 手动备份生成")

# T7 离线回退路径（不写，避免覆盖在线存档）
SC.ONLINE = False
legacy = C("u3333333333333333")
chk(SS.save_path(legacy) == SC.LEGACY_SAVE_PATH, "T7 离线回退全局档路径")

print("ALL OK — 线上存档隔离" if not FAIL else "FAILED: %s" % FAIL)
try:
    shutil.rmtree(TMP, ignore_errors=True)
except Exception:
    pass
sys.exit(1 if FAIL else 0)
