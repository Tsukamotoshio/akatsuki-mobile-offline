# -*- coding: utf-8 -*-
"""B2 账号 API + 香港网页客户端联调测试。

  B1  token 校验（无 token 401）
  B2  normalize / create / get_by_username
  B3  authenticate 正确/错误密码；错误密码 errno=16
  B4  set_password 后旧密码失效、新密码可用
  B5  set_status 封禁后不能登录，解封恢复
  B6  list_accounts / count_auth_actions / delete
  B7  香港网页客户端 AccountApiClient 全流程
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(os.path.dirname(HERE), "tools", "online")
sys.path.insert(0, HERE)
sys.path.insert(0, TOOLS)

TMP = tempfile.mkdtemp(prefix="ak_b2_")
os.environ["AKATSUKI_ONLINE"] = "1"
os.environ["AKATSUKI_DATA_DIR"] = TMP
os.environ["AKATSUKI_SAVE_DIR"] = os.path.join(TMP, "saves")
os.environ["AKATSUKI_BACKUP_DIR"] = os.path.join(TMP, "backups")
os.environ["AKATSUKI_WORLD_DIR"] = os.path.join(TMP, "world")
os.environ["AKATSUKI_LOG_DIR"] = os.path.join(TMP, "logs")
os.environ["AKATSUKI_AUTH_ITERATIONS"] = "1000"
os.environ["AKATSUKI_ACCOUNT_API_PORT"] = "0"

import accounts as A              # noqa: E402
import account_api as API         # noqa: E402
import web_account_api as W       # noqa: E402

TOKEN = "test-token-b2-123456"
A.init_db(os.path.join(TMP, "accounts.sqlite3"))

srv = API.make_server("127.0.0.1", 0, TOKEN)
PORT = int(srv.server_address[1])
stop = threading.Event()
th = threading.Thread(target=API.serve, args=(stop, srv), daemon=True)
th.start()
BASE = "http://127.0.0.1:%d" % PORT


def raw(method, payload, token=TOKEN):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        BASE + "/v1/accounts/" + method, data=data,
        headers={"Content-Type": "application/json", "X-Akatsuki-Token": token})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


try:
    # B1
    code, obj = raw("normalize", {"username": "b2user"}, token="wrong")
    assert code == 401, (code, obj)
    print("B1 OK：无 token 被拒")

    # B2（2026-11-02：用户名区分大小写，key 就是显示名原样）
    code, obj = raw("normalize", {"username": "B2User"})
    assert code == 200 and obj["display"] == "B2User" and obj["key"] == "B2User", obj
    assert A.get_by_username("b2user") is None
    acct = A.create_account("B2User", b"password123", "127.0.0.1")
    assert acct.uid.startswith("u")
    code, obj = raw("get_by_username", {"username": "B2User"})
    assert code == 200 and obj["account"]["uid"] == acct.uid, obj
    code, obj = raw("get_by_username", {"username": "b2user"})
    assert code == 200 and obj["account"] is None, obj
    print("B2 OK：normalize / create / get_by_username（大小写敏感）")

    # B3
    code, obj = raw("authenticate", {
        "username": "B2User", "password": "wrongpass", "ip": "127.0.0.1",
        "register": False})
    assert obj["errno"] == 16 and obj["account"] is None, obj
    code, obj = raw("authenticate", {
        "username": "B2User", "password": "password123", "ip": "127.0.0.1",
        "register": False})
    assert obj["errno"] == 0 and obj["account"]["uid"] == acct.uid, obj
    print("B3 OK：密码错误 16 / 正确登录")

    # B4
    code, obj = raw("set_password", {
        "uid": acct.uid, "password": "newpassword123"})
    assert code == 200 and obj["ok"], obj
    _, obj = raw("authenticate", {
        "username": "B2User", "password": "password123", "ip": "127.0.0.1",
        "register": False})
    assert obj["errno"] == 16, obj
    _, obj = raw("authenticate", {
        "username": "B2User", "password": "newpassword123", "ip": "127.0.0.1",
        "register": False})
    assert obj["errno"] == 0, obj
    print("B4 OK：改密后旧密码失效")

    # B5
    code, obj = raw("set_status", {
        "uid": acct.uid, "status": "banned", "reason": "b2 test"})
    assert code == 200 and obj["ok"], obj
    _, obj = raw("authenticate", {
        "username": "B2User", "password": "newpassword123", "ip": "127.0.0.1",
        "register": False})
    assert obj["errno"] == 16, obj
    raw("set_status", {"uid": acct.uid, "status": "active"})
    _, obj = raw("authenticate", {
        "username": "B2User", "password": "newpassword123", "ip": "127.0.0.1",
        "register": False})
    assert obj["errno"] == 0, obj
    print("B5 OK：封禁/解封")

    # B6
    code, obj = raw("list", {"limit": 20})
    assert code == 200 and any(a["uid"] == acct.uid for a in obj["accounts"]), obj
    code, obj = raw("count_auth", {
        "ip": "127.0.0.1", "since": 0, "actions": ["create", "register"]})
    assert code == 200 and obj["count"] >= 1, obj
    print("B6 OK：list / count_auth")

    # B7
    c = W.AccountApiClient(BASE, TOKEN)
    display, key = c.normalize_username("B2Client")
    assert (display, key) == ("B2Client", "B2Client")
    acct2 = c.create_account("B2Client", b"clientpass123", "127.0.0.1")
    assert acct2 and acct2.username == "B2Client"
    got, err = c.authenticate_or_register(
        "B2Client", b"clientpass123", register=False)
    assert err == 0 and got.uid == acct2.uid
    c.set_password(acct2.uid, b"clientpass456")
    _, err = c.authenticate_or_register(
        "B2Client", b"clientpass123", register=False)
    assert err == 16
    _, err = c.authenticate_or_register(
        "B2Client", b"clientpass456", register=False)
    assert err == 0
    assert any(a.uid == acct2.uid for a in c.list_accounts(50))
    assert c.count_auth_actions("127.0.0.1", 0) >= 1
    assert c.get_by_username("B2Client").uid == acct2.uid
    c.set_status(acct2.uid, "banned", "test")
    assert c.get(acct2.uid).status == "banned"
    c.set_status(acct2.uid, "active")
    c.delete_account(acct2.uid)
    assert c.get_by_username("B2Client") is None
    print("B7 OK：香港网页客户端全流程（大小写敏感）")

    print("ALL OK")
finally:
    stop.set()
    th.join(3)
    try:
        srv.server_close()
    except Exception:
        pass
    shutil.rmtree(TMP, ignore_errors=True)
