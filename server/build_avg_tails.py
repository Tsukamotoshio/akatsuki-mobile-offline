# -*- coding: utf-8 -*-
"""扫描 data_avg_data_*.unity3d → avg_tails.json（AVG id → 内嵌 triggerID）。

为什么需要：AVG 数据本身不带"我是哪个任务的第几步"的索引；只有播完后要
发回的 `triggerID`。而 trigger 表里 `_aAvgId` 是"怎么播这个 AVG"的入口。
两者一拼，才能自动还原"第 n 步完成 → 播哪个 AVG → 尾触发器推进"的链
（quest 304 步4-10 就是这样找出来的）。供 quests.scene_trigger_for_step
的自动兜底和 audit_main_quests.py 使用。
"""
import glob
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import UnityPy     # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FILES = sorted(glob.glob(os.path.join(ROOT, "webroot", "data",
                                      "data_avg_data_*.unity3d")))


def main():
    out = {}
    graph = {}
    for p in FILES:
        try:
            env = UnityPy.load(p)
        except Exception as e:
            print("! load fail", os.path.basename(p), e)
            continue
        for o in env.objects:
            if o.type.name != "MonoBehaviour":
                continue
            try:
                d = o.read_typetree()
            except Exception:
                continue
            nm = str(d.get("m_Name") or "")
            if not nm.isdigit():
                continue
            tid = int(d.get("triggerID") or 0)
            if tid:
                out[nm] = tid
            ending = d.get("ending") or {}
            opts = []
            for opt in (ending.get("options") or []):
                a = int((opt or {}).get("avgID") or 0)
                if a:
                    opts.append(a)
            chars = set()
            for fr in (d.get("dialogueFrames") or []):
                ch = int(((fr or {}).get("character") or {}).get("charID") or 0)
                if ch:
                    chars.add(ch)
            graph[nm] = {"tail": tid, "options": opts,
                         "chars": sorted(chars)}
    path = os.path.join(HERE, "avg_tails.json")
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, sort_keys=True)
    path2 = os.path.join(HERE, "avg_graph.json")
    with io.open(path2, "w", encoding="utf-8", newline="\n") as f:
        json.dump(graph, f, ensure_ascii=False, indent=1, sort_keys=True)
    print("avg_tails:", len(out), "->", os.path.basename(path))
    print("avg_graph:", len(graph), "->", os.path.basename(path2))


if __name__ == "__main__":
    main()
