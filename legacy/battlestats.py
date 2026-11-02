# -*- coding: utf-8 -*-
"""戦闘手帳（PlayerMonsterBook）服务端：战斗统计 + 魔獣図鑑。

背景（2026-10-11 用户报"手帐里战斗标签下的数据不计数，全是0"）：
    手帳「戦闘」页 = 戦闘手帳，数据来自 **S_MONSTER_BOOK**（不是成就）：
        请求：MeetList=256 / WatchList=257 / CombatInfoAll=258
        （客户端登录时各发一次；页面读取 PlayerMonsterBook 单例的缓存）
        回包：512 MeetList / 513 WatchList / 516 CombatInfoAll / 517 CombatInfoPart
        * MeetList  → {"data": {図鑑id: 遭遇回数}}  (MonsterBookMeetData.list)
        * WatchList → {"data": {図鑑id: true}}      (MonsterBookData.list)
          → 客户端 CombatRecordData.AddRecordNumber(count) = 手帳右上
            「情報記録数 N/1951」
        * CombatInfoAll → **恰好 15 个 int 的 JSON 数组**（CombatRecordData.SetData，
          Count!=15 直接整段丢弃 —— 这就是"全是 0"的根因：之前回的是 "[]"）
        * CombatInfoPart(517) → 同形 15 int 数组，客户端走 AddData（**增量**），
          用来在战斗后实时刷新手帳数字（推送，不需要等下次登录）。
    15 项顺序（CombatRecordData 字段序）：
        [0]累積戦闘回数 [1]一般戦闘回数 [2]強行突破 [3]戦闘勝利 [4]ダンジョン攻略
        [5]ボス撃破 [6]奇襲攻撃 [7]先制攻撃 [8]奇襲被害 [9]S-Break発動
        [10]回避反撃 [11]アーツ解除 [12]武術大会試合 [13]武術大会勝利 [14]最高排名
    本 mock 只统计有机制的五项（total/common/victory/dungeon/sbreak）；突破/
    BOSS/奇襲/回避/解除/武術大会 没有对应玩法，保持 0（诚实计数）。

魔獣図鑑映射（monster_book_map.json，构建 _incoming/_build_monster_book.py）：
    booktabs 表 maintitle=3 & titlelevel=3 的行 = 魔物条目，`_param` **直接就是
    role id**；一个 role 可能在多个分组页各有条目，取 id 最小的一条。1906 条。
    ⚠️ 客户端 `PlayerMonsterBook.IsWatched/IsMeeted` 的键是 **role id**
    （`UIMonsterRecord.SetRecord(monsterId=booktabs._param)`、
    `BattleUnit.Property.Data.id = DesignRoleRow.Id`），**不是 booktabs 行 id**。
    旧实现用行 id（100113→55008 里的 55008）当键 → 情报卡「属性有効率/
    状態変化有効率」永远 ???、図鑑遭遇数也对不上。2026-10-25 起统一用 role id，
    旧存档由 `migrate_book_ids` 自愈。

状态（进 quests.SAVE_KEYS）：
    conn.state["combat_stats"] = {key: n}（15 项里的计数）
    conn.state["monster_book"] = {"meet": {roleId: n}, "watch": {roleId: true}}
"""
import json
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
_MAP = None

# 15 项在协议数组里的下标（推送增量时用）
IDX = {"total": 0, "common": 1, "breach": 2, "victory": 3, "dungeon": 4,
       "boss": 5, "ambush": 6, "initiative": 7, "enemy_ambush": 8,
       "sbreak": 9, "evade": 10, "disarm": 11, "arena": 12,
       "arena_wins": 13, "arena_rank": 14}
_KEYS = [None] * 15
for _k, _i in IDX.items():
    _KEYS[_i] = _k


def _log(msg):
    try:
        import game_server as GS
        GS.log(msg)
    except Exception:
        pass


def _book_map():
    global _MAP
    if _MAP is None:
        try:
            with open(os.path.join(_HERE, "monster_book_map.json"),
                      encoding="utf-8") as f:
                _MAP = {int(k): int(v) for k, v in json.load(f).items()}
        except (OSError, ValueError):
            _MAP = {}
    return _MAP


def stats(conn):
    return conn.state.setdefault("combat_stats", {})


def book(conn):
    return conn.state.setdefault("monster_book", {})


def bump(conn, key, n=1):
    s = stats(conn)
    s[key] = int(s.get(key) or 0) + int(n)


def _enemy_roles(conn):
    try:
        return [int(r) for r
                in ((conn.state.get("battle_mobs") or {}).get("roles") or [])]
    except Exception:
        return []


def _push_part(conn, deltas):
    """CombatInfoPart(517)：15 项增量数组推送（客户端 AddData 实时刷新手帳）。"""
    try:
        import rpc_ids as R
        arr = [0] * 15
        for k, n in deltas.items():
            if k in IDX and n:
                arr[IDX[k]] = int(n)
        if any(arr):
            conn.push(R.C_MONSTER_BOOK, uint32=[[517], []],
                      strings=[[json.dumps(arr, separators=(",", ":"))]])
    except Exception:
        pass


def _push_change(conn, cmd, args):
    """MeetChanged(514) / WatchChanged(515) 推送（図鑑页实时登记）。"""
    try:
        import rpc_ids as R
        conn.push(R.C_MONSTER_BOOK, uint32=[[cmd], list(args)],
                  strings=[[]])
    except Exception:
        pass


