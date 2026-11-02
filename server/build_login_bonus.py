# -*- coding: utf-8 -*-
"""导出登录奖励表 → login_bonus_data.json（服务器运行时用）。

数据源 = design_3 的 login_bonus（3347 行）+ mail（_gift → giftbox 组）。
客户端 UILoginBonus 的 `_displayMethods` 实际只有两组在表里：
  group 2  = 累计登录 3304 天（_lbTotalDay 页签，ShowDuration=0）
  group 8  = 每月 28 天（Toggle_Monthly，ShowDuration=1，cycle=1）
group 1001（14 天）/1002（1 天）不在 _displayMethods 里，不下发（否则
AllLoginBonusGroupChecked 永远 false，登录面板每天自动弹）。

用法（在 servers 目录）：
  uv run --offline --with UnityPy==1.25.4 python build_login_bonus.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import peek_quest as P

GROUPS = (2, 8)
OUT = os.path.join(HERE, "login_bonus_data.json")


def main():
    fl, lb = P.table("login_bonus")
    fm, mails = P.table("mail")
    print("login_bonus %s rows=%d / mail %s rows=%d"
          % (fl, len(lb), fm, len(mails)))

    groups = {}
    for rid, r in lb.items():
        g = int(r.get("_group") or 0)
        if g not in GROUPS:
            continue
        day = int(r.get("_day") or 0)
        mid = int(r.get("_mail") or 0)
        m = mails.get(mid) or {}
        gift = int(m.get("_gift") or 0)
        days = groups.setdefault(g, {})
        if day in days:
            # 同一天多行（1002 有重复）：保留第一条
            continue
        days[day] = {"grade": int(r.get("_grade") or 0),
                     "mail": mid, "gift": gift}

    out = {"groups": {}}
    for g in GROUPS:
        days = groups.get(g) or {}
        if not days:
            print("! group %s 无数据" % g)
            continue
        final = max(days)
        # 补齐缺号（防御：客户端按 day<=reached 遍历，缺号会提前截断）
        missing = [d for d in range(1, final + 1) if d not in days]
        if missing:
            print("! group %s 缺 %d 天（首 %s）"
                  % (g, len(missing), missing[:10]))
            prev = None
            for d in range(1, final + 1):
                if d in days:
                    prev = days[d]
                elif prev is not None:
                    days[d] = dict(prev)
        out["groups"][str(g)] = {
            "final_day": final,
            "days": {str(d): days[d] for d in sorted(days)},
        }
        print("group %s: %d 天（final %d），首日 %s，末日 %s"
              % (g, len(days), final, days[1], days[final]))

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print("wrote", OUT, os.path.getsize(OUT), "bytes")


if __name__ == "__main__":
    main()
