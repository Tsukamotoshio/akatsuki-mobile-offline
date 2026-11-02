# -*- coding: utf-8 -*-
"""P0-1 装备随机词条 + 套装（原生 eq_extra_attr）。

客户端早已内置官方随机词条结构：
  item.attr["eq_extra_attr"] = {"attrs": {idx: {"id", "value_type", "value"}}}
  RoleData.SetRoleFormula / ItemStruct.Note1 在 DesignEquipmentForm.USE_EXTRA_ATTRS
  为 true 时自动读取。服务器只负责生成/保存/重铸，不新增 item/equipment 行。

本模块：
  * roll_affixes(item_id)      所有品质随机生成 1-3 条词条
  * new_item_attr(item_id)     新装备 = 词条 + 套装标签
  * ensure_item_attr(...)      items.grant 的统一入口（新装备滚动；旧装备补标签）
  * inject_set_bonus(eij)      把已激活的 2/3 件套属性注入 RoleData 的装备副本
  * set_text(...)              生成 tooltip 用的套装文字

套装标签 eq_set_id = 1..4，所有装备都带；0/缺失 = 未归类（旧档）。
3 个现有装备槽（武器/防具/饰品）→ 2/3 件套；P0-1.5 加靴子后再扩 4 件套。
"""
import os
import random

# key, RoleAttribute, value_type(1=Point,2=Percent), 各档数值, 类别, 权重
AFFIXES = [
    ("str_pct",  6, 2, (3, 4, 5, 6),   "off",  12),
    ("ats_pct",  8, 2, (3, 4, 5, 6),   "off",  12),
    ("hp_pct",   2, 2, (4, 5, 6, 8),   "def",  12),
    ("def_pct",  7, 2, (4, 5, 6, 8),   "def",  10),
    ("adf_pct",  9, 2, (4, 5, 6, 8),   "def",  10),
    ("ep_flat",  4, 1, (5, 8, 10, 12), "util",  6),
    ("spd",     10, 1, (1, 1, 2, 3),   "util",  8),
    ("dmg",     24, 2, (2, 3, 4, 5),   "off",   8),
    ("reduce",  26, 1, (1, 2, 3, 4),   "def",   6),
    ("crit_rate",19, 1, (2, 3, 4, 5),  "off",   6),
    ("crit_dmg",21, 1, (2, 3, 4, 5),   "off",   6),
]

