# -*- coding: utf-8 -*-
"""登录奖励（PlayerLoginBonus / UILoginBonus）。

③⁸⁴（2026-10-21 用户："登录ボックス点了没反应，把这个功能修复一下"）

根因
----
客户端点登录ボックス → PanelBulletin.OpenLoginBonus →
UILoginBonus.ShowRewardUIFromBeginning → GetNextValidMethodIndex：
  ① 组必须在 prefab `_displayMethods` 里（实测 4 项：组 2 / 8 / 67 / 65）
  ② PlayerLoginBonus.GroupData 必须含该组（= SyncRply 的 group_data）
  ③ design login_bonus 里有该组、且未超过最终日
旧服务器固定回 `group_data:[]` → 永远 -1 → ClosePanel()，看起来"点了没反应"。

组
--
  group 2 = 累计登录 3304 天（prefab 第 1 页签，ShowDuration=0）
  group 8 = 每月 28 天（Toggle_Monthly，cycle=1）
  67 / 65 在 design 表里不存在 → 客户端自动跳过（不能下发，否则
  AllLoginBonusGroupChecked 恒 false，每天登录都自动弹窗）。
  1001 / 1002 不在 _displayMethods，同样不下发。

领奖
----
UILoginBonus.ShowRewardList 末尾会**自动**发 LoginBonusCheckedReq（cmd17，
intargs=[group]）；服务器必须回 18 [0, group] 并发放当天 mail._gift 指向的
giftbox 奖励，否则客户端 AsyncOp 20s 超时（"操作失敗"）。
`l_checked` 客户端不读，固定 0。

状态（SAVE_KEYS 的 "login_bonus"）
---------------------------------
  {"cycle": <JST 06:00 日序号>,
   "groups": {"2": {"day": n, "checked": n}, "8": {...}}}
  day     = 登录天数（新的一天首次 Sync 时 +1；group 8 到 28 后回到 1）
  checked = 已领到第几天（0=未领）。day 前进后自然变成"未领"。
"""
import calendar
import datetime
import json
import os
import time

import game_server as GS

_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "login_bonus_data.json")
_DATA = None

GROUPS = (2, 8)          # 与 prefab _displayMethods + design 表的交集
COUNT_PER_PAGE = 28      # UILoginBonus._DEAFAULT_MAX_COUNT
_JST_OFFSET = 9 * 3600
_DAY_START_OFFSET = 6 * 3600
_CYCLE_SECONDS = 86400


def data():
    global _DATA
    if _DATA is None:
        try:
            with open(_PATH, encoding="utf-8") as f:
                _DATA = json.load(f)
        except (OSError, ValueError) as e:
            GS.log("! 登录奖励表读取失败：%s %s" % (type(e).__name__, e))
            _DATA = {"groups": {}}
    return _DATA


