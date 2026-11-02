# -*- coding: utf-8 -*-
"""盒子内容覆盖（Studio「盒子内容」页 ↔ 服务器，mtime 热加载）。

文件：servers/box_overrides.json

    {
      "giftbox":  {"1000251": [[1, 16, 2000], [2, 1014, 100]]},
      "itemdrop": {"86101":   [[2, 28012, 1], [1, 32, 5]]}
    }

每个 id 的值是槽位列表 [[type, id, amount], ...]：
    type 1 = 货币（16=米拉 / 32-38=七曜耀晶片 / 48=友情）
    type 2 = 物品          type 3 = 角色
    type 4 = 抽取池（id 指向 itemdrop；giftbox 的 amount=抽几次）

语义与 design 表一致：
  * giftbox：非 type4 槽全部直接发放；type4 槽随机挑一个池、抽 amount 次。
  * itemdrop：所有槽等概率抽一格；type4 继续嵌套抽。
覆盖只在 rewards.gift_row / drop_row 出口生效，因此任务礼盒、训练礼盒、
破坏箱、采掘点/宝箱、容器鉴定（class 8）全部走同一份数据。

热加载：最多每 1 秒 stat 一次；工具保存后下一场/下一次开箱即生效，
不用重启服务器。JSON 解析失败（保存到一半）时保留上一份有效数据。
"""
import io
import json
import os
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "box_overrides.json")

_SIDES = ("giftbox", "itemdrop")
_CHECK_INTERVAL = 1.0
_lock = threading.Lock()
_state = {"sig": None, "ts": 0.0,
          "data": {"giftbox": {}, "itemdrop": {}}}


def _sig():
    try:
        st = os.stat(PATH)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _clean_slots(raw):
    """把任意 JSON 值清洗成 [(type, id, amount)]。"""
    if isinstance(raw, dict):
        raw = raw.get("slots")
    out = []
    for s in raw or []:
        try:
            t, i, a = int(s[0]), int(s[1]), int(s[2])
        except (TypeError, ValueError, IndexError):
            continue
        if t <= 0 or i <= 0 or a <= 0:
            continue
        out.append((t, i, a))
    return out


def _load():
    now = time.time()
    if now - _state["ts"] < _CHECK_INTERVAL:
        return _state["data"]
    _state["ts"] = now
    sig = _sig()
    if sig == _state["sig"]:
        return _state["data"]
    data = {"giftbox": {}, "itemdrop": {}}
    try:
        with io.open(PATH, encoding="utf-8") as f:
            raw = json.load(f) or {}
    except OSError:
        # 文件不存在 = 全部还原设计值
        _state["sig"] = sig
        _state["data"] = data
        return data
    except ValueError:
        # 保存中途/手改坏了：继续用上一份，避免把玩家箱子清空
        return _state["data"]
    if not isinstance(raw, dict):
        raw = {}
    for side in _SIDES:
        src = raw.get(side) or {}
        if not isinstance(src, dict):
            continue
        for k, v in src.items():
            try:
                gid = str(int(k))
            except (TypeError, ValueError):
                continue
            data[side][gid] = _clean_slots(v)
    _state["sig"] = sig
    _state["data"] = data
    return data


def slots(side, gid):
    """返回覆盖槽位列表；None = 该表没有覆盖（用设计值）。

    空列表 [] 是有效覆盖（把盒子清空）。
    """
    try:
        gid = str(int(gid))
    except (TypeError, ValueError):
        return None
    return (_load().get(side) or {}).get(gid)


def has(side, gid):
    return slots(side, gid) is not None


def reset_cache():
    """测试/工具用：强制下次重新读文件。"""
    _state["sig"] = None
    _state["ts"] = 0.0
    _state["data"] = {"giftbox": {}, "itemdrop": {}}
