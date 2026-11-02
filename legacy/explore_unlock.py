# -*- coding: utf-8 -*-
"""普通探索地解锁门（③⁵⁹ 2026-10-15）。

用户："查看探索地列表不同难度的出现条件……否则有的究极的回路如果初期就能
拿到不太行"。考证结论与裁定（细节见 explore_unlock.json 的 _note）：

  * 站点级门 = 前置主线/支线任务完成 +（后期站点）分隊等级——触发器
    20301-20321/20351-20371 实锤（如 ジオフロントB 需 任务204、リッター
    需 任务205+分隊Lv16）。已通关过的 section 永远保持解锁（grandfather，
    旧档/测试期清过的不会被锁回去）。
  * 难度/关卡级门 = **逐级推进**（用户 2026-10-15 定案）：站点内按
    [中級-1..N, 上級-1..N, 究極-1..N]（= section 升序）线性链——第一关随
    站点解锁，其余需前一关已通关。
  * 未解锁的 section 在列表里发 enable=false —— 客户端（InstanceList.
    CheckEnable）会把它们**直接隐藏**（原版就没有"灰显"状态；能做出来的
    只有"解锁后才出现"）。

实现口径：本模块只回答"这个 section 现在解锁了吗"。dungeon.GetList 把它
写进 InstanceListData。"8"（enable）。任何异常一律 **fail-open**（返回 True）
——宁可多放一个，不能把玩家的列表整没了。
"""
import json
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
_DATA = None          # explore_unlock.json 原文
_SITES = None         # {site_key: site_dict}
_RANGES = None        # [(lo, hi, site_key)] 升序
_CHAINS = None        # {site_key: [section,...] 升序}


def _load():
    global _DATA, _SITES, _RANGES, _CHAINS
    if _DATA is not None:
        return
    try:
        with open(os.path.join(_HERE, "explore_unlock.json"),
                  encoding="utf-8") as f:
            _DATA = json.load(f)
    except (OSError, ValueError):
        _DATA = {"sites": {}}
    _SITES = _DATA.get("sites") or {}
    ranges = []
    chains = {}
    for key, st in _SITES.items():
        secs = []
        for a, b in (st.get("sections") or []):
            ranges.append((int(a), int(b), str(key)))
            secs.extend(range(int(a), int(b) + 1))
        chains[str(key)] = sorted(secs)
    ranges.sort()
    _RANGES = ranges
    _CHAINS = chains


def site_of(section):
    """section 属于哪个站点（site_key 字符串）；不属于探索地表 → None。"""
    _load()
    try:
        sec = int(section)
    except (TypeError, ValueError):
        return None
    for lo, hi, key in _RANGES:
        if lo <= sec <= hi:
            return key
    return None


def chain_of(site_key):
    """站点内的关卡链（升序 = [中-1..N, 上-1..N, 究-1..N]）。"""
    _load()
    return list(_CHAINS.get(str(site_key)) or [])


def cleared_set(conn):
    """已通关 section 集合：dgn_cleared（首通标记）∪ dgn_ranks（评价账）。

    两者口径略有出入（rank 可能比 cleared 先有/后补），并集最稳。
    """
    out = set()
    try:
        for s in (conn.state.get("dgn_cleared") or []):
            out.add(int(s))
    except (TypeError, ValueError):
        pass
    try:
        for s in (conn.state.get("dgn_ranks") or {}).keys():
            out.add(int(s))
    except (TypeError, ValueError):
        pass
    return out


def site_unlocked(conn, site_key):
    """站点门：前置任务（+附加任务）完成 且 分隊等级达标。"""
    _load()
    st = _SITES.get(str(site_key)) or {}
    try:
        import quests as _Q
        rq = int(st.get("require_quest") or 0)
        if rq and not _Q.done(conn, rq):
            # ★ 2026-10-26 用户实报「接了東ボース街道探索任务，探索地列表空」：
            #   离线服 h_quest 257 不校验前置，玩家可能先接了本站的【探索】
            #   委托（site 数据里的 qid，如 10501），前置主线（104
            #   詐欺事件の調査(2)）却还没做 → 站点门不过 → 6 个 section
            #   全部 enable=false，客户端直接隐藏成空列表，任务卡死。
            #   委托本身就是"去这个探索地"的邀请，已接取/已完成时放行本站；
            #   逐级推进链仍然生效（只开第一关）。
            oq = int(st.get("qid") or 0)
            if not (oq and (_Q.started(conn, oq) or _Q.done(conn, oq))):
                return False
        eq = int(st.get("extra_quest") or 0)
        if eq and not _Q.done(conn, eq):
            return False
    except Exception:
        return True                      # fail-open（见模块头）
    try:
        import leveling as _LV
        if int(st.get("min_lv") or 0) > int(_LV.level_of(conn) or 0):
            return False
    except Exception:
        pass
    return True


def section_enabled(conn, section):
    """该 section 是否解锁（列表 enable）。未登记的 section 一律放行。"""
    site = site_of(section)
    if site is None:
        return True
    cl = cleared_set(conn)
    try:
        sec = int(section)
    except (TypeError, ValueError):
        return True
    if sec in cl:
        return True                      # grandfather：通关过的永锁不回去
    if not site_unlocked(conn, site):
        return False
    chain = _CHAINS.get(site) or []
    if sec not in chain:
        return True
    i = chain.index(sec)
    if i == 0:
        return True
    return chain[i - 1] in cl             # 逐级推进：前一关已通关


def first_s_bc(section):
    """该 section 所在（站点,难度档）的初回 S 評価 BC 额；无站点数据 → None。

    档位按站点时代（sWIKI 一覧表实锤）：早期 30/60/90、中期 37/75/112、
    后期 45/90/135；难度档 = dgn_section_info._secType（1 中 / 2 上 / 3 究）。
    """
    _load()
    site = site_of(section)
    if site is None:
        return None
    eras = _DATA.get("first_s_bc") or {}
    era = None
    for name in ("era_early", "era_mid", "era_late"):
        e = eras.get(name) or {}
        if str(site) in [str(x) for x in (e.get("sites") or [])]:
            era = e
            break
    if not era:
        return None
    tier = 1
    try:
        import design as _D
        tier = int((_D.section(int(section)) or {}).get("_secType") or 1)
    except Exception:
        tier = 1
    return int(era.get({1: "mid", 2: "high", 3: "ultimate"}.get(tier, "mid"),
                       era.get("mid") or 30))


def unlock_report(conn, sections):
    """给日志用：(已解锁数, 锁定数, 首个锁定原因)。不抛异常。"""
    try:
        en = sum(1 for s in sections if section_enabled(conn, s))
        locked = len(sections) - en
        reason = ""
        if locked:
            for s in sections:
                if not section_enabled(conn, s):
                    site = site_of(s)
                    st = _SITES.get(site) or {}
                    reason = ("site%s(%s) quest%s/Lv%s" %
                              (site, st.get("name"), st.get("require_quest"),
                               st.get("min_lv")))
                    break
        return en, locked, reason
    except Exception:
        return len(sections), 0, ""
