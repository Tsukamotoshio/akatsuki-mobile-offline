"""背包（PlayerBackpack）：物品存储、全量同步（81 → 82）、变更推送（145）、发放 / 扣除。

规则按原版（2026-11-04 查证，见本地 docs/mobile/03-开发计划.md 5.2.2）：
  - 叠加上限按 item 表：リュック里 `_backpack_stack`，倉庫里 `_storage_stack`（装备、大师石英、星石都是 1，一件一格）；
  - 探索中获得的进リュック（客户端教学文本 4010），但 item_setting `_backpack_group` 为 0 的不能进リュック，进倉庫；
    任务物品、キューブ、灵魂、星石有自己的包，不进リュック；
    离开探索地**不**自动搬回倉庫（旧实现那样做是原作者加的）；
  - 其他获得进倉庫。倉庫的分类页签由客户端按 item_setting `_storage_group` 自己分，服务器给哪个倉庫页签号都行，
    这里沿用旧实现的 3 普通 / 4 装备 / 5 素材；
  - 新装备不滚随机词条（原作者的自创体系）。
容量（BackpackType 顺序，82 / 145 的 info 串）：リュック 20（每次 +1、最多 20 次，PC wiki）、倉庫 150（每次 +5，手游 wiki）、
  キューブ 10（手游 wiki）；其余几个包没查到，沿用旧实现的 100。倉庫最多扩到 700（手游 wiki，BUY_LIMIT）。
  扩容价格、步长客户端写死（70 BC，リュック +1 / 倉庫 +5）。飞行船给的容量在 services/bag 里加。
  满了拿不到（原版文本 2000104）暂不在发放时强制（2026-11-04 用户同意）：旧代码的商店、邮件、奖励都不先查容量，
  现在限制会"扣了钱却拿不到"；那些模块迁过来、每处先查容量后再打开。移动（25）查目标空位，满了就不动。

和旧实现共用存档 `items`（2f 导力器、2e 装备、第 3 组星石还在旧代码里，按这个格式读写，所以格式不变）：
  {键: {"a": 数量, "slot": 背包槽, "bp": 客户端页签, "loc": 石英所在处, "attr": {...}}}，键 = 物品 id，同 id 第二条起 "<id>@<槽>"；
  槽号来自 item_slot_next，单调递增；客户端物品 uid = "item-<槽>"。
  石英暂时照旧实现：bp 恒 8，另按 loc（2 リュック / 3 倉庫）发一份展示镜像，装在导力器上的只发 8。
  原版是没装的石英放倉庫、装上才进石英包（服务端 Quartz=5 → 客户端 8），2f 做导力器时改过来。
下面的函数只操作装着 items / item_slot_next 的字典 s；发生变化的记录作为 (类型列表, 槽, 物品 id, 数量, attr) 返回，
由调用方组 145 推送（change_json）。删除 = 物品 id 0（客户端按 Id==0 移除）。
"""
import json

from ..core.context import utf8_chunks
from ..ids import C_BACKPACK, S_BACKPACK
from ..services import currency as CUR
from ..services.airship import behaviors
from ..services.bag import *                                       # noqa: F401,F403（旧调用方按 backpack.X 用这些名字）
from ..services.bag import (BC_TYPE, BUY_LIMIT, EMPTY_SLOT, NO_ENOUGH_CURR, NO_MORE_EXTEND, OK, Rules, change_rpcs, count, info_rpc,
                            drop, equipped_slots, exchange, find, grant, info_json, key_iid, sell, sync_json, take, take_slot)
from ..services.equipment import Wear
from ..services.role_data import instances, sync_role_message

SYNC, SYNC_REPLY = 81, 82
WEAR, WEAR_REPLY = 33, 34
UNKNOWN, UNKNOW_ITEM = 1, 12
SAVE_KEYS = ("equip_times_v1", GAINED)
SELL, SELL_REPLY, DROP, DROP_REPLY, EXCHANGE, EXCHANGE_REPLY, BUY_CAPACITY, BUY_CAPACITY_REPLY = 3, 4, 23, 24, 25, 26, 29, 30
BUY_COST = 70                   # BC，每次扩容（客户端 BuyBackpackCapacity / BuyStorageCapacity 写死）


