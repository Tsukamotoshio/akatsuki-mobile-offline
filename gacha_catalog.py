"""历史卡池目录：列出、筛选、核对（服务在 server/services/gacha_catalog.py，规则和局限见那里的说明）。

先要有 data/gacha_wiki.json（python design/gacha_wiki.py 生成）。没有也能列，只是核对栏全是 unverifiable。

用法（在 tools/jp_mobile 下，PYTHONIOENCODING=utf-8）：
  python gacha_catalog.py --summary                      核对结果统计
  python gacha_catalog.py [筛选…] [--merge] [--limit N]  列出
  筛选：--name 角色名子串  --element 1-7  --class 1-6  --kind single_up|multi_up|no_up|six  --from 组号  --to 组号
        --status full,partial,weak,none,unverifiable   --hide-extra（去掉同一 UP 组合里比 wiki 期数多出来的组）
  核对状态：full 全部 UP 在 wiki 同一期 / partial / weak / event 只在 wiki「イベント」栏 / none 总表里没有 / wide UP ≥ 5 个不下结论 / unverifiable 整池等权重不下结论
  --merge  UP 组合相同的合并，只列组号最大的（merged 栏是被合并掉的）
"""
import argparse
import collections
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from server.data import Design                                    # noqa: E402
from server.services import gacha_catalog as C                   # noqa: E402

WIKI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "gacha_wiki.json")
ELEMENTS = {0: "-", 1: "地", 2: "水", 3: "火", 4: "风", 5: "时", 6: "空", 7: "幻"}


def load(design=None):
    design = design or Design()
    rows = []
    if os.path.exists(WIKI):
        with open(WIKI, encoding="utf-8") as f:
            rows = json.load(f)
    return C.build(design, rows)


def main():
    ap = argparse.ArgumentParser(description="历史卡池目录")
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--name")
    ap.add_argument("--element", type=int, choices=range(1, 8))
    ap.add_argument("--class", dest="klass", type=int, choices=range(1, 7))
    ap.add_argument("--kind", choices=("single_up", "multi_up", "no_up", "six"))
    ap.add_argument("--from", dest="id_min", type=int)
    ap.add_argument("--to", dest="id_max", type=int)
    ap.add_argument("--status", help="逗号分隔：%s" % ",".join(C.STATUS_ORDER))
    ap.add_argument("--hide-extra", action="store_true")
    ap.add_argument("--merge", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    if a.status and set(a.status.split(",")) - set(C.STATUS_ORDER):
        ap.error("--status 只能是：%s" % ",".join(C.STATUS_ORDER))
    items = load()
    if a.summary:
        print("组 %d；%s" % (len(items), "，".join("%s %d" % (s, n) for s, n in sorted(collections.Counter(i["status"] for i in items).items(),
                                                                                   key=lambda x: C.STATUS_ORDER.index(x[0])))))
        print("kind：%s" % dict(collections.Counter(i["kind"] for i in items)))
        print("有日期 %d、多出来的 %d；合并后 %d" % (sum(1 for i in items if i["date"]), sum(1 for i in items if i["extra"]), len(C.dedupe(items))))
        return
    if a.merge:
        items = C.dedupe(items)
    items = C.filter_items(items, a.name, a.element, a.klass, a.kind, a.id_min, a.id_max, a.status, a.hide_extra)
    for it in items[:a.limit or None]:
        print("%d  %s  %s%s  %s  %s  UP %s%s" % (it["id"], it["date"] or "----------", ELEMENTS[it["element"]], it["klass"] or "-", it["kind"], it["status"],
                                                "、".join(it["up_names"]) or "（整池 %d 人）" % it["size"], "  合并 %s" % it["merged"] if it["merged"] else ""))
    print("共 %d 个" % len(items))


if __name__ == "__main__":
    main()
