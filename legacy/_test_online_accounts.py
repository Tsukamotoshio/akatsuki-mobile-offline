# -*- coding: utf-8 -*-
"""线上账号系统：注册/登录/锁定/封禁/改密。"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import accounts as A
import server_config as SC

FAIL = []
TMP = tempfile.mkdtemp(prefix="akatsuki_acc_")


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


SC.ACCOUNTS_DB = os.path.join(TMP, "accounts.sqlite3")
SC.LOG_DIR = os.path.join(TMP, "logs")
SC.AUTH_LOG_PATH = os.path.join(SC.LOG_DIR, "auth.jsonl")
SC.REGISTRATION_OPEN = True
SC.REGISTER_PER_IP_HOURLY = 100
SC.LOGIN_FAIL_LIMIT = 3
SC.LOGIN_FAIL_WINDOW = 900
SC.LOGIN_LOCK_SECONDS = 60
SC.AUTH_ITERATIONS = 1000

A.init_db(SC.ACCOUNTS_DB)

# T1 首次注册
a, err = A.authenticate_or_register("Alice", b"Pass123", "1.1.1.1")
chk(err == 0 and a and a.username == "Alice" and a.uid.startswith("u"),
    "T1 首次登录自动注册")
chk(A.count() == 1, "T1 账号数 = 1")

# 线上 AKATSUKI_REGISTRATION_OPEN=0：未知用户名不能靠客户端登录自动建号。
SC.REGISTRATION_OPEN = False

# T2 大小写严格匹配（2026-11-02 用户要求）
a2, err = A.authenticate_or_register("alice", b"Pass123", "1.1.1.1")
chk(err == 16 and a2 is None, "T2 大小写不同的登录被拒绝")
a2b, err = A.authenticate_or_register("Alice", b"Pass123", "1.1.1.1")
chk(err == 0 and a2b and a2b.uid == a.uid and a2b.username == "Alice",
    "T2 精确大小写登录成功、显示名保留")

# T3 错误密码
a3, err = A.authenticate_or_register("Alice", b"Wrong123", "1.1.1.1")
chk(err == 16 and a3 is None, "T3 错误密码 -> errno 16")

# T4 非法用户名/密码
for name, pwd, label in (
        ("ab", b"Pass123", "T4 用户名过短"),
        ("bad name", b"Pass123", "T4 用户名含空格"),
        ("Bobby", b"", "T4 空密码"),
        ("Bobby", "密码1234".encode("utf-8"), "T4 非 ASCII 密码"),
        ("Bobby", b"x" * 65, "T4 密码过长")):
    _a, _e = A.authenticate_or_register(name, pwd, "1.1.1.1")
    chk(_e == 16 and _a is None, label)

# T5 已有账号再次“注册”= 登录
a5, err = A.authenticate_or_register("Alice", b"Pass123", "1.1.1.1")
chk(err == 0 and a5.uid == a.uid and A.count() == 1,
    "T5 已存在账号不重复建号")

# T5b 大小写不同可注册为独立账号
al = A.create_account("alice", b"Lower123", "1.1.1.1")
chk(al.uid != a.uid and A.count() == 2, "T5b Alice/alice 是两个账号")
_a, _e = A.authenticate_or_register("alice", b"Lower123", "1.1.1.1")
chk(_e == 0 and _a and _a.uid == al.uid, "T5b 小写账号独立登录")

# T6 失败锁定
A.create_account("Bobby", b"BobPass1", "2.2.2.2")
for i in range(3):
    _a, _e = A.authenticate_or_register("Bobby", b"bad%d" % i, "2.2.2.2")
    chk(_e == 16, "T6 失败第 %d 次 -> 16" % (i + 1))
_a, _e = A.authenticate_or_register("Bobby", b"BobPass1", "2.2.2.2")
chk(_e == 16 and _a is None, "T6 锁定后正确密码也拒绝")
# 手动解锁，验证恢复
A._db().execute("UPDATE accounts SET lock_until=0 WHERE username_key='Bobby'")
A._db().commit()
_a, _e = A.authenticate_or_register("Bobby", b"BobPass1", "2.2.2.2")
chk(_e == 0 and _a and _a.username == "Bobby", "T6 解锁后可登录")

# T7 封禁/解封
b = A.get_by_username("Bobby")
A.set_status(b.uid, "banned", "test")
_a, _e = A.authenticate_or_register("Bobby", b"BobPass1", "2.2.2.2")
chk(_e == 16 and _a is None, "T7 封禁 -> 16")
A.set_status(b.uid, "active")
_a, _e = A.authenticate_or_register("Bobby", b"BobPass1", "2.2.2.2")
chk(_e == 0 and _a, "T7 解封后可登录")

# T8 改密
A.set_password(b.uid, b"NewPass9")
_a, _e = A.authenticate_or_register("Bobby", b"BobPass1", "2.2.2.2")
chk(_e == 16, "T8 旧密码失效")
_a, _e = A.authenticate_or_register("Bobby", b"NewPass9", "2.2.2.2")
chk(_e == 0 and _a, "T8 新密码可登录")

# T9 create_account 重名
try:
    A.create_account("Alice", b"Another1", "3.3.3.3")
    chk(False, "T9 重复 create_account 应抛异常")
except A.AccountExists:
    chk(True, "T9 重复 create_account 抛 AccountExists")

# T10 注册限流
SC.REGISTRATION_OPEN = True
SC.REGISTER_PER_IP_HOURLY = 1
_d, _e = A.authenticate_or_register("Carol", b"Carol123", "9.9.9.9")
chk(_e == 0 and _d, "T10 同 IP 第 1 个账号可注册")
_d2, _e2 = A.authenticate_or_register("Dave", b"Dave1234", "9.9.9.9")
chk(_e2 == 5 and _d2 is None, "T10 同 IP 超限 -> errno 5")

# T11 列表
names = [x.username for x in A.list_accounts()]
chk("Alice" in names and "Bobby" in names, "T11 list_accounts")

# T12 旧库 lower(username) 键迁移为大小写敏感键
A._db().execute("UPDATE accounts SET username_key='carol' WHERE username='Carol'")
A._db().commit()
A.init_db(SC.ACCOUNTS_DB)
chk(A.get_by_username("Carol") is not None, "T12 迁移后 Carol 可查")
chk(A.get_by_username("carol") is None, "T12 迁移后 carol 不匹配")

print("ALL OK — 线上账号系统" if not FAIL else "FAILED: %s" % FAIL)
A.close()
try:
    shutil.rmtree(TMP, ignore_errors=True)
except Exception:
    pass
sys.exit(1 if FAIL else 0)
