# -*- coding: utf-8 -*-
"""活动探索地轮换 override 自测（临时写文件，跑完删除）。"""
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")
import event_dungeon as ED

HERE = os.path.dirname(os.path.abspath(__file__))
P = os.path.join(HERE, "event_list_override.json")
had = os.path.exists(P)
backup = None
if had:
    with io.open(P, encoding="utf-8") as f:
        backup = f.read()

try:
    # E1 默认列表
    d = json.loads(ED.public_list_json(None, use_override=False))
    assert len(d) == 10 and "10" in d, d
    print("E1 OK：默认 10 项（計略の森 + 9 日常）")

    # E2 override 顺序/过滤/去重
    with io.open(P, "w", encoding="utf-8") as f:
        json.dump({"version": 1, "use": True,
                   "ids": [12, 10, 1, 12, 99999, "3"]}, f,
                  ensure_ascii=False)
    d2 = json.loads(ED.public_list_json(None))
    assert list(d2.keys()) == ["12", "10", "1", "3"], list(d2.keys())
    # startTime 递减 → 客户端保持顺序
    st = [d2[k]["1"] for k in d2]
    assert st == sorted(st, reverse=True), st
    print("E2 OK：override 顺序 12,10,1,3（去重/未知 id/重复丢弃）")

    # E3 use=false → 回默认
    with io.open(P, "w", encoding="utf-8") as f:
        json.dump({"version": 1, "use": False, "ids": [12, 10]}, f,
                  ensure_ascii=False)
    d3 = json.loads(ED.public_list_json(None))
    assert len(d3) == 10, list(d3.keys())
    print("E3 OK：use=false 回默认列表")

    # E4 use=true 但 ids 空 → 回默认
    with io.open(P, "w", encoding="utf-8") as f:
        json.dump({"version": 1, "use": True, "ids": []}, f,
                  ensure_ascii=False)
    d4 = json.loads(ED.public_list_json(None))
    assert len(d4) == 10, list(d4.keys())
    print("E4 OK：空 ids 回默认列表")
finally:
    if had:
        with io.open(P, "w", encoding="utf-8") as f:
            f.write(backup)
    elif os.path.exists(P):
        try:
            os.remove(P)
        except OSError:
            pass

print("ALL OK — 活动探索地轮换 override")
