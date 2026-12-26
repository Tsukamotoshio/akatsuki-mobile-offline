"""设计表数据：读 design/export.py 导出的 JSON（tools/jp_mobile/data/design/）。

按日服客户端（语言 Jp、版本 JAPAN）的规则合并地区版本：基础表 → `_jp` → `_JAPAN`，按 _id 逐行覆盖、追加。
规则的依据和待确认事项见本地 docs/mobile/06-PC与手游数据对照.md 第 2 节。
"""
import json
import os

from .rowfile import EXT, Layers, RowFile

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "design")
OVERLAYS = ("_jp", "_JAPAN")


class Design:
    lang = "jp"                   # 发给客户端的文字用哪种语言（配置 lang）；规则一律读日文表，和它无关
    skip_quests = frozenset()     # 不做的教学任务，接到就完成（配置 skip_tutorials）

    def __init__(self, data_dir=DATA_DIR):
        self._dir = data_dir
        self._tables = {}

    def table(self, name):
        """{_id: 行}。返回的是缓存本身，只读（改了会影响之后所有请求）。"""
        if name not in self._tables:
            layers = [self._read(name), *(self._read(name + s) for s in OVERLAYS if self._exists(name + s))]
            if any(isinstance(rows, RowFile) for rows in layers):
                self._tables[name] = Layers(layers) if len(layers) > 1 else layers[0]
            else:
                self._tables[name] = {rid: row for rows in layers for rid, row in rows.items()}
        return self._tables[name]

    def row(self, name, rid):
        return self.table(name).get(rid)

    def _path(self, name, ext=".json"):
        return os.path.join(self._dir, name + ext)

    def _exists(self, name):
        return os.path.exists(self._path(name)) or os.path.exists(self._path(name, EXT))

    def _read(self, name):
        if os.path.exists(self._path(name, EXT)):          # 手机应用里的大表，见 rowfile.py
            return RowFile(self._path(name, EXT))
        with open(self._path(name), encoding="utf-8") as f:
            return {r["_id"]: r for r in json.load(f)}
