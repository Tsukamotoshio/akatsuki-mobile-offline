# -*- coding: utf-8 -*-
"""自测：bscene_override.json 热切换（⑮⁴）。
覆盖 5001=17 / 覆盖优先级 > 常量表 / 无覆盖回落 / 删文件回落 / 坏文件不炸。"""
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dungeon as D          # noqa: E402

F = D._BSCENE_FILE
BAK = None
if os.path.exists(F):
    BAK = open(F, "rb").read()


def write(obj):
    with io.open(F, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)


n = 0


def chk(name, cond):
    global n
    n += 1
    print(("PASS " if cond else "FAIL ") + name)
    assert cond, name


try:
    # 1) 覆盖生效
    write({"5001": 17, "5002": 17})
    chk("override 5001 -> 17", D.battle_scene_for(5001) == 17)
    try:
        os.remove(F)
    except OSError:
        pass
    # 2) 删文件后回落常量（3201=29），探索地回落 None
    chk("no file: 3201 -> 29", D.battle_scene_for(3201) == 29)
    chk("no file: 5001 -> None", D.battle_scene_for(5001) is None)
    # 3) 覆盖优先级高于常量表（3201 被覆盖成 5）
    write({"3201": 5})
    chk("override beats const: 3201 -> 5", D.battle_scene_for(3201) == 5)
    # 4) _note 键被跳过、不炸
    write({"_note": "x", "5003": 17})
    chk("_note skipped; 5003 -> 17", D.battle_scene_for(5003) == 17)
    chk("_note skipped; 3201 -> 29", D.battle_scene_for(3201) == 29)
    # 5) 坏文件不炸、整体回落
    with io.open(F, "w", encoding="utf-8") as f:
        f.write("{bad json")
    chk("bad file: 3201 -> 29", D.battle_scene_for(3201) == 29)
    chk("bad file: 5001 -> None", D.battle_scene_for(5001) is None)
finally:
    if BAK is not None:
        with open(F, "wb") as f:
            f.write(BAK)
    elif os.path.exists(F):
        os.remove(F)

print("ALL OK (%d)" % n)
