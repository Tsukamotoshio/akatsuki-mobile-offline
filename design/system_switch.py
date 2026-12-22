"""功能开关：给客户端的 system_switcher 表补上最终版里被关掉的功能。

客户端按 _name 查这张表，查不到的功能就不显示入口。「OfflineReward」（放置ボーナス：主界面按钮 PanelMenuBtn.btnOfflineReward 和进城时的面板）在日服最终版的表里没有，
文本、礼盒、协议都还在，补一行就开。重复运行结果一样。
用法：python tools/jp_mobile/design/system_switch.py --bundles <design_bin_*.unity3d 所在目录> --out <输出目录>
  输出的包放进设备 files/design/ 同名替换，或放补丁服的覆盖目录 data/overlay/design/。别的补丁改同一个包时，--bundles 给已经打过那些补丁的目录。
"""
import argparse
import glob
import importlib.util
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
TABLE = "system_switcher_JAPAN"
SWITCHES = ("OfflineReward",)


def _sibling(name):
    spec = importlib.util.spec_from_file_location("system_switch_" + name, os.path.join(HERE, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def convert(rows):
    """补缺的行（原地），返回补了哪些。"""
    have = {r["_name"] for r in rows}
    added = [name for name in SWITCHES if name not in have]
    for name in added:
        rows.append({"_name": name, "_params": ["", ""], "_id": max(r["_id"] for r in rows) + 1})
    return added


def build(bundle_dir, out_dir):
    export, pack = _sibling("export"), _sibling("pack")
    import UnityPy
    with open(os.path.join(HERE, "schema.json"), encoding="utf-8") as f:
        fields = json.load(f)[TABLE]
    for path in sorted(glob.glob(os.path.join(bundle_dir, "design_bin_*.unity3d"))):
        for o in UnityPy.load(path).objects:
            if o.type.name == "TextAsset" and o.read().m_Name == TABLE:
                script = o.read().m_Script
                rows = export.read_table(script.encode("utf-8", "surrogateescape") if isinstance(script, str) else bytes(script), fields)
                added = convert(rows)
                os.makedirs(out_dir, exist_ok=True)
                out = os.path.join(out_dir, os.path.basename(path))
                pack.patch_bundle(path, out, {TABLE: rows})
                return added, out
    raise FileNotFoundError("%s 里没有 %s" % (bundle_dir, TABLE))


def main():
    ap = argparse.ArgumentParser(description="补上被关掉的功能开关")
    ap.add_argument("--bundles", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    print("补了 %s → %s" % build(a.bundles, a.out))


if __name__ == "__main__":
    main()
