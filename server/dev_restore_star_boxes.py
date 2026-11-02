# -*- coding: utf-8 -*-
"""③⁸¹ 补偿：补回被"空鉴定"吞掉的 ★NメディカルクオーツBOX。

2026-10-18 用户："我明明鉴定过星石但是哪里都找不到"。
服务器日志实锤（旧 rewards.identify_container 不认 type=4 嵌套池）：
    13:38:25（wa68）  ★1×18、★2×72               -> (空)
    10:11:09（wa83）  ★1×66、★2×144、★3×5、★4×4、★5×1、★6×1 -> (空)
合计：★1=84 ★2=216 ★3=5 ★4=4 ★5=1 ★6=1（物品 407-412）。

⚠️ 只能在**服务器停止时**跑（脚本直接改 save_state.json；会先备份）。
用法：uv run --offline python servers/dev_restore_star_boxes.py
"""
import io
import json
import os
import shutil
import sys
import time

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import items as IT   # noqa: E402
import quests as Q   # noqa: E402

SAVE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                    "save_state.json")

GRANTS = [(407, 84), (408, 216), (409, 5), (410, 4), (411, 1), (412, 1)]


class FakeConn:
    def __init__(self, state):
        self.state = state

    def push(self, *a, **kw):
        pass


def main():
    with open(SAVE, encoding="utf-8") as f:
        data = json.load(f)
    bak = "%s.bak_starbox_%s" % (SAVE, time.strftime("%Y%m%d_%H%M%S"))
    shutil.copy2(SAVE, bak)
    print("备份：%s" % bak)

    conn = FakeConn(data)
    conn.state.setdefault("items", {})
    conn.state.setdefault("item_slot_next", 1)
    for iid, n in GRANTS:
        before = IT.count(conn, iid)
        after = IT.grant(conn, iid, n)
        print("  +%s x%s -> 现有 %s" % (iid, n, after))
        assert after >= before + n, (iid, before, after)

    out = {k: conn.state.get(k) for k in Q.SAVE_KEYS if conn.state.get(k)}
    with open(SAVE, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("写回 %s（%d 个键）" % (SAVE, len(out)))


if __name__ == "__main__":
    main()
