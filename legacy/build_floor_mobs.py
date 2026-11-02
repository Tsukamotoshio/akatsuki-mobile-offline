"""离线生成「副本楼层 uid -> 战斗怪」映射表：servers/floor_mobs.json。

为什么需要这张表：
    副本战斗（完整战斗）里出场的怪由服务器在 StartBattle 里指定
    （BattleInput.mob_ids 查 role 表 -> role_model_info -> 战斗模型）。
    而地图上每只怪是谁，只写在**楼层 JSON**（data_dungeon_floor_json_*）里：
        Interact { MobId: 3661, Uid: 101000297, MinLevel: -1, MaxLevel: 0 }
    MobId 是 **mob_group 表**的行，里面只有皮肤/动作/AI 参数，没有战斗 role。
    mob_group.Skin（如 oc000_01）就是战斗模型名 —— 顺着它去
    role_model_info 里找 _battleModel 相同前缀的 role，就是该怪的战斗角色。

等级：MaxLevel 0/1/2 -> lv 1/2/3。oc000 系 role 的数值是阶梯
    （hp = 100*lv, spd = 10*lv），按 lv 取对应的那个（51/52/53...）。

输出（dungeon.py 直接 json.load，不依赖 UnityPy）：
    {
      "36505_00001": {
        "101000297": {"group": 3661, "skin": "oc000_01",
                      "role": 51, "lv": 1, "spd": 10.0, "hp": 100.0}
      }, ...
    }

用法： uv run --with UnityPy python build_floor_mobs.py
"""
import json
import os
import sys
import UnityPy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import peek_quest as P

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _all_floors():
    """全部 section 用到的楼层（section_floors.json + explore_runs.json）
    + 旧兜底族（FLOORS_BY_SECTION）。

    ⚠️ 2026-10-14 下午⑲：普通探索地改用 [池抽 1 张 → BOSS] 二层链
    （explore_runs.json），必须把它用的池/BOSS 楼层也收进来——否则那些
    楼层没有怪表，进本后战斗出默认测试怪（用户一眼就看出来）。"""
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
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "floor_mobs.json")

# 2005X 链（section 51 考试层）的 MobId（1012/1013/1014）在我们这份旧设计里没有
# mob_group 行（终版才有）。兜底：用该楼层 ModuleList 预载的 art/character 模型名
# （= 该怪的战斗模型）去 role 表找同族 role（2026-10-10）。
MOB_SKIN_FALLBACK = {
    "20051_00000": {"1012": "nm001_05"},
    "20052_00000": {"1013": "nm003_07"},
    "20053_00000": {"1014": "bm002_01"},
}


def load_floor_json(name):
    p = os.path.join(ROOT, "webroot", "data",
                     "data_dungeon_floor_json_%s.unity3d" % name)
    env = UnityPy.load(p)
    for obj in env.objects:
        if obj.type.name != "TextAsset":
            continue
        d = obj.read()
        raw = d.m_Script
        if isinstance(raw, str):
            raw = raw.encode("utf-8", "surrogateescape")
        return json.loads(raw.decode("utf-8"))
    return None


def walk_interacts(floor_json):
    """遍历 Buildings.*.RoomData.GridDatas.*.Interact，产出 (uid, interact)。"""
    for b in (floor_json.get("Buildings") or {}).values():
        grids = ((b.get("RoomData") or {}).get("GridDatas")) or {}
        for cell in grids.values():
            it = cell.get("Interact")
            if it and it.get("Kind") == 1:      # InteractiveKind.Mob
                yield it.get("Uid"), it


