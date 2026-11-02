# -*- coding: utf-8 -*-
"""PR #23 复审：reward_overrides 热加载遇到半截 JSON 时保留上一份好数据。"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import reward_overrides as RO  # noqa: E402

fd, path = tempfile.mkstemp(suffix=".json")
os.close(fd)
_old_path = RO.PATH
_old_cache = {"mtime": RO._CACHE.get("mtime"),
              "data": RO._CACHE.get("data")}
try:
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"tower": {"1": {"items": {"304001": 2}}}}, f)
    RO.PATH = path
    RO._CACHE = {"mtime": None, "data": {}}
    d1 = RO.load()
    assert RO.items("tower", 1) == {304001: 2}, d1
    mt1 = RO._CACHE.get("mtime")

    # 半截写入：解析失败，必须保留 d1 且不更新 mtime
    with open(path, "w", encoding="utf-8") as f:
        f.write('{"tower": {"1": ')
    d2 = RO.load()
    assert d2 is d1, (d2, d1)
    assert RO.items("tower", 1) == {304001: 2}, d2
    assert RO._CACHE.get("mtime") == mt1, RO._CACHE

    # 文件写完整后（mtime 变化）恢复重读
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"tower": {"1": {"items": {"304001": 5}}}}, f)
    os.utime(path, (mt1 + 2, mt1 + 2))
    d3 = RO.load()
    assert RO.items("tower", 1) == {304001: 5}, d3
finally:
    RO.PATH = _old_path
    RO._CACHE = _old_cache
    try:
        os.remove(path)
    except OSError:
        pass

print("OK：半截 JSON 保留上一份配置；写完后再重读")
print("ALL OK")
