"""限时登录奖励：把 7–11 月的月度组补进设计表。

日服停服时 login_bonus_JAPAN 里只剩 12 月到 6 月的月度登录奖励，7–11 月的行已经删了，但奖励邮件（mail 表，标题「○月ログインキャンペーン」，一天一封）还在。
这里照别的月份的样子补上行：组 207–211，一天一行；宝箱的样子（_grade）照 5 月的。客户端的签到面板只显示 LoginBonusGroupDisplay_JAPAN 里列出的组，也各补一行。
哪天开哪一组是服务器定的（rules/login_campaigns.json）。
用法：python design/login_months.py --bundles <design_bin_*.unity3d 所在目录> --out <输出目录> --tables <服务器设计表目录>
  前两个目录可以相同；重复运行结果一样。
"""
import argparse
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from design import export, pack  # noqa: E402

TABLE, DISPLAY = "login_bonus_JAPAN", "LoginBonusGroupDisplay_JAPAN"
TITLES = {207: 200020571, 208: 200020584, 209: 200020590, 210: 200020722, 211: 200020724}        # 组 → 邮件标题（有几年的取最近一年的）
LIKE = 113


def convert(rows, mails):
    """补缺的组（原地），返回补了几行。mails：mail 表的行。"""
    have, grades = {r["_group"] for r in rows}, {r["_day"]: r["_grade"] for r in rows if r["_group"] == LIKE}
    added = []
    for group, title in TITLES.items():
        for day, mail in enumerate(sorted(m["_id"] for m in mails if m["_subject"] == title), 1):
            if group not in have:
                added.append({"_group": group, "_day": day, "_grade": grades.get(day, 0), "_mail": mail})
    first = max(r["_id"] for r in rows) + 1
    rows += [{**r, "_id": first + n} for n, r in enumerate(added)]
    return len(added)


def display(text):
    """面板显示哪些组：一行一组（组、标题图、显不显示起止日、显不显示），照已有的活动组补。"""
    have = {line.split()[0] for line in text.splitlines() if line.strip()}
    return text.rstrip("\r\n") + "\r\n" + "".join("%d   32      Y        Y\r\n" % g for g in TITLES if str(g) not in have)


def read(folder, name):
    with open(os.path.join(folder, name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def main():
    import UnityPy
    ap = argparse.ArgumentParser(description="补上 7–11 月的登录奖励")
    ap.add_argument("--bundles", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tables", required=True)
    a = ap.parse_args()
    with open(export.SCHEMA, encoding="utf-8") as f:
        fields = json.load(f)[TABLE]
    mails = list({m["_id"]: m for name in ("mail", "mail_JAPAN") for m in read(a.tables, name)}.values())
    done = set()
    for path in sorted(glob.glob(os.path.join(a.bundles, "design_bin_*.unity3d"))):
        raw = {t.m_Name: pack.script(t) for o in UnityPy.load(path).objects if o.type.name == "TextAsset" and (t := o.read()).m_Name in (TABLE, DISPLAY)}
        new = {}
        if TABLE in raw:
            rows = new[TABLE] = export.read_table(raw[TABLE], fields)
            print("补了 %d 行" % convert(rows, mails))
            with open(os.path.join(a.tables, TABLE + ".json"), "w", encoding="utf-8") as f:
                json.dump(rows, f, ensure_ascii=False, separators=(",", ":"))
        if DISPLAY in raw:
            new[DISPLAY] = pack.code(display(pack.code(raw[DISPLAY]).decode("utf-8")).encode("utf-8"))
        if new:
            pack.replace_bundle(path, os.path.join(a.out, os.path.basename(path)), new)
        done |= set(new)
    if done != {TABLE, DISPLAY}:
        raise SystemExit("%s 里没有 %s" % (a.bundles, sorted({TABLE, DISPLAY} - done)))


if __name__ == "__main__":
    main()
