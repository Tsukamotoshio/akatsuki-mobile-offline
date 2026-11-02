# -*- coding: utf-8 -*-
"""真实 TCP 登录：起一个 22710 的线上服，用 Titan 协议登录。"""
import io
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import titan as T
import rpc_ids as R

HERE = os.path.dirname(os.path.abspath(__file__))
TMP = tempfile.mkdtemp(prefix="akatsuki_tcp_")


def _free_port():
    """避免和正在运行的在线启动器/游戏服抢 22710。"""
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


PORT = _free_port()
ADMIN_PORT = _free_port()
FAIL = []


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


env = dict(os.environ)
env.update({
    "AKATSUKI_ONLINE": "1",
    "AKATSUKI_HOST": "127.0.0.1",
    "AKATSUKI_PORTS": str(PORT),
    "AKATSUKI_PROXY_PROTOCOL": "0",
    "AKATSUKI_DATA_DIR": TMP,
    "AKATSUKI_SAVE_DIR": os.path.join(TMP, "saves"),
    "AKATSUKI_BACKUP_DIR": os.path.join(TMP, "backups"),
    "AKATSUKI_WORLD_DIR": os.path.join(TMP, "world"),
    "AKATSUKI_ACCOUNTS_DB": os.path.join(TMP, "accounts.sqlite3"),
    "AKATSUKI_LOG_DIR": os.path.join(TMP, "logs"),
    "AKATSUKI_ENABLE_FILE_TRIGGERS": "0",
    "AKATSUKI_RPC_LOG": "0",
    "AKATSUKI_AUTH_ITERATIONS": "1000",
    "AKATSUKI_REGISTER_PER_IP_HOURLY": "100",
    "AKATSUKI_ADMIN_HOST": "127.0.0.1",
    "AKATSUKI_ADMIN_PORT": str(ADMIN_PORT),
    "AKATSUKI_ADMIN_TOKEN": "tcp-test-token",
})
log_path = os.path.join(TMP, "logs", "game_server.log")
proc = subprocess.Popen(
    [sys.executable, "game_server.py"], cwd=HERE, env=env,
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

try:
    # 等端口
    ready = False
    for _ in range(80):
        try:
            s0 = socket.create_connection(("127.0.0.1", PORT), timeout=0.2)
            s0.close()
            ready = True
            break
        except OSError:
            time.sleep(0.1)
    chk(ready, "T1 服务器监听 %d" % PORT)

    body = T.f_bytes(11,
                     T.f_bytes(1, b"Alice") +
                     T.f_bytes(2, b"Pass1234") +
                     T.f_bytes(3, b""))
    s = socket.create_connection(("127.0.0.1", PORT), timeout=5)
    s.sendall(T.frame(T.MSG_LOGIN, body, T.RC4(T.KEY_C2S)))
    rcv = T.RC4(T.KEY_S2C)
    buf = b""

    def read_frame(timeout=5.0):
        global buf
        s.settimeout(timeout)
        while True:
            if len(buf) >= 4:
                chk2, mtype, size = buf[0], buf[1], (buf[2] << 8) | buf[3]
                if len(buf) >= 4 + size:
                    b = buf[4:4 + size]
                    buf = buf[4 + size:]
                    return mtype, b
            raw = s.recv(65536)
            if not raw:
                raise EOFError("connection closed")
            buf += rcv.crypt(raw)

    login_ok = False
    session_ok = False
    for _ in range(8):
        mtype, b = read_frame()
        if mtype == T.MSG_LOGIN:
            f = T.parse_message(b)
            inner = T.parse_message(f[12][0][1])
            success = inner.get(1, [(0, 0)])[0][1]
            errno = inner.get(2, [(0, 0)])[0][1]
            chk(int(success) == 1 and int(errno) == 0,
                "T2 登录应答 success=True errno=0")
            login_ok = True
        elif mtype == T.MSG_RPC:
            _cmd, _l, rpcs = T.parse_client(b)
            if rpcs and rpcs[0].get("index") == R.C_SESSION:
                session_ok = True
        if login_ok and session_ok:
            break
    chk(login_ok, "T2 收到登录成功")
    chk(session_ok, "T3 收到 NotifySessionEstablished")
    s.close()

    # 登录时应已创建账号存档
    saves = os.path.join(TMP, "saves")
    files = [x for x in os.listdir(saves) if x.endswith(".json")] \
        if os.path.isdir(saves) else []
    chk(len(files) == 1, "T4 生成独立账号存档")
    if files:
        with io.open(os.path.join(saves, files[0]), encoding="utf-8") as f:
            d = __import__("json").load(f)
        chk(d.get("player_name") == "Alice", "T4 存档 player_name=Alice")

    # 日志无 Traceback
    try:
        with io.open(log_path, encoding="utf-8", errors="replace") as f:
            txt = f.read()
        chk("Traceback" not in txt, "T5 服务器日志无 Traceback")
        chk("登录应答 success=True" in txt, "T5 日志记录登录成功")
    except OSError:
        chk(False, "T5 读取服务器日志")
finally:
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass

print("ALL OK — 线上 TCP 登录" if not FAIL else "FAILED: %s" % FAIL)
try:
    shutil.rmtree(TMP, ignore_errors=True)
except Exception:
    pass
sys.exit(1 if FAIL else 0)
