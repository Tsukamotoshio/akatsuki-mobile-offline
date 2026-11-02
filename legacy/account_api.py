# -*- coding: utf-8 -*-
"""B2 账号 API：大陆游戏服把账号库借给香港网页用。

拓扑（B2）：
    香港网页 web_server.py --(WireGuard, X-Akatsuki-Token)-->
        大陆游戏服 127.0.0.1:22880 / 10.x:22880 --> accounts.sqlite3

为什么不是反方向：游戏登录是热路径，账号库必须跟 game_server 同机；
网页注册/改密是低频操作，走一次内网 API 可以接受。

安全：
- 默认不启动（AKATSUKI_ACCOUNT_API_PORT=0），单机部署完全不受影响。
- 只应绑定 WireGuard/内网地址，不要暴露公网。
- 所有请求必须带 X-Akatsuki-Token；token 文件默认
  data/account_api.token（0600），由 ensure_token() 生成。
- 不记录请求体（密码不落日志）。

接口（POST JSON）：
    /v1/accounts/normalize          {username}
    /v1/accounts/get                {uid}
    /v1/accounts/get_by_username    {username}
    /v1/accounts/create             {username,password,ip}
    /v1/accounts/authenticate       {username,password,ip,register}
    /v1/accounts/set_password       {uid,password}
    /v1/accounts/set_status         {uid,status,reason}
    /v1/accounts/rename             {uid,new_username}
    /v1/accounts/delete             {uid}
    /v1/accounts/list               {limit}
    /v1/accounts/count_auth         {ip,since,actions}
    GET /health                     需 token，返回账号数
"""
import hmac
import io
import json
import os
import secrets
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import accounts as A
import server_config as SC

_MAX_BODY = 64 * 1024


