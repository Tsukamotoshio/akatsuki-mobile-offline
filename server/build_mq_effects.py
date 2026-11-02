# -*- coding: utf-8 -*-
"""把 106 个核心回路（マスタークオーツ）的效果文本解析成机器可读表。

背景（2026-10-18 用户问"核心回路的效果难道数据里没有可连接到战斗的地方
吗，每个都要我一条条告诉你？"）：

  * design 的 quartz 表只有 `_attrIds/_attrValues`（属性加成）、元素值和
    3 组 `_statusDescsOnTitle/_statusDescsOnContent` 文本；**没有任何
    skill/status 引用**。对全部 skill/status 行扫描这些文本 id，0 命中。
    → 特殊效果在数据层没有"连线"，原版是服务器代码按 quartz id 实现的。
  * 但文本格式高度结构化（"Nターンの間、ATTR+X%"，"HPn%以下で発動
    （戦闘中m回まで）"…），可以一次性解析成规则表，不需要用户逐条报。

本脚本生成 `mq_effects.json`（battle 读取）与 `MQ_EFFECTS.md`（审计表）。
字体里的 `[969696]...[-]` = 该 rank 未解锁的下一级预览，跳过。
"""
import io
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from peek_quest import table     # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))

ATTRS = ("STR", "ATS", "SPD", "DEF", "ADF", "DEX", "AGL", "MOV", "RNG",
         "HIT", "MISS", "CRIT", "LUCK")
ATTR_KEY = {a: a.lower() for a in ATTRS}


def _texts(T, ids):
    return [T(i) for i in ids]


