"""手机里的服务器入口：由 ServerService.java 调用 main(apk, root)，在应用自己的进程里跑游戏服、Web API 和补丁服。

补丁服发的文件（assets/ 下的资源包和 assets/orpheus/files/）直接从安装包读。
安装包里的 assets/orpheus/server.zip 是 tools/jp_mobile 的程序和生成好的数据（embed.py 打的），解到 root/app，目录结构和电脑上一样，
所以服务器代码按相对位置找数据、写存档都不用改。包里有 update.json（发布地址和公钥）时，启动先查更新（updater.py），再解。升级应用时只覆盖包里带的文件：存档、日志不在包里，不会动；config/server.json 每次启动按包里的 app.json 重写。
"""
import json
import os
import shutil
import sys
import threading
import time
import traceback
import zipfile

import local_server
from updater import Updater

ASSET = "assets/orpheus/server.zip"
FILES = "assets/orpheus/files/"
VERSION = "assets/orpheus/server.version"
UPDATE = "assets/orpheus/update.json"
PORT = 22710


def read_json(path):
    """读不了（没有、断电后变成空文件）就返回 None，由调用的人重建：玩家碰不到这里的文件，坏了自己修不了。"""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".tmp", path)


def original(apk, inner):
    """updater.Updater.prepare 用：更新包里的名字 → 安装包里的原文件。"""
    def read(name):
        top, _, rel = name.partition("/")
        if top == "app":
            return inner.read(rel)
        return apk.read(FILES + rel if FILES + rel in apk.namelist() else "assets/" + rel)
    return read


def unpack(apk, app, up=None):
    """包里的程序版本（加上用哪一版更新）和已解开的不同就重新解；上一版有、这一版没有的文件删掉。"""
    stamp = os.path.join(app, "installed.json")
    with zipfile.ZipFile(apk) as z:
        base = z.read(VERSION).decode()
        old = read_json(stamp) or {"version": "", "files": []}
        if up:
            up.begin()
            up.running = up.number()
        if old["version"] == with_update(base, up):
            return
        started = time.time()
        with z.open(ASSET) as raw, zipfile.ZipFile(raw) as inner:
            names = {n for n in inner.namelist() if not n.endswith("/")}
            changed, drop = [], []
            if up:
                try:
                    changed, drop = up.prepare(original(z, inner))
                except OSError as e:
                    if old["version"].partition("+")[0] != base:
                        raise
                    print("这次换不上，先用原来的：%r" % e)              # 比如空间不够
                    up.postpone(int(old["version"].partition("+")[2] or 0))
                    return
                up.running = up.number()
            changed = [n.partition("/")[::2] for n in changed]
            wanted = (names | {rel for top, rel in changed if top == "app"}) - {n.partition("/")[2] for n in drop}
            # 从这里开始动文件：先把版本号抹掉，中途被打断的话下次不管要哪一版都会重来
            write_json(stamp, {"version": "", "files": sorted({*old["files"], *names, *wanted})})
            for name in names:
                inner.extract(name, app)
        if up:
            shutil.rmtree(up.patch, ignore_errors=True)
            for top, rel in changed:
                path = os.path.join({"app": app, "patch": up.patch}[top], rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                os.replace(os.path.join(up.stage, top, rel), path)
        for name in {*old["files"], *names} - wanted:
            if os.path.exists(os.path.join(app, name)):
                os.remove(os.path.join(app, name))
    if hasattr(os, "sync"):
        os.sync()                      # 文件都落盘了才记版本号
    write_json(stamp, {"version": with_update(base, up), "files": sorted(wanted)})
    print("解开 %d 个文件，%.1f 秒" % (len(wanted), time.time() - started))


def with_update(base, up):
    return "%s+%d" % (base, up.running) if up and up.running else base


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


def apply_app_config(app):
    """应用里的配置玩家改不到，每次启动都换成包里的，旧版本写下的不留。"""
    path = os.path.join(app, "config", "server.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fixed = read_json(os.path.join(app, "app.json"))
    if read_json(path) != fixed:
        write_json(path, fixed)


def updates(apk, root):
    """安装包里写了发布地址才有。"""
    with zipfile.ZipFile(apk) as z:
        if UPDATE not in z.namelist():
            shutil.rmtree(os.path.join(root, "update"), ignore_errors=True)        # 以前的安装包留下的
            return None
        return Updater(os.path.join(root, "update"), z.read(VERSION).decode(), json.loads(z.read(UPDATE)))


def watch(up):
    while not local_server.wait_for_game(PORT):
        pass
    up.steady()


def tell(folder, news):
    """换安装包的提示，UpdatePrompt.java 来取。写不了就不提示，不能挡住进游戏。"""
    try:
        os.makedirs(folder)
        with open(os.path.join(folder, "update_notice.tmp"), "w", encoding="utf-8") as f:
            f.write("%s\n%s" % (news["url"], news["note"]) if news else "")
        os.replace(os.path.join(folder, "update_notice.tmp"), os.path.join(folder, "update_notice.txt"))
    except OSError as e:
        print("提示写不了：%r" % e)


def main(apk, root):
    app = os.path.join(root, "app")
    open_log(app)
    up, notice = None, os.path.join(root, "notice")
    shutil.rmtree(notice, ignore_errors=True)
    try:
        print("==== 启动 %s" % time.strftime("%Y-%m-%d %H:%M:%S"))
        # 客户端一打开就会来问服务器列表：先把这个起来，由它等游戏服就绪
        local_server.start(["--game-host", "127.0.0.1", "--wait-for-game"],
                           [local_server.Folder(notice), local_server.Folder(os.path.join(root, "update", "patch")), local_server.Archive(apk, FILES), local_server.Archive(apk, "assets/")])
        up = updates(apk, root)
        news = up.check() if up else None
        unpack(apk, app, up)
        if up:
            up.ready = True
        tell(notice, news)
        os.chdir(app)
        sys.path.insert(0, app)
        os.environ["AKATSUKI_SUPERVISED"] = "1"          # 进程退出后系统会把服务拉起来，管理页的重启按钮可用
        apply_app_config(app)
        from server import main as server
        sys.argv = ["server"]
        if up:
            threading.Thread(target=watch, args=(up,), daemon=True).start()
        server.main()
    except BaseException:
        traceback.print_exc()
        if up:
            up.failed()
        raise
