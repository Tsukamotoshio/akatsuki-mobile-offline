# -*- coding: utf-8 -*-
"""导出「アーツ駆動解除」战技表 + 妨害石英真实概率（2026-11-02）。

数据事实：
  * 所有带解除驱动描述的战技只加 status 550（case 1059
    InterruptSpellingSkill），**没有独立概率字段**；
  * 但技能的**升级行**（`_skillLV` ≥ 2）带 `_note3` 文本，明确写了每级
    增量，例如：
        LV2：攻撃力+25%、暗闇の確率+5%、駆動解除の確率+15%
        LV2：攻撃力+16%、炎傷/技/アーツ駆動解除の確率も5%アップ
        LV2：攻撃力+15%、SPD-2、追加効果の発生確率+15%
    → 发动率 = 基础率 + Σ(链上 LV2..当前级的增量)，不是写死；
  * 妨害石英（item 308001-308030 / 329001-329003）的 `_note1` 直接写
    「確率 NN%で敵が駆動中の技とアーツを解除」→ 单独导出真实概率。

基础率（note1 的解除子句）：
  * 子句里写了 NN% → NN%（只认“駆動”所在子句，避免误读 SPD/暗闇 的百分比）
  * 整个 note1 出现「確率」→ 30%（暂定基础值）
  * 无「確率」→ 100%

输出：
  servers/dispel_skills.json   {"skills": {skill_id: 最终发动率}}
  servers/kansho_rates.json    {"items": {item_id: 发动率}}

用法（stageA 目录）：
  uv run --offline --with "UnityPy==1.25.4" python servers\\build_dispel_skills.py
"""
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tools", "loc"))
import unitypy_fix  # noqa: F401
import UnityPy

SKILL_BUNDLE = os.path.join(ROOT, "webroot", "design",
                            "design_5.unity3d")
TEXT_JSON = os.path.join(HERE, "text_full.json")
DESIGN_JSON = os.path.join(HERE, "design_data.json")
OUT = os.path.join(HERE, "dispel_skills.json")
OUT_KANSHO = os.path.join(HERE, "kansho_rates.json")

DEFAULT_BASE = 0.30
_PCT_RE = re.compile(r"(\d{1,3})\s*%")
_INC_RE = re.compile(r"駆動解除の確率(?:も)?\s*\+?\s*(\d+)\s*%")
_INC_RE2 = re.compile(r"追加効果の発生確率\s*\+?\s*(\d+)\s*%")
# 改/EX/極/SP 各自是独立技能链（LV1 重新开始），基础率按档位提高：
# 改 +10% / EX +20% / 極 +30% / SP +30%（2026-11-02 用户口径）。
_TIER_BONUS = {"改": 0.10, "EX": 0.20, "極": 0.30, "SP": 0.30}
_PAREN_RE = re.compile(r"[（(][^）)]*[）)]")
_ROMAN_RE = re.compile(r"\s*(?:Ⅰ|Ⅱ|Ⅲ|Ⅳ|Ⅴ|Ⅵ|Ⅶ|Ⅰ|1|2|3|4|5|6)$")


def _skill_rows():
    env = UnityPy.load(SKILL_BUNDLE)
    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        try:
            d = o.read_typetree()
        except Exception:
            continue
        if (d.get("m_Name") or "").lower() == "skill":
            return d.get("_rows") or []
    raise SystemExit("design_5 里没有 skill 表")


def _base_rate(note):
    """基础发动率（只看“駆動…解除”所在子句里的百分比）。"""
    note = str(note or "")
    if "駆動" not in note or "解除" not in note:
        return 0.0
    for clause in re.split(r"[、。\n]", note):
        if "駆動" not in clause or "解除" not in clause:
            continue
        m = _PCT_RE.search(clause)
        if m:
            return max(0, min(100, int(m.group(1)))) / 100.0
    if "確率" in note:
        return DEFAULT_BASE
    return 1.0


