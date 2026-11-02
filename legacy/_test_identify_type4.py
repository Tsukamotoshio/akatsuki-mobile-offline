# -*- coding: utf-8 -*-
"""I1-I4：鉴定箱 type=4 嵌套池 / ランダム备注（2026-11-01 用户第 5 条）。

用户实报「鉴定BOX后没有道具」——鍛冶職人武器/防具箱（item 320-325）的
itemdrop 池**整池都是 type=4 子池**，旧实现走 grant_all → _add 不认 type4
→ 结果空。设计备注实锤「鑑定したらランダムで～一本/一個」。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D  # noqa: E402
import rewards as RW  # noqa: E402

FAIL = []


def chk(ok, msg):
    print(("PASS " if ok else "FAIL ") + msg)
    if not ok:
        FAIL.append(msg)


# I1 鍛冶職人系列 320-325：各出 1 件（不是空，也不是多件）
for iid in (320, 321, 322, 323, 324, 325):
    r = RW.identify_container(iid)
    n = sum(int(v) for v in (r or {}).get("items", {}).values())
    chk(n == 1, "I1 item %s -> %s（共 %d 件）"
        % (iid, RW.result_summary(r), n))

# I2 403（鍛冶職人のバッジ）：直列条目全发（144 x5）
r = RW.identify_container(403)
chk((r or {}).get("items") == {144: 5}, "I2 item 403 -> %s"
    % RW.result_summary(r))

# I3 直列清单型（原木の破片：无「ランダム」）仍然是全部条目
r = RW.identify_container(75151)
chk(len((r or {}).get("items") or {}) >= 3,
    "I3 item 75151（原木清单）-> %s" % RW.result_summary(r))

# I4 混合池 708（専属武器ボックス）：备注ランダム → 只出 1 件
for _ in range(5):
    r = RW.identify_container(708)
    n = sum(int(v) for v in (r or {}).get("items", {}).values())
    if n != 1:
        chk(False, "I4 item 708 -> %s（%d 件）"
            % (RW.result_summary(r), n))
        break
else:
    chk(True, "I4 item 708 -> 每次 1 件（5 次抽查）")

# I5 星石箱保持原行为（随机 1 颗）
r = RW.identify_container(407)
chk(len((r or {}).get("items") or {}) == 1,
    "I5 ★1メディカルクオーツBOX -> %s" % RW.result_summary(r))

print("ALL OK" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
