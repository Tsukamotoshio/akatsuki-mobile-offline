"""这台设备上是哪一版、这次启动查更新的结果。管理页显示。

release.json 由 embed.py（安装包）和 make_update.py（热更新）写：{"version": 安装包版本, "number": 热更新号, "note": 这次更新的说明}，在电脑上跑没有。
查更新在服务器起来之前，由安装包里的 updater.py 做，热更新换不掉它，所以结果从它打印在日志里的话认。
"""
import json
import os
import re

START, DOWNLOADED, MISSED = "==== 启动", re.compile(r"更新包 (\d+) 下载好了"), "没有更新："
REFUSED = re.compile(r"这次换不上|更新 \d+ (跑不起来|不能用)")
CURRENT, UPDATED, SKIPPED, OFFLINE = "current", "updated", "skipped", "offline"


def checked(log, number, bad=()):
    """最近一次启动查更新的结果。number：现在在用的热更新号；bad：装不上、不再试的（updater.py 的 state.json）。"""
    last = log[log.rfind(START):] if START in log else ""
    new = [int(n) for n in DOWNLOADED.findall(last)]
    if REFUSED.search(last) or any(n > number for n in (*new, *bad)):
        return SKIPPED
    if new:
        return UPDATED
    return OFFLINE if MISSED in last else CURRENT


def _bad(path):
    if not os.path.exists(path):
        return ()
    with open(path, encoding="utf-8") as f:
        return json.load(f).get("bad") or ()


def read(root):
    """→ {"version", "number", "note", "check"}；没有 release.json 给 None。"""
    path = os.path.join(root, "release.json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        out = json.load(f)
    log = os.path.join(root, "logs", "server.log")
    if os.path.exists(log):
        with open(log, encoding="utf-8", errors="replace") as f:
            out["check"] = checked(f.read(), out["number"], _bad(os.path.join(os.path.dirname(root), "update", "state.json")))
    return out