# 2026-10-29 第一阶段：灼熱 / 会心 两条特殊词条线。
# 特殊词条不占 RoleAttribute，单独存 item.attr["eq_traits"] = {槽位: key}。
# 改造页仍按槽位 1-3 显示（eq_affixN），战斗由服务器结算。
TRAITS = {
    "burn_blade": {
        "name": "灼熱の刃", "slot": "【灼熱の刃】25%で灼熱",
        "text": "命中時25%の確率で灼熱を付与（2ターン、毎ターン最大HPの8%）",
        "weight": 20,
    },
    "burn_spread": {
        "name": "延焼", "slot": "【延焼】灼熱+50%・延焼",
        "text": "灼熱ダメージ+50%、灼熱状態の敵が倒れた時ほかの敵に延焼",
        "weight": 12,
    },
    "burn_detonate": {
        "name": "爆燃", "slot": "【爆燃】3層で爆発250%",
        "text": "灼熱3層の敵を爆発させ、攻撃力250%の追加ダメージ（灼熱を解除）",
        "weight": 6,
    },
    "burn_ember": {
        "name": "余燼", "slot": "【余燼】灼熱死でCP回復",
        "text": "灼熱状態の敵が倒れた時CP+10（爆燃所持時はCP+20）",
        "weight": 10,
    },
    "crit_blade": {
        "name": "会心の刃", "slot": "【会心の刃】クリティカル率+8%",
        "text": "クリティカル率+8%",
        "weight": 20,
    },
    "crit_boost": {
        "name": "会心強化", "slot": "【会心強化】クリティカルダメージ+20%",
        "text": "クリティカルダメージ+20%",
        "weight": 12,
    },
    "crit_chain": {
        "name": "連鎖会心", "slot": "【連鎖会心】会心時CP回復",
        "text": "クリティカル時30%の確率でCP+15、対象が灼熱状態ならCP+30",
        "weight": 10,
    },
    "crit_exec": {
        "name": "必殺の目", "slot": "【必殺の目】瀕死斬り",
        "text": "HP30%未満の敵へのクリティカルダメージ+40%、クリティカル率50%以上ならHP12%未満の敵を戦闘不能にする（戦闘中1回）",
        "weight": 6,
    },
    # ---- 第二阶段：守護 / 疾風 / 錬気 ----
    "guard_wall": {
        "name": "鉄壁", "slot": "【鉄壁】被ダメージ-10%",
        "text": "受けるダメージ-10%",
        "weight": 14,
    },
    "guard_counter": {
        "name": "反撃の構え", "slot": "【反撃の構え】20%で反撃",
        "text": "攻撃を受けた時20%の確率で反撃（攻撃力100%）",
        "weight": 16,
    },
    "guard_retaliate": {
        "name": "報復", "slot": "【報復】反撃+100%",
        "text": "反撃ダメージ+100%、HP50%未満なら反撃が必ず発動",
        "weight": 8,
    },
    "guard_indomitable": {
        "name": "不屈", "slot": "【不屈】1回だけ耐える",
        "text": "戦闘中1回だけ致命傷を耐えてHP1で残る（反撃の構え所持時は即座に反撃）",
        "weight": 5,
    },
    "wind_spd": {
        "name": "疾風", "slot": "【疾風】SPD+6",
        "text": "SPD+6",
        "weight": 16,
    },
    "wind_first": {
        "name": "先手", "slot": "【先手】開始AT+20",
        "text": "戦闘開始時AT+20",
        "weight": 12,
    },
    "wind_chase": {
        "name": "追風", "slot": "【追風】先制ダメージ+15%",
        "text": "敵より先に行動している時、ダメージ+15%",
        "weight": 10,
    },
    "wind_afterimage": {
        "name": "残影", "slot": "【残影】行動後AT+10",
        "text": "行動終了時20%の確率でAT+10",
        "weight": 6,
    },
    "cp_gain": {
        "name": "錬気", "slot": "【錬気】CP獲得+20%",
        "text": "CP獲得量+20%",
        "weight": 16,
    },
    "cp_save": {
        "name": "節約", "slot": "【節約】CP消費-10%",
        "text": "CP消費-10%",
        "weight": 12,
    },
    "cp_surge": {
        "name": "昂揚", "slot": "【昂揚】CP100でAT+10",
        "text": "CPが100に達した時AT+10",
        "weight": 8,
    },
    "cp_flow": {
        "name": "奔流", "slot": "【奔流】S技+25%・CP回復",
        "text": "S技ダメージ+25%、S技使用後CP+30",
        "weight": 6,
    },
}

# 每件装备每个槽位出特殊词条的概率（按稀有度）；高于设计稿是为了方便实机测试。
_TRAIT_CHANCE = {1: 0.15, 2: 0.18, 3: 0.22,
                 4: 0.28, 5: 0.40, 6: 0.50}

# 在线版可以先关闭 2026-10-29 新特殊词条（默认开启）。
TRAITS_ENABLED = os.environ.get("AKATSUKI_EQ_TRAITS", "1") not in ("0", "false", "False")
if not TRAITS_ENABLED:
    TRAITS.clear()
    _TRAIT_CHANCE.clear()

# 稀有度 -> (旧词条数, 数值档位 1..4)
# 2026-10-29 用户改定：**所有品质装备都随机 1-3 条词条**，条数不再按稀有度；
# 第二个值只作为数值档位（稀有度越高数值越大）。
_RARITY = {
    1: (1, 1),
    2: (1, 2),
    3: (2, 2),
    4: (2, 3),
    5: (3, 3),
    6: (4, 4),
}