def battle_start(conn):
    """战斗开始（run_auto_battle）：累積+1 / 一般+1；図鑑「遭遇」登记。"""
    bump(conn, "total")
    bump(conn, "common")
    _push_part(conn, {"total": 1, "common": 1})
    m = _book_map()
    meet = book(conn).setdefault("meet", {})
    for rid in set(_enemy_roles(conn)):
        if not m.get(rid):
            continue                    # 図鑑没有这个 role 的条目
        k = str(rid)                    # 客户端键 = role id（不是 booktabs 行 id）
        meet[k] = int(meet.get(k) or 0) + 1
        _push_change(conn, 514, [rid, meet[k]])   # MeetChanged [id, value]


def watch_role(conn, rid, push=True):
    """把一只怪登记进魔獣図鑑「watch」（情報分析/アナライズ 用）。

    2026-10-25：アナライズ（skill 360/1360）的设计效果是「敵の情報を解析」，
    对应图鉴的 Watch（客户端 `PlayerMonsterBook.IsWatched(roleId)`）——
    登记后用「目」按钮打开战斗情报卡才会显示属性有効率/状態変化有効率/
    ドロップ（客户端 `UIWatch.UpdateData`：`IsWatched(unit.Property.Data.id)`）。
    **键必须是 role id**；旧版推的是 booktabs 行 id，客户端永远查不到。
    図鑑表里没有的 role（例如世界BOSS 990300）也照推——客户端只把它当
    "已解析"，多一条 watch 记录只会让「情報記録数」+1，不影响其它页面。
    返回 role id。
    """
    try:
        rid = int(rid)
        if rid <= 0:
            return 0
        watch = book(conn).setdefault("watch", {})
        if watch.get(str(rid)):
            return rid
        watch[str(rid)] = True
        if push:
            _push_change(conn, 515, [rid])            # WatchChanged [id=role]
        return rid
    except (TypeError, ValueError):
        return 0


def battle_win(conn):
    """战斗胜利（push_end_battle win）：戦闘勝利+1；図鑑「登録」（watch）。"""
    bump(conn, "victory")
    _push_part(conn, {"victory": 1})
    m = _book_map()
    watch = book(conn).setdefault("watch", {})
    for rid in set(_enemy_roles(conn)):
        if not m.get(rid):
            continue                    # 図鑑没有条目（世界BOSS 等）
        if not watch.get(str(rid)):
            watch[str(rid)] = True
            _push_change(conn, 515, [rid])            # WatchChanged [id=role]


def migrate_book_ids(conn):
    """旧存档自愈：meet/watch 的键从 booktabs 行 id 换成 role id。

    旧版 `battle_start/watch_role/battle_win` 存的键是 booktabs 行 id
    （55008），而客户端 `IsWatched/IsMeeted` 用的是 role id（100113）。
    映射表 value=booktabs 行 id、key=role id，直接反转即可。
    返回改写的条目数（日志用）。
    """
    rev = {bid: rid for rid, bid in _book_map().items()}
    if not rev:
        return 0
    mb = book(conn)
    changed = 0
    for kind in ("meet", "watch"):
        tbl = mb.get(kind)
        if not isinstance(tbl, dict):
            continue
        new = {}
        for k, v in tbl.items():
            try:
                kk = int(k)
            except (TypeError, ValueError):
                continue
            nk = rev.get(kk, kk)
            if nk != kk:
                changed += 1
            if kind == "meet":
                new[str(nk)] = int(new.get(str(nk)) or 0) + int(v or 0)
            else:
                new[str(nk)] = True
        mb[kind] = new
    if changed:
        _log("> [戦闘手帳] 図鑑键迁移 booktabs行id→role id：%d 条" % changed)
    return changed


def dungeon_clear(conn):
    """副本通关（dungeon.GAME_COMPLETE）：ダンジョン攻略+1。"""
    bump(conn, "dungeon")
    _push_part(conn, {"dungeon": 1})


def sbreak(conn):
    """S技发动（battle.on_sbreak）：S-Break発動+1。"""
    bump(conn, "sbreak")
    _push_part(conn, {"sbreak": 1})


def record_payload(conn):
    """手帳「戦闘」页的 15 项数组（顺序 = 客户端 CombatRecordData.SetData）。"""
    s = stats(conn)
    return [int(s.get(k) or 0) for k in _KEYS]


def backfill(conn):
    """老存档自愈（quests.restore 调）：统计表还空时，用已有账本回填**下界**。

    统计 2026-10-11 才实装——此前打的战斗没记录。qb_clear_count（战斗训练
    通关数，用户实机打过）是唯一可靠的战斗账本：每场训练 = 一次一般战斗 +
    一次胜利 → total/common/victory 各回填该值（剧情战没数进去，是下界
    近似，宁可偏低不可虚高）。返回回填值（0 = 没回填）。
    """
    if conn.state.get("combat_stats"):
        return 0
    try:
        n = int(conn.state.get("qb_clear_count") or 0)
    except (TypeError, ValueError):
        n = 0
    if n <= 0:
        return 0
    st = stats(conn)
    st["total"] = n
    st["common"] = n
    st["victory"] = n
    _log("> [戦闘手帳] 回填历史战斗 %s 场（qb_clear_count 下界近似）" % n)
    return n
