"""街区里看不到的剧情光点：客户端设计表 district_event 有几行把光点放在了城市地图上没有的地点，进了城找不到，只能从世界地图进。
改成同一座城里真有的地点（_npc_id），别的列不动。

- 171004（任务 710 第 4 步「アーデント・新市街」）：9114 是モンレイン市的地点。剧情开头在アーデント空港 → 4126，空港和新市街的光点都用它。
- 180106（任务 801 第 6 步「地下水道」）：4137 地图上没有 → 4125，另外两处「地下水道」用的就是它。
- 186703（任务 867 第 3 步「街道」，デナイ村）：8114 地图上没有 → 8101，同村支线 760 的「デナイの森」也用它。
- 其余几行属于 PC 版才有的主线结局（pc_story.py；不加那些任务时这几行用不到，改了也没有影响）：
  198102、198302、198402、192203 エイヤ「ゲート」11101 → 11116（同村外围的「農地」，922、982 也用它）；
  192302、192402 モンレイン「廃坑」9117 → 9114（市街区，这座城的两份地图上都有）；192502「アーデント・新市街」4130 → 4127，同名的别的行都用它。

地点有没有，看 OBB 的 exploration_data 包里城市地图预制件的 location<编号>。
用法：python tools/jp_mobile/design/event_spots.py --bundles <design_bin_1_*.unity3d 所在目录> --out <输出目录>
  两个目录可以相同。输出放进补丁服的覆盖目录 data/overlay/design/，要在补繁中文本、封面这些改同一个包的步骤之后跑；重复运行结果一样。
"""
import argparse
import gc
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from design import export, pack  # noqa: E402

TABLE = "district_event"
SPOTS = {171004: (9114, 4126), 180106: (4137, 4125), 186703: (8114, 8101),         # 行 → (原来的地点, 改成的地点)
         198102: (11101, 11116), 198302: (11101, 11116), 198402: (11101, 11116), 192203: (11101, 11116), 192302: (9117, 9114), 192402: (9117, 9114), 192502: (4130, 4127)}


def convert(rows):
    """改行（原地），返回改了几行。原来的地点对不上就停：表换过版本，要重新核对。"""
    found = {r["_id"]: r for r in rows if r["_id"] in SPOTS}
    changed = 0
    for spot, (old, new) in SPOTS.items():
        row = found.get(spot)
        if not row or row["_npc_id"] not in (old, new):
            raise SystemExit("%s 的 %d 和预期不符：%s" % (TABLE, spot, row and row["_npc_id"]))
        changed += row["_npc_id"] != new
        row["_npc_id"] = new
    return changed


def build(bundle_dir, out_dir):
    import UnityPy
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.json"), encoding="utf-8") as f:
        schema = json.load(f)
    for path in sorted(glob.glob(os.path.join(bundle_dir, "design_bin_*.unity3d"))):
        for o in UnityPy.load(path).objects:
            if o.type.name == "TextAsset" and o.read().m_Name == TABLE:
                script = o.read().m_Script
                raw = script.encode("utf-8", "surrogateescape") if isinstance(script, str) else bytes(script)
                rows = export.read_table(raw, schema[TABLE])
                changed = convert(rows)
                os.makedirs(out_dir, exist_ok=True)
                out = os.path.join(out_dir, os.path.basename(path))
                pack.patch_bundle(path, out + ".new", {TABLE: rows})
                del o
                gc.collect()                       # UnityPy 还开着源文件，输入输出是同一目录时 Windows 换不了
                os.replace(out + ".new", out)
                return changed
    raise FileNotFoundError("%s 里没有 %s" % (bundle_dir, TABLE))


def main():
    ap = argparse.ArgumentParser(description="修正看不到的剧情光点")
    ap.add_argument("--bundles", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    print("改了 %d 行 → %s" % (build(a.bundles, a.out), a.out))


if __name__ == "__main__":
    main()
