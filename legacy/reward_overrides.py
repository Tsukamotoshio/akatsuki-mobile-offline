# -*- coding: utf-8 -*-
"""奖励编辑器的「追加奖励」账本（wa244，2026-10-25）。

整合工具 Studio →「奖励编辑」页签写 servers/reward_overrides.json；
服务器按文件 mtime **热加载**（不用重启）。

结构：
{
  "version": 1,
  "tower":    {"<层号>":   {"items": {"<itemId>": 数量}, "mira": 0}},
  "training": {"<关卡id>": {"items": {...}, "mira": 0}},
  "royale":   {"<关卡id>": {"items": {...}, "mira": 0}}
}

语义：**追加**——在原有奖励之外再发一次。
  * items → items.grant（塔/训练/大乱斗都进战斗结算「獲得物一覧」）
  * mira  → currency 16（米拉），直接到账（结算面板不显示货币）
经验（分隊经验）暂不改写：训练走 _rewardExp，塔 r_exp 未实装显示。
"""
import json
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(_HERE, "reward_overrides.json")
KINDS = ("tower", "training", "royale")

_CACHE = {"mtime": None, "data": {}}


def _log(msg):
    try:
        import game_server as GS
        GS.log(msg)
    except Exception:
        pass


def load():
    """读账本（mtime 变化才重新读盘；文件缺失/损坏 → 空）。"""
    try:
        mt = os.path.getmtime(PATH)
    except OSError:
        _CACHE["mtime"] = None
        _CACHE["data"] = {}
        return _CACHE["data"]
    if _CACHE["mtime"] != mt:
        try:
            with open(PATH, encoding="utf-8") as f:
                data = json.load(f) or {}
            if not isinstance(data, dict):
                raise ValueError("reward_overrides root is not an object")
        except (OSError, ValueError) as e:
            # 2026-10-31 PR #23 复审：Studio 非原子写时可能读到半截文件。
            # 解析失败不要用 {} 顶掉上一份好数据，也不更新 mtime；下次
            # 文件写完（mtime 变化）再重试。
            _log("! [奖励覆盖] 读取失败，保留上一份配置：%s" % e)
            return _CACHE["data"]
        _CACHE["data"] = data
        _CACHE["mtime"] = mt
    return _CACHE["data"]


def entry(kind, key):
    """某内容/关卡的追加奖励条目（没有 → {}）。"""
    data = load().get(str(kind)) or {}
    if not isinstance(data, dict):
        return {}
    return data.get(str(int(key or 0))) or {}


def items(kind, key):
    """{itemId: 数量}（过滤非法值，同 id 合并）。"""
    out = {}
    raw = (entry(kind, key) or {}).get("items") or {}
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        try:
            iid = int(k)
            n = int(v)
        except (TypeError, ValueError):
            continue
        if iid > 0 and n > 0:
            out[iid] = out.get(iid, 0) + n
    return out


def mira(kind, key):
    try:
        return max(0, int((entry(kind, key) or {}).get("mira") or 0))
    except (TypeError, ValueError):
        return 0


def merge_into(dst, kind, key):
    """把追加物品合并进 dst={itemId: 数量}（用于结算预览）。返回 dst。"""
    for iid, n in items(kind, key).items():
        dst[iid] = int(dst.get(iid, 0)) + int(n)
    return dst


def grant_currency(conn, kind, key, tag=""):
    """只发米拉（物品在结算/回城路径里已经发过）。返回发放数。"""
    n = mira(kind, key)
    if n <= 0:
        return 0
    try:
        import currency as C
        C.grant(conn, 16, n)
        _log("> [奖励编辑] %s %s 追加米拉 +%s" % (tag or kind, key, n))
    except Exception as e:
        _log("! [奖励编辑] 追加米拉发放失败：%s %s" % (type(e).__name__, e))
        return 0
    return n


def grant(conn, kind, key, tag=""):
    """发放某关卡的追加物品 + 米拉。返回 {'items': {...}, 'mira': n}。"""
    got = items(kind, key)
    if got:
        try:
            import items as IT
            for iid, n in got.items():
                IT.grant(conn, iid, n)
            _log("> [奖励编辑] %s %s 追加物品：%s"
                 % (tag or kind, key,
                    "、".join("%s×%s" % (k, v) for k, v in got.items())))
        except Exception as e:
            _log("! [奖励编辑] 追加物品发放失败：%s %s"
                 % (type(e).__name__, e))
            got = {}
    n = grant_currency(conn, kind, key, tag=tag)
    return {"items": got, "mira": n}