# 套装：2 件/3 件效果（RoleAttribute, value_type, value）
SETS = {
    1: {
        "name": "紅蓮の剣士",
        "b2": [(24, 2, 5)],
        "b3": [(6, 2, 5), (21, 1, 3)],
    },
    2: {
        "name": "蒼穹の賢者",
        "b2": [(4, 1, 10)],
        "b3": [(8, 2, 5), (24, 2, 5)],
    },
    3: {
        "name": "金剛の守護者",
        "b2": [(7, 2, 8)],
        "b3": [(9, 2, 8), (26, 1, 4)],
    },
    4: {
        "name": "疾風の追跡者",
        "b2": [(10, 1, 3)],
        "b3": [(21, 1, 3), (10, 1, 2)],
    },
}

_ATTR_TEXT = {
    2: "MAX HP",
    4: "MAX EP",
    6: "STR",
    7: "DEF",
    8: "ATS",
    9: "ADF",
    10: "SPD",
    19: "クリティカル率",
    21: "クリティカルダメージ",
    24: "ダメージ",
    26: "被ダメージ",
}

# 改造页 1-3 框空间有限，显示用短名。
# 2026-10-29 用户定案：会心ダメ→クリティカルダメージ、与ダメ→ダメージ、
# 会心→クリティカル率；同时客户端 DesignEquipmentForm.AttrText 也被
# 补丁成同名，保证 tooltip 与改造框一致。
_ATTR_SHORT = {
    2: "HP",
    4: "EP",
    6: "STR",
    7: "DEF",
    8: "ATS",
    9: "ADF",
    10: "SPD",
    19: "クリティカル率",
    21: "クリティカルダメージ",
    24: "ダメージ",
    26: "被ダメージ",
}

_EQ_CLASSES = (4, 12, 13, 14)


def _item_row(item_id):
    try:
        import design as D
        return D.table("item").get(str(int(item_id))) or {}
    except Exception:
        return {}


def _rarity(item_id):
    try:
        return max(1, min(6, int(_item_row(item_id).get("_rarity") or 1)))
    except (TypeError, ValueError):
        return 1


def _class(item_id):
    try:
        return int(_item_row(item_id).get("_class") or 0)
    except (TypeError, ValueError):
        return 0


def _qty(base, rng):
    # 0.85～1.15 品质浮动；至少 1。
    return max(1, int(round(float(base) * rng.uniform(0.85, 1.15))))


def _tier(item_id):
    return _RARITY.get(_rarity(item_id), (1, 1))[1]


def _pick_trait(used, rng):
    """随机一条未使用的特殊词条 key；没有可选项返回 None。"""
    cands = [(int((v or {}).get("weight") or 10), k)
             for k, v in TRAITS.items() if k not in used]
    if not cands:
        return None
    total = sum(w for w, _k in cands)
    x = rng.random() * total
    acc = 0
    for w, k in cands:
        acc += w
        if x < acc:
            return k
    return cands[-1][1]


def _pick_stat(item_id, used_ids, cats, rng, first=False, tier=None):
    """随机一条未使用的属性词条。used_ids = 已占用的 RoleAttribute id。"""
    tier = int(tier or _tier(item_id))
    cls = _class(item_id)
    candidates = []
    for key, aid, vt, vals, cat, weight in AFFIXES:
        if int(aid) in used_ids:
            continue
        if cats and cats.get(cat, 0) >= 2:
            continue
        # 武器偏攻击、防具偏防御；首个槽位权重更高。
        w = weight
        if first and cls == 12 and cat == "off":
            w += 6
        if first and cls == 13 and cat == "def":
            w += 6
        candidates.append((w, key, aid, vt, vals[tier - 1], cat))
    if not candidates and cats:
        # 类别上限挡住全部候选时放宽（保证槽位能填满）。
        return _pick_stat(item_id, used_ids, {}, rng, first, tier)
    if not candidates:
        return None
    total = sum(c[0] for c in candidates)
    x = rng.random() * total
    acc = 0
    picked = candidates[-1]
    for c in candidates:
        acc += c[0]
        if x < acc:
            picked = c
            break
    _w, key, aid, vt, base, cat = picked
    return {"key": key, "cat": cat,
            "entry": {"id": int(aid), "value_type": int(vt),
                      "value": _qty(base, rng)}}


