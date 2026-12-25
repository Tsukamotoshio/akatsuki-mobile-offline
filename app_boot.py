"""手机里的服务器入口：由 ServerService.java 调用 main(apk, root)，在应用自己的进程里跑游戏服、Web API 和补丁服。

补丁服发的文件（assets/ 下的资源包和 assets/orpheus/files/）直接从安装包读。
安装包里的 assets/orpheus/server.zip 是 tools/jp_mobile 的程序和生成好的数据（embed.py 打的），解到 root/app，目录结构和电脑上一样，
所以服务器代码按相对位置找数据、写存档都不用改。升级应用时只覆盖包里带的文件：存档、配置、日志不在包里，不会动。
"""
import json
import os
import sys
import time
import traceback
import zipfile

ASSET = "assets/orpheus/server.zip"
FILES = "assets/orpheus/files/"
VERSION = "assets/orpheus/server.version"


def read_json(path):
    """读不了（没有、断电后变成空文件）就返回 None，由调用的人重建：玩家碰不到这里的文件，坏了自己修不了。"""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def write_json(path, data):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".tmp", path)


def unpack(apk, app):
    """包里的程序版本和已解开的不同就重新解；上一版有、这一版没有的文件删掉。"""
    stamp = os.path.join(app, "installed.json")
    with zipfile.ZipFile(apk) as z:
        version = z.read(VERSION).decode()
        old = read_json(stamp) or {"version": "", "files": []}
        if old["version"] == version:
            return
        started = time.time()
        with z.open(ASSET) as raw, zipfile.ZipFile(raw) as inner:
            names = [n for n in inner.namelist() if not n.endswith("/")]
            # 解到一半被打断时，版本号还是旧的，下次重来
            for name in names:
                inner.extract(name, app)
        for name in set(old["files"]) - set(names):
            if os.path.exists(os.path.join(app, name)):
                os.remove(os.path.join(app, name))
    if hasattr(os, "sync"):
        os.sync()                      # 文件都落盘了才记版本号
    write_json(stamp, {"version": version, "files": names})
    print("解开 %d 个文件，%.1f 秒" % (len(names), time.time() - started))


class Log:
    """标准输出：写文件，同时按行送到系统日志（adb logcat -s orpheus），文件在应用私有目录里，外面读不到。"""

    def __init__(self, path):
        from java import jclass
        self._file = open(path, "a", encoding="utf-8", errors="replace", buffering=1)
        self._system = jclass("android.util.Log")
        self._line = ""

    def write(self, text):
        self._file.write(text)
        *lines, self._line = (self._line + text).split("\n")
        for line in lines:
            self._system.i("orpheus", line.encode("utf-8", "replace").decode())
        return len(text)

    def flush(self):
        self._file.flush()


def open_log(app):
    logs = os.path.join(app, "logs")
    os.makedirs(logs, exist_ok=True)
    path = os.path.join(logs, "server.log")
    if os.path.exists(path) and os.path.getsize(path) > 5 * 1024 * 1024:
        os.replace(path, path + ".old")
    sys.stdout = sys.stderr = Log(path)


def apply_app_config(app, config):
    """安装包决定的配置（界面语言、地址）每次启动都以包里的为准；其余配置项留着玩家改过的，这一版没有的去掉。"""
    fixed = read_json(os.path.join(app, "app.json"))
    path = os.path.join(app, "config", "server.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    current = read_json(path)
    wanted = {**{k: v for k, v in (current or {}).items() if k in config.DEFAULTS}, **fixed}
    if wanted != current:
        write_json(path, wanted)


def main(apk, root):
    app = os.path.join(root, "app")
    open_log(app)
    try:
        print("==== 启动 %s" % time.strftime("%Y-%m-%d %H:%M:%S"))
        import local_server
        # 客户端一打开就会来问服务器列表：先把这个起来，由它等游戏服就绪
        local_server.start(["--game-host", "127.0.0.1", "--wait-for-game"],
                           [local_server.Archive(apk, FILES), local_server.Archive(apk, "assets/")])
        unpack(apk, app)
        os.chdir(app)
        sys.path.insert(0, app)
        os.environ["AKATSUKI_SUPERVISED"] = "1"          # 进程退出后系统会把服务拉起来，管理页的重启按钮可用
        from server import config, rowfile
        json.load = rowfile.json_load                    # 旧战斗代码的大数据文件打包时换了格式，见 embed.compact
        apply_app_config(app, config)
        from server import main as server
        sys.argv = ["server"]
        server.main()
    except BaseException:
        traceback.print_exc()
        raise
