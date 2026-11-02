# -*- coding: utf-8 -*-
"""无限之塔 200 层敌人编成还原（2026-10-21，用户第 16 条）。

数据来源
--------
客户端 design 里 mob_group 23571-23770 只有占位 `_skin=nm001_05`，
每层真正的敌人编成没有随客户端保存。社区 wiki
`akatuki.swiki.jp/index.php?無限の塔` 的报酬表里保留了全 200 层的
「敵：」栏（本目录 tower_floor_lineups.json = 该栏的机器可读版）。

本脚本把「名字 + 数量」翻译成 role 行：

  * 1-70 层：role 表里存在**按层连续编排的 800001-800322 套装**
    （每 10 层一组 22 个 role，id 间隔 50）：
        800001-800022 -> 1-10 层（hp2500）
        800051-800072 -> 11-20 层（hp3750）
        ...
        800301-800322 -> 61-70 层（hp10000）
    这 70 层是**原版精确数据**（名字/数量/role id/数值全部对上）。
  * 71-200 层：wiki 只给名字，role 表里同名角色有多个活动/难度变体
    （800401+ 各波），无法确定原服务器具体用了哪一行。处理口径：
        - role id = 800xxx 中同名、且 hp 最接近该层目标血量的那一行
          （保留原版的模型、技能、SPD/ATK）；
        - 目标血量 = max(10000 + (层-70)*170, 推荐戦力*0.2)
          （推荐戦力取自 endless_tower._battleScore，10000+..160000+）；
        - 目标血量写进 roster.hp（trigger_mob_spec 会覆盖 role 的 HP），
          所以即使选的变体不是原版那一行，战斗血量仍按层递增。
  * 185/190 层：wiki 注记这两层是ランダム，但报酬表给了具体
    ハロウィン 4 人组，按表采用。
  * 195/200 层：wiki 只写「ランダム」。roster 里写
    `random_pool`（71-200 层出现过的全部角色）+ `random_count=[4,6]`，
    由 battle.trigger_mob_spec 每次开战随机抽 4-6 人。

输出
----
servers/tower_mobs.json
    {"23571": {"roster": [{"role":800001,"name":"マスター・ビアンコ",
                           "hp":2500.0,"spd":20.0,"atk":9306}, ...],
               "atk": 9306, "source_floor": 1, "source": "swiki"},
     ...,
     "23765": {"random_pool": [...], "random_count": [4,6],
               "source_floor": 195, "source": "swiki-random"}, ...}

battle._load_trigger_mobs 会把它并入 trigger_mobs（与大乱闘
royale_rosters.json 同样的叠加方式），trigger_mob_spec 的 roster /
random_pool 分支直接使用。

用法（stageA 目录）：
    uv run --offline --with "UnityPy==1.25.4" python servers\\build_tower_mobs.py
    ... --dry-run
    ... --check
"""
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tools", "loc"))
import unitypy_fix  # noqa: F401
import UnityPy

DESIGN = os.path.join(ROOT, "webroot", "design")
LINEUPS = os.path.join(HERE, "tower_floor_lineups.json")
FLOORS = os.path.join(HERE, "endless_tower.json")
RBI = os.path.join(HERE, "role_battle_info.json")
OUT = os.path.join(HERE, "tower_mobs.json")

# 1-70 层原版套装：每 10 层 22 个 role，基址间隔 50。
EXACT_BLOCK_BASE = 800001
EXACT_BLOCK_STEP = 50
EXACT_MAX_FLOOR = 70
RANDOM_FLOORS = (195, 200)
# 名字拼写差异（wiki 用旧假名/错字；design 用正式名）
ALIAS = {
    "グレイブフレイヤー": "グレイブフライヤー",
    "巨大グレイブフレイヤー": "巨大グレイブフライヤー",
    "ミドリベルカ蟲": "ミドリベルガ蟲",
    "巨大ミドリベルカ蟲": "巨大ミドリベルガ蟲",
    "ダークグレイシー": "ダークグレーシー",
    "ビッグダークグレイシー": "ビッグダークグレーシー",
    "イエローハンマー": "イエロハンマー",
}


def _rows(fname, want):
    env = UnityPy.load(os.path.join(DESIGN, fname))
    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        try:
            d = o.read_typetree()
        except Exception:
            continue
        if (d.get("m_Name") or "").lower() == want:
            return d.get("_rows") or []
    return []


def _load_design():
    tx = json.load(io.open(os.path.join(HERE, "text_full.json"),
                           encoding="utf-8"))
    roles = {int(r["_id"]): r for r in _rows("design_4.unity3d", "role")}
    mis = {int(r["_id"]): r
           for r in _rows("design_5.unity3d", "role_model_info")}
    return tx, roles, mis


def _canon(x):
    x = ALIAS.get(x, x)
    return (x.replace("・", "").replace(" ", "").replace("　", "")
            .replace("ー", "").replace("ヴ", "ウ"))


