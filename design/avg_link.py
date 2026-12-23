"""剧情包 → data/design/avg_link.json：每段剧情播完、选了选项以后接什么。服务器靠它从表里反查「这一步的剧情从哪个触发器开始」
（services/story_link.py）。只取编号，不导出台词。

每行：_id 剧情号；_trigger 播完客户端发的触发器（AvgPlayData.triggerID，0 没有）；
_optionAvgs / _optionTriggers 各选项接着播的剧情、发的触发器（Ending.options 的 avgID / eventID，0 没有）。
同一个剧情包下载缓存里有就用缓存的（比 OBB 新），没有就用 OBB 里的。

用法：python tools/jp_mobile/design/avg_link.py --obb <手游 OBB> [--cache <下载缓存目录>] [--out 输出目录]
需要 UnityPy==1.25.4：只在导出时用。
"""
import argparse
import glob
import json
import os
import re
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUT = os.path.join(os.path.dirname(HERE), "data", "design")
NAME = re.compile(r"data_avg_data_(\d+)_(\d+)\.unity3d$")


def bundles(obb, cache):
    """{包号: 内容}。"""
    out = {}
    with zipfile.ZipFile(obb) as z:
        for name in z.namelist():
            m = NAME.search(name)
            if m:
                out[int(m[1])] = (int(m[2]), z.read(name))
    for path in glob.glob(os.path.join(cache, "data", "data_avg_data_*.unity3d")) if cache else ():
        m = NAME.search(path)
        if m and int(m[2]) > out.get(int(m[1]), (0,))[0]:
            with open(path, "rb") as f:
                out[int(m[1])] = (int(m[2]), f.read())
    return {n: raw for n, (_, raw) in sorted(out.items())}


def rows(raw):
    import UnityPy
    for obj in UnityPy.load(raw).objects:
        if obj.type.name != "MonoBehaviour":
            continue
        d = obj.read_typetree()
        if not d["m_Name"].isdigit():
            continue
        options = d["ending"]["options"]
        yield {"_id": int(d["m_Name"]), "_trigger": d["triggerID"],
               "_optionAvgs": [o["avgID"] for o in options], "_optionTriggers": [o["eventID"] for o in options]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--obb", required=True)
    ap.add_argument("--cache")
    ap.add_argument("--out", default=DEFAULT_OUT)
    args = ap.parse_args()
    found = {r["_id"]: r for raw in bundles(args.obb, args.cache).values() for r in rows(raw)}
    path = os.path.join(args.out, "avg_link.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump([found[k] for k in sorted(found)], f, separators=(",", ":"))
    print("%d 段剧情，写入 %s" % (len(found), path))


if __name__ == "__main__":
    main()
