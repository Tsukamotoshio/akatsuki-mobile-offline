# -*- coding: utf-8 -*-
"""日服手游（改过的 APK，见 patch_apk.py）用的本地 Web API + 补丁服。

Web API（--web-port，默认 8081）：游戏自己的 WebApiRequest。请求是
  GET <path>?id=<命令>&time=<秒>&data=<JSON>&cs=<校验>
应答一律 {"errno": 0, "data": …}。id=101 是 GetVersion（data 为空，点登录时发），其余按 data 里的键分发：
  - version   → GetWebServerUrl：weburl / version_check / version / compatibility / allow_acc
  - patchName → GetAllLoginServers：loginServers = {名字: {"id", "gates": [[host, port]]}}，
                  patchServer = JSON 字符串 [{"Name", "Scheme", "Host", …}]（APK 里补丁服列表是空的，全靠它）
  其他请求记日志、回空 data，方便以后补。

补丁服（--patch-port，默认 8082）：按请求路径（去掉 ?v=）先找覆盖目录（--overlay，可以给多个，排在前面的先找；
放我们打过补丁的文件：design/gacha_covers.py 的输出目录就是这个结构，里面的 holder 和图集包客户端每次启动都会按它重新下载），
再找下载缓存目录（--cache，整机数据里 Android/data/com.userjoy.brcmjp/files/ 解出来的），每处都再按"去掉 _时间戳"的名字找；
找不到回 404 并记日志。

用法：
  python tools/jp_mobile/local_server.py --cache _client/jp_mobile/cache --game-host 10.0.2.2
  （同时要起游戏服：在 tools/jp_mobile 下 python -m server.main，监听 22710）
"""
import argparse
import json
import os
import re
import socket
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

CLIENT_VERSION = "1.1.52"
COMPATIBILITY = "102"
STAMP = re.compile(r"^(.*)_\d{9,10}(\.unity3d)$")


def log(tag, text):
    print("%s [%s] %s" % (time.strftime("%H:%M:%S"), tag, text), flush=True)


def wait_for_game(port, seconds=60):
    """等同一台机器上的游戏服开始监听；到时间就不等了，由客户端报错。"""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        with socket.socket() as s:
            s.settimeout(0.5)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.2)
    return False


class WebApi(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    cfg = None

    def log_message(self, *a):
        pass

    def _reply(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            q.update({k: v[0] for k, v in parse_qs(self.rfile.read(n).decode("utf-8", "replace")).items()})
        try:
            data = json.loads(q.get("data") or "{}")
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        c = self.cfg
        if c.wait_for_game:
            wait_for_game(c.game_port)
        if q.get("id") == "101":
            # GetVersion：点「ログイン」时发，data 是空的
            out = {"versionCheck": False, "version": CLIENT_VERSION, "compatibility": COMPATIBILITY,
                   "maintainUrl": ""}
            what = "GetVersion"
        elif "version" in data:
            out = {"weburl": c.web_url, "version_check": False, "version": CLIENT_VERSION,
                   "compatibility": COMPATIBILITY, "allow_acc": []}
            what = "GetWebServerUrl"
        elif "patchName" in data:
            # patchServer 是一段 JSON（ConfigPatch.ParseAndSetPatch → List<RPatchSerInfo>）；
            # Name 要等于 ConfigPatch.PatchServerDefault，Uri = "http://" + Host
            patch = [{"Name": data["patchName"], "Scheme": 0, "Host": c.patch_host,
                      # Pandora（公告板 / 礼包等 JSON）的 URL = "http://" + PandoraPath + "board/…"
                      "PatchMiddleNameHost": "", "PandoraPath": c.patch_host}]
            out = {"version": CLIENT_VERSION, "compatibility": COMPATIBILITY, "versionCheck": False,
                   "patchServer": json.dumps(patch), "androidGoogleAdsId": "", "iosGoogleAdsId": "",
                   "loginServers": {c.server_name: {"id": 1, "gates": [[c.game_host, c.game_port]]}}}
            what = "GetAllLoginServers"
        else:
            out = {}
            what = "未知"
        log("web", "%s %s id=%s data=%s → %s" % (self.command, u.path, q.get("id"), data, what))
        self._reply({"errno": 0, "data": out})

    do_POST = do_GET


class Folder:
    def __init__(self, path):
        self.path = os.path.abspath(path)

    def read(self, rel):
        p = os.path.normpath(os.path.join(self.path, rel))
        if os.path.commonpath([p, self.path]) == self.path and os.path.isfile(p):
            with open(p, "rb") as f:
                return f.read()
        return None


class Archive:
    """zip（APK）里的一个目录：装在应用里时直接从安装包读，不用先解出来。"""

    def __init__(self, path, prefix):
        self._zip, self._prefix = zipfile.ZipFile(path), prefix
        self._names = {n for n in self._zip.namelist() if n.startswith(prefix)}

    def read(self, rel):
        name = self._prefix + rel
        return self._zip.read(name) if name in self._names else None


class Patch(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    cfg = None

    def log_message(self, *a):
        pass

    def _read(self, rel):
        cands = [rel]
        m = STAMP.match(rel)
        if m:
            cands.append(m.group(1) + m.group(2))
        for root in self.cfg.roots:
            for c in cands:
                if (body := root.read(c)) is not None:
                    return body
        return None

    def do_GET(self):
        rel = unquote(urlparse(self.path).path).lstrip("/")
        body = self._read(rel)
        if body is None:
            log("patch", "404 %s" % self.path)
            self.send_response(404)
            self.end_headers()
            return
        log("patch", "200 %s（%d 字节）" % (self.path, len(body)))
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    do_HEAD = do_GET


def start(argv=None, roots=None):
    """在后台线程里起两个服务，马上返回。手机里（app_boot.py）和游戏服在同一个进程，直接调用这个，roots 是补丁服找文件的地方（不给就是 --overlay 和 --cache 的目录）。"""
    ap = argparse.ArgumentParser(description="日服手游的本地 Web API + 补丁服")
    ap.add_argument("--cache", required=roots is None, help="下载缓存目录（Android/data/.../files/ 解出来的）")
    ap.add_argument("--overlay", action="append", default=[], help="覆盖目录（先于 --cache 找），可重复")
    ap.add_argument("--game-host", default="10.0.2.2", help="下发给客户端的游戏服地址（客户端看到的电脑地址）")
    ap.add_argument("--game-port", type=int, default=22710, help="下发给客户端的游戏服端口；默认是 server.main 的 22710")
    ap.add_argument("--web-port", type=int, default=8081)
    ap.add_argument("--patch-port", type=int, default=8082)
    ap.add_argument("--server-name", default="brcm_jp_beta", help="服务器名（和 ConfigLogin 默认名一致）")
    ap.add_argument("--bind", default="127.0.0.1", help="监听地址；真机连局域网时用 0.0.0.0")
    ap.add_argument("--wait-for-game", action="store_true", help="应答前等本机的游戏服就绪（装在应用里时用：两边同时启动，客户端可能先到）")
    c = ap.parse_args(argv)
    c.roots = roots or [Folder(d) for d in (*c.overlay, c.cache)]
    c.web_url = "http://%s:%d/" % (c.game_host, c.web_port)
    c.patch_host = "%s:%d/" % (c.game_host, c.patch_port)
    WebApi.cfg = Patch.cfg = c
    for handler, port in ((WebApi, c.web_port), (Patch, c.patch_port)):
        srv = ThreadingHTTPServer((c.bind, port), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        log("start", "%s 监听 %s:%d" % (handler.__name__, c.bind, port))


def main():
    start()
    threading.Event().wait()


if __name__ == "__main__":
    main()
