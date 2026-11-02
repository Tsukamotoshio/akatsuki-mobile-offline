# -*- coding: utf-8 -*-
"""导出物品目录（GM 工具"物品邮件发放"的下拉菜单用）。

输出 servers/item_catalog.tsv（UTF-8 无 BOM，GB 头注释）：
    id<TAB>class<TAB>name<TAB>tags(搜索关键词，可空)
只收有正常名字的行（跳过字串表占位错误行）。全部 7921 行筛完约 79xx。

⚠️ 2026-10-12 追记（用户报"物品列表里没看见具体的回路，只有回路礼包"）：
**没有任何道具的名字里带「回路/石英/クォーツ」**——石英的名字是
「攻撃 1」「防御 1」「フォース」这种；搜「回路/石英/クォーツ」只会命中
セット/パック（礼包）类。所以给石英类补 **tags 搜索关键词**
（回路 石英 クォーツ quartz 導力 / 核心回路 …），GM 工具筛选会一并匹配。

类别 class（客户端 ItemType）：2=消耗品 3=素材 6=普通石英 7=大师石英
15=强化石英 8=未鉴定容器 9=推薦状 12=武器 13=防具 16=星石 等。

用法: uv run python servers/build_item_catalog.py
"""
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "item_catalog.tsv")

sys.path.insert(0, HERE)
import design as D

txt = json.load(open(os.path.join(HERE, "text_full.json"), encoding="utf-8"))
it = D.table("item")

TAGS = {
    6: "回路 石英 クォーツ quartz 導力",
    7: "回路 核心回路 大师回路 石英 クォーツ quartz 導力",
    15: "回路 强化回路 强化石英 石英",
    9: "推荐状 推薦状 推荐信 指名召集 灵魂",
}


def tags_of(cls, name):
    t = TAGS.get(cls, "")
    if "強化石" in name:
        t = (t + " 强化石 强化石").strip()
    return t


rows = []
skipped = 0
for iid_s, r in it.items():
    try:
        iid = int(iid_s)
    except ValueError:
        continue
    tid = str(r.get("_itemName") or 0)
    name = txt.get(tid) or ""
    if not name or "字串" in name[:6]:
        skipped += 1
        continue
    cls = int(r.get("_class") or 0)
    rows.append((iid, cls, name, tags_of(cls, name)))
rows.sort()

# 2026-10-29：GM 工具改成三语目录。本脚本仍只算日文名，但会保留
# item_catalog.tsv 里已有的 name_cn/name_en，避免重跑时把三语列冲掉。
old_names = {}
if os.path.exists(OUT):
    for line in io.open(OUT, encoding="utf-8"):
        if not line or line.startswith("#"):
            continue
        p = line.rstrip("\n").split("\t")
        if len(p) >= 7:
            try:
                old_names[int(p[0])] = (p[4], p[5], p[6])
            except ValueError:
                pass

with io.open(OUT, "w", encoding="utf-8", newline="\n") as f:
    f.write("#id\tclass\tname\ttags\tname_jp\tname_cn\tname_en\n")
    for iid, cls, name, tags in rows:
        jp, cn, en = old_names.get(iid, (name, name, name))
        f.write("%d\t%d\t%s\t%s\t%s\t%s\t%s\n"
                % (iid, cls, name, tags, jp, cn, en))

print("物品目录: %d 条（跳过无名 %d）-> %s（%.1f KB）"
      % (len(rows), skipped, OUT, os.path.getsize(OUT) / 1024.0))
for probe in (304001, 300001, 75601, 308001, 91001, 1014):
    hit = [r for r in rows if r[0] == probe]
    print("  抽查", probe, hit[0] if hit else "(无)")
print("  带 tags 的条数:", sum(1 for r in rows if r[3]))

