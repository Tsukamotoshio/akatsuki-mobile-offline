"""生成 floor_interacts.json：楼层里所有交互物（怪/压力板/门/宝箱）的 uid 表。

游戏服务器（game_server）跑在 `uv run python` 下，没有 UnityPy，
所以要用这个脚本（`uv run --with UnityPy python`）把楼层 JSON 里的交互物
预先抽出来：

    {floorName: {"<uid>": {"kind":k, "mob":mobGroupId, "launch":LaunchId,
                           "trigger":TriggerId, "model":"obj019_01"}}}

用途（服务端逻辑）：
    * kind=4 压力板（绿色地板）：uid -> LaunchId 是**剧情事件 id**，
      玩家踩上去（dungeon S_INTERACT kind=4）时服务器按 LaunchId 走剧情。
    * kind=1 怪：uid -> MobId(=mob_group id)。
    * kind=7 关底交互球、kind=5 门等留给排查用。

所有字段都是设计数据里的原值，不做解读。

用法：
    uv run --with UnityPy python build_floor_interacts.py
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "webroot", "data")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "floor_interacts.json")


def _all_floors():
    """全部 section 用到的楼层（section_floors.json + explore_runs.json）
    + 旧兜底族（FLOORS_BY_SECTION）。

    ⚠️ 2026-10-15：普通探索地（5001-5069）的池/BOSS 楼层此前未并入 →
    build_floor_interacts 生成的表只含 50001_00001 一张池图，进本抽到其它
    变体时所有采集点/门"floor_interacts 缺数据"全部交互不了（用户实报
    "东柏斯街道采集点/门交互不了"）。并入 explore_runs 的全部 pool+boss
    楼层（与 build_floor_mobs 同日做法）。"""
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "section_floors.json")
    out = set(["60001_00000",
               "37005_00001", "37005_00002", "37005_00003", "37005_00004",
               "37005_00005", "37006_00000",
               "37505_00001", "37505_00002", "37505_00003", "37505_00004",
               "37505_00005", "37506_00000"])
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        for v in data.values():
            out.update(v)
    except (OSError, ValueError):
        pass
    pe = os.path.join(os.path.dirname(os.path.abspath(__file__)), "explore_runs.json")
    try:
        with open(pe, encoding="utf-8") as f:
            for e in json.load(f).values():
                for pl in (e.get("pools") or []):     # ③⁶⁰ 多层：每层一个池
                    out.update(pl)
                out.update(e.get("pool") or [])        # 旧格式兼容
                if e.get("boss"):
                    out.add(e["boss"])
    except (OSError, ValueError):
        pass
    return sorted(out)


FLOORS = _all_floors()


def load_json(floor):
    # ③⁷⁷j：叠加目录优先（webroot_fix > webroot_cn > webroot 原版）——
    # shopfix 系列补丁改过的楼层（如七曜池：ModuleList/破坏箱改造）在
    # 本表中要与客户端实际下发的一致。
    import UnityPy
    for root in (os.path.join(ROOT, "webroot_fix"),
                 os.path.join(ROOT, "webroot_cn"),
                 os.path.join(ROOT, "webroot")):
        p = os.path.join(root, "data",
                         "data_dungeon_floor_json_%s.unity3d" % floor)
        if not os.path.exists(p):
            continue
        env = UnityPy.load(p)
        for o in env.objects:
            if o.type.name == "TextAsset":
                try:
                    d = o.read_typetree()
                    return d.get("m_Script")
                except Exception:
                    pass
        return None
    return None


def walk(node, out):
    if isinstance(node, dict):
        if "Kind" in node and "Uid" in node:
            out.append(node)
        for v in node.values():
            walk(v, out)
    elif isinstance(node, list):
        for v in node:
            walk(v, out)


# ③⁷⁷j：七曜回廊水晶在客户端是 shopfix 改出来的 kind12 破坏箱
# （tools/shopfix/build_sepith_floor_item.py 改 webroot_fix 叠加）。
# 干净检出 / CI 没有叠加目录时，原始楼层仍是 kind3 采掘 —— 这里按同一
# 规则在内存里转换一次，保证 build_all --assets 生成的数据与实机一致。
SEPITH_FLOOR_FAMS = (32009, 32011, 32013, 32015, 32017, 32019, 32021)
SEPITH_BREAKBOX_ID = 5087
SEPITH_SALVAGE_RE = r"220(?:09|1\d|2[0-2])"


def _apply_sepith_breakbox(text, floor):
    m = re.match(r"(\d+)_\d+$", floor)
    if not m or int(m.group(1)) not in SEPITH_FLOOR_FAMS:
        return text
    if '"BreakBoxId":%d' % SEPITH_BREAKBOX_ID in text:
        return text
    n_sal = len(re.findall(r'"SalvageId":' + SEPITH_SALVAGE_RE, text))
    n_k3 = len(re.findall(r'"Kind":3\b', text))
    n_md = len(re.findall(r'"ModelName":"obj005_01"', text))
    if not (n_sal == n_k3 == n_md == 20):
        print("!! %s 七曜水晶计数不符 sal=%d kind3=%d model=%d（跳过转换）"
              % (floor, n_sal, n_k3, n_md))
        return text
    text = re.sub(r'"SalvageId":(' + SEPITH_SALVAGE_RE + r')',
                  r'"BreakBoxId":%d,"SalvageId":\1' % SEPITH_BREAKBOX_ID,
                  text)
    text = re.sub(r'"Kind":3\b', '"Kind":12', text)
    text = re.sub(r'"ModelName":"obj005_01"', '"ModelName":"empty"', text)
    print("   七曜水晶 fallback：%s kind3 -> kind12/5087" % floor)
    return text


def main():
    result = {}
    for floor in FLOORS:
        s = load_json(floor)
        if s is None:
            print("!! %s 不存在" % floor)
            continue
        s = _apply_sepith_breakbox(s, floor)
        objs = []
        walk(json.loads(s), objs)
        entry = {}
        for ob in objs:
            uid = int(ob.get("Uid") or 0)
            if not uid:
                continue
            rec = {"kind": int(ob.get("Kind") or 0)}
            if ob.get("MobId"):
                rec["mob"] = int(ob["MobId"])
            if ob.get("LaunchId"):
                rec["launch"] = int(ob["LaunchId"])
            if ob.get("TriggerId"):
                rec["trigger"] = int(ob["TriggerId"])
            # 奖励类交互物的"奖励组 id"（rewards.py 按 id 查 itemdrop/giftbox）：
            if ob.get("SalvageId"):
                rec["salvage"] = int(ob["SalvageId"])   # kind=3 采掘/岩石
            if ob.get("BreakBoxId"):
                rec["box"] = int(ob["BreakBoxId"])      # kind=12 破坏箱
            model = ob.get("ModelName")
            if model and model != "empty":
                rec["model"] = model
            entry[str(uid)] = rec
        result[floor] = entry
        k4 = sum(1 for r in entry.values() if r["kind"] == 4)
        k1 = sum(1 for r in entry.values() if r["kind"] == 1)
        print("%s: 交互物 %d（怪 %d / 压力板 %d）" % (floor, len(entry), k1, k4))

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    print("写出", OUT)


if __name__ == "__main__":
    main()
