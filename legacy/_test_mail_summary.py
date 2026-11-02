# -*- coding: utf-8 -*-
"""GM 邮件正文附件摘要（2026-10-31 用户：领取后「没东西」）。

M1 物品：1146 推荐状 → 正文追加「物品 バイオレットみっしぃの推薦状 x200」
M2 模板已有 {summary} → 替换，不重复追加
M3 无附件 → 正文原样
M4 货币：BC / ミラ
M5 角色：角色名 + 数量
M6 礼盒
M7 空正文 → 只返回摘要
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import handlers as H  # noqa: E402

FAIL = []


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


# M1 物品 1146（推荐状/灵魂）
c = H.mail_content_with_summary("GM からのプレゼントです。",
                                {"items": {"1146": 200}})
chk("GM からのプレゼントです。" in c
    and "バイオレットみっしぃの推薦状" in c and "x200" in c,
    "M1 物品摘要：%s" % c.replace("\n", "\\n"))

# M2 模板有 {summary}
c = H.mail_content_with_summary("附件：{summary}", {"items": {"1146": 200}})
chk(c.startswith("附件：") and "x200" in c and "{summary}" not in c
    and "\n" not in c, "M2 替换占位：%s" % c)

# M3 无附件
c = H.mail_content_with_summary("hello", {})
chk(c == "hello", "M3 无附件原样：%r" % c)

# M4 货币
c = H.mail_content_with_summary("x", {"currencies": {"1": 100, "16": 5000}})
chk("BC x100" in c and "ミラ x5000" in c, "M4 货币摘要：%s" % c)

# M5 角色（62506 有名字就带名字，没有就 id）
c = H.mail_content_with_summary("x", {"role": {"62506": 2}})
chk("角色 " in c and "x2" in c, "M5 角色摘要：%s" % c)

# M6 礼盒
c = H.mail_content_with_summary("x", {"giftbox": 29101})
chk("礼盒 29101" in c, "M6 礼盒摘要：%s" % c)

# M7 空正文
c = H.mail_content_with_summary("", {"items": {"1146": 1}})
chk(c.startswith("物品 ") and "x1" in c, "M7 空正文：%s" % c)

print("ALL OK — mail summary" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
