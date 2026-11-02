# -*- coding: utf-8 -*-
"""被动/Command 图标缺口报告（wa219，2026-10-24）。

判定“有图标”的三条来源：
  1. 技能 add 状态的 status._iconId != 0（客户端直接显示）；
  2. passive_icon_status.json 里有族名映射（服务器 passive_inject 会挂
     190xxx 常驻图标；本批新增 制圧準備=190088 / 精度向上=190089）；
  3. passive_named_buffs.json 里的具名 buff（获得时动态挂图标）。

输出：
  - passive_icon_gaps.md：按角色列出现有被动/Command 中仍无图标的技能；
  - passive_icon_gaps.csv：机器可读全量。
"""
import csv
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)

import battle as B  # noqa: E402
import player_data as PD  # noqa: E402

SAVE = json.load(io.open("save_state.json", encoding="utf-8"))
NAMES = json.load(io.open("skill_names.json", encoding="utf-8"))
ADDS = json.load(io.open("skill_adds.json", encoding="utf-8"))
SM = json.load(io.open("status_meta.json", encoding="utf-8"))
ICON = json.load(io.open("passive_icon_status.json", encoding="utf-8"))
NAMED = json.load(io.open("passive_named_buffs.json", encoding="utf-8"))
ROLE_NAMES = json.load(io.open("role_names.json",
                               encoding="utf-8")).get("roles") or {}


class C:
    def __init__(self):
        self.state = {"deploy": list(SAVE.get("deploy") or []),
                      "team_sub": list(SAVE.get("team_sub") or [])}
        self.addr = "test"


c = C()
owned = sorted({int(x) for x in (SAVE.get("roles_owned") or [])})
if not owned:
    owned = sorted({int(x) for x in (SAVE.get("deploy") or [])})

rows = []
for rid in owned:
    rname = (ROLE_NAMES.get(str(rid)) or {}).get("name") or str(rid)
    for sid in B._passive_skill_ids(c, rid):
        base = B._skill_base_name(sid)
        adds = ADDS.get(str(sid)) or []
        add_icons = [int((SM.get(str(a[0])) or {}).get("iconId") or 0)
                     for a in adds]
        add_icons = [x for x in add_icons if x]
        source = ""
        if add_icons:
            source = "add:%s" % ",".join(str(x) for x in add_icons)
        elif base in ICON:
            source = "display:%s(status %s)" % (
                ICON[base].get("sprite"), ICON[base].get("status"))
        elif base in NAMED:
            source = "named:%s" % base
        kind = "缺图标"
        if "オーブメント・M効果" in (NAMES.get(str(sid), "")):
            kind = "M效果（不显示状态图标）"
        elif base in ("猫の秘密", "護るべき絆", "御伽語り"):
            kind = "微笑状态显示（激活时才有图标）"
        rows.append({
            "role_id": rid, "role": rname, "skill_id": int(sid),
            "skill": NAMES.get(str(sid), ""), "base": base,
            "scope": ("party" if B._passive_party_scope(sid) else "self"),
            "enemy": int(sid) in B._passive_enemy_debuff_ids(),
            "icon": source, "has_icon": bool(source), "kind": kind,
        })

missing = [r for r in rows if not r["has_icon"]]
covered = [r for r in rows if r["has_icon"]]
uniq = {}
for r in missing:
    uniq.setdefault(r["base"], r)

real = [r for r in missing if r["kind"] == "缺图标"]
real_uniq = {}
for r in real:
    real_uniq.setdefault(r["base"], r)
m_eff = [r for r in missing if r["kind"].startswith("M效果")]
smile = [r for r in missing if r["kind"].startswith("微笑")]

md = ["# 被动/Command 图标缺口（wa219）", "",
      "- 已拥有角色：%d" % len(owned),
      "- 被动/Command 技能条目：%d" % len(rows),
      "- 已有图标：%d（add %d / display %d / named %d）" % (
          len(covered),
          len([r for r in covered if r["icon"].startswith("add:")]),
          len([r for r in covered if r["icon"].startswith("display:")]),
          len([r for r in covered if r["icon"].startswith("named:")])),
      "- **真正缺图标：%d 条 / %d 个族名**" % (len(real), len(real_uniq)),
      "- 由微笑状态显示：%d 条" % len(smile),
      "- M效果（设计上无状态图标）：%d 条" % len(m_eff), "",
      "> 判定：add 状态 iconId / passive_icon_status 映射 / 具名 buff。",
      "> 「真正缺图标」= 三者都没有，且不属于微笑/M效果；可能原版本身就",
      "> 不显示图标，或素材不在 atlas_battlestate（如 ビーチの熱戦）。", "",
      "## 真正缺图标的族名", "",
      "| 族名 | 技能示例 | 条数 |", "|---|---|---|"]
for base in sorted(real_uniq):
    arr = [r for r in real if r["base"] == base]
    md.append("| %s | %s | %d |" % (
        base, arr[0]["skill"], len(arr)))
if smile:
    md += ["", "## 由微笑状态显示（不算缺）", "",
           "| 族名 | 技能 |", "|---|---|"]
    for base in sorted({r["base"] for r in smile}):
        rr = [r for r in smile if r["base"] == base][0]
        md.append("| %s | %s (%s) |" % (base, rr["skill"], rr["skill_id"]))
if m_eff:
    md += ["", "## M效果（无状态图标）", "",
           "| 族名 | 技能 |", "|---|---|"]
    for base in sorted({r["base"] for r in m_eff}):
        rr = [r for r in m_eff if r["base"] == base][0]
        md.append("| %s | %s |" % (base, rr["skill"]))
md += ["", "## 按角色（仅真正缺图标）", "",
       "| 角色 | 技能 | 族名 | 作用域 |", "|---|---|---|---|"]
for r in sorted(real, key=lambda x: (x["role_id"], x["skill_id"])):
    md.append("| %s(%s) | %s (%s) | %s | %s%s |" % (
        r["role"], r["role_id"], r["skill"], r["skill_id"], r["base"],
        r["scope"], "/enemy" if r["enemy"] else ""))

with io.open("passive_icon_gaps.md", "w", encoding="utf-8-sig") as f:
    f.write("\n".join(md) + "\n")
with io.open("passive_icon_gaps.csv", "w", encoding="utf-8-sig",
             newline="") as f:
    w = csv.writer(f)
    w.writerow(["role_id", "role", "skill_id", "skill", "base", "scope",
                "enemy", "has_icon", "icon_source", "kind"])
    for r in rows:
        w.writerow([r["role_id"], r["role"], r["skill_id"], r["skill"],
                    r["base"], r["scope"], int(r["enemy"]),
                    int(r["has_icon"]), r["icon"], r["kind"]])

print("owned", len(owned), "entries", len(rows),
      "covered", len(covered), "missing", len(missing),
      "real_missing", len(real), "real_unique", len(real_uniq),
      "smile", len(smile), "m_effect", len(m_eff))
for base in sorted(uniq):
    print("  MISS", base)