def wear(s, worn, currencies, rules, wear_rules, role_group, uid, eq_type, slot, iid, equipped=()):
    """穿 / 脱一件装备（规则见 services/equipment.Wear）。s 是背包，worn 是 equip_items，currencies 是货币，都原地改；
    先全部校验、算好费用，够了才动。返回 (错误码, [背包变化], [货币变化])。
    存法沿用旧实现：穿上的从背包拿掉、记在 equip_items[角色 uid][装备类型] = {iid, slot 原背包槽, attr}；
    脱下（或被换下）的按原 attr 放回倉庫（新的一格）。客户端身上那件的 uid 是 item-<原背包槽>。"""
    if eq_type not in Wear.TYPE_CLASS:
        return UNKNOWN, [], []
    mine = worn.get(uid) or {}
    if not slot and not iid:                                       # 脱下
        old = mine.pop(str(eq_type), None)
        changes = grant(s, rules, old["iid"], 1, False, old.get("attr") or {}, equipped, back=True) if old and old.get("iid") else []
        return OK, changes, []
    key, rec = find(s, slot)
    if not rec or slot in equipped:
        return EMPTY_SLOT, [], []
    if key_iid(key) != iid:
        return UNKNOW_ITEM, [], []
    if not wear_rules.fits(iid, eq_type, role_group):
        return UNKNOWN, [], []
    attr = wear_rules.attrs(iid, rec.get("attr"))
    times, updates, changes = Wear.times(attr), [], []
    if times == 0:                                                 # 回数用完：装備使用券 1 张，没有就 50 BC
        if count(s, Wear.TICKET, equipped) >= 1:
            changes += take(s, Wear.TICKET, 1, equipped)[1]
        else:
            paid, updates = CUR.spend(currencies, [(BC_TYPE, Wear.TICKET_BC)])
            if not paid:
                return NO_ENOUGH_CURR, [], []
    attr = wear_rules.attrs(iid, attr, Wear.after_wear(times))
    changes += take_slot(s, slot, 1, equipped)[1]
    old = mine.get(str(eq_type))
    if old and old.get("iid"):                                     # 换下来的回倉庫（脱下不减回数）
        changes += grant(s, rules, old["iid"], 1, False, old.get("attr") or {}, equipped, back=True)
    mine[str(eq_type)] = {"iid": iid, "slot": slot, "attr": attr}
    worn[uid] = mine
    return OK, changes, updates


