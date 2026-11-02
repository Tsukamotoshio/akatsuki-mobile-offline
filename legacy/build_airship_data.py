"""导出飞行船 / 遠征要用的设计表到 airship_data.json。

游戏服（uv run python）没有 UnityPy，所以这里预导出。价格在导出时展开：
cost 表行 → {"currency": {货币类型: 数量}, "items": {物品 id: 数量}}，
船体改装另经 upgrade 表（条件：3 = 分队等级、2 = 任务完成）。

    ship_ranks   船等级 0–50（airship_upgrade）：船型、各项基础值、升到下一级的条件和价格
    cabin_unlock 第 n 个舱位的开放条件和价格（cabin_unlock）
    cabins       舱室（cabin）：种类、等级、尺寸、持有上限、船员上限、买卖 / 改装价格、
                 设备组、配方组、加成（type / modifier / v1–v3 / limit）
    techs        设备（cabin_technology）；tech_groups：设备组 → 设备 id（cabin_technology_group）
    recipes      生产配方（cabin_recipe）：每格结果 (id, 概率, 数量)、批数上限、价格、分钟、AP
    crewmods     船员加成（crewmod）
    expeditions  遠征（expedition）；掉落 drop 是 itemdrop id，见 design_data.json

协议和规则见 docs/protocol/20-airship.md、docs/findings/05-airship.md（本地）。

用法: uv run --with UnityPy python servers/build_airship_data.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESIGN = os.path.join(ROOT, "webroot", "design")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "airship_data.json")

TABLES = ["airship_upgrade", "cabin_unlock", "cabin", "cabin_technology",
          "cabin_technology_group", "cabin_recipe", "crewmod", "expedition",
          "upgrade", "cost", "text"]


def load_tables():
    found = {}
    for r, _, fs in os.walk(DESIGN):
        for f in sorted(fs):
            try:
                env = UnityPy.load(os.path.join(r, f))
            except Exception:
                continue
            for o in env.objects:
                if o.type.name != "MonoBehaviour":
                    continue
                try:
                    d = o.read_typetree()
                except Exception:
                    continue
                nm = (d.get("m_Name") or "").lower()
                if nm in TABLES and nm not in found and d.get("_rows") is not None:
                    found[nm] = {int(row["_id"]): row for row in d["_rows"]}
                    print("抓到 %s: %d 行 (from %s)" % (nm, len(found[nm]), f))
    missing = [t for t in TABLES if t not in found]
    if missing:
        raise SystemExit("设计包里找不到：%s" % ", ".join(missing))
    return found


def main():
    T = load_tables()
    text = T["text"]

    def name(tid):
        row = text.get(int(tid or 0))
        return (row or {}).get("_text") or ""

    def cost(cid):
        """cost 行展开；0 = 免费；查不到返回 None（调用方当"不可用"）。"""
        cid = int(cid or 0)
        if not cid:
            return {"currency": {}, "items": {}}
        c = T["cost"].get(cid)
        if c is None:
            return None
        out = {"currency": {}, "items": {}}
        for t, a in zip(c["_currType"], c["_currAmount"]):
            if t:
                out["currency"][str(t)] = out["currency"].get(str(t), 0) + int(a)
        for i, a in zip(c["_itemId"], c["_itemAmount"]):
            if i:
                out["items"][str(i)] = out["items"].get(str(i), 0) + int(a)
        return out

    def upgrade(uid):
        u = T["upgrade"].get(int(uid or 0))
        if u is None:
            return None
        cond = {"level": 0, "quest": 0}
        for c, p in ((u["_condition1"], u["_param1"]), (u["_condition2"], u["_param2"])):
            if c == 3:
                cond["level"] = int(p)
            elif c == 2:
                cond["quest"] = int(p)
            elif c:
                raise SystemExit("upgrade %s 有没见过的条件类型 %s" % (uid, c))
        return dict(cond, cost=cost(u["_cost"]))

    ship_ranks = {}
    for r in T["airship_upgrade"].values():
        ship_ranks[str(r["_shipRank"])] = {
            "model": r["_shipModel"], "crew": r["_crewCount"],
            "storage": r["_storageCount"], "conserve": r["_conserveCount"],
            "backpack": r["_backpackCount"], "morale": r["_moraleCount"],
            # 当前等级这一行的价格 = 升到下一级的价格；最高级为 None
            "next": upgrade(r["_upgradePrice"]),
        }

    cabin_unlock = {
        str(r["_unlockConut"]): {"level": r["_playerLevel"], "ship_rank": r["_shipRank"],
                                 "cost": cost(r["_unlockPrice"])}
        for r in T["cabin_unlock"].values()}

    cabins = {}
    for r in T["cabin"].values():
        adds = []
        for t, m, a, b, c, lim in zip(r["_addition_type"], r["_addition_modifire"],
                                      r["_addition_v1"], r["_addition_v2"],
                                      r["_addition_v3"], r["_addition_limit"]):
            # 类型 0 的格也保留（客户端按下标对位、计算时跳过）
            adds.append({"type": t, "mod": m, "v": [a, b, c], "limit": lim})
        cabins[str(r["_id"])] = {
            "name": name(r["_cabin_name"]), "origin": r["_origin_id"],
            "rank": r["_cabin_rank"], "size": r["_cabin_size"], "type": r["_cabin_type"],
            "model": r["_cabin_model"], "have_limit": r["_have_limit"],
            "people_limit": r["_people_limit"],
            "buy_level": r["_buy_level_cap"], "buy_ship_rank": r["_buy_shiprank_cap"],
            "buy_price_id": r["_buy_price"], "buy": cost(r["_buy_price"]),
            "sale": cost(r["_sale_price"]),
            "upgrade_to": r["_upgrade_cabin_id"], "upgrade": cost(r["_upgrade_price"]),
            "tech_group": r["_implement_group"], "recipe_group": r["_produce_recipe"],
            "additions": adds,
        }

    techs = {
        str(r["_id"]): {"name": name(r["_techNameID"]), "rank": r["_techRank"],
                        "cost": cost(r["_techPrice"]), "add_type": r["_techAdditionType"],
                        "meth": list(r["_techMeth"]), "mod": list(r["_techMod"]),
                        "recipe_group": r["_techRecipe"]}
        for r in T["cabin_technology"].values()}
    tech_groups = {
        str(r["_id"]): [r["_techID%d" % i] for i in range(1, 21) if r.get("_techID%d" % i)]
        for r in T["cabin_technology_group"].values()}

    recipes = {}
    for r in T["cabin_recipe"].values():
        outs = [{"id": i, "rate": p, "stack": s}
                for i, p, s in zip(r["_recipe_id"], r["_recipe_rate"], r["_stack"])]
        recipes[str(r["_id"])] = {
            "name": name(r["_title"]), "group": r["_recipe_group"], "type": r["_recipe_type"],
            "rank": r["_recipe_rank"], "out": outs, "stack": r["_recipe_stack"],
            "stack_max": r["_recipe_stack_max"], "cost": cost(r["_recipe_price"]),
            "minutes": r["_recipe_time"], "ap": r["_recipe_ap"]}

    crewmods = {
        str(r["_id"]): {"enable": list(r["_enable_mod"]), "formula": list(r["_crewModifier"]),
                        "para1": list(r["_para1"]), "alt1": list(r["_alt1"]),
                        "para2": list(r["_para2"]), "alt2": list(r["_alt2"])}
        for r in T["crewmod"].values()}

    def ints(s):
        return [int(x) for x in str(s or "").split(",") if x.strip()]

    expeditions = {}
    for r in T["expedition"].values():
        expeditions[str(r["_id"])] = {
            "world": r["_worldID"], "section": r["_sectionID"],
            "section_lv": r["_sectionLV"], "ship_rank": r["_lockCLV"],
            "minutes": r["_costTime"],
            "mira": ints(r["_costMira"]),     # [ミラ, 运加成]
            "item": ints(r["_costItem"]),     # [物品 id, 数量, 运加成]
            "luck_mode": r["_lockMode"],      # 1 = 取成员最高运，其余 = 相加（客户端 GetLuckByUIDList）
            "exp": r["_getExp"],
            "gets": [[r["_getID1"], r["_getCount1"], r["_getLimit1"]],
                     [r["_getID2"], r["_getCount2"], r["_getLimit2"]]],
            "drop": r["_dropID"]}

    data = {"ship_ranks": ship_ranks, "cabin_unlock": cabin_unlock, "cabins": cabins,
            "techs": techs, "tech_groups": tech_groups, "recipes": recipes,
            "crewmods": crewmods, "expeditions": expeditions}
    with open(OUT, "w", encoding="utf-8") as fp:
        json.dump(data, fp, ensure_ascii=False, separators=(",", ":"))
    print("写出 %s（%.0f KB）：船等级 %d、舱位 %d、舱室 %d、设备 %d、配方 %d、遠征 %d"
          % (OUT, os.path.getsize(OUT) / 1024.0, len(ship_ranks), len(cabin_unlock),
             len(cabins), len(techs), len(recipes), len(expeditions)))


if __name__ == "__main__":
    main()
