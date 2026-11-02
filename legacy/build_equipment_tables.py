# -*- coding: utf-8 -*-
"""装备系统数据导出（供 S_BACKPACK 35/36、97/98、99/100 三个功能用）。

导出 servers/equipment_tables.json：
  equip  {equip_id: {"up": 升级链基id, "next": 满级后继, "rr": 稀有度要求,
                     "rarity": r, "mt": mainType}}
  upg    {upgrade_row_id: cost_id}          （只导 equip.up + 0..9）
  costs  {cost_id: {"curr": [[type,amt]], "item": [[id,amt]]}}
  items  {item_id: {"eq": _param1, "ei": _enhancedItem, "rar": _rarity,
                    "cls": _class}}
  enh    {ei_id: {"eg": 经验组, "up": 强化费cost, "sreq": [素材组...],
                  "sprice": 錬成费cost, "sbox": 錬成产出box, "et": 装备次数}}
  exp    {group: {lv: exp}}                  （item_exp：素材 lv→提供经验）
  pick   {rarity: [可铸出的装备 item id...]}  （99 产出池：参数指向 equipment
         行的 class 4/12/13 item，按装备稀有度分组）

用法: uv run --with UnityPy python servers/build_equipment_tables.py
"""
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import peek_quest as P  # noqa: E402

OUT = os.path.join(HERE, "equipment_tables.json")


def main():
    _, eq = P.table("equipment")
    _, up = P.table("upgrade")
    _, cost = P.table("cost")
    _, item = P.table("item")
    _, enh = P.table("enhanced_item")
    _, iexp = P.table("item_exp")

    # 抽查键名（防表结构理解错）
    r0 = eq.get(500001) or {}
    print("equipment 500001 键样本:", sorted(r0.keys())[:40])

    equip = {}
    upg = {}
    costs = {}
    n_upg = 0
    for k, r in eq.items():
        base = int(r.get("_equipUpgrade") or 0)
        equip[str(k)] = {
            "up": base,
            "next": int(r.get("_nextEquipId") or 0),
            "rr": int(r.get("_upgradeRarityRequirement") or 0),
            "rarity": int(r.get("_rarity") or 0),
            "mt": int(r.get("_mainType") or 0),
        }
        if base:
            for lv in range(10):
                ur = up.get(base + lv)
                if not ur:
                    continue
                cid = int(ur.get("_cost") or 0)
                if cid:
                    upg[str(base + lv)] = cid
                    n_upg += 1
    # cost 行（只导被 upgrade 引用的）
    for cid in set(upg.values()):
        c = cost.get(cid)
        if not c:
            continue
        curr = []
        its = []
        for i in range(8):
            ct = int((c.get("_currType") or [])[i] if i < len(c.get("_currType") or []) else 0)
            ca = int((c.get("_currAmount") or [])[i] if i < len(c.get("_currAmount") or []) else 0)
            if ct and ca:
                curr.append([ct, ca])
            ii = int((c.get("_itemId") or [])[i] if i < len(c.get("_itemId") or []) else 0)
            ia = int((c.get("_itemAmount") or [])[i] if i < len(c.get("_itemAmount") or []) else 0)
            if ii and ia:
                its.append([ii, ia])
        costs[str(cid)] = {"curr": curr, "item": its}
    print("equip=%d upg=%d costs=%d" % (len(equip), n_upg, len(costs)))

    items = {}
    pick = {}
    for k, r in item.items():
        p1 = int(r.get("_param1") or 0)
        ei = int(r.get("_enhancedItem") or 0)
        cls = int(r.get("_class") or 0)
        items[str(k)] = {"eq": p1, "ei": ei,
                         "rar": int(r.get("_rarity") or 0), "cls": cls}
        # 99 产出池：class 4/12/13（饰品/武器/机装），**按物品自身 _rarity 分池**
        # （2026-10-16 修复：原条件按 equipment 行的 _rarity——那批行全是 0，
        # 池子永远为空；旧 json 是更早版本脚本产的 84/204/300/339/296/100。
        # 物品的 _rarity 1..6 才是对的分组键）。
        if cls in (4, 12, 13) and p1:
            pick.setdefault(str(int(r.get("_rarity") or 0)), []).append(int(k))
    print("items=%d pick 组=%s" % (len(items), {k: len(v) for k, v in pick.items()}))

    enhout = {}
    for k, r in enh.items():
        enhout[str(k)] = {
            "eg": int(r.get("_expGroup") or 0),
            # lg = 设计 LevelGroup：客户端 Level JSON 的 "id"——优化界面按它查
            # LvMax/XpCap；缺 id 会被算成 lvMax=0 → 显示"已满"（2026-10-16 用户
            # 实报"装上以后再想改良就提示升满了"）。1002→(lvMin0,lvMax5)。
            "lg": int(r.get("_levelGroup") or 0),
            "up": int(r.get("_upgradePrice") or 0),
            "sreq": [int(x) for x in (r.get("_syntheticRequirement") or []) if x],
            "sprice": int(r.get("_syntheticPrice") or 0),
            "sbox": int(r.get("_syntheticBox") or 0),
            "et": int(r.get("_equippedTimes") or 0),
        }
    print("enh=%d" % len(enhout))

    exp = {}
    for k, r in iexp.items():
        g = str(int(r.get("_group") or 0))
        lv = int(r.get("_lv") or 0)
        exp.setdefault(g, {})[str(lv)] = int(r.get("_exp") or 0)
    print("exp 组=%d" % len(exp))

    # lvl：{lg: {"min","max","caps":{lv: xp_cap}}} —— **客户端 Level 模型的
    # 每级升级阈值**（DesignLevelRow：ival_id_start..end → level_ival 行）。
    # 2026-10-16 实锤：客户端"强化完成度 %"/预览都按 xp_cap 算（緋紅丸每级
    # 100、410000 每级 500、最高级 999999=不封顶），服务器必须同模型消费经验，
    # 之前误用 item_exp 曲线（250/500/750…）当阈值 → 预览满级实际 +1、750%。
    _, lv_tab = P.table("level")
    _, iv_tab = P.table("level_ival")
    lvl = {}
    for _k, r in enh.items():
        lg = int(r.get("_levelGroup") or 0)
        if not lg or str(lg) in lvl:
            continue
        lr = lv_tab.get(lg)
        if not lr:
            continue
        lo = int(lr.get("_lvMin") or 0)
        hi = int(lr.get("_lvMax") or 0)
        s = int(lr.get("_ivalIdStart") or 0)
        caps = {}
        for i, lv in enumerate(range(lo, hi + 1)):
            ir = iv_tab.get(s + i)
            if ir:
                caps[str(lv)] = int(ir.get("_xpCap") or 0)
        lvl[str(lg)] = {"min": lo, "max": hi, "caps": caps}
    print("lvl 组=%d 例: %s" % (len(lvl), {k: lvl[k] for k in list(lvl)[:3]}))

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"equip": equip, "upg": upg, "costs": costs, "items": items,
                   "enh": enhout, "exp": exp, "pick": pick, "lvl": lvl},
                  f, ensure_ascii=False, separators=(",", ":"))
    print("已写 %s（%.1f KB）" % (OUT, os.path.getsize(OUT) / 1024.0))
    # 抽查
    e = equip.get("500001")
    print("500001:", e, "升级行:", [upg.get(str((e or {}).get("up", 0) + i)) for i in range(3)])
    print("items 65162:", items.get("65162"), "65482:", items.get("65482"))
    print("exp eg 例:", list(exp.items())[:2])


if __name__ == "__main__":
    main()