def parse_effect(title, content):
    """title/content → 结构化效果。

    返回 {trigger, turns?, hp_below?, max_uses?, components:[...], title, content}
    components 里每一项 = {"kind": "...", ...参数}。一条文本可能同时含多个
    效果（如 "CP10回復/1ターンの間、STR+10%"）。
    """
    if not title:
        return None
    trig = "passive"
    if "戦闘開始時" in title:
        trig = "start"
    elif "ピンチ時" in title:
        trig = "pinch"
    elif "HPが少なくなるほど" in title:
        trig = "passive_hp_low"
    e = {"trigger": trig, "title": title, "content": content, "components": []}
    comps = e["components"]
    m = re.search(r"(\d+)ターンの間", content)
    if m:
        e["turns"] = int(m.group(1))
    m = re.search(r"HP\s*(\d+)%以下で発動（戦闘中(\d+)回まで）", content)
    if m:
        e["hp_below"] = int(m.group(1))
        e["max_uses"] = int(m.group(2))

    def add(kind, **kw):
        c = {"kind": kind}
        c.update(kw)
        comps.append(c)

    # 属性 %（STR・ATS+15% / ATS+10%）。MAXHP 单独处理。
    for m in re.finditer(r"([A-Z]+(?:・[A-Z]+)*)\s*\+\s*(\d+)%", content):
        names = [n for n in m.group(1).split("・") if n in ATTRS]
        if names:
            add("stat", mods={ATTR_KEY[n]: int(m.group(2)) for n in names})
    for m in re.finditer(r"MAXHP\s*\+\s*(\d+)%", content):
        add("stat", mods={"maxhp": int(m.group(1))})

    # 伤害减免 / 无效 / 反射
    for m in re.finditer(r"ダメージを最大(\d+)%軽減", content):
        add("damage_reduce", pct=int(m.group(1)))
    if "物理ダメージ" in content and "無効" in content:
        add("nullify", physical=1)
    if "魔法ダメージ" in content and "無効" in content:
        add("nullify", magical=1)
    if "完全防御" in content:
        add("immune_any", times=1)
    if "反射" in content:
        add("reflect",
            physical=1 if "物理" in content else 0,
            magical=1 if "魔法" in content else 0)

    # 回复（先匹配"1体ごと"和"%"类，避免被普通 HPn回復 抢先）
    m = re.search(r"1体ごとにHP(\d+)、EP(\d+)回復", content)
    if m:
        add("kill_recover", hp=int(m.group(1)), ep=int(m.group(2)))
    m = re.search(r"1体ごとにCP(\d+)回復", content)
    if m:
        add("kill_recover_cp", cp=int(m.group(1)))
    m = re.search(r"1体ごとにEP(\d+)回復", content)
    if m:
        add("kill_recover_ep", ep=int(m.group(1)))
    m = re.search(r"味方全員のHPを(\d+)%回復", content)
    if m:
        add("heal_party_hp_pct", pct=int(m.group(1)))
    m = re.search(r"HPを(\d+)%回復", content)
    if m and not re.search(r"味方全員", content):
        add("heal_hp_pct", pct=int(m.group(1)))
    m = re.search(r"HP\s*(\d+)を回復", content)
    if m:
        add("heal_hp", value=int(m.group(1)))
    if re.search(r"\d+ターンの間、HP\d+回復", content):
        m = re.search(r"HP(\d+)回復", content)
        if m:
            add("regen_hp", value=int(m.group(1)))
    elif not re.search(r"1体ごとにHP\d+", content):
        m = re.search(r"HP(\d+)回復", content)
        if m:
            add("heal_hp", value=int(m.group(1)))
    if not re.search(r"1体ごとにEP\d+", content):
        m = re.search(r"EP\s*(\d+)回復", content)
        if m:
            add("heal_ep", value=int(m.group(1)))
    if not re.search(r"1体ごとにCP\d+", content):
        m = re.search(r"CP\s*(\d+)回復", content)
        if m:
            add("heal_cp", value=int(m.group(1)))

    # 状态/概率类
    if "睡眠" in content or "睡眠" in title:
        m = re.search(r"発生確率(\d+)%", content)
        add("sleep", pct=int(m.group(1)) if m else 0)
    if "即死" in content:
        m = re.search(r"(\d+)%の確率", content)
        add("instant_death", pct=int(m.group(1)) if m else 0)
    if "先制攻撃" in title:
        m = re.search(r"発生確率(\d+)%", content)
        add("preemptive", pct=int(m.group(1)) if m else 0)
    if "奇襲攻撃" in title:
        m = re.search(r"発生確率(\d+)%", content)
        add("ambush", pct=int(m.group(1)) if m else 0)
    if "消費しない" in title:
        m = re.search(r"発生確率(\d+)%", content)
        add("item_save", pct=int(m.group(1)) if m else 0)

    # 战斗数值类
    m = re.search(r"命中値\s*\+\s*(\d+)", content)
    if m:
        add("hit_up", value=int(m.group(1)))
    m = re.search(r"回避値\s*\+\s*(\d+)", content)
    if m:
        add("miss_up", value=int(m.group(1)))
    m = re.search(r"クリティカル率\s*\+\s*(\d+)%", content)
    if m:
        add("crit_rate", pct=int(m.group(1)))
    m = re.search(r"クリティカルダメージ\s*\+\s*(\d+)%", content)
    if m:
        add("crit_damage", pct=int(m.group(1)))
    m = re.search(r"ダメージ最大(\d+)%アップ", content)
    if m:
        add("hp_low_damage", pct=int(m.group(1)))
    m = re.search(r"ダメージ0%～(\d+)%アップ", content)
    if m:
        if "物理攻撃時" in content:
            add("random_phys_damage", pct=int(m.group(1)))
        elif "魔法攻撃時" in content:
            add("random_mag_damage", pct=int(m.group(1)))
    m = re.search(r"回復量\s*\+\s*(\d+)%", content)
    if m:
        add("heal_up", pct=int(m.group(1)))
    m = re.search(r"RNG\s*\+\s*(\d+)", content)
    if m:
        add("rng_up", value=int(m.group(1)))
    m = re.search(r"与えたダメージの(\d+)%回復", content)
    if m:
        add("drain_hp", pct=int(m.group(1)))
    m = re.search(r"弱点属性ダメージ\s*\+\s*(\d+)%", content)
    if m:
        add("weak_element_damage", pct=int(m.group(1)))
    m = re.search(r"クリティカル発生確率(\d+)%", content)
    if m:
        add("arts_crit", pct=int(m.group(1)))
    m = re.search(r"確率(\d+)%で(魔法|物理・魔法)ダメージを吸収", content)
    if m:
        add("absorb", pct=int(m.group(1)),
            magical=1, physical=1 if "物理" in m.group(2) else 0)
    m = re.search(r"属性毎に(\d+)個ずつ増える", content)
    if m:
        add("sepith_bonus", count=int(m.group(1)),
            arts=1 if "攻撃アーツで敵を倒した時" in content else 0,
            craft=1 if "通常攻撃・クラフトで敵を倒した時" in content else 0)
    m = re.search(r"攻撃命中時、(\d+)ターン対象のDEF-(\d+)%", content)
    if m:
        add("hit_def_down", turns=int(m.group(1)), pct=int(m.group(2)))
    if "次の攻撃の「クリティカル率」が上昇" in title:
        add("evade_crit")
    if not comps:
        add("unparsed")
    return e