def _pick_affix(item_id, used, rng, first=False):
    """兼容旧调用：只随机一条属性词条。"""
    got = _pick_stat(item_id, set(used or ()), {}, rng, first)
    return got["entry"] if got else None


def roll_affixes(item_id, rng=None, tier_override=None):
    """生成 1-3 个词条槽位。

    返回 {"attrs": {槽位: 原生词条}, "traits": {槽位: 特殊词条 key}}。
    两个 map 的键都是显示槽位 0..2；同一槽位不会同时出现在两边。
    tier_override 仅供调试/旧测试强制属性数值档位使用。
    """
    rng = rng or random
    rar = _rarity(item_id)
    tier = _RARITY.get(rar, (1, 1))[1]
    if tier_override:
        tier = max(1, min(4, int(tier_override)))
    count = rng.randint(1, 3)          # ★ 条数不再看稀有度
    chance = _TRAIT_CHANCE.get(rar, 0.25)

    attrs, traits = {}, {}
    used_ids = set()
    used_traits = set()
    cats = {"off": 0, "def": 0, "util": 0}
    for slot in range(count):
        if rng.random() < chance:
            key = _pick_trait(used_traits, rng)
            if key:
                traits[str(slot)] = key
                used_traits.add(key)
                continue
        picked = _pick_stat(item_id, used_ids, cats, rng,
                            first=(slot == 0), tier=tier)
        if not picked:
            break
        attrs[str(slot)] = picked["entry"]
        used_ids.add(int(picked["entry"]["id"]))
        cats[picked["cat"]] = cats.get(picked["cat"], 0) + 1
    return {"attrs": attrs, "traits": traits}


def _stat_map(attr):
    ex = attr.get("eq_extra_attr")
    if not isinstance(ex, dict):
        return None
    attrs = ex.get("attrs")
    return attrs if isinstance(attrs, dict) else None


def _trait_map(attr):
    tr = attr.get("eq_traits")
    return tr if isinstance(tr, dict) else None


def _slot_keys(attr):
    """该装备实际存在的槽位（原生属性 + 特殊词条）。"""
    keys = set()
    attrs = _stat_map(attr) or {}
    for k, v in attrs.items():
        try:
            ik = int(k)
        except (TypeError, ValueError):
            continue
        if ik < 100 and isinstance(v, dict):
            keys.add(ik)
    tr = _trait_map(attr) or {}
    for k, v in tr.items():
        try:
            ik = int(k)
        except (TypeError, ValueError):
            continue
        if isinstance(v, str) and v in TRAITS:
            keys.add(ik)
    return sorted(keys)


def _slot_entry(attr, slot):
    """返回 {"kind":"stat","data":{...}} / {"kind":"trait","key":...} / None。"""
    try:
        slot = int(slot)
    except (TypeError, ValueError):
        return None
    tr = _trait_map(attr) or {}
    key = tr.get(str(slot))
    if isinstance(key, str) and key in TRAITS:
        return {"kind": "trait", "key": key, "slot": slot}
    attrs = _stat_map(attr) or {}
    rec = attrs.get(str(slot))
    if isinstance(rec, dict):
        return {"kind": "stat", "data": rec, "slot": slot}
    return None


def _entries(attr):
    return [e for e in (_slot_entry(attr, i) for i in _slot_keys(attr))
            if e]


def has_slot(attr, slot):
    """该槽位是否存在（原生词条或特殊词条）。空槽不能改造。"""
    return _slot_entry(attr, slot) is not None


