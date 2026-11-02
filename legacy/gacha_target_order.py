# -*- coding: utf-8 -*-
"""卡池目标角色排序（2026-10-27 用户第 2 条）。

客户端角色一览 `UISupportBookIntroDetail.SetData` 按
`(稀有度降序, 原列表顺序)` 排序，原列表来自 design_2 `gacha` 行的
`_role` 数组。想让目标角色排在同稀有度的第一页第一位，必须把它们
排到该稀有度 chunk 的最前面（目标顺序优先）。

本模块只依赖标准库，服务器自测和 tools/gachafix 共用。
"""


def reorder_pool_targets(pool, targets):
    """返回新的 pool：每个稀有度列表里目标角色按 targets 顺序排最前。

    * 只改顺序，不改权重/成员；
    * 非目标角色保持原相对顺序（Python sort 稳定）；
    * targets 里不在 pool 的 role 忽略。
    """
    rank = {}
    for i, r in enumerate(targets or []):
        try:
            rank[int(r)] = i
        except (TypeError, ValueError):
            continue
    out = {}
    for k, entries in (pool or {}).items():
        lst = list(entries or [])
        try:
            lst.sort(key=lambda x: rank.get(int(x[0]), 10 ** 9))
        except (TypeError, ValueError, IndexError):
            pass
        out[k] = lst
    return out
