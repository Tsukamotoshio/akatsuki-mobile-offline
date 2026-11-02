# -*- coding: utf-8 -*-
"""图标覆盖报告 v2（wa219，2026-10-24 修正用户第 1 条）。

上一版（wa216）的问题：拿 swiki「画像置場」的 541 张图，按**日文名字**
在 skill_names / skill_passive_texts / 代码字符串里搜，搜不到就叫「未引用」。
这会把两类完全不同的东西混在一起：

  1. **技能图标**：图鉴里有「制圧準備」「ビーチの熱戦」这类名字，但它们是
     技能名（客户端技能表自带图标），服务器根本不需要按名字引用；
  2. **状态图标**：真正的战斗状态图标由技能 add 状态的 status._iconId
     决定，上一版没有去查 add → status → iconId 这条链。

所以「未引用」≠「图里没有」，也≠「客户端不显示」。v2 改为按数据链分类：

  * mapped          — passive_icon_status / named buff 表里有映射（服务器会挂）
  * skill_add_icon  — 同名技能 add 的状态带 iconId（图标由 add 状态显示）
  * skill_name_only — 同名技能，但 add 状态 iconId 全 0（多为技能/帮助图标）
  * text_only       — 只在技能说明文本里出现，没有同名技能
  * unmatched       — 名字对不上任何技能/文本（需人工看图辨认）

输出 icon_coverage_report.md + icon_coverage.csv（均 UTF-8 BOM）。
"""
import io
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))


def load(n, up=False):
    p = os.path.join(HERE, n)
    if not os.path.exists(p) and up:
        p = os.path.join(HERE, "..", "..", n)
    with io.open(p, encoding="utf-8") as f:
        return json.load(f)


def norm(s):
    """去掉扩展名/空白；保留 ·改/EX 等后缀（base() 再剥）。"""
    s = re.sub(r"\.png$", "", str(s), flags=re.I)
    return re.sub(r"\s+", "", s).strip()


BASE_SPLIT = re.compile(
    r"(?:・(?:改|EX|極|SP|Ⅱ|Ⅲ|Ⅳ|甲|列)|Ⅱ|Ⅲ|Ⅳ|改|極|EX|SP)$")
PAREN = re.compile(r"[（(][^）)]*[）)]$")


def base(s):
    s = PAREN.sub("", s)
    for _ in range(3):
        t = BASE_SPLIT.sub("", s)
        if t == s:
            break
        s = t
    return s


UI_PAT = re.compile(
    r"^(?:[地水火風時空幻](?:角|丸|のセピス|黄|赤|緑|青|黄2|赤2|緑2|青2)"
    r"|m[地水火風時空幻]"
    r"|(?:HP|CP|EP|STR|DEF|ATS|ADF|DEX|AGL|SPD|MOV|DMG|CRI|AT|HEAL|属)"
    r"(?:黄|赤|緑|青|黄2|赤2|緑2|青2|黄3|赤3|緑3|青3)?"
    r"|CP|CP2|CP3|EP|EP2|EP3|CP\+|CP赤2"
    r"|m\d+|r\d+|box|ミラ|BC|薬瓶|カプセル|鉱石|食材|金属|宝石|生地|材木"
    r"|薬剤|料理|部品|精密部品|強化素材|アクセサリー|APチャージ"
    r"|セピスパウダー[ⅠⅡⅢⅣⅤ]|旗|メダル|トロフィー|キャラクター"
    r"|限定みっしぃ|原木|キューブ|フレンド支援チケット|ストーリー支援チケット"
    r"|記念ガチャチケット|ボーナス支援チケット|自動チケット"
    r"|(?:グリーン|アクア|バイオレット|サクラ|ゴールド|シルバー|ブロンズ)推薦状"
    r"|クロスベル自治州|リベール王国|レミフェリア公国)$")

