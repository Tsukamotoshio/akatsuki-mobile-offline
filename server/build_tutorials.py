"""离线生成教程 id 表 servers/tutorials.json（= design 表 tutorial 的全部行 id）。

为什么需要：
    客户端的"教学弹窗"按 `PlayerGeneral.Tutorial`（Dictionary<string,uint>，
    服务器 sync 下发）判断这条教学看没看过：
        if (row != null && !Tutorial.ContainsKey(row.Id.ToString())) -> 弹教学
    我们的 mock 服务器以前在 general sync 里没给 tutorial 字段 -> 客户端
    `Tutorial` 是 null/空 -> **每次战斗都弹"戦闘 - 基本操作"教学**，
    而且缺图集（manual_4）时弹窗还会卡住，把战斗/结算界面挡住。
    把全部教程 id 都标成"已读"，弹窗就再也不出现了。

用法： uv run --with UnityPy python build_tutorials.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import peek_quest as P

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tutorials.json")


def main():
    f, rows = P.table("tutorial")
    ids = sorted(int(i) for i in rows.keys())
    print("tutorial 表 %d 行 from %s" % (len(ids), f))
    print("id:", ids[:20], "..." if len(ids) > 20 else "")
    with open(OUT, "w", encoding="utf-8") as fp:
        json.dump(ids, fp)
    print("已写", OUT)


if __name__ == "__main__":
    main()
