# -*- coding: utf-8 -*-
"""把 quest 10512（巨石の砦・西区画・中級－１）退回到"未接之前"。

2026-10-19 用户要求：该委托停在"已接/步1"但实际已通关过（服务器没落账），
用户要自己重玩，所以删掉 quests["10512"]（等价 GM abort 516）——
下次任务同步会按 _triggerOnQualify 重新显示为可接（Lv36 ≥ 27、quest 401 已完成）。

⚠️ 服务器必须在**没有已登录连接**时改（本脚本会先检查 _gs_stdout.log 末尾
是否还有 RPC；有连接就拒绝执行）。先备份 save_state.json。
"""
import datetime
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SAVE = os.path.join(HERE, "save_state.json")
LOG = os.path.join(HERE, "_gs_stdout.log")


def require_no_connection():
    """有已登录连接时拒绝改存档（内存状态会在下次 persist 时盖回来）。"""
    try:
        with io.open(LOG, encoding="utf-8", errors="replace") as f:
            tail = f.read()[-20000:]
    except OSError:
        return
    ts = re.findall(r"\[(\d\d:\d\d:\d\d)\]", tail)
    if not ts:
        return
    now = datetime.datetime.now()
    last = datetime.datetime.strptime(ts[-1], "%H:%M:%S").replace(
        year=now.year, month=now.month, day=now.day)
    gap = (now - last).total_seconds()
    closed = "连接关闭" in tail.rstrip().splitlines()[-1] if tail.strip() else False
    if gap < 60 or not closed:
        raise SystemExit(
            "! 服务器最近 %.0fs 内仍有活动/连接（最后日志 %s，最后一行%s连接关闭）"
            "——拒绝改存档。请先关闭客户端再跑。" % (gap, ts[-1],
                                            "是" if closed else "不是"))


def main():
    require_no_connection()
    st = json.load(io.open(SAVE, encoding="utf-8"))
    q = (st.get("quests") or {}).get("10512")
    if not q:
        print("10512 已不在 quests 里（已经是未接状态），无需处理")
        return 0
    print("before:", json.dumps(q, ensure_ascii=False))
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = SAVE + ".bak_q10512_" + ts
    with io.open(SAVE, "rb") as fi, io.open(bak, "wb") as fo:
        fo.write(fi.read())
    print("backup ->", bak)
    del st["quests"]["10512"]
    st.pop("q10512", None)
    with io.open(SAVE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    st2 = json.load(io.open(SAVE, encoding="utf-8"))
    assert "10512" not in (st2.get("quests") or {})
    print("after: quests 里已无 10512（未接状态）；dgn_cleared 保留 5136")
    return 0


if __name__ == "__main__":
    sys.exit(main())
