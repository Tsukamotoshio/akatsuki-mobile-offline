"""按需读的设计表：文件映射进内存，用到哪行才解哪行。装进手机应用时用（embed.py 打包），电脑上开发仍直接读 JSON。

文件 = MAGIC + 目录长度（4 字节）+ marshal((编号列表, 每行长度列表, 列名组合列表)) + 各行，行的顺序和 JSON 里一样。
每行是 marshal((列名组合的下标, 值…))：列名只存一份。
"""
import json
import marshal
import mmap
import struct
from collections.abc import Mapping
from itertools import accumulate

MAGIC, WHOLE = b"ORPR", b"ORPM"
EXT = ".rows"
FORMAT = 4                   # marshal 的格式版本：打包用的 Python 比手机里的新也读得出


def dump(rows):
    columns = {}
    blobs = [marshal.dumps((columns.setdefault(tuple(r), len(columns)), *r.values()), FORMAT) for r in rows]
    head = marshal.dumps(([r["_id"] for r in rows], [len(b) for b in blobs], list(columns)), FORMAT)
    return b"".join((MAGIC, struct.pack("<I", len(head)), head, *blobs))


def share(value, seen):
    """相同的字符串、数字、列表只留一份（表里大量重复），内容不变。"""
    if isinstance(value, dict):
        return {share(k, seen): share(v, seen) for k, v in value.items()}
    if isinstance(value, list):
        value = [share(v, seen) for v in value]
        return seen.setdefault((list, *map(id, value)), value)
    return seen.setdefault((type(value), value), value)


def dump_whole(value):
    """整个读进来的 JSON 换成 marshal：读得快，相同的值在内存里只有一份。读的人不能改里面的列表。"""
    return WHOLE + marshal.dumps(share(value, {}), FORMAT)


def json_load(f, **kw):
    """替换 json.load：文件内容是 dump_whole 写的就按它读，否则照常。"""
    raw = getattr(f, "buffer", f)
    if hasattr(raw, "peek") and raw.peek(4)[:4] == WHOLE:
        return marshal.loads(raw.read()[4:])
    return json.loads(f.read(), **kw)


class RowFile(Mapping):
    """{_id: 行}，只读。按编号取过的行留着，下次直接给；遍历时现解现用，不留。"""

    def __init__(self, path):
        with open(path, "rb") as f:
            self._data = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        if self._data[:4] != MAGIC:
            raise ValueError("%s 不是行文件" % path)
        size, = struct.unpack("<I", self._data[4:8])
        ids, lengths, self._columns = marshal.loads(self._data[8:8 + size])
        self._span = dict(zip(ids, zip(accumulate(lengths, initial=8 + size), lengths)))
        self._seen = {}

    def __getitem__(self, rid):
        row = self._seen.get(rid)
        if row is None:
            row = self._seen[rid] = self.peek(rid)
        return row

    def peek(self, rid):
        """取一行但不留。"""
        if rid in self._seen:
            return self._seen[rid]
        start, length = self._span[rid]
        columns, *values = marshal.loads(self._data[start:start + length])
        return dict(zip(self._columns[columns], values))

    def __iter__(self):
        return iter(self._span)

    def __len__(self):
        return len(self._span)

    def __contains__(self, rid):
        return rid in self._span

    def items(self):
        return ((rid, self.peek(rid)) for rid in self._span)

    def values(self):
        return (self.peek(rid) for rid in self._span)


class Layers(Mapping):
    """几张 {_id: 行} 叠在一起，后面的盖住前面的；顺序和 dict.update 一样。"""

    def __init__(self, layers):
        self._where = {}
        for layer in layers:
            self._where.update(dict.fromkeys(layer, layer))

    def __getitem__(self, rid):
        return self._where[rid][rid]

    def __iter__(self):
        return iter(self._where)

    def __len__(self):
        return len(self._where)

    def __contains__(self, rid):
        return rid in self._where

    def items(self):
        return ((rid, layer.peek(rid) if isinstance(layer, RowFile) else layer[rid]) for rid, layer in self._where.items())

    def values(self):
        return (row for _, row in self.items())
