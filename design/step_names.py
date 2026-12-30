"""街区里剧情入口的名字带上进度：「遊擊士資質考試 4/8」。

原版入口写的是任务名，一个任务走几步就连着出现几个一模一样的入口，看不出推进了没有。
光点（district_event）一步一行，这里给每一行起一个「任务名 第几步/共几步」的名字；只有一步的还是任务名。
共几步把世界地图上的剧情点（world_event）（要点的）也算进去，它们自己的名字不改。
客户端原来只在光点不分步时才用光点自己的名字，patch_apk.py 改成一律用它。**设计包和 APK 补丁要一起装**：只装补丁会显示成地名。
用法：python tools/jp_mobile/design/step_names.py --bundles <design_bin_*.unity3d 所在目录> --out <输出目录>
  两个目录可以相同。要在别的改文本、改任务的步骤之后跑；重复运行结果一样。
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from design import pack  # noqa: E402

SPOTS = ("district_event", "district_event_JAPAN")
WORLD = ("world_event",)
QUESTS = ("quest", "quest_JAPAN")                  # 日服表同号的行盖住基础表的
TEXTS = ("text", "text_jp", "text_zh")
FIRST = 900000000                                  # 新加的文本从这个编号起


def staged(row):
    return row["_step_npc_enabled"] != row["_step_npc_closed"]


def convert(spots, spots_japan, world, quests, quests_japan, *texts):
    """改光点的行、往每张文本表里补名字（原地），返回起了几个名字。"""
    names = {r["_id"]: r["_name"] for r in (*quests, *quests_japan)}
    merged = {r["_id"]: r for r in (*spots, *spots_japan)}
    steps = {}
    for row in merged.values():
        if staged(row):
            steps.setdefault(row["_quest_id"], set()).add(row["_step_npc_enabled"])
    for row in world:
        if row["_actionTime"] == 1 and row["_questID"] in steps:     # 要点的；2 是进城自己演的
            steps[row["_questID"]].add(row["_stepNpcEnabled"])
    ids = {}
    for quest in sorted(steps):
        for n, step in enumerate(sorted(steps[quest]), 1):
            ids[quest, step] = (FIRST + len(ids), names.get(quest), " %d/%d" % (n, len(steps[quest])) if len(steps[quest]) > 1 else "")
    for row in (*spots, *spots_japan):
        if staged(row) and ids[row["_quest_id"], row["_step_npc_enabled"]][1]:
            row["_npc_name_id"] = ids[row["_quest_id"], row["_step_npc_enabled"]][0]
    for table in texts:
        table[:] = [r for r in table if not FIRST <= r["_id"] < FIRST + 1000000]
        known = {r["_id"]: r["_text"] for r in table}
        table += [{"_id": i, "_text": known[name] + tail} for i, name, tail in ids.values() if known.get(name)]
    return len(ids)


def main():
    ap = argparse.ArgumentParser(description="剧情入口的名字带上进度")
    ap.add_argument("--bundles", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    print("起了 %d 个名字 → %s" % (pack.edit_tables(a.bundles, a.out, (*SPOTS, *WORLD, *QUESTS, *TEXTS), convert), a.out))


if __name__ == "__main__":
    main()