def reroll_slot(item_id, attr, slot, rng=None):
    """只重滚第 slot（0-2）个槽位。

    2026-10-29 用户定案：**空槽不能改造**——槽位不存在时原样返回，
    不再追加词条。重滚可能把属性词条换成特殊词条，或反过来。
    """
    rng = rng or random
    slot = max(0, min(2, int(slot)))
    cur = _slot_entry(attr, slot)
    if cur is None:
        return attr
    # 其他槽位已占用的属性 id / 特殊 key，避免同件装备重复。
    used_ids, used_traits = set(), set()
    for i in _slot_keys(attr):
        if i == slot:
            continue
        e = _slot_entry(attr, i)
        if not e:
            continue
        if e["kind"] == "trait":
            used_traits.add(e["key"])
        else:
            try:
                used_ids.add(int((e.get("data") or {}).get("id") or 0))
            except (TypeError, ValueError):
                pass
    new = None
    chance = _TRAIT_CHANCE.get(_rarity(item_id), 0.25)
    if rng.random() < chance:
        key = _pick_trait(used_traits, rng)
        if key:
            new = {"kind": "trait", "key": key}
    if new is None:
        picked = _pick_stat(item_id, used_ids, {}, rng, first=(slot == 0))
        if not picked:
            return attr
        new = {"kind": "stat", "data": picked["entry"]}
    # 从两个 map 里摘掉旧槽位，再写新槽位。
    ex = attr.get("eq_extra_attr")
    if not isinstance(ex, dict):
        ex = {}
        attr["eq_extra_attr"] = ex
    attrs = ex.get("attrs")
    if not isinstance(attrs, dict):
        attrs = {}
        ex["attrs"] = attrs
    tr = attr.get("eq_traits")
    if not isinstance(tr, dict):
        tr = {}
        attr["eq_traits"] = tr
    attrs.pop(str(slot), None)
    tr.pop(str(slot), None)
    if new["kind"] == "trait":
        tr[str(slot)] = new["key"]
    else:
        attrs[str(slot)] = new["data"]
    return attr


def reroll_set(attr, rng=None):
    """只重滚套装（eq_set_id/文本/名称），不动词条。"""
    rng = rng or random
    sid = _new_set_id(rng)
    attr["eq_set_id"] = sid
    attr["eq_set_text"] = set_text(sid, 0)
    attr["eq_set_name"] = set_name(sid)
    return attr


def affix_text(entry):
    """单条词条的显示文本（改造页 1-3 框用）。

    entry 可以是 _slot_entry 的包装，也可以直接是原生词条 dict。
    """
    if not isinstance(entry, dict):
        return ""
    if entry.get("kind") == "trait":
        t = TRAITS.get(entry.get("key")) or {}
        return t.get("slot") or t.get("name") or ""
    if entry.get("kind") == "stat":
        entry = entry.get("data") or {}
    try:
        aid = int(entry.get("id"))
        vt = int(entry.get("value_type"))
        val = int(entry.get("value"))
    except (TypeError, ValueError):
        return ""
    name = _ATTR_SHORT.get(aid, _ATTR_TEXT.get(aid, str(aid)))
    sign = "+" if val >= 0 else ""
    pct = "%" if vt == 2 or aid in (19, 21, 24, 26) else ""
    return "%s%s%d%s" % (name, sign, val, pct)


def _trait_lines(attr):
    tr = _trait_map(attr) or {}
    return trait_texts([v for v in tr.values() if v in TRAITS])


def set_text_for(attr, count=0):
    """套装说明 + 改造特殊词条说明（tooltip 走 eq_set_text）。"""
    try:
        sid = int(attr.get("eq_set_id") or 0)
    except (TypeError, ValueError):
        sid = 0
    base = set_text(sid, count)
    lines = _trait_lines(attr)
    if not lines:
        return base
    return ((base + "\n") if base else "") + "\n".join(lines)


def refresh_texts(attr):
    """把当前 3 个槽位 + 套装/特殊词条说明写进 attr。

    客户端不解析 eq_extra_attr/eq_traits，只读这些字符串：
      eq_affix0..2（无词条时固定 "无词条"）、eq_set_name（无套装 "无套装"）、
      eq_set_text（tooltip 套装说明 + 特殊词条说明）。
    """
    for i in range(3):
        e = _slot_entry(attr, i)
        attr["eq_affix%d" % i] = affix_text(e) if e else "无词条"
    try:
        sid = int(attr.get("eq_set_id") or 0)
    except (TypeError, ValueError):
        sid = 0
    attr["eq_set_name"] = set_name(sid) or "无套装"
    attr["eq_set_text"] = set_text_for(attr, 0)
    return attr


