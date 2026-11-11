"""假的 UnityPy：让旧实现（legacy/）的导出脚本从手游设计表读数据。只给 legacy_data/build.py 的构建目录用。

旧脚本的读法都是：UnityPy.load(webroot/design/某个包) → 遍历 objects → MonoBehaviour 的 read_typetree()
得到 {"m_Name": 表名, "_rows": [行…]}。手游的表已经由 design/export.py 导成 JSON（行的列名和 PC 的一样），
这里按同样的样子给出去：
  - 路径是 <表名>.tbl（构建目录里每张表一个空占位文件）：只给这张表；
  - 路径在 design 目录下的其他文件名（脚本里写死的 design_2.unity3d 之类）：给全部表；
  - 其他路径（楼层、剧情等资源包）：空的，对应脚本要另外处理。
地区版本的合并规则和 server/data.py 一样：基础表 → _jp → _JAPAN，按 _id 逐行覆盖、追加。
布尔值转成 0 / 1：PC 导出里就是整数，旧脚本的"去掉零值字段"靠它。
"""
import json
import os

SRC = os.environ.get("MOBILE_DESIGN", "")
OVERLAYS = ("", "_jp", "_JAPAN")
_cache = {}


def _plain(v):
    if isinstance(v, bool):
        return int(v)
    return [_plain(x) for x in v] if isinstance(v, list) else v


def rows(name, src=None):
    key = (src or SRC, name)
    if key not in _cache:
        merged = {}
        for suffix in OVERLAYS:
            path = os.path.join(key[0], name + suffix + ".json")
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    for r in json.load(f):
                        merged[r["_id"]] = {k: _plain(v) for k, v in r.items()}
        _cache[key] = list(merged.values())
    return _cache[key]


class _Type:
    def __init__(self, name):
        self.name = name


class _Table:
    def __init__(self, name):
        self._name = name
        self.type = _Type("MonoBehaviour")
        self.path_id = name

    def read_typetree(self):
        return {"m_Name": self._name, "_rows": rows(self._name)}


class _Env:
    def __init__(self, objects):
        self.objects = objects
        self.container = {}


def load(path):
    path = str(path)
    folder, base = os.path.split(path)
    if base.endswith(".tbl"):
        return _Env([_Table(base[:-4])])
    if os.path.basename(folder) == "design" and os.path.isdir(folder):
        return _Env([_Table(f[:-4]) for f in sorted(os.listdir(folder)) if f.endswith(".tbl")])
    return _Env([])
