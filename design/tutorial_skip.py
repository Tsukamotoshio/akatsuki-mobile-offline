"""挡住操作的教学引导都能按右下角的「Skip」。

客户端只给设计包里 TutorialSkipQuestIds 的 NEEDSKIPQID 一节列着的教学显示这个按钮（一行一组，按一次整组完成），原版没列的（第一次招募 9004、起名字 9009 等）没走完就出不去。
这里把 rules/tutorials.json 里会开、名单里没有的各补一行，原来的分组不动；按下以后由服务器完成（services/story.skip_tutorials）。
只提示一下就自己收起的（规则里写了 show）不给按钮：提示挂在主界面上，进了别的画面看不到它，按钮却还在。
文件是文本，存的时候每个字节取反、整个倒过来。
用法：python design/tutorial_skip.py --bundles <design_bin_*.unity3d 所在目录> --out <输出目录>
  两个目录可以相同；重复运行结果一样。
"""
import argparse
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from design import pack  # noqa: E402

NAME, SECTION, END = "TutorialSkipQuestIds", "NEEDSKIPQID", "END"


def code(data):
    """编码和解码是同一个操作。"""
    return bytes(255 - b for b in data)[::-1]


def convert(text, rules):
    """给还没有按钮的各补一行，去掉只是提示的，返回 (新文本, 补的, 去掉的)。"""
    hints = {int(q) for q, rule in rules.items() if "show" in rule}
    opened = {int(q) for q, rule in rules.items() if rule.get("until") not in rule["after"]}          # 一轮到就算做完的不会开
    lines = text.splitlines()
    start = lines.index(SECTION) + 1
    end = lines.index(END, start)
    groups = [[int(q) for q in line.split(",")] for line in lines[start:end] if line.strip()]
    kept = [left for group in groups if (left := [q for q in group if q not in hints])]
    listed = {q for group in groups for q in group}
    added = sorted(opened - hints - listed)
    section = [",".join(map(str, group)) for group in kept + [[q] for q in added]]
    return "\r\n".join(lines[:start] + section + lines[end:]) + "\r\n", added, sorted(listed & hints)


def main():
    import UnityPy
    ap = argparse.ArgumentParser(description="教学引导都能跳过")
    ap.add_argument("--bundles", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    with open(os.path.join(HERE, "rules", "tutorials.json"), encoding="utf-8") as f:
        rules = json.load(f)["tutorials"]
    for path in sorted(glob.glob(os.path.join(a.bundles, "design_bin_*.unity3d"))):
        raw = next((pack.script(o.read()) for o in UnityPy.load(path).objects if o.type.name == "TextAsset" and o.read().m_Name == NAME), None)
        if raw is None:
            continue
        text, added, dropped = convert(code(raw).decode("utf-8"), rules)
        pack.replace_bundle(path, os.path.join(a.out, os.path.basename(path)), {NAME: code(text.encode("utf-8"))})
        print("补了 %s，去掉 %s → %s" % (added, dropped, a.out))
        return
    raise SystemExit("%s 里没有 %s" % (a.bundles, NAME))


if __name__ == "__main__":
    main()