def _new_set_id(rng=None):
    rng = rng or random
    return rng.randint(1, len(SETS))


def set_name(set_id):
    return (SETS.get(int(set_id or 0)) or {}).get("name") or ""


def set_text(set_id, count=0):
    """套装 tooltip 文本；count=0 时只显示套装名。"""
    s = SETS.get(int(set_id or 0))
    if not s:
        return ""
    if count < 2:
        return "セット：%s" % s["name"]
    lines = ["セット：%s %d/3" % (s["name"], count)]
    lines.append("2件：" + _bonus_text(s["b2"]))
    if count >= 3:
        lines.append("3件：" + _bonus_text(s["b3"]))
    return "\n".join(lines)


def _bonus_text(rows):
    parts = []
    for aid, vt, val in rows:
        sign = "+" if int(val) >= 0 else ""
        pct = "%" if int(vt) == 2 or int(aid) in (19, 21, 24, 26) else ""
        parts.append("%s%s%d%s" % (_ATTR_TEXT.get(int(aid), str(aid)),
                                   sign, int(val), pct))
    return "、".join(parts)


def new_item_attr(item_id, rng=None):
    """新装备的 attr：随机属性/特殊词条 + 套装标签。"""
    rng = rng or random
    sid = _new_set_id(rng)
    rolled = roll_affixes(item_id, rng)
    return {
        "eq_extra_attr": {"attrs": rolled["attrs"]},
        "eq_traits": rolled["traits"],
        "eq_set_id": sid,
        "eq_set_text": set_text(sid, 0),
    }


def ensure_item_attr(item_id, attr, new_item=False, rng=None):
    """items.grant 的统一入口。

    * 新装备（attr=None）→ 滚属性/特殊词条 + 套装
    * 旧装备归还/重铸带 attr → 只补缺失的套装标签，不重滚词条
    """
    if _class(item_id) not in _EQ_CLASSES:
        return attr
    a = dict(attr or {})
    if new_item and "eq_extra_attr" not in a:
        rng = rng or random
        rolled = roll_affixes(item_id, rng)
        a["eq_extra_attr"] = {"attrs": rolled["attrs"]}
        a["eq_traits"] = rolled["traits"]
    if not isinstance(a.get("eq_traits"), dict):
        a["eq_traits"] = {}
    if "eq_set_id" not in a:
        rng = rng or random
        a["eq_set_id"] = _new_set_id(rng)
    if "eq_set_text" not in a:
        a["eq_set_text"] = set_text(a.get("eq_set_id"), 0)
    refresh_texts(a)
    return a


