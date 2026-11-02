"""生成 shop_events.json：地图商店事件 → store → OpenShop 触发器的映射。

背景：运行时（game_server 的 uv run python）没有 UnityPy，所以 shops.py
不能现场读设计表——这里离线算好（逻辑见原 shops.py 注释）。

⑮⁸（2026-10-15）重写：用户报"柏斯的工房商店打不开，顺便查查其他城市的一起修"。
全量扫描了 district_event × store（_tmp_shop9/10）后发现两个问题：
  ① 名字规则有错配：14004《商店》(icon512=雑貨) 被塞给了 store 41（武器，
     因为 41 的招呼语"武器商店へようこそ"也含"商店"二字且先被命中）。
  ② 大量城市的商店 NPC 名字不含关键词（オーブメント工房/メルダース工房/
     エーデル百貨店…），名字规则整个漏掉 → 事件落到 [4][0]（点击无反应）。
所以现在改成**显式全量表**（逐条人工核对 icon/类型/招呼语）：

  icon 含义（全表统计反推）：508=空港 509=工房 510=武器 511=交換屋
  512=雑貨 515=出航 516=探索地 519/520=任务追踪标记 522=特販ショップ。
  store._storeType：1=武器商店 2=工房 3=雑貨商店 4=交換屋（招呼语实锤）。

触发器侧：6 个城市的店有 OpenShop 触发器（11-17/21-24/41-44/16/301/303），
但 **32（ボース工房）/52（ツァイス工房）/62（ロレント工房）/72 没有**——
客户端 trigger 表里根本没有这些行 → 原版服务端也开不了这几家店，需要
给客户端打补丁（tools\\shopfix\\build_shop_triggers.py 往 design_8 里加
27032/27052/27062/27072 行）。这里 SHOP_TRIGGER_ADD 把它们并进映射表。

产物：{"event_shop": {...}, "shop_trigger": {...}} → servers\\shop_events.json
用法：uv run --with "UnityPy==1.25.4" python servers\\build_shop_events.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import peek_quest as P

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "shop_events.json")

# 显式全量表（2026-10-15 全量核对；键=district_event id，值=store id）。
EVENT_SHOP = {
    # ── クロスベル市（101）──
    10003: 12,   # オーバルストア《ゲンテン》 工房（合成）
    10004: 13,   # 《タリーズ商店》雑貨
    10005: 14,   # 交換屋《ナインヴァリ》
    10008: 15,   # 《特販ショップ》（临时特卖店）
    10011: 17,   # 修理屋《ギヨーム工房》→ 専属武器交換屋（17）
    10013: 16,   # スペシャルショップ（限定品）
    # ── 王都（201）──
    12002: 21,   # ヴァイス武器商会
    12003: 22,   # ウィンガルド工房
    12004: 23,   # エーデル百貨店（icon512 雑貨）
    12005: 24,   # 交換屋
    12007: 15,   # 《特販ショップ》
    # ── ボース（301）──（此城只有工房+特販两家）
    13002: 32,   # オーブメント工房
    13003: 15,   # 《特販ショップ》
    # ── 公都（401）──
    14002: 41,   # 武器商会
    14003: 42,   # オーブメント工房
    14004: 43,   # 商店（icon512 雑貨）※旧规则错配给 41 的修正
    14005: 44,   # 交換屋
    14007: 15,   # 《特販ショップ》
    # ── ツァイス（501）──
    15002: 52,   # オーブメント工房
    15003: 15,   # 《特販ショップ》
    # ── ロレント（601）──
    16003: 62,   # メルダース工房
    16006: 15,   # 《特販ショップ》
    # ── マインツ近郊（701）──
    17002: 72,   # オーブメント工房
    17003: 15,   # 《特販ショップ》
    # ── その他 ──
    19002: 15,   # 《特販ショップ》（901）
    # ── quest 追踪标记变体（icon519/520，剧情态点同一家店）──
    51302: 12, 51303: 12, 51304: 12, 53115: 12,
    115802: 12, 115803: 13, 115806: 12,
}

# 手动补的 OpenShop 触发器（客户端 design_8 里没有、由 shopfix 补丁添加）。
SHOP_TRIGGER_ADD = {32: 27032, 52: 27052, 62: 27062, 72: 27072}


def main():
    _, trg = P.table("trigger")
    shop_trigger = {}
    for tid, t in trg.items():
        if t.get("_aOpenShopEnabled"):
            shop_trigger.setdefault(str(int(t.get("_aOpenShopId") or 0)),
                                    int(tid))
    shop_trigger.update({str(k): v for k, v in SHOP_TRIGGER_ADD.items()})

    event_shop = {str(e): s for e, s in EVENT_SHOP.items()}

    # 校验：每个事件指向的店必须存在、且该店有触发器（否则点了也没反应）。
    _, store = P.table("store")
    miss = []
    for e, s in sorted(event_shop.items()):
        if int(s) not in {int(k) for k in store.keys()}:
            miss.append("event %s -> store %s 不存在" % (e, s))
        elif str(s) not in shop_trigger:
            miss.append("store %s 没有 OpenShop 触发器（事件 %s）" % (s, e))
    if miss:
        raise SystemExit("映射表校验失败：\n  " + "\n  ".join(miss))

    data = {"event_shop": event_shop, "shop_trigger": shop_trigger}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print("写出 %s：事件 %d 个 / 商店触发器 %d 个" % (OUT, len(event_shop),
                                                     len(shop_trigger)))
    for e in ("13002", "13003", "15002", "16003", "17002", "14004", "12004"):
        s = event_shop.get(e)
        print("  ev %s -> shop %s -> trigger %s" % (e, s, shop_trigger.get(str(s))))


if __name__ == "__main__":
    main()
