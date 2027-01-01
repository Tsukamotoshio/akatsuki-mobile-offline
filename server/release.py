"""这台设备上是哪一版。管理页显示。

release.json 由 embed.py（安装包）和 make_update.py（热更新）写：{"version": 安装包版本, "number": 热更新号, "note": 这次更新的说明}，在电脑上跑没有。
"""
import json
import os


def read(root):
    """→ {"version", "number", "note"}；没有 release.json 给 None。"""
    path = os.path.join(root, "release.json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)
