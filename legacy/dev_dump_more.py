# -*- coding: utf-8 -*-
"""一次性：progressive_price / attribute_up / role_attribute_bonus(_rule) /
craft_learning / skill(全表) 导出 → _incoming/more_rows.json + skill_chains.json。

背景（2026-10-12 深夜7批）：
  * 特販ショップ(15) 在 shop 表里只有 7 行（全是耀晶片卖却）——用户报
    "特卖商店点购买没反应"，疑似特売库存走 progressive_price 表。
  * ミッシィ训练效果（设计说明文实锤）：
      21 バイオレット=紫：训练素材 → HP/STR/DEF 随机潜在力↑
      31 サクラ=桜/粉：训练素材 → EP/ATS/ADF 随机潜在力↑
      41 アクア=水蓝：满足条件学战技；否则 30% 战技等级+1
      91 グレン=红莲：训练素材 → 战技等级↑
    "潜在力"疑似 attribute_up / role_attribute_bonus 系统；战技等级 =
    skill._nextLevel 链（PanelCraftUpgrade.CompareAndSetNewCraftIDs 实锤）。
本脚本导出相关全表看结构，并生成 skill_chains.json（id -> group/lv/next）
供服务器战技升级用。
输出: stageA/_incoming/more_rows.json + servers/skill_chains.json
用法: uv run --with UnityPy python servers/dev_dump_more.py
"""
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESIGN = os.path.join(ROOT, "webroot", "design")
OUT1 = os.path.join(ROOT, "_incoming", "more_rows.json")
OUT2 = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                    "skill_chains.json")

WANT = ("progressive_price", "attribute_up", "role_attribute_bonus",
        "role_attribute_bonus_rule", "craft_learning", "skill")


def main():
    tables = {}
    for r, _, fs in os.walk(DESIGN):
        for f in sorted(fs):
            p = os.path.join(r, f)
            try:
                env = UnityPy.load(p)
            except Exception:
                continue
            for o in env.objects:
                if o.type.name != "MonoBehaviour":
                    continue
                try:
                    d = o.read_typetree()
                except Exception:
                    continue
                nm = (d.get("m_Name") or "").lower()
                if nm in WANT and nm not in tables:
                    tables[nm] = d.get("_rows") or []

    def _i(row, *names):
        for n in names:
            v = row.get(n)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                return int(v)
        return 0

    out = {}
    for k, rows in tables.items():
        if k == "skill":
            continue
        out[k] = rows[:400]
        print(k, "行数", len(rows))
    os.makedirs(os.path.dirname(OUT1), exist_ok=True)   # 新 clone 没有 _incoming/
    with io.open(OUT1, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, default=str)

    # skill：全量（id -> {grp, lv, next}），升级链服务端用
    chains = {}
    for row in tables.get("skill") or []:
        sid = _i(row, "_id")
        if not sid:
            continue
        chains[str(sid)] = {"grp": _i(row, "_skillGroup"),
                            "lv": _i(row, "_skillLV"),
                            "next": _i(row, "_nextLevel")}
    with io.open(OUT2, "w", encoding="utf-8") as f:
        json.dump(chains, f, ensure_ascii=False, separators=(",", ":"))
    print("skill %d 行 -> %s" % (len(chains), OUT2))
    # 预览：6601 组链
    seen = [s for s, r in chains.items() if r["next"] and int(s) < 200000][:5]
    for s in seen:
        print("  skill", s, chains[s], "-> next", chains.get(str(chains[s]["next"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
