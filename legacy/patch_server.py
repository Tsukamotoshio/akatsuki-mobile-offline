"""
本地补丁服务器：把 webroot/ 里的 AssetBundle 按客户端请求的路径提供出去。

客户端把包请求拼成  <PatchServer.Uri> + <包路径>     例如
    http://127.0.0.1:8080/art/camera/artcamera_batca.unity3d?v=1512037484
我们只需要忽略 ?v= 查询串，按路径返回文件即可。

离线中文化（方案2）扩展：
    --port 8081       第二实例端口（中文版客户端指向它；URL 不同 → 客户端
                      Unity WWW 缓存天然隔离，不串日文/中文资源）
    --overlay webroot_cn
                      叠加目录：命中 overlay 里的文件优先返回（design_7 /
                      holder 等中文替换件），其余回落 webroot——不用复制 1.5GB。
用法：
    uv run python servers\patch_server.py                     # 日文版（原样）
    uv run python servers\patch_server.py --port 8081 --overlay webroot_cn
"""
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WEBROOT = os.path.join(ROOT, "webroot")
LOGDIR = os.path.join(ROOT, "logs")
HOST = "127.0.0.1"
PORT = 8080
OVERLAY = None          # --overlay：叠加目录（None = 纯 webroot）

_argv = sys.argv[1:]
for _i, _a in enumerate(_argv):
    if _a == "--port" and _i + 1 < len(_argv):
        PORT = int(_argv[_i + 1])
    elif _a == "--overlay" and _i + 1 < len(_argv):
        _o = _argv[_i + 1]
        OVERLAY = _o if os.path.isabs(_o) else os.path.join(ROOT, _o)

os.makedirs(LOGDIR, exist_ok=True)
LOG_PATH = os.path.join(LOGDIR, "patch_requests.log")
_lock = None
try:
    import threading
    _lock = threading.Lock()
except Exception:
    pass


def log(line: str):
    stamp = time.strftime("%H:%M:%S")
    text = f"[{stamp}] {line}"
    print(text, flush=True)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(text + "\n")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, fmt, *args):      # 关掉默认的 stderr 噪音
        pass

    def _resolve(self):
        path = unquote(urlparse(self.path).path)
        rel = path.lstrip("/").replace("\\", "/")
        # 防目录穿越
        full = os.path.normpath(os.path.join(WEBROOT, rel))
        if not full.startswith(os.path.normpath(WEBROOT)):
            return None, rel
        # overlay 优先（离线中文化：design_7 / holder 等替换件放在叠加目录里）
        if OVERLAY:
            cand = os.path.normpath(os.path.join(OVERLAY, rel))
            if cand.startswith(os.path.normpath(OVERLAY)) and os.path.isfile(cand):
                return cand, rel
        return full, rel

    def do_GET(self):
        self._serve(with_body=True)

    def do_HEAD(self):
        self._serve(with_body=False)

    def _serve(self, with_body: bool):
        t0 = time.time()
        full, rel = self._resolve()
        log(f">>> {self.command} {self.path}")
        log(f"    头: {dict(self.headers)}")
        if full and os.path.isfile(full):
            size = os.path.getsize(full)
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(size))
            self.send_header("Connection", "close")
            self.end_headers()
            if with_body:
                with open(full, "rb") as f:
                    sent = 0
                    while True:
                        chunk = f.read(1 << 20)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        sent += len(chunk)
            else:
                sent = 0
            dt = (time.time() - t0) * 1000
            log(f"<<< 200 {rel} 声明 {size} 字节，实发 {sent if with_body else '(HEAD)'}，耗时 {dt:.0f} ms")
            globals()["_served"] = globals().get("_served", 0) + 1
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()
            log(f"<<< 404 {rel}")
            globals()["_miss"] = globals().get("_miss", 0) + 1

    def handle_one_request(self):
        try:
            super().handle_one_request()
        finally:
            pass


def main():
    if not os.path.isdir(WEBROOT):
        print(f"找不到 webroot: {WEBROOT}", file=sys.stderr)
        return 1
    count = sum(len(fs) for _, _, fs in os.walk(WEBROOT))
    extra = ("   overlay=" + OVERLAY) if OVERLAY else ""
    log(f"补丁服务器启动 http://{HOST}:{PORT}/   webroot 内 {count} 个文件{extra}")
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        log(f"停止。命中 {globals().get('_served', 0)} 次，未命中 {globals().get('_miss', 0)} 次")
    return 0


if __name__ == "__main__":
    sys.exit(main())