def _level_inc(note3):
    """该升级行（_note3）带来的驱动解除概率增量。"""
    t = str(note3 or "")
    m = _INC_RE.search(t) or _INC_RE2.search(t)
    if m:
        return max(0, min(100, int(m.group(1)))) / 100.0
    return 0.0


def _tier_bonus(name):
    """技能名档位（・改/・EX/・極/・SP）→ 基础率加成。

    这些档位在数据里是**独立技能链**（_skillGroup 从自己开始、LV1），
    所以 _note3 增量不会跨档累加；用户要求按档位把基础率也抬高：
    改 +10% / EX +20% / 極 +30% / SP +30%。
    """
    s = _PAREN_RE.sub("", str(name or ""))
    s = s.replace(" ", "").replace("　", "")
    s = _ROMAN_RE.sub("", s)
    for suf, bonus in _TIER_BONUS.items():
        if s.endswith("・" + suf) or s.endswith(suf):
            return bonus
    return 0.0


def _chain_inc(row, rows_by_id, texts):
    """LV1 → 当前级，累计每级 _note3 的驱动解除增量。"""
    lv = int(row.get("_skillLV") or 1)
    if lv <= 1:
        return 0.0
    gid = int(row.get("_skillGroup") or 0)
    cur = rows_by_id.get(gid) if gid else None
    total = 0.0
    seen = set()
    while cur is not None:
        cid = int(cur.get("_id") or 0)
        if cid == int(row.get("_id") or 0):
            return total
        if cid in seen:
            break
        seen.add(cid)
        nxt = int(cur.get("_nextLevel") or 0)
        nrow = rows_by_id.get(nxt)
        if not nrow:
            break
        total += _level_inc(texts.get(str(nrow.get("_note3")), ""))
        cur = nrow
    # 链不完整：退回当前行自己的 note3
    return _level_inc(texts.get(str(row.get("_note3")), ""))


def _kansho_rates(texts):
    """妨害石英（item）→ 真实发动率。"""
    data = json.load(io.open(DESIGN_JSON, encoding="utf-8"))
    out = {}
    for iid, row in (data.get("item") or {}).items():
        if not isinstance(row, dict):
            continue
        note = texts.get(str(row.get("_note1")), "")
        s = str(note)
        if "駆動" not in s or "解除" not in s:
            continue
        m = _PCT_RE.search(s)
        if not m:
            continue
        out[str(int(iid))] = round(
            max(0, min(100, int(m.group(1)))) / 100.0, 2)
    return out


def main():
    texts = json.load(io.open(TEXT_JSON, encoding="utf-8"))
    rows = _skill_rows()
    rows_by_id = {int(r.get("_id") or 0): r for r in rows}
    out = {}
    for row in rows:
        sid = int(row.get("_id") or 0)
        if not sid:
            continue
        adds = []
        for i in range(1, 10):
            a = row.get("_add%d" % i)
            if a:
                adds.append(int(a))
        if 550 not in adds:
            continue
        base = _base_rate(texts.get(str(row.get("_note1")), ""))
        if base <= 0:
            continue
        name = texts.get(str(row.get("_name")), "")
        base = min(1.0, base + _tier_bonus(name))
        inc = _chain_inc(row, rows_by_id, texts)
        rate = min(1.0, base + inc)
        out[str(sid)] = round(rate, 2)
    counts = {}
    for v in out.values():
        key = ("%d%%" % round(v * 100))
        counts[key] = counts.get(key, 0) + 1
    with io.open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"skills": out}, f, ensure_ascii=False,
                  indent=0, sort_keys=True)
        f.write("\n")
    kr = _kansho_rates(texts)
    with io.open(OUT_KANSHO, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"items": kr}, f, ensure_ascii=False,
                  indent=0, sort_keys=True)
        f.write("\n")
    print("dispel_skills.json: %d 条（%s）" % (len(out), counts))
    print("kansho_rates.json: %d 条（%s）" % (len(kr), kr))


if __name__ == "__main__":
    main()