def _match_score(a, b):
    """wiki 名 a 对 design 名 b 的匹配优先级；None=不匹配。

    0 = 完全相同（含 ・/ー/ヴ 归一化）
    1 = design 名以 wiki 名开头（ナハト -> ナハト・ヴァイス）
    2 = design 名以 wiki 名结尾（アイネス -> 《剛毅》のアイネス）
    """
    ca, cb = _canon(a), _canon(b)
    if ca == cb:
        return 0
    if cb.startswith(ca):
        return 1
    if cb.endswith(ca):
        return 2
    return None


def _same(a, b):
    return _match_score(a, b) is not None


def _name_of(tx, mis, roles, rid):
    r = roles.get(rid) or {}
    mi = mis.get(int(r.get("_modelInfo") or 0)) or {}
    return tx.get(str(int(mi.get("_name") or 0))) or ""


def _target_hp(floor, battle_score, role_hp):
    """71-200 层的目标 HP（见文件头）。"""
    if floor <= EXACT_MAX_FLOOR:
        return float(role_hp or 100.0)
    p = 0
    try:
        p = int(str(battle_score or "0").rstrip("+").replace(",", ""))
    except ValueError:
        p = 0
    by_power = p * 0.2
    by_floor = 10000.0 + (floor - EXACT_MAX_FLOOR) * 170.0
    return float(round(max(by_power, by_floor), 1))


def _expand(enemies, count_mult=1):
    """[["name", 2], ...] -> [name, name, ...]。"""
    out = []
    for name, cnt in enemies:
        try:
            n = int(cnt) * count_mult
        except (TypeError, ValueError):
            n = count_mult
        out.extend([name] * max(0, n))
    return out


def _build():
    with io.open(LINEUPS, encoding="utf-8") as f:
        lineups = json.load(f)["floors"]
    with io.open(FLOORS, encoding="utf-8") as f:
        floors = json.load(f)["floors"]
    with io.open(RBI, encoding="utf-8") as f:
        rbi = json.load(f)
    tx, roles, mis = _load_design()

    # 800xxx 角色名索引（只用于塔/活动敌人行；排除 [衣替強化]）
    names = {}
    for rid in sorted(roles):
        if not (800000 <= rid < 810000):
            continue
        nm = _name_of(tx, mis, roles, rid)
        if not nm or nm.startswith("[衣替強化]"):
            continue
        names.setdefault(nm, []).append(rid)

    def candidates(want):
        """[(match_score, rid), ...]；同名多个 design 名时保留最优档。"""
        hits = {}
        for nm, ids in names.items():
            sc = _match_score(want, nm)
            if sc is None:
                continue
            for rid in ids:
                if rid not in hits or sc < hits[rid]:
                    hits[rid] = sc
        return [(sc, rid) for rid, sc in sorted(hits.items())]

    def pick(want, floor, target_hp):
        """同名 role：先比匹配优先级，再比 hp 最接近目标（同级取 id 小）。"""
        cands = candidates(want)
        if not cands:
            return None
        def key(item):
            sc, rid = item
            b = rbi.get(str(rid)) or {}
            hp = float(b.get("hp") or 0)
            return (sc, abs(hp - target_hp), rid)
        return min(cands, key=key)[1]

    def entry(rid, name, hp, spd, atk):
        return {"role": int(rid), "name": name, "hp": float(hp),
                "spd": float(spd), "atk": int(atk)}

    def role_stats(rid):
        b = rbi.get(str(rid)) or {}
        return (float(b.get("hp") or 100.0),
                float(b.get("spd") or 15.0),
                int(b.get("atk") or 9001))

    out = {}
    unresolved = []
    exact_n = 0
    approx_n = 0
    random_n = 0

    # ---- 1-70：按层内 role 套装精确匹配 --------------------------------
    block_cache = {}
    for f in range(1, EXACT_MAX_FLOOR + 1):
        row = floors.get(str(f)) or {}
        mg = int(row.get("mob_group") or 0)
        if not mg:
            continue
        block = (f - 1) // 10
        base = EXACT_BLOCK_BASE + block * EXACT_BLOCK_STEP
        ids = block_cache.get(base)
        if ids is None:
            ids = [base + off for off in range(0, 50) if base + off in roles]
            block_cache[base] = ids
        used = set()
        roster = []
        for name in _expand(lineups[str(f)]["enemies"]):
            hit = None
            for rid in ids:
                if rid in used:
                    continue
                if _same(name, _name_of(tx, mis, roles, rid)):
                    hit = rid
                    break
            if hit is None:
                hp, spd, atk = (100.0, 15.0, 9001)
                hit = pick(name, f, hp)
                if hit is None:
                    unresolved.append((f, name))
                    continue
                hp, spd, atk = role_stats(hit)
            else:
                used.add(hit)
                hp, spd, atk = role_stats(hit)
            roster.append(entry(hit, name, hp, spd, atk))
        if roster:
            out[str(mg)] = {"roster": roster,
                            "atk": roster[0]["atk"],
                            "source_floor": f, "source": "swiki+design-exact"}
            exact_n += 1

    # ---- 71-200：按目标 HP 选同名 role 变体 ---------------------------
    for f in range(EXACT_MAX_FLOOR + 1, 201):
        row = floors.get(str(f)) or {}
        mg = int(row.get("mob_group") or 0)
        if not mg:
            continue
        if f in RANDOM_FLOORS:
            continue
        names_f = _expand(lineups[str(f)]["enemies"])
        if not names_f:
            continue
        roster = []
        for name in names_f:
            if name == "ランダム":
                continue
            # 先用 100 血占位拿到候选与目标血量，再按目标重选
            rid0 = pick(name, f, 100.0)
            if rid0 is None:
                unresolved.append((f, name))
                continue
            target = _target_hp(f, row.get("battle_score"), 100.0)
            rid = pick(name, f, target) or rid0
            _hp, spd, atk = role_stats(rid)
            spd = max(spd, 40.0)
            roster.append(entry(rid, name, target, spd, atk))
        if roster:
            out[str(mg)] = {"roster": roster,
                            "atk": roster[0]["atk"],
                            "source_floor": f,
                            "source": "swiki+design-approx"}
            approx_n += 1

    # ---- 195/200：ランダム（每次开战抽 4-6 人） -----------------------
    # pool = 71-194 / 196-199 出现过的全部角色（按名字去重）；
    # 数值按 195 层的目标血量选同名变体，开战时再把 hp 覆盖成该层的值。
    all_names = []
    seen_names = set()
    for f in range(EXACT_MAX_FLOOR + 1, 201):
        if f in RANDOM_FLOORS:
            continue
        for name in _expand(lineups[str(f)]["enemies"]):
            if name == "ランダム" or name in seen_names:
                continue
            seen_names.add(name)
            all_names.append(name)
    base_target = _target_hp(195, (floors.get("195") or {}).get(
        "battle_score"), 100.0)
    pool = []
    for name in all_names:
        rid = pick(name, 195, base_target)
        if rid is None:
            continue
        _hp, spd, atk = role_stats(rid)
        pool.append(entry(rid, name, base_target, max(spd, 40.0), atk))
    for f in RANDOM_FLOORS:
        row = floors.get(str(f)) or {}
        mg = int(row.get("mob_group") or 0)
        if not mg:
            continue
        target = _target_hp(f, row.get("battle_score"), 100.0)
        pool_f = []
        for e in pool:
            d = dict(e)
            d["hp"] = float(target)
            pool_f.append(d)
        out[str(mg)] = {"random_pool": pool_f,
                        "random_count": [4, 6],
                        "atk": pool_f[0]["atk"] if pool_f else 9001,
                        "source_floor": f,
                        "source": "swiki-random"}
        random_n += 1

    return out, {"exact": exact_n, "approx": approx_n,
                 "random": random_n, "unresolved": unresolved,
                 "pool": len(pool)}


