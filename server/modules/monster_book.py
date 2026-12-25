"""魔獣図鑑 + 戦闘手帳（PlayerMonsterBook）。

协议（手游 dump 枚举，和 PC 相同）：
  上行 MeetList=256 / WatchList=257 / CombatInfoAll=258（登录时各发一次）；
  下行 512 MeetList / 513 WatchList：{"data": {role id: 遭遇次数 / true}}，可以分片，u32 参数 1 = 最后一片；
       514 MeetChanged [role id, 次数] / 515 WatchChanged [role id]：战斗中实时登记；
       516 CombatInfoAll：恰好 15 个 int 的数组（CombatRecordData.SetData，个数不对整段丢弃）；
       517 CombatInfoPart：同形的增量数组（AddData，战斗后实时刷新手帳）。
图鉴的键是 role id（客户端 IsMeeted / IsWatched 按 DesignRoleRow.Id 查），条目 = booktabs 表
maintitle 3、titlelevel 3 的行的 _param。条目表用手游自己的 booktabs（旧实现用 PC 导出的映射，
手游 1723 条里有 51 条 PC 没有）。

15 项计数（COUNTERS，顺序 = CombatRecordData 字段序）：战斗的在开战、胜利时记（累積、一般、強行突破、先制、奇襲被害、
勝利、ボス撃破），战斗中的（S-Break、回避反撃、アーツ解除）按每个请求记；ダンジョン由副本记，武術大会由它自己记；「奇襲攻撃」没有来源。
最高排名不是累加的（客户端 AddData 对第 15 项非 0 就直接覆盖），combat 事件的 rank 给了就是它。

登记规则按原版（手游 wiki「戦闘手帳」：看全部情报要用クラフト / アーツ「アナライズ」解析；主线、支线的敌人
不解析也显示全部）：开战记遭遇，只有解析才记"已解析"。主线、支线敌人的例外是客户端自己做的
（UIMonsterRecord.SetRecord：已解析，或图鉴条目标了 meet 且遇到过就全显示）。旧实现胜利就把敌人都登记成已解析，是简化，不搬。

存档键沿用旧实现：monster_book {"meet": {role id: n}, "watch": {role id: true}}、combat_stats {计数名: n}。
下面的函数只操作这两个字典，返回要推的 [(u32, strs), …]。
"""
import json

from ..core.context import utf8_chunks
from ..ids import C_MONSTER_BOOK, S_MONSTER_BOOK
from ..services.battle_flow import WON

SYNC_MEET, SYNC_WATCH, SYNC_COMBAT = 256, 257, 258
MEET_LIST, WATCH_LIST, MEET_CHANGED, WATCH_CHANGED, COMBAT_ALL, COMBAT_PART = 512, 513, 514, 515, 516, 517
COUNTERS = ("total", "common", "breach", "victory", "dungeon", "boss", "ambush", "initiative",
            "enemy_ambush", "sbreak", "evade", "disarm", "arena", "arena_wins", "arena_rank")
BOSS = 2                                            # mob_group._mobClass（客户端 DungeonUnitMobClass.Epic）


def entries(design):
    """图鉴里有条目的 role id。"""
    return {r["_param"] for r in design.table("booktabs").values()
            if r["_maintitle"] == 3 and r["_titlelevel"] == 3}


def _dumps(v):
    return json.dumps(v, separators=(",", ":"))


def record(stats):
    return [int(stats.get(k) or 0) for k in COUNTERS]


def count(stats, deltas):
    """deltas = {计数名: 增量}。"""
    arr = [0] * len(COUNTERS)
    for k, n in deltas.items():
        stats[k] = int(stats.get(k) or 0) + n
        arr[COUNTERS.index(k)] += n
    return [([[COMBAT_PART], []], [[_dumps(arr)]])] if any(arr) else []


def opening(group):
    """开战时记哪几项：mob_group._combatState（客户端 EnCombatState）1 Raid 强行突破、2 先制、3 被奇襲，强行突破以外的算一般战斗。
    「奇襲攻撃」没有对上的状态，不记。"""
    state = group.get("_combatState")
    return {"breach": 1} if state == 1 else {"common": 1, **({2: {"initiative": 1}, 3: {"enemy_ambush": 1}}.get(state) or {})}


def best_rank(stats, rank):
    """武術大会最高排名（越小越好）：比记录好才更新，推的是排名本身。"""
    if stats.get("arena_rank") and stats["arena_rank"] <= rank:
        return []
    stats["arena_rank"] = rank
    arr = [0] * len(COUNTERS)
    arr[COUNTERS.index("arena_rank")] = rank
    return [([[COMBAT_PART], []], [[_dumps(arr)]])]


def meet(book, known, roles):
    """开战：这场的敌人各记一次遭遇（图鉴里没有的不记）。"""
    tbl, pushes = book.setdefault("meet", {}), []
    for rid in sorted(set(roles) & known):
        tbl[str(rid)] = int(tbl.get(str(rid)) or 0) + 1
        pushes.append(([[MEET_CHANGED], [rid, tbl[str(rid)]]], [[]]))
    return pushes


def watch(book, rid):
    """登记"已解析"（アナライズ、バトルスコープ）。图鉴没有条目的也记（客户端只当已解析，情报卡要用）。"""
    tbl = book.setdefault("watch", {})
    if tbl.get(str(rid)):
        return []
    tbl[str(rid)] = True
    return [([[WATCH_CHANGED], [rid]], [[]])]


def subscribe(events):
    events.on("combat", combat)
    events.on("battle_opened", battle_opened)
    events.on("battle_over", battle_over)


def _push(ctx, pushes):
    for u32, strs in pushes:
        ctx.send(C_MONSTER_BOOK, u32=u32, strs=strs)


def combat(ctx, what, seen=(), rank=0):
    stats, book = ctx.state("combat_stats", {}), ctx.state("monster_book", {})
    _push(ctx, count(stats, what) + [p for rid in seen for p in watch(book, rid)] + (best_rank(stats, rank) if rank else []))


def battle_opened(ctx, booked):
    group = ctx.design.row("mob_group", booked["group"]) or {}
    combat(ctx, {"total": 1, **opening(group)})
    _push(ctx, meet(ctx.state("monster_book", {}), entries(ctx.design), booked["roles"]))


def battle_over(ctx, booked, battle, how, reward):
    if how == WON:
        combat(ctx, {"victory": 1, "boss": int(booked["cls"] >= BOSS)})


def register(router):
    def send_list(ctx, cmd, data):
        chunks = utf8_chunks(_dumps({"data": data}))
        for i, c in enumerate(chunks):
            ctx.send(C_MONSTER_BOOK, u32=[[cmd], [int(i == len(chunks) - 1)]], strs=[[c]])

    @router.route(S_MONSTER_BOOK, SYNC_MEET)
    def sync_meet(ctx, rpc):
        send_list(ctx, MEET_LIST, ctx.state("monster_book", {}).get("meet", {}))

    @router.route(S_MONSTER_BOOK, SYNC_WATCH)
    def sync_watch(ctx, rpc):
        send_list(ctx, WATCH_LIST, ctx.state("monster_book", {}).get("watch", {}))

    @router.route(S_MONSTER_BOOK, SYNC_COMBAT)
    def sync_combat(ctx, rpc):
        ctx.send(C_MONSTER_BOOK, u32=[[COMBAT_ALL], []], strs=[[_dumps(record(ctx.state("combat_stats", {})))]])
