"""城市地图商店：district_event →（store → OpenShop 触发器）（运行时，纯 json）。

流（反编译实锤，2026-10-10）：
    点地图上的商店 NPC -> panel_show_npc_info 按钮
      -> S_EXPLORATION cmd32 DistrictEventCheck [eventId]
      -> 服务器推该店对应的 OpenShop 触发器（trigger 表
         _aOpenShopEnabled / _aOpenShopId，如 27012 = 开商店 12）
      -> 客户端 SceneExploration.CBTriggerEvent 看到 OpenShop 动作
         -> 打开 panel_shop(shopId)
    面板打开后自己再发 S_SHOP OpenShop=256 [shopId]
      -> 服务器回 OpenShop=512 [shopId, part=1] + str '{"products":{}}'
         （products = 每行商品的"已售数量"；空表 = 都没卖过）

映射由 build_shop_events.py 离线生成（shop_events.json）：名字规则 +
手动覆盖（见该脚本注释）。⚠️ 本模块是**运行时**代码：不要 import UnityPy /
peek_quest（game_server 的 uv 环境里没有）。
"""
import json
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
_DATA = None


def _load():
    global _DATA
    if _DATA is None:
        try:
            with open(os.path.join(_HERE, "shop_events.json"), encoding="utf-8") as f:
                _DATA = json.load(f)
        except (OSError, ValueError):
            _DATA = {}
    return _DATA


def shop_for_event(ev):
    """district_event id → store（=shop）id；0 = 不是商店事件。"""
    ev = int(ev or 0)
    if not ev:
        return 0
    return int((_load().get("event_shop") or {}).get(str(ev)) or 0)


def trigger_for_shop(shop_id):
    """开某商店的触发器 id（0 = 没有）。"""
    return int((_load().get("shop_trigger") or {}).get(str(int(shop_id or 0))) or 0)


def event_shop_trigger(ev):
    """事件 → OpenShop 触发器 id（0 = 不处理）。"""
    shop = shop_for_event(ev)
    if not shop:
        return 0
    return trigger_for_shop(shop)
