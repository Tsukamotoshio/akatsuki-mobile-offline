"""手游服务器的一键启动和开机常驻：游戏服（server.main）+ 补丁服 / Web API（local_server.py），挂了自动拉起，不开窗口。

装了开机常驻之后，直接点模拟器里的游戏图标就能登录，不用先手动起服务器。

用法（在哪个目录都行）：
  python run_servers.py             前台运行两个服务（Ctrl+C 停）；已经在跑就什么都不做
  pythonw run_servers.py            同上，不开窗口（开机常驻用的就是这个）
  python run_servers.py --install   装开机常驻（Windows 启动文件夹里放一个快捷方式）并马上启动
  python run_servers.py --uninstall 去掉开机常驻
  python run_servers.py --stop      停掉正在跑的
  python run_servers.py --status    各端口有没有在听
端口、地址、补丁服用的目录在 config/server.json（第一次运行生成；game_host / patch_cache / patch_overlay 只有这里用）。
日志在 logs/server.log、logs/local_server.log、logs/supervisor.log（超过 5 MB 的下次启动时清掉）。
要重启（改了 config、更新了代码）：先 --stop 再运行；以后管理页的「重启」按钮就是让游戏服进程退出，由这里拉起。
"""
import argparse
import os
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from server import config                                   # noqa: E402

LOGS = os.path.join(HERE, "logs")
PIDFILE = os.path.join(LOGS, "supervisor.pid")
SHORTCUT = "Akatsuki Mobile Servers.lnk"
WIN = os.name == "nt"
NO_WINDOW = 0x08000000 if WIN else 0                        # CREATE_NO_WINDOW


def python():
    """子进程用的解释器：pythonw 没有标准输出，换成同目录的 python（窗口由 NO_WINDOW 挡掉）。"""
    exe = sys.executable
    return os.path.join(os.path.dirname(exe), "python.exe") if WIN and exe.lower().endswith("pythonw.exe") else exe


def commands(cfg):
    """{名字: 命令行}。补丁服的覆盖目录不存在就不带（没生成过封面包）。"""
    patch = [python(), "local_server.py", "--cache", os.path.normpath(os.path.join(HERE, cfg["patch_cache"])), "--game-host", cfg["game_host"],
             "--game-port", str(cfg["port"]), "--bind", cfg["bind"]]
    overlay = os.path.normpath(os.path.join(HERE, cfg["patch_overlay"]))
    if os.path.isdir(overlay):
        patch += ["--overlay", overlay]
    return {"server": [python(), "-m", "server.main"], "local_server": patch}


def ports(cfg):
    """名字 → 端口（本机能连上就是在听）。"""
    out = {"游戏服": cfg["port"], "补丁服": 8082, "Web API": 8081}
    if cfg["admin_port"]:
        out["管理页"] = cfg["admin_port"]
    return out


def listening(port):
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def log(text):
    os.makedirs(LOGS, exist_ok=True)
    with open(os.path.join(LOGS, "supervisor.log"), "a", encoding="utf-8") as f:
        f.write("%s %s\n" % (time.strftime("%m-%d %H:%M:%S"), text))


def spawn(name, cmd):
    os.makedirs(LOGS, exist_ok=True)
    path = os.path.join(LOGS, name + ".log")
    if os.path.exists(path) and os.path.getsize(path) > 5 * 1024 * 1024 and name not in _started:
        os.remove(path)
    _started.add(name)
    out = open(path, "ab")
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1", AKATSUKI_SUPERVISED="1")      # 管理页看它判断能不能自己重启
    return subprocess.Popen(cmd, cwd=HERE, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env, creationflags=NO_WINDOW)


_started = set()


def run(cfg):
    if listening(cfg["port"]):
        print("游戏服已经在 %d 端口运行，什么都不做" % cfg["port"])
        return 0
    if not os.path.isdir(os.path.join(HERE, cfg["patch_cache"])):
        log("没有启动：找不到下载缓存目录 %s" % cfg["patch_cache"])
        raise SystemExit("找不到下载缓存目录 %s：先运行 build_all.py，或者改 config/server.json 的 patch_cache" % cfg["patch_cache"])
    os.makedirs(LOGS, exist_ok=True)
    with open(PIDFILE, "w") as f:
        f.write(str(os.getpid()))
    cmds = commands(cfg)
    procs = {n: spawn(n, c) for n, c in cmds.items()}
    log("启动 %s" % {n: p.pid for n, p in procs.items()})
    try:
        while True:
            time.sleep(1)
            for name, proc in list(procs.items()):
                if proc.poll() is not None:
                    log("%s 退出了（%s），3 秒后重新拉起" % (name, proc.returncode))
                    time.sleep(3)
                    procs[name] = spawn(name, cmds[name])
    except KeyboardInterrupt:
        return 0
    finally:
        for proc in procs.values():
            proc.terminate()
        if os.path.exists(PIDFILE):
            os.remove(PIDFILE)
        log("停止")


def stop():
    try:
        with open(PIDFILE) as f:
            pid = int(f.read())
    except (OSError, ValueError):
        print("没有在跑（没有 %s）" % PIDFILE)
        return 1
    if WIN:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    else:
        os.kill(pid, 15)
    if os.path.exists(PIDFILE):
        os.remove(PIDFILE)
    log("被 --stop 停掉")
    print("已停")
    return 0


def startup_path():
    return os.path.join(os.environ["APPDATA"], "Microsoft", "Windows", "Start Menu", "Programs", "Startup", SHORTCUT)


def install():
    if not WIN:
        print("开机常驻只支持 Windows（手机上由伴随 APK 负责）")
        return 1
    exe = sys.executable
    exe = os.path.join(os.path.dirname(exe), "pythonw.exe") if exe.lower().endswith("python.exe") else exe
    script = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%s');$s.TargetPath='%s';$s.Arguments='\"%s\"';$s.WorkingDirectory='%s';"
              "$s.WindowStyle=7;$s.Save()" % (startup_path(), exe, os.path.join(HERE, "run_servers.py"), HERE))
    subprocess.run(["powershell", "-NoProfile", "-Command", script], check=True)
    print("已装开机常驻：%s" % startup_path())
    subprocess.Popen([exe, os.path.join(HERE, "run_servers.py")], cwd=HERE, creationflags=NO_WINDOW)
    print("正在后台启动，几秒后用 --status 看")
    return 0


def uninstall():
    if WIN and os.path.exists(startup_path()):
        os.remove(startup_path())
        print("已去掉开机常驻（正在跑的不受影响，要停用 --stop）")
    else:
        print("没有装开机常驻")
    return 0


def status(cfg):
    for name, port in ports(cfg).items():
        print("%-6s %d  %s" % (name, port, "在听" if listening(port) else "没有"))
    return 0


def main():
    ap = argparse.ArgumentParser(description="手游服务器一键启动 / 开机常驻")
    group = ap.add_mutually_exclusive_group()
    for flag in ("install", "uninstall", "stop", "status"):
        group.add_argument("--" + flag, action="store_true")
    a = ap.parse_args()
    if a.stop:
        return stop()
    if a.uninstall:
        return uninstall()
    cfg = config.load()
    if a.status:
        return status(cfg)
    if a.install:
        return install()
    return run(cfg)


if __name__ == "__main__":
    sys.exit(main())