def _cycle_index():
    return int((time.time() + _JST_OFFSET - _DAY_START_OFFSET)
               // _CYCLE_SECONDS)


def _cycle_remain():
    return _CYCLE_SECONDS - int(
        (time.time() + _JST_OFFSET - _DAY_START_OFFSET) % _CYCLE_SECONDS)


def _cycle_start_epoch():
    return (_cycle_index() * _CYCLE_SECONDS - _JST_OFFSET
            + _DAY_START_OFFSET)


def _month_end_epoch():
    """下一个月的 1 日 06:00（JST）→ epoch 秒（group 8 的显示期限）。"""
    now = datetime.datetime.utcfromtimestamp(time.time() + _JST_OFFSET)
    if now.month == 12:
        y, m = now.year + 1, 1
    else:
        y, m = now.year, now.month + 1
    end = datetime.datetime(y, m, 1, 6, 0, 0)
    return calendar.timegm(end.timetuple()) - _JST_OFFSET


def _st(conn):
    st = conn.state.get("login_bonus")
    if not isinstance(st, dict):
        st = {}
        conn.state["login_bonus"] = st
    groups = st.get("groups")
    if not isinstance(groups, dict):
        groups = {}
        st["groups"] = groups
    return st


def _roll(conn):
    """登录日推进：新的一天（JST 06:00）每个组 +1 天，checked 保留旧值。"""
    st = _st(conn)
    cur = _cycle_index()
    groups = st["groups"]
    if not st.get("cycle"):
        st["cycle"] = cur
        for gid in GROUPS:
            g = groups.setdefault(str(gid), {})
            if int(g.get("day") or 0) <= 0:
                g["day"] = 1
            if "checked" not in g:
                g["checked"] = 0
        return st
    if int(st.get("cycle") or 0) != cur:
        for gid in GROUPS:
            g = groups.setdefault(str(gid), {"day": 1, "checked": 0})
            final = int((data()["groups"].get(str(gid)) or {})
                        .get("final_day") or 1)
            day = int(g.get("day") or 1)
            if gid == 8:
                if day >= final:        # 月度循环回第 1 天（重新可领）
                    day = 1
                    g["checked"] = 0
                else:
                    day += 1
            else:
                day = min(final, day + 1)              # 累计登录封顶
            g["day"] = day
        st["cycle"] = cur
    return st


def _group_payload(conn, gid, st):
    g = st["groups"].setdefault(str(gid), {"day": 1, "checked": 0})
    day = max(1, int(g.get("day") or 1))
    checked = int(g.get("checked") or 0)
    start = _cycle_start_epoch()
    if gid == 8:
        end = _month_end_epoch()
        cycle = 1
    else:
        end = start + _CYCLE_SECONDS
        cycle = 0
    return {
        "group": gid,
        "day_count": day,
        "duration_s": int(start),
        "duration_e": int(end),
        "reward_day": day,
        "checked": 1 if checked == day else 0,
        "count_per_page": COUNT_PER_PAGE,
        "cycle": cycle,
    }


def _grant_daily_friend_points(conn):
    """在线版每日友情点（JST 06:00 周期，SAVE_KEYS 防重复）。"""
    try:
        import server_config as SC
        if not (SC.ONLINE or SC.ONLINE_RULES):
            return 0
        amount = int(getattr(SC, "FRIEND_POINT_DAILY", 0) or 0)
        if amount <= 0:
            return 0
        day = _cycle_index()
        st = conn.state.get("friend_point_daily")
        if isinstance(st, dict) and int(st.get("day") or 0) == day:
            return 0
        conn.state["friend_point_daily"] = {"day": day}
        import currency as CUR
        CUR.grant(conn, 48, amount)
        GS.log("> [友情点] 每日 +%d（JST 06:00 周期）" % amount)
        return amount
    except Exception as e:
        GS.log("! [友情点] 每日发放失败：%s %s" % (type(e).__name__, e))
        return 0


def sync_json(conn):
    """SyncRply 的 JSON 串。"""
    _grant_daily_friend_points(conn)
    st = _roll(conn)
    payload = [_group_payload(conn, gid, st) for gid in GROUPS
               if str(gid) in (data().get("groups") or {})]
    out = {"group_data": payload,
           "l_checked": 0,
           "active": 1,
           "second": int(_cycle_remain())}
    return json.dumps(out, ensure_ascii=False)


def _reward_entry(group, day):
    ds = ((data().get("groups") or {}).get(str(group)) or {}).get("days") or {}
    return ds.get(str(day))


def handle_checked(conn, group):
    """cmd17：标记当天已领 + 发 giftbox。返回 (ok, day)。"""
    st = _roll(conn)
    g = st["groups"].get(str(group))
    if not g:
        GS.log("! 登录奖励：未知组 %s" % group)
        return False, 0
    day = max(1, int(g.get("day") or 1))
    if int(g.get("checked") or 0) == day:
        GS.log("> 登录奖励：组 %s 第 %d 天已领" % (group, day))
        return True, day
    ent = _reward_entry(group, day)
    gift = int((ent or {}).get("gift") or 0)
    if not ent:
        GS.log("! 登录奖励：组 %s 第 %d 天无设计数据" % (group, day))
        return False, day
    if not gift:
        GS.log("! 登录奖励：组 %s 第 %d 天没有礼盒" % (group, day))
        return False, day
    try:
        import rewards as RW
        res = RW.resolve_group(gift)
        if not res or not any(
                (res.get(key) or {}) for key in ("currency", "items", "roles")):
            GS.log("! 登录奖励：giftbox %s 解析为空" % gift)
            return False, day
        RW.grant_result(conn, res,
                        tag="登录奖励组%s第%d天" % (group, day))
    except Exception as e:
        GS.log("! 登录奖励发放失败：%s %s" % (type(e).__name__, e))
        return False, day
    g["checked"] = day
    GS.log("> 登录奖励：组 %s 第 %d 天领取（mail %s / gift %s）"
           % (group, day, (ent or {}).get("mail"), gift))
    return True, day