def trait_bonus(keys):
    """把角色身上所有特殊词条 key 汇总成战斗用加成字典。"""
    b = {
        "crit_rate": 0.0, "crit_dmg": 0.0, "burn_chance": 0.0,
        "burn_spread": False, "burn_detonate": False, "burn_ember": False,
        "crit_chain": False, "crit_exec": False,
        # 第二阶段
        "guard_wall": 0.0, "guard_counter": 0.0,
        "guard_retaliate": False, "guard_indomitable": False,
        "wind_spd": 0.0, "wind_start_at": 0.0,
        "wind_first": False, "wind_chase": False,
        "wind_afterimage": False, "wind_kill_at": 0.0,
        "cp_gain": 0.0, "cp_save": 0.0, "cp_start": 0.0,
        "cp_surge": False, "cp_flow": False, "cp_s_after_at": 0.0,
        "guard_count": 0, "wind_count": 0, "cp_count": 0,
        "traits": list(keys or []),
    }
    burn_n = crit_n = critdmg_n = 0
    guard_n = wind_n = cp_n = 0
    for k in (keys or []):
        if k == "burn_blade":
            burn_n += 1
        elif k == "burn_spread":
            b["burn_spread"] = True
        elif k == "burn_detonate":
            b["burn_detonate"] = True
        elif k == "burn_ember":
            b["burn_ember"] = True
        elif k == "crit_blade":
            crit_n += 1
        elif k == "crit_boost":
            critdmg_n += 1
        elif k == "crit_chain":
            b["crit_chain"] = True
        elif k == "crit_exec":
            b["crit_exec"] = True
        elif k == "guard_wall":
            guard_n += 1
            b["guard_wall"] += 10.0
        elif k == "guard_counter":
            guard_n += 1
            b["guard_counter"] += 20.0
        elif k == "guard_retaliate":
            guard_n += 1
            b["guard_retaliate"] = True
        elif k == "guard_indomitable":
            guard_n += 1
            b["guard_indomitable"] = True
        elif k == "wind_spd":
            wind_n += 1
            b["wind_spd"] += 6.0
        elif k == "wind_first":
            wind_n += 1
            b["wind_first"] = True
            b["wind_start_at"] += 20.0
        elif k == "wind_chase":
            wind_n += 1
            b["wind_chase"] = True
        elif k == "wind_afterimage":
            wind_n += 1
            b["wind_afterimage"] = True
        elif k == "cp_gain":
            cp_n += 1
            b["cp_gain"] += 20.0
        elif k == "cp_save":
            cp_n += 1
            b["cp_save"] += 10.0
        elif k == "cp_surge":
            cp_n += 1
            b["cp_surge"] = True
        elif k == "cp_flow":
            cp_n += 1
            b["cp_flow"] = True
    # 同类词条可叠（多件装备都带），但设上限避免早期数值失控。
    b["burn_chance"] = min(75.0, 25.0 * burn_n)
    b["crit_rate"] = min(40.0, 8.0 * crit_n)
    b["crit_dmg"] = min(120.0, 20.0 * critdmg_n)
    b["guard_count"] = guard_n
    b["wind_count"] = wind_n
    b["cp_count"] = cp_n
    # 共鸣 I / II
    if guard_n >= 2:
        b["guard_counter"] += 15.0
    if guard_n >= 3:
        b["guard_wall"] += 5.0
    b["guard_counter"] = min(100.0, b["guard_counter"])
    if wind_n >= 2:
        b["wind_start_at"] += 10.0
    if wind_n >= 3:
        b["wind_kill_at"] = 15.0
    if cp_n >= 2:
        b["cp_start"] = 30.0
    if cp_n >= 3:
        b["cp_s_after_at"] = 10.0
    return b


def role_traits(conn, rid):
    """读该角色**穿着中**装备的 eq_traits，返回词条 key 列表。"""
    if conn is None:
        return []
    uid = None
    try:
        import player_data as PD
        uid = PD.base_uid_of(conn, int(rid))
    except Exception:
        uid = None
    eis = conn.state.get("equip_items") or {}
    m = eis.get(str(uid)) if uid is not None else None
    if not isinstance(m, dict) and uid is not None:
        base = str(uid).split("#")[0]
        for k, v in eis.items():
            if str(k).split("#")[0] == base and isinstance(v, dict):
                m = v
                break
    if not isinstance(m, dict):
        return []
    keys = []
    for rec in m.values():
        if not isinstance(rec, dict):
            continue
        a = rec.get("attr")
        if not isinstance(a, dict):
            continue
        tr = a.get("eq_traits")
        if not isinstance(tr, dict):
            continue
        for v in tr.values():
            if isinstance(v, str) and v in TRAITS:
                keys.append(v)
    return keys


def trait_texts(keys):
    """tooltip 用：每条特殊词条的完整说明。"""
    out = []
    for k in (keys or []):
        t = TRAITS.get(k) or {}
        if t.get("text"):
            out.append("【%s】%s" % (t.get("name") or k, t["text"]))
    return out


def _item_attrs(item):
    if not isinstance(item, dict):
        return None
    a = item.get("attrs")
    if not isinstance(a, dict):
        a = item.get("attr")
    return a if isinstance(a, dict) else None