def register(router):
    def rid(rpc):
        return rpc.u64[0][0] if rpc.u64 and rpc.u64[0] else 0

    @router.route(S_BACKPACK, SYNC)
    def sync(ctx, rpc):
        s = {"items": ctx.state("items", {}), "backpack_buys": ctx.state("backpack_buys", {}), "ship_bonus": ctx.session.get("ship_bonus")}
        equipped = equipped_slots(ctx.state("orbments"))
        info = info_json(s, equipped=equipped)
        chunks = utf8_chunks(sync_json(s, equipped))
        for i, c in enumerate(chunks):                 # 客户端按请求 id 拼接，u32 参数 [错误码, 1 = 最后一片]
            ctx.send(C_BACKPACK, u32=[[SYNC_REPLY], [0, int(i == len(chunks) - 1)]], u64=[[rid(rpc)]], strs=[[c, info]])

    def state(ctx):
        return {"items": ctx.state("items", {}), "item_slot_next": ctx.state("item_slot_next", 1), GAINED: ctx.state(GAINED, {}),
                "backpack_buys": ctx.state("backpack_buys", {}), "ship_bonus": ctx.state("ship_bonus", {})}

    def commit(ctx, s, changes):
        for k, v in s.items():
            ctx.put(k, v)
        if changes:
            u32, u64, strs = change_rpcs(s, changes, equipped_slots(ctx.state("orbments")))
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)

    def pay_out(ctx, currencies, updates):
        ctx.put("currencies", currencies["currencies"])
        for update in updates:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)

    def reply(ctx, rpc, cmd, err, strs=((),)):
        ctx.send(C_BACKPACK, u32=[[cmd], [0, err]], u64=[[rid(rpc)]], strs=[list(x) for x in strs])

    def args(rpc):
        return list(rpc.u32[1]) if len(rpc.u32) > 1 else []

    @router.route(S_BACKPACK, WEAR)
    def wear_req(ctx, rpc):
        a = args(rpc) + [0, 0, 0, 0]
        uid = rpc.strs[0][0] if rpc.strs and rpc.strs[0] else ""
        role = next((r for _, u, r in instances(ctx.session) if u == uid), None) if uid else None
        group = (ctx.design.row("role", role) or {}).get("_roleGroup") if role else None
        s, worn, currencies = state(ctx), ctx.state("equip_items", {}), {"currencies": ctx.state("currencies", {})}
        if group is None:
            err, changes, updates = UNKNOWN, [], []
        else:
            err, changes, updates = wear(s, worn, currencies, Rules(ctx.design), Wear(ctx.design), group, uid, a[0], a[2], a[3],
                                         equipped_slots(ctx.state("orbments")))
        if err == OK:
            commit(ctx, s, changes)
            ctx.put("equip_items", worn)
            pay_out(ctx, currencies, updates)
        ctx.send(C_BACKPACK, u32=[[WEAR_REPLY], [err]], u64=[[rid(rpc)]], strs=[[]])   # 客户端读第一个数当错误码
        if err == OK:                                              # 角色面板「身上那件」靠 561 刷新
            state_after = dict(ctx.session, items=s["items"], equip_items=worn)
            msg = sync_role_message(ctx.design, state_after, [uid], behaviors(ctx.session))
            if msg:
                ctx.send(msg[0], u32=msg[1], strs=msg[2])

    @router.route(S_BACKPACK, EXCHANGE)
    def exchange_req(ctx, rpc):
        a = args(rpc) + [0, 0, 0, 0]
        s = state(ctx)
        err, changes = exchange(s, Rules(ctx.design), a[0], a[1], a[2], a[3], equipped_slots(ctx.state("orbments")))
        if err == OK:
            commit(ctx, s, changes)                    # 先推 145 再回 26
        reply(ctx, rpc, EXCHANGE_REPLY, err)

    @router.route(S_BACKPACK, SELL)
    def sell_req(ctx, rpc):
        """手游上行：u32 [背包类型] + strs [JSON {背包槽: 数量}]（UIStorage 可以一次选多格卖；PC 版是一次一格）。"""
        a = args(rpc)
        text = rpc.strs[0][0] if rpc.strs and rpc.strs[0] else "{}"
        try:
            amounts = {int(k): int(v) for k, v in json.loads(text).items()}
        except (ValueError, AttributeError, TypeError, OverflowError):            # 不是 {槽: 数量}：当成什么都没选，下面按失败回
            amounts = {}
        s, rules, currencies = state(ctx), Rules(ctx.design), {"currencies": ctx.state("currencies", {})}
        err, changes, cur, got = sell(s, rules, ctx.design.table("cost"), a[0] if a else 0, amounts, equipped_slots(ctx.state("orbments")))
        if err == OK:
            for iid, n in got:                         # 卖石英得粉末之类：进倉庫
                changes += grant(s, rules, iid, n, False)
            commit(ctx, s, changes)
            updates = []
            for t, n in cur:
                updates += CUR.grant(currencies, t, n)[1]
            pay_out(ctx, currencies, updates)
        reply(ctx, rpc, SELL_REPLY, err)

    @router.route(S_BACKPACK, DROP)
    def drop_req(ctx, rpc):
        a = args(rpc)
        s = state(ctx)
        err, changes, dropped = drop(s, a[0] if a else 0, a[1:], equipped_slots(ctx.state("orbments")))
        if err == OK:
            commit(ctx, s, changes)
        reply(ctx, rpc, DROP_REPLY, err, [[json.dumps([list(d) for d in dropped], separators=(",", ":"))]])

    @router.route(S_BACKPACK, BUY_CAPACITY)
    def buy_capacity(ctx, rpc):
        """扩容：リュック +1 / 倉庫 +5，每次 70 BC（客户端写死的数）；到上限或 BC 不够就不扣、回错误码。"""
        a = args(rpc)
        bag = a[0] if a else 0
        s, currencies = state(ctx), {"currencies": ctx.state("currencies", {})}
        bought = int(s["backpack_buys"].get(str(bag), 0))
        if bag not in BUY_LIMIT or bought >= BUY_LIMIT[bag]:
            return reply(ctx, rpc, BUY_CAPACITY_REPLY, NO_MORE_EXTEND)
        paid, updates = CUR.spend(currencies, [(BC_TYPE, BUY_COST)])
        if not paid:
            return reply(ctx, rpc, BUY_CAPACITY_REPLY, NO_ENOUGH_CURR)
        s["backpack_buys"][str(bag)] = bought + 1
        ctx.put("backpack_buys", s["backpack_buys"])
        pay_out(ctx, currencies, updates)
        reply(ctx, rpc, BUY_CAPACITY_REPLY, OK)
        u32, u64, strs = info_rpc(s, equipped_slots(ctx.state("orbments")))
        ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)


def subscribe(events):
    events.on("login", reset_equip_times)


def reset_equip_times(ctx):
    """旧实现给所有装备写了 −1（不限回数）。每个存档登录时按表重置一次（Wear.reset）。"""
    if ctx.state("equip_times_v1"):
        return
    items, worn = ctx.state("items", {}), ctx.state("equip_items", {})
    Wear(ctx.design).reset(items, worn)
    ctx.put("items", items)
    ctx.put("equip_items", worn)
    ctx.put("equip_times_v1", 1)
