"""训练活动的历史关卡：把客户端设计表里「日期窗已经结束」的关卡改成靠原版的 hidden 开关显示，这样服务器才能让选中的那一期重新出现。

为什么要改：客户端 TrainingEventUtil.IsStageBrowsable 按 _dateStart / _dateEnd 判断关卡显示不显示，日期窗是 2019 – 2023 年的关卡现在永远不显示，
服务器没法让它们出现。原版另有一个开关：_closeType 为 1 的关卡，只有服务器的 hidden 字典（Sync 全量发、Activate 22 / Inactivate 23 增删）里有这一关、
并且 设备的现在 > hidden 里的值 + _closeParam × 60 才显示（反汇编 IsStageBrowsable：现在 ≤ 这个时刻就判不显示，所以 hidden 给一个过去的时刻、_closeParam 给 0）。现在表里这一列全是 0，没人用。
改法（training_event_JAPAN，客户端把它叠在基础表上读，4273 行都在里面）：日期窗在 HISTORIC_BEFORE（2030 年，和服务器 services/training_event 的同名常量一致）
之前结束的行，清空 _dateStart / _dateEnd，_closeType 改 1，_closeParam 改成 0；_weekday 等别的列不动。
活动列表（「選擇活動」）里的「{0}~{1}期間限定」（文本 100060018）也去掉日期：日期窗清空后客户端会显示成 01/01~01/01。
开不开由服务器的排期决定（services/training_event.open_rows：大乱闘当周、管理页选中的活动）。
**服务器读的 data/design/training_event_JAPAN.json 必须是没改过的**（服务器要靠原来的日期窗认出历史关卡和各关的开放顺序）：本脚本只输出设计包，不输出 JSON；
别用改过的包重新导出覆盖 data/design。重复运行结果一样（已改过的行没有日期窗了，不会再被碰）。
用法：python tools/jp_mobile/design/training_event_open.py --bundles <设备上的 design_bin_2_*.unity3d 所在目录> --out <输出目录>
  输出的包放进设备 files/design/ 同名替换，或放补丁服的覆盖目录 data/overlay/design/。
"""
import argparse
import glob
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
TABLE = "training_event_JAPAN"
HISTORIC_BEFORE = "203001010000"
OPEN_MINUTES = 0
TEXTS, PERIOD_TEXT, PERIOD = ("text", "text_jp", "text_zh"), 100060018, "{0}~{1}"


def _sibling(name):
    import importlib.util
    spec = importlib.util.spec_from_file_location("training_event_open_" + name, os.path.join(HERE, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def convert(rows):
    """改行（原地），返回改了几行。"""
    n = 0
    for r in rows:
        if r["_dateEnd"] and r["_dateEnd"] < HISTORIC_BEFORE:
            r.update(_dateStart="", _dateEnd="", _closeType=1, _closeParam=OPEN_MINUTES)
            n += 1
    return n


def undate(rows):
    """活动期限那条文本去掉日期（原地），返回改了几行。"""
    n = 0
    for r in rows:
        if r["_id"] == PERIOD_TEXT and PERIOD in r["_text"]:
            r["_text"] = r["_text"].replace(PERIOD, "")
            n += 1
    return n


def build(bundle_dir, out_dir):
    export, pack = _sibling("export"), _sibling("pack")
    import UnityPy
    found = sorted(glob.glob(os.path.join(bundle_dir, "design_bin_*.unity3d")))
    with open(os.path.join(HERE, "schema.json"), encoding="utf-8") as f:
        schema = json.load(f)
    for path in found:
        raw = {}
        for o in UnityPy.load(path).objects:
            if o.type.name == "TextAsset" and (a := o.read()).m_Name in (TABLE, *TEXTS):
                raw[a.m_Name] = a.m_Script.encode("utf-8", "surrogateescape") if isinstance(a.m_Script, str) else bytes(a.m_Script)
        if TABLE in raw:                                  # 文本表和它在同一个包里
            tables = {name: export.read_table(raw[name], schema[name]) for name in (TABLE, *TEXTS)}
            n, texts = convert(tables[TABLE]), sum(undate(tables[name]) for name in TEXTS)
            os.makedirs(out_dir, exist_ok=True)
            pack.patch_bundle(path, os.path.join(out_dir, os.path.basename(path)), tables)
            return n, texts
    raise FileNotFoundError("%s 里没有 %s" % (bundle_dir, TABLE))


def main():
    ap = argparse.ArgumentParser(description="训练活动历史关卡改成 hidden 开关")
    ap.add_argument("--bundles", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    print("改了 %d 关、%d 条文本 → %s" % (*build(a.bundles, a.out), a.out))


if __name__ == "__main__":
    main()
