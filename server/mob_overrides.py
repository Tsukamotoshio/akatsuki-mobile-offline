# -*- coding: utf-8 -*-
"""战斗数值覆盖表（外置工具 tools/battle_cfg/battle_tool.py 写）。

文件：servers/mob_overrides.json
结构：
  {
    "version": 1,
    "_note": "...",
    "floors": {
      "<floorName>": {              # 例 "5055_00002"（探索地楼层文件名）
        "<uid>": {                  # 地图上那只怪的 uid（floor_mobs 的键）
          "role": 100227,           # 可选：替换怪物（模型/名称/普攻技能都跟着变）
          "lv": 5,                  # 可选：战斗等级（整场，影响 DEF/ADF 成长）
          "hp": 12345,              # 可选：血量（覆盖 floor_mobs 的 hp）
          "spd": 18.5,              # 可选：速度
          "def": 200,               # 可选：物理防御绝对值（不填按 role_stats 公式）
          "adf": 120,               # 可选：魔法防御绝对值
          "atk": 9301               # 可选：普攻技能 id（不填用该 role 的 _commonAtk）
        }
      }
    }
  }

热载入：每次 mob_spec_for 调用时按 mtime 判断是否重读，工具保存后
下一场战斗立即生效（不需要重启服务器）。
"""
import json
import os
import threading

_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "mob_overrides.json")
_lock = threading.Lock()
_cache = {"mtime": None, "data": {}}


def path():
    return _PATH


def _load():
    try:
        st = os.stat(_PATH)
    except OSError:
        return {}
    with _lock:
        if _cache["mtime"] == st.st_mtime_ns:
            return _cache["data"]
        try:
            with open(_PATH, encoding="utf-8") as f:
                data = json.load(f) or {}
        except (OSError, ValueError):
            data = {}
        _cache["mtime"] = st.st_mtime_ns
        _cache["data"] = data
    return data


def floor_overrides(floor):
    return ((_load().get("floors") or {}).get(str(floor or "")) or {})


def get(floor, uid):
    return floor_overrides(floor).get(str(uid or "")) or {}


# ---------------------------------------------------------------------------
# 2026-10-21 战斗工具扩展（用户第 6/7/8 条）：
#   * 敌方站位：uid 覆盖里的 "positions": [[x,y,dir], …]（按战斗内敌人下标）；
#   * 全场状态：楼层级 "_enemy_statuses": [{"id":…, "params":[…]}…]；
#     文本 id/数字 id 都接受（数字 = status 表 id，params 用设计值）；
#   * 敌方被动：楼层级 "_enemy_passives": [skillId, …]（skill_passives 的
#     type 3/4 技能；服务器展开成 skill_adds 里的状态）。
# ---------------------------------------------------------------------------
def floor_meta(floor):
    """楼层级字段（不含 uid 键）。"""
    return floor_overrides(floor)


def enemy_positions(floor, uid):
    return list((get(floor, uid) or {}).get("positions") or [])


def enemy_statuses(floor, uid=None):
    out = list(floor_meta(floor).get("_enemy_statuses") or [])
    if uid is not None:
        out += list((get(floor, uid) or {}).get("statuses") or [])
    return out


def enemy_passives(floor, uid=None):
    out = list(floor_meta(floor).get("_enemy_passives") or [])
    if uid is not None:
        out += list((get(floor, uid) or {}).get("passives") or [])
    return out