def inject_set_bonus(eij):
    """在 RoleData 的 equipment_item 副本上注入已激活套装属性。

    eij = {slot: {"iid":..., "attrs": {...}, ...}}
    只改本次下发的副本；不写存档。客户端 SetRoleFormula 会把注入的
    eq_extra_attr 当成装备词条，面板/战斗与服务端 role_attrs 一致。
    """
    if not isinstance(eij, dict):
        return
    groups = {}
    for slot, item in eij.items():
        a = _item_attrs(item)
        if not a:
            continue
        try:
            sid = int(a.get("eq_set_id") or 0)
        except (TypeError, ValueError):
            sid = 0
        if sid not in SETS:
            continue
        groups.setdefault(sid, []).append((slot, item, a))

    for sid, rows in groups.items():
        n = len(rows)
        s = SETS[sid]
        # 所有同套装备都显示套装状态（+ 各自的特殊词条说明）；
        # 未激活时只显示名字。
        for _slot, _item, a in rows:
            a["eq_set_text"] = set_text_for(a, n if n >= 2 else 0)
        if n < 2:
            continue
        # 属性只注入第一件，避免重复加算。
        _slot, _item, a = rows[0]
        ex = a.get("eq_extra_attr")
        if not isinstance(ex, dict):
            ex = {}
            a["eq_extra_attr"] = ex
        attrs = ex.get("attrs")
        if not isinstance(attrs, dict):
            attrs = {}
            ex["attrs"] = attrs
        # 清掉上一次注入的 100+ 条目（本函数通常只调用一次，防御性）。
        for k in list(attrs.keys()):
            try:
                if int(k) >= 100:
                    attrs.pop(k, None)
            except (TypeError, ValueError):
                pass
        idx = 100
        for aid, vt, val in s["b2"] + (s["b3"] if n >= 3 else []):
            attrs[str(idx)] = {"id": int(aid), "value_type": int(vt),
                               "value": int(val)}
            idx += 1


def heal_set_tags(conn):
    """给旧存档里所有装备补 eq_set_id/eq_set_text（不滚词条）。

    返回补了标签的记录数；调用方负责 persist。
    """
    n = 0
    try:
        st = conn.state.get("items") or {}
        for _k, rec in st.items():
            if not isinstance(rec, dict):
                continue
            iid = int(rec.get("iid") or 0)
            if _class(iid) not in _EQ_CLASSES:
                continue
            a = rec.get("attr")
            if not isinstance(a, dict):
                a = {}
                rec["attr"] = a
            changed = False
            if "eq_set_id" not in a:
                a["eq_set_id"] = _new_set_id()
                changed = True
            if "eq_set_text" not in a:
                a["eq_set_text"] = set_text(a.get("eq_set_id"), 0)
                changed = True
            if any(k not in a for k in
                   ("eq_affix0", "eq_affix1", "eq_affix2", "eq_set_name")):
                changed = True
            refresh_texts(a)
            if changed:
                n += 1
        # 穿着中的装备也补（equip_items 账本）
        for _ru, m in (conn.state.get("equip_items") or {}).items():
            if not isinstance(m, dict):
                continue
            for _slot, rec in m.items():
                if not isinstance(rec, dict):
                    continue
                iid = int(rec.get("iid") or 0)
                if _class(iid) not in _EQ_CLASSES:
                    continue
                a = rec.get("attr")
                if not isinstance(a, dict):
                    a = {}
                    rec["attr"] = a
                changed = False
                if "eq_set_id" not in a:
                    a["eq_set_id"] = _new_set_id()
                    changed = True
                if "eq_set_text" not in a:
                    a["eq_set_text"] = set_text(a.get("eq_set_id"), 0)
                    changed = True
                if any(k not in a for k in
                       ("eq_affix0", "eq_affix1", "eq_affix2", "eq_set_name")):
                    changed = True
                refresh_texts(a)
                if changed:
                    n += 1
    except Exception:
        pass
    return n
