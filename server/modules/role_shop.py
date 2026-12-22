"""角色商店（指名召集，PlayerRoleShop）：用角色专属的推薦状（或免换券）换指定角色。

上行 PlayerRoleShopServerCmd(uint cmd, List<uint>, List<string>)；下行 Invoke：
  272 兑换 [角色 id, 当前页签, 个数]（客户端 RequestServerExchange）→ 528 [角色 id]（客户端弹「ゲット！」并刷新列表）
      失败 65535 [错误码]（角色栏放不下还要弹文本 83）
  273 有效 id → 529，strs ['{"ids": [role_shop 行 id, …]}']（客户端 HandleValidIds 按 RoleShopIdList 解析，JSON 键 ids；
      发成裸数组客户端报 decode role shop id list json error，列表建不出来）
规则：
  - 只能换 role_shop 表里的角色（原版数据，一个角色一行；旧实现为「全角色开放」另加了行，这里不带）。
  - 兑换 n 个要 _itemCount × n 个该角色的推薦状（_itemID）；不够的部分用免换券补：_notify 带标志 4（CanUseCommon）的用「誰でも推薦状」
    （system_define 行 16 的物品），带标志 8（CanUseProCommon）的用「★5誰でも推薦状」（行 15）；都没有的只能用专属推薦状。
  - 换 n 个 = n 只实例（新角色 = 本体 + n − 1 个複製体，已有 = n 个複製体）；角色栏装不下整个拒绝，不扣东西。同成同败。
  - 限时的行（表里没有时间列，CondQuestID 是任务条件，客户端自己判断）按「限时内容默认全开」处理：有效 id = 表里全部的行。
  - 成就计数（新人訓練「指名召集」累计、みっしぃ计数）还在旧实现（桥提供者 role_named）。
"""
import json
import logging

from ..ids import C_BACKPACK, C_ROLE_SHOP, S_ROLE_SHOP
from ..services import bag as B
from ..services.role_instances import add_dupes, full_message, grant, slots_left
from ..services.role_training import Failed

log = logging.getLogger(__name__)
EXCHANGE, VALID_IDS = 272, 273
EXCHANGE_REPLY, VALID_IDS_REPLY, ERROR = 528, 529, 65535
ERR_FAILED = 1
SAVE_KEYS = ()
KEYS = ("roles_owned", "role_dupes", "role_base_gone", "role_uid_override", "role_dupe_serial", "role_lv", "role_attr_bonus",
        "role_luck", "role_locked", "orbments", "equip_items", "items", "item_slot_next", "role_max_extra", "role_book", "equip_lv", "equip_ovr",
        "star_plates", "kizuna", "backpack_buys", "ship_bonus", "_orbment_dirty",
        "deploy", "team_sub")
FLAG_COMMON, FLAG_PRO_COMMON = 4, 8
COUPON_COMMON_ROW, COUPON_PRO_ROW = 16, 15


def find_row(design, role_id):
    return next((r for _, r in sorted(design.table("role_shop").items()) if r["_roleID"] == role_id), None)


def coupon_of(design, row):
    """这一行能用的免换券物品 id（没有给 0）。"""
    for flag, define in ((FLAG_COMMON, COUPON_COMMON_ROW), (FLAG_PRO_COMMON, COUPON_PRO_ROW)):
        if row["_notify"] & flag:
            return int((design.row("system_define", define) or {}).get("_defineInt") or 0)
    return 0


def exchange(design, s, role_id, times):
    """兑换 times 个 role_id。返回 {"changes", "got_new", "used": {物品: 数}}；不行抛 Failed（s 没动）。s 是工作副本。"""
    row = find_row(design, role_id)
    if not row:
        raise Failed("角色 %d 不在指名召集里" % role_id)
    if times < 1:
        raise Failed("个数不对")
    if times > slots_left(s):
        raise Failed("角色栏放不下")
    equipped = B.equipped_slots(s.get("orbments"))
    need, item, coupon = row["_itemCount"] * times, row["_itemID"], coupon_of(design, row)
    have = B.count(s, item, equipped)
    from_soul = min(have, need)
    from_coupon = need - from_soul
    if from_coupon and (not coupon or B.count(s, coupon, equipped) < from_coupon):
        raise Failed("推薦状不够：要 %d × %d，有 %d，券 %d" % (need, item, have, coupon))
    changes, used = [], {}
    for iid, n in ((item, from_soul), (coupon, from_coupon)):
        if n:
            taken, more = B.take(s, iid, n, equipped)
            if not taken:
                raise RuntimeError("物品 %d 校验过了却扣不掉" % iid)
            changes += more
            used[iid] = n
    new = grant(s, role_id) == "new"
    extra = times - 1 if new else times
    if extra:
        add_dupes(s, role_id, extra)
    return {"changes": changes, "got_new": new, "used": used, "times": times}


def valid_ids(design):
    return sorted(design.table("role_shop"))


def register(router):
    @router.route(S_ROLE_SHOP, EXCHANGE)
    def exchange_req(ctx, rpc):
        a = (list(rpc.u32[1]) if len(rpc.u32) > 1 else []) + [0, 0, 1]
        role_id, times = a[0], max(a[2], 1)
        work = ctx.work(KEYS)
        try:
            result = exchange(ctx.design, work, role_id, times)
        except Failed as e:
            log.info("指名召集失败：%s", e)
            full = "角色栏" in str(e)
            if full:
                msg = full_message()
                ctx.send(msg[0], u32=msg[1], strs=msg[2])
            return ctx.send(C_ROLE_SHOP, u32=[[ERROR], [ERR_FAILED]], strs=[[""]])
        except Exception:
            log.exception("指名召集出错")
            return ctx.send(C_ROLE_SHOP, u32=[[ERROR], [ERR_FAILED]], strs=[[""]])
        for key, value in work.items():
            ctx.put(key, value)
        ctx.put("_orbment_dirty", True)
        teams = ctx.legacy["roles_teams"](ctx.state("teams"))
        ctx.put("teams", teams)
        if result["changes"]:
            u32, u64, strs = B.change_rpcs(work, result["changes"], B.equipped_slots(work.get("orbments")))
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        ctx.defer(lambda: ctx.legacy["roles_sync"](teams))
        ctx.defer(ctx.legacy["level_messages"])
        ctx.send(C_ROLE_SHOP, u32=[[EXCHANGE_REPLY], [role_id]], strs=[[""]])
        if result["got_new"]:
            ctx.defer(lambda: ctx.legacy["roles_got"]([role_id]) or [])
        ctx.defer(lambda: ctx.legacy["role_named"](role_id, times) or [])

    @router.route(S_ROLE_SHOP, VALID_IDS)
    def valid_ids_req(ctx, rpc):
        ctx.send(C_ROLE_SHOP, u32=[[VALID_IDS_REPLY], []], strs=[[json.dumps({"ids": valid_ids(ctx.design)}, separators=(",", ":"))]])