FACE_PAT = re.compile(
    r"(?:^|[぀-ヿ])[a-z]\d*$|^(?:カシウス|ユウナ|ミュゼ|クルト|アッシュ"
    r"|ロゼ|マリアベル|リースi|Airi|ティータx|雪花|アルティナw|バレエリ"
    r"|花嫁トワ|花嫁デュバ|ワンピユウナ|水着ミレ|Xミュゼ|晴ミュゼ)$")

URLS = load("_tmp_swiki_icon_urls.json", up=True)
ICON_MAP = load("passive_icon_status.json")
NAMED = load("passive_named_buffs.json")
CMD = load("command_named_buffs.json")
NAMES = load("skill_names.json")
TEXTS = load("skill_passive_texts.json")
ADDS = load("skill_adds.json")
SM = load("status_meta.json")
EFF = load("passive_text_effects.json")

# 技能名索引：normalized 全名 / 去掉等级后缀的 base 名 → [skill_id]
SK_BY_NAME = {}
SK_BY_BASE = {}
for sk, nm in NAMES.items():
    n = norm(nm)
    if n:
        SK_BY_NAME.setdefault(n, []).append(str(sk))
        SK_BY_BASE.setdefault(base(n), []).append(str(sk))

TEXT_CORPUS = " ".join(
    str(v) for ent in TEXTS.values() for v in (ent or {}).values()
    if isinstance(v, str))

# 具名 buff 的 source 技能（passive_named_buffs 自带 sources）
NAMED_SOURCES = {}
for name, ent in NAMED.items():
    for sk in (ent or {}).get("sources") or []:
        NAMED_SOURCES.setdefault(name, set()).add(str(sk))
for name, ent in CMD.items():
    sk = (ent or {}).get("skill")
    if sk:
        NAMED_SOURCES.setdefault(name, set()).add(str(sk))


def exact_skills(n):
    """同名技能（全名或 base 名相同；不按子串，避免「地」命中一片）。"""
    out = []
    for cand in (n, base(n)):
        for sk in (SK_BY_NAME.get(cand) or []) + (SK_BY_BASE.get(cand) or []):
            if sk not in out:
                out.append(sk)
    return out


def mapped_entry(n):
    for key in (n, base(n)):
        if key in ICON_MAP:
            e = ICON_MAP[key]
            return ("mapped", int(e.get("status") or 0),
                    "passive_icon_status（sprite %s）" % e.get("sprite"))
        if key in NAMED:
            e = NAMED[key]
            return ("mapped", int(e.get("icon_status") or 0),
                    "passive_named_buffs（%s）" % (e.get("icon_sprite") or "?"))
        if key in CMD:
            e = CMD[key]
            return ("mapped", int(e.get("icon_status") or 0),
                    "command_named_buffs（%s）" % (e.get("icon_sprite") or "?"))
    return None


def icon_adds(skills):
    out = []
    for sk in skills:
        for a in ADDS.get(str(sk)) or []:
            meta = SM.get(str(a[0])) or {}
            iid = int(meta.get("iconId") or 0)
            if iid:
                out.append((str(sk), int(a[0]), iid,
                            int(meta.get("case") or 0)))
    return out


rows = []
for raw in URLS:
    n = norm(raw)
    if not n or UI_PAT.match(n) or FACE_PAT.match(n):
        continue
    hit = mapped_entry(n)
    skills = exact_skills(n)
    adds = icon_adds(skills)
    text_hit = (n in TEXT_CORPUS or base(n) in TEXT_CORPUS)
    if hit:
        cls, status, src = hit
        note = src
    elif adds:
        cls, status, note = "skill_add_icon", 0, "技能 add 状态带图标"
    elif skills:
        cls, status, note = "skill_name_only", 0, "同名技能（add 无图标）"
    elif text_hit:
        cls, status, note = "text_only", 0, "只在技能说明文本"
    else:
        cls, status, note = "unmatched", 0, "名字对不上技能/文本"
    eff_ids = [sk for sk in skills if str(sk) in EFF]
    if eff_ids and cls in ("skill_name_only", "text_only"):
        note += "；文本效果已解析(%d)" % len(eff_ids)
    if cls == "mapped" and status and not any(
            str(a[1]) == str(status) for a in adds):
        # 映射了 190xxx 图标状态，但 190xxx 通常不直接出现在 add 里；
        # 这里只记录来源技能，不判错。
        pass
    rows.append({
        "name": n, "cls": cls, "status": status,
        "skills": skills, "adds": adds, "note": note,
        "text_hit": text_hit,
    })

