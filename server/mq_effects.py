# -*- coding: utf-8 -*-
"""核心回路（マスタークオーツ）特殊效果规则表。

`mq_effects.json` 由 `build_mq_effects.py` 从 design 的 quartz 文本解析
生成。数据层没有 skill/status 连线（原版由服务器代码实现），这里用解析
出的组件驱动 battle 的通用效果。
"""
import json
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
_DATA = None


def _load():
    global _DATA
    if _DATA is None:
        with open(os.path.join(_HERE, "mq_effects.json"), encoding="utf-8") as f:
            _DATA = json.load(f)
    return _DATA


def quartz_id_of(conn, uid):
    """uid 当前装备的 M 石英 → quartz id（0=没装/解析失败）。"""
    try:
        m = (conn.state.get("orbments") or {}).get(str(uid)) or {}
        miid = int(m.get("master_iid") or 0)
        if not miid:
            return 0
        import design as D
        row = (D.table("item") or {}).get(str(miid)) or {}
        return int(row.get("_param1") or 0)
    except Exception:
        return 0


def effects_of(conn, uid):
    """uid 当前 M 石英的解析效果列表（没有则 []）。"""
    qid = quartz_id_of(conn, uid)
    if not qid:
        return []
    rec = (_load().get("quartz") or {}).get(str(qid)) or {}
    return rec.get("effects") or []


def record_of(quartz_id):
    return (_load().get("quartz") or {}).get(str(int(quartz_id or 0))) or {}