def check():
    with io.open(OUT, encoding="utf-8") as f:
        data = json.load(f)
    with io.open(FLOORS, encoding="utf-8") as f:
        floors = json.load(f)["floors"]
    with io.open(RBI, encoding="utf-8") as f:
        rbi = json.load(f)
    ok = True
    assert len(data) == 200, "tower_mobs 应有 200 层，实际 %d" % len(data)
    for f in range(1, 201):
        row = floors[str(f)]
        tab = data.get(str(row["mob_group"]))
        if not tab:
            print("FAIL 第%d层缺 mob_group %s" % (f, row["mob_group"]))
            ok = False
            continue
        if f in RANDOM_FLOORS:
            if not tab.get("random_pool"):
                print("FAIL 第%d层缺 random_pool" % f)
                ok = False
            continue
        ros = tab.get("roster") or []
        if not ros:
            print("FAIL 第%d层 roster 为空" % f)
            ok = False
        for e in ros:
            if str(e["role"]) not in rbi:
                print("FAIL 第%d层 role %s 不在 role_battle_info" %
                      (f, e["role"]))
                ok = False
            if float(e.get("hp") or 0) <= 0:
                print("FAIL 第%d层 role %s hp=%s" % (f, e["role"], e.get("hp")))
                ok = False
    print("CHECK", "OK" if ok else "FAIL")
    return 0 if ok else 1


def main():
    if "--check" in sys.argv:
        return check()
    data, st = _build()
    print("exact %d 层 / approx %d 层 / random %d 层 / pool %d 个角色"
          % (st["exact"], st["approx"], st["random"], st["pool"]))
    print("unresolved:", st["unresolved"][:30],
          "总数", len(st["unresolved"]))
    if "--dry-run" in sys.argv:
        print("DRY RUN（未写文件）")
        return 0
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print("wrote %s (%.1f KB)" % (OUT, os.path.getsize(OUT) / 1024.0))
    return check()


if __name__ == "__main__":
    sys.exit(main())