def main():
    _, QZ = table("quartz")
    _, IT = table("item")
    _, TX = table("text")

    def T(i):
        try:
            i = int(i)
        except Exception:
            return ""
        return ((TX.get(i) or {}).get("_text") or "")

    items = {}
    for iid, r in IT.items():
        if int(r.get("_class") or 0) == 7:
            items.setdefault(int(r.get("_param1") or 0), []).append(int(iid))

    out = {"quartz": {}}
    report = []
    for qid, r in QZ.items():
        if int(r.get("_type") or 0) != 1:
            continue
        titles = _texts(T, r.get("_statusDescsOnTitle") or [])
        contents = _texts(T, r.get("_statusDescsOnContent") or [])
        effs = []
        for title, content in zip(titles, contents):
            if not title or title.startswith("[969696]"):
                continue
            e = parse_effect(title, content)
            if e:
                effs.append(e)
        out["quartz"][str(int(qid))] = {
            "rank": int((r.get("_rank")) or 0),
            "rank_up": int((r.get("_rankOnUpgrade")) or 0),
            "items": sorted(items.get(int(qid)) or []),
            "effects": effs,
        }
        report.append((int(qid), out["quartz"][str(int(qid))]))

    with io.open(os.path.join(HERE, "mq_effects.json"), "w",
                 encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, sort_keys=True)

    lines = ["# 核心回路（マスタークオーツ）效果自动解析", "",
             "来源：design `quartz` 表的 `_statusDescsOnTitle/Content`。",
             "`[969696]` 预览（未解锁 rank）已跳过。", ""]
    lines.append("| quartz | rank | item | trigger | components | 原文 |")
    lines.append("|---|---|---|---|---|---|")
    for qid, rec in sorted(report):
        for e in rec["effects"]:
            comp = json.dumps(e["components"], ensure_ascii=False)
            extras = []
            if "turns" in e:
                extras.append("turns=%s" % e["turns"])
            if "hp_below" in e:
                extras.append("hp_below=%s/max_uses=%s"
                              % (e["hp_below"], e.get("max_uses")))
            lines.append("| %s | %s | %s | %s | %s%s | %s |" % (
                qid, rec["rank"], ",".join(map(str, rec["items"])),
                e["trigger"], comp,
                (" " + " ".join(extras)) if extras else "",
                e["content"].replace("|", "\\|").replace("\n", "<br>")))
    with io.open(os.path.join(HERE, "MQ_EFFECTS.md"), "w",
                 encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")

    kinds = {}
    for _q, rec in report:
        for e in rec["effects"]:
            for c in e["components"]:
                kinds[c["kind"]] = kinds.get(c["kind"], 0) + 1
    print("quartz:", len(report), "effects:", sum(len(r["effects"]) for _, r in report))
    for k, v in sorted(kinds.items(), key=lambda kv: str(kv[0])):
        print("  %-22s %d" % (k, v))
    un = [(q, e) for q, r in report for e in r["effects"]
          if any(c["kind"] == "unparsed" for c in e["components"])]
    print("unparsed entries:", len(un))
    for q, e in un[:20]:
        print("   Q%s %r / %r" % (q, e["title"], e["content"]))


if __name__ == "__main__":
    main()
