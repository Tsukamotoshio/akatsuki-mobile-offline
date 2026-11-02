# -*- coding: utf-8 -*-
"""卡池工具 2026-10-27 新增功能自测：
  * 目标角色排序（角色一览同稀有度第一页第一位）；
  * 十连附赠 FES 券 ×N 的 box 字段读取。
"""
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import handlers as H  # noqa: E402
import gacha_target_order as GTO  # noqa: E402

fails = []


def chk(name, cond, detail=""):
    print("%-4s %-58s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


# 1) 目标排序：★5 目标 1305/2405 排到组首，非目标保持原顺序
pool = {"5": [[6005, 1], [1405, 1], [1305, 1], [2405, 1], [4705, 1]],
        "4": [[7104, 1], [1304, 1], [5504, 1]],
        "3": [[6703, 1], [7303, 1]]}
out = GTO.reorder_pool_targets(pool, [1305, 1304, 2405])
chk("1 target5 first", [x[0] for x in out["5"]]
    == [1305, 2405, 6005, 1405, 4705], out["5"])
chk("1 target4 first", [x[0] for x in out["4"]]
    == [1304, 7104, 5504], out["4"])
chk("1 no target untouched", [x[0] for x in out["3"]]
    == [6703, 7303], out["3"])
chk("1 weights kept", out["5"][2] == [6005, 1], out["5"][2])

# 2) 十连附赠字段：新列表（多券）+ 旧单券兼容
H._gacha_boxes_data = lambda: {"boxes": [
    {"id": 100, "ten_tickets": [{"item": 3311, "count": 2},
                                {"item": 3285, "count": 1}]},
    {"id": 101, "ten_ticket_item": 3311, "ten_ticket_count": 2},
    {"id": 102, "ten_ticket_item": 0, "ten_ticket_count": 0},
    {"id": 103},
    {"id": 104, "disable_single": 1, "disable_ten": 0},
    {"id": 105, "disable_single": 0, "disable_ten": 1},
    {"id": 106, "disable_single": 1, "disable_ten": 1},
]}
chk("2 multi tickets", H._gacha_ten_ticket_bonus(100)
    == [(3311, 2), (3285, 1)], H._gacha_ten_ticket_bonus(100))
chk("2 legacy", H._gacha_ten_ticket_bonus(101) == [(3311, 2)],
    H._gacha_ten_ticket_bonus(101))
chk("2 disabled", H._gacha_ten_ticket_bonus(102) == [])
chk("2 absent", H._gacha_ten_ticket_bonus(103) == [])
chk("2 unknown", H._gacha_ten_ticket_bonus(999) == [])
chk("2 lock single", H._gacha_button_disabled(104, 1)
    and not H._gacha_button_disabled(104, 2))
chk("2 lock ten", H._gacha_button_disabled(105, 2)
    and not H._gacha_button_disabled(105, 1))
chk("2 lock both", H._gacha_button_disabled(106, 1)
    and H._gacha_button_disabled(106, 2))
chk("2 lock none", not H._gacha_button_disabled(100, 1)
    and not H._gacha_button_disabled(100, 2))

# 3) h_gacha 只在十连（mtype=2）调用十连附赠
src = io.open(os.path.join(HERE, "handlers.py"), encoding="utf-8").read()
chk("3 mtype guard", "_gacha_ten_ticket_bonus(box_id) if mtype == 2" in src)
chk("3 batch gift reply", '_json.dumps(_batch_gift) if _batch_gift else ""'
    in src)

print()
print("ALL OK" if not fails else "FAILS: %s" % fails)
sys.exit(0 if not fails else 1)