def _log(msg):
    line = "[%s] [account_api] %s" % (
        time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        print(line, flush=True)
    except Exception:
        pass
    try:
        os.makedirs(SC.LOG_DIR, exist_ok=True)
        with io.open(os.path.join(SC.LOG_DIR, "account_api.log"), "a",
                     encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def ensure_token():
    """环境变量优先；否则读/生成 data/account_api.token（0600）。"""
    tok = (SC.ACCOUNT_API_TOKEN or "").strip()
    if tok:
        return tok
    path = SC.ACCOUNT_API_TOKEN_PATH
    try:
        with io.open(path, encoding="utf-8") as f:
            tok = f.read().strip()
        if len(tok) >= 16:
            return tok
    except OSError:
        pass
    tok = secrets.token_hex(32)
    try:
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, (tok + "\n").encode("utf-8"))
        finally:
            os.close(fd)
        _log("已生成账号 API token：%s" % path)
    except OSError as e:
        _log("生成账号 API token 失败：%s" % e)
    return tok


def _account_json(acct):
    if acct is None:
        return None
    try:
        import sessions as S
        online = S.find(acct.uid) is not None
    except Exception:
        online = False
    return {
        "uid": acct.uid,
        "username": acct.username,
        "status": acct.status,
        "created_at": acct.created_at,
        "last_login_at": acct.last_login_at,
        "last_logout_at": acct.last_logout_at,
        "last_ip": acct.last_ip,
        "login_count": acct.login_count,
        "ban_until": acct.ban_until,
        "online": online,
    }


def _password(value):
    if not isinstance(value, str):
        raise A.InvalidPassword("password")
    try:
        return value.encode("ascii")
    except UnicodeEncodeError:
        raise A.InvalidPassword("password")


class _Handler(BaseHTTPRequestHandler):
    server_version = "AkatsukiAccountAPI/1.0"

    def log_message(self, fmt, *args):
        # 避免默认 access log 把路径/长度刷进 journal；错误由 _log 记录。
        return

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass

    def _authed(self):
        want = getattr(self.server, "token", "")
        got = self.headers.get("X-Akatsuki-Token") or ""
        return bool(want) and hmac.compare_digest(want, got)

    def _read_json(self):
        try:
            n = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            n = 0
        if n <= 0 or n > _MAX_BODY:
            return None
        try:
            raw = self.rfile.read(n)
            obj = json.loads(raw.decode("utf-8"))
            return obj if isinstance(obj, dict) else None
        except (OSError, ValueError, UnicodeDecodeError):
            return None

    def do_GET(self):
        if not self._authed():
            return self._send(401, {"ok": False, "error": "unauthorized"})
        if self.path == "/health":
            return self._send(200, {"ok": True, "accounts": A.count()})
        return self._send(404, {"ok": False, "error": "not_found"})

    def do_POST(self):
        if not self._authed():
            return self._send(401, {"ok": False, "error": "unauthorized"})
        prefix = "/v1/accounts/"
        if not self.path.startswith(prefix):
            return self._send(404, {"ok": False, "error": "not_found"})
        method = self.path[len(prefix):].strip("/")
        obj = self._read_json()
        if obj is None:
            return self._send(400, {"ok": False, "error": "bad_json"})
        try:
            return self._dispatch(method, obj)
        except Exception as e:
            _log("接口 %s 异常：%s %s\n%s"
                 % (method, type(e).__name__, e, traceback.format_exc()))
            return self._send(500, {"ok": False, "error": "server"})

    def _dispatch(self, method, obj):
        if method == "normalize":
            try:
                display, key = A.normalize_username(obj.get("username"))
            except A.InvalidUsername:
                return self._send(400, {"ok": False,
                                        "code": "invalid_username"})
            return self._send(200, {"ok": True, "display": display, "key": key})

        if method == "get":
            return self._send(200, {"ok": True,
                                    "account": _account_json(
                                        A.get(str(obj.get("uid") or "")))})

        if method == "get_by_username":
            acct = A.get_by_username(obj.get("username"))
            return self._send(200, {"ok": True, "account": _account_json(acct)})

        if method == "create":
            try:
                acct = A.create_account(
                    obj.get("username"), _password(obj.get("password")),
                    str(obj.get("ip") or ""))
            except A.InvalidUsername:
                return self._send(400, {"ok": False,
                                        "code": "invalid_username"})
            except A.InvalidPassword:
                return self._send(400, {"ok": False,
                                        "code": "invalid_password"})
            except A.AccountExists:
                return self._send(409, {"ok": False, "code": "exists"})
            return self._send(200, {"ok": True,
                                    "account": _account_json(acct)})

        if method == "authenticate":
            try:
                pw = _password(obj.get("password"))
            except A.InvalidPassword:
                return self._send(200, {"ok": False, "errno": 16,
                                        "account": None})
            acct, err = A.authenticate_or_register(
                obj.get("username"), pw, str(obj.get("ip") or ""),
                register=obj.get("register"))
            return self._send(200, {
                "ok": not err,
                "errno": int(err or 0),
                "account": _account_json(acct),
            })

        if method == "set_password":
            try:
                A.set_password(str(obj.get("uid") or ""),
                               _password(obj.get("password")))
            except A.InvalidPassword:
                return self._send(400, {"ok": False,
                                        "code": "invalid_password"})
            return self._send(200, {"ok": True})

        if method == "set_status":
            try:
                days = int(obj.get("days") or 0)
            except (TypeError, ValueError):
                days = 0
            try:
                ban_until = int(obj.get("ban_until") or 0)
            except (TypeError, ValueError):
                ban_until = 0
            if days > 0:
                ban_until = int(time.time()) + days * 86400
            try:
                A.set_status(str(obj.get("uid") or ""),
                             str(obj.get("status") or ""),
                             str(obj.get("reason") or ""),
                             ban_until=ban_until)
            except ValueError:
                return self._send(400, {"ok": False, "code": "bad_status"})
            return self._send(200, {"ok": True})

        if method == "rename":
            try:
                acct = A.rename_account(str(obj.get("uid") or ""),
                                        obj.get("new_username"))
            except (KeyError, A.InvalidUsername):
                return self._send(400, {"ok": False,
                                        "code": "invalid_username"})
            except A.AccountExists:
                return self._send(409, {"ok": False, "code": "exists"})
            return self._send(200, {"ok": True,
                                    "account": _account_json(acct)})

        if method == "delete":
            try:
                acct = A.delete_account(str(obj.get("uid") or ""))
            except KeyError:
                return self._send(404, {"ok": False, "code": "not_found"})
            return self._send(200, {"ok": True,
                                    "account": _account_json(acct)})

        if method == "list":
            try:
                limit = int(obj.get("limit") or 200)
            except (TypeError, ValueError):
                limit = 200
            limit = max(1, min(2000, limit))
            return self._send(200, {
                "ok": True,
                "accounts": [_account_json(a)
                             for a in A.list_accounts(limit=limit)],
            })

        if method == "count_auth":
            try:
                since = int(obj.get("since") or 0)
            except (TypeError, ValueError):
                since = 0
            actions = obj.get("actions") or ["create", "register"]
            if not isinstance(actions, (list, tuple)):
                actions = ["create", "register"]
            return self._send(200, {
                "ok": True,
                "count": A.count_auth_actions(
                    str(obj.get("ip") or ""), since, actions),
            })

        return self._send(404, {"ok": False, "error": "not_found"})


class AccountApiServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, token, handler=_Handler):
        super().__init__(addr, handler)
        self.token = token


def make_server(host=None, port=None, token=None):
    host = host if host is not None else SC.ACCOUNT_API_HOST
    port = int(SC.ACCOUNT_API_PORT if port is None else port)
    token = token or ensure_token()
    if not token:
        raise RuntimeError("账号 API token 为空")
    srv = AccountApiServer((host, port), token)
    _log("监听 %s:%s" % (host, srv.server_address[1]))
    return srv


def serve(stop_event, srv=None):
    srv = srv or make_server()
    srv.timeout = 1.0
    while not stop_event.is_set():
        try:
            srv.handle_request()
        except Exception as e:
            _log("接受请求异常：%s %s" % (type(e).__name__, e))
    try:
        srv.server_close()
    except Exception:
        pass


def start_background(stop_event):
    """在 game_server 进程里启动；未配置端口时返回 None。"""
    if int(SC.ACCOUNT_API_PORT or 0) <= 0:
        return None
    srv = make_server()
    t = threading.Thread(target=serve, args=(stop_event, srv), daemon=True)
    t.start()
    _log("账号 API 已启动（%s:%s）"
         % (SC.ACCOUNT_API_HOST, srv.server_address[1]))
    return srv