def pick_role(skin, lv, role_rows, oc_models):
    """模型 == skin 的 role 里，hp=100*lv 的那个（数值阶梯）。

    oc000 系里 hp 是 100 的整数倍、且 hp/spd/str/def = 100l/10l/... 同阶梯，
    直接按 hp 匹配；匹配不到就退回"该模型 hp 最小的 role"。
    """
    cands = [r for r in role_rows
             if r.get("_modelInfo") in oc_models.get(skin, set())]
    if not cands:
        # 兜底：同族前缀（旧设计缺行、只有楼层预载模型名时用）
        fam = skin.rsplit("_", 1)[0] if "_" in skin else skin
        mids = set()
        for k, v in oc_models.items():
            if k.startswith(fam):
                mids |= v
        cands = [r for r in role_rows if r.get("_modelInfo") in mids]
    if not cands:
        return None
    # 2026-10-11：同皮肤往往有多个 role（标准怪 100xxx/101xxx/102xxx 三档 +
    # 900xxx 特殊事件用 + 10xxx 早期编号）。探索地层要的是**标准怪系里最小的
    # id**（基础档，如 オノクジャク 100108 / ヒツジン 100107），否则会挑到
    # 900xxx（数值/演出口味不对）。优先 100100-103000 已核实的怪块。
    for lo, hi in ((100100, 103000), (100000, 100100), (120000, 140000)):
        std = [r for r in cands if lo <= int(r.get("_id") or 0) < hi]
        if std:
            return min(std, key=lambda r: int(r["_id"]))
    target = 100.0 * lv
    for r in cands:
        if float(r.get("_hp") or 0) == target:
            return r
    return min(cands, key=lambda r: float(r.get("_hp") or 0))


def main():
    _, mrows = P.table("mob_group")
    _, mis = P.table("role_model_info")
    _, roles = P.table("role")
    role_rows = list(roles.values())

    # battleModel 前缀 -> model_info id 集合
    skin_models = {}
    for mid, row in mis.items():
        bm = (row.get("_battleModel") or "").split("/")[0]
        if bm:
            skin_models.setdefault(bm, set()).add(mid)

    out = {}
    for name in FLOORS:
        fj = load_floor_json(name)
        if fj is None:
            print("!! 读不到楼层", name)
            continue
        floor_map = {}
        fb = MOB_SKIN_FALLBACK.get(name) or {}
        for uid, it in walk_interacts(fj):
            gid = it.get("MobId")
            grow = mrows.get(gid) or {}
            skin = grow.get("_skin") or ""
            if not skin and str(gid) in fb:
                skin = fb[str(gid)]        # 旧设计缺 mob_group 行 → 楼层预载模型兜底
            lv = int(it.get("MaxLevel") or 0) + 1
            role = pick_role(skin, lv, role_rows, skin_models)
            # 2026-10-31：計略の森 BOSS 层（mob_group 20001-20012）——
            # 楼层 JSON 的 art/character 预载（quest_floor_map.chars）是
            # nm004_05/nm006_05/nm007_05，对应 role 200001-200012（HP 1.1 万）。
            # mob_group._skin 却是 nm001_05，按皮肤会错配成普通怪 100128 →
            # 客户端模型没预载，BOSS 不显示、封门不开。
            if 20001 <= int(gid or 0) <= 20012:
                _brid = 200000 + (int(gid) % 10)
                _br = next((r for r in role_rows
                            if int(r.get("_id") or 0) == _brid), None)
                if _br is not None:
                    role = _br
                    _bmi = mis.get(_br.get("_modelInfo")) or {}
                    skin = (_bmi.get("_battleModel") or skin).split("/")[0]
            if role is None:
                print("!! %s uid=%s group=%s skin=%s 找不到 role"
                      % (name, uid, gid, skin))
                continue
            floor_map[str(uid)] = {
                "group": gid,
                "skin": skin,
                "role": role.get("_id"),
                "lv": lv,
                "spd": float(role.get("_spd") or 10.0),
                "hp": float(role.get("_hp") or 100.0),
                # 普通攻击技能 id。**必须按 role 取**：战斗里播放时客户端会去
                # 找该技能的动作资源（如 9001 -> nm001_atk）。用错别的系的技能，
                # 动作资源没预载 -> "dosen't preload" -> 演出卡死（实测过）。
                "atk": int(role.get("_commonAtk") or 0),
                # mob_group._mobClass：0=杂怪，2=Boss（3664 猟兵那只）。
                # quest102 剧情用它判"打倒猟兵"。
                "cls": int(grow.get("_mobClass") or 0),
            }
        out[name] = floor_map
        print("%s: %d 只怪" % (name, len(floor_map)))
        for uid, m in sorted(floor_map.items()):
            print("   uid=%s group=%s skin=%s -> role %s lv %s (spd %s hp %s)"
                  % (uid, m["group"], m["skin"], m["role"], m["lv"],
                     m["spd"], m["hp"]))

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("已写", OUT)


if __name__ == "__main__":
    main()