order = ("mapped", "skill_add_icon", "skill_name_only", "text_only",
         "unmatched")
groups = {k: [] for k in order}
for r in rows:
    groups[r["cls"]].append(r)

TITLES = {
    "mapped": "已映射（服务器会挂图标）",
    "skill_add_icon": "技能 add 状态带图标（需核对是否已下发 add）",
    "skill_name_only": "同名技能但 add 无图标（多为技能/帮助图标）",
    "text_only": "仅说明文本出现（无同名技能）",
    "unmatched": "名字未匹配（需人工看图辨认）",
}

md = ["# 图标覆盖报告 v2（swiki 画像置場 vs 服务器数据链）", "",
      "- swiki 图片总数：%d" % len(URLS),
      "- 已映射：%d" % len(groups["mapped"]),
      "- 技能 add 带图标：%d" % len(groups["skill_add_icon"]),
      "- 同名技能/add 无图标：%d" % len(groups["skill_name_only"]),
      "- 仅说明文本：%d" % len(groups["text_only"]),
      "- 名字未匹配：%d" % len(groups["unmatched"]), "",
      "> **口径修正（2026-10-24）**：上一版把「服务器代码里没写这个日文名字」",
      "> 当成「图标未引用」。图鉴里当然每张图都有——`未引用` 并不表示图不存在。",
      "> 本版改为按『技能名 / 技能 add 状态 iconId / 具名 buff 映射』分类；",
      "> 技能图标（客户端技能表自带）不需要服务器按名字引用。", ""]

for cls in order:
    arr = groups[cls]
    if not arr:
        continue
    md += ["## %s（%d）" % (TITLES[cls], len(arr)), "",
           "| 图标名 | 映射状态 | 同名技能 | add 图标状态 | 备注 |",
           "|---|---|---|---|---|"]
    for r in sorted(arr, key=lambda x: x["name"]):
        sk = ", ".join(r["skills"][:6])
        if len(r["skills"]) > 6:
            sk += " …"
        ad = ", ".join("%s→%s(icon %s)" % (a[0], a[1], a[2])
                       for a in r["adds"][:6])
        if len(r["adds"]) > 6:
            ad += " …"
        md.append("| %s | %s | %s | %s | %s |"
                  % (r["name"], r["status"] or "", sk, ad, r["note"]))
    md.append("")

with io.open(os.path.join(HERE, "icon_coverage_report.md"), "w",
             encoding="utf-8-sig") as f:
    f.write("\n".join(md) + "\n")

_csv_path = os.path.join(HERE, "icon_coverage.csv")


def _write_csv(path):
    with io.open(path, "w", encoding="utf-8-sig", newline="") as f:
        f.write("name,class,status,skills,add_icon_statuses,note\n")
        for r in rows:
            f.write("%s,%s,%s,%s,%s,%s\n" % (
                r["name"], r["cls"], r["status"] or "",
                "|".join(r["skills"]),
                "|".join("%s:%s:%s" % (a[0], a[1], a[2])
                         for a in r["adds"]),
                r["note"].replace(",", "，")))


try:
    _write_csv(_csv_path)
except PermissionError:
    # 用户可能正在 Excel 里打开旧 CSV；不阻塞报告生成，写 v2 文件名。
    _csv_path = os.path.join(HERE, "icon_coverage_v2.csv")
    _write_csv(_csv_path)
    print("icon_coverage.csv 被占用（Excel？），已写 icon_coverage_v2.csv")

print("total:", len(rows))
for cls in order:
    print("[%s] %d" % (cls, len(groups[cls])))
