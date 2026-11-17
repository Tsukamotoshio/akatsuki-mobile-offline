"""邮件（PlayerMail）：列表、未读数、领取、全部领取、删除、全部删除。规则和存档见 services/mail。

上行 PlayerMailServerCmd(uint cmd, ulong id, List<uint>, List<string>)；id 是客户端托管 AsyncOp 的 id，原样回传（u64 桶）：
  1 列表 → 2 [错误码, 是否最后一片] + [邮件 JSON 数组]（太长就分片，前面的片是 0、最后一片是 1）
  3 未读数 → 4 [0, 未读数]（u32 第二组必须有两个数）
  5 领取 ["邮件 uid"] → 6 [错误码] + ["uid"]；7 全部领取 → 8 [错误码] + ["[领成功的 uid]"]
  9 删除 ["uid"] → 10 [0] + ["uid"]；11 全部删除 → 12 [0] + ["[删掉的 uid]"]（只删已读的；客户端按这个数组从列表移除）
领取之后：背包变化 145、货币更新，有新角色的先推整套角色同步再回应答（客户端弹提示前角色表里要有这个角色）；成就计数还在旧实现（桥）。
系统邮件（开服礼包、GM 发的、活动邀请）由旧实现往 mails 里加，这里只管读和领。
"""
import copy
import json
import logging

from ..core.context import SEGMENT
from ..ids import C_BACKPACK, C_MAIL, S_MAIL
from ..services import bag as B
from ..services import currency as CUR
from ..proto import MODULES
from ..services import mail as ML
from ..services.rewards import Rewards

M = MODULES["mail"]
log = logging.getLogger(__name__)
LIST, UNREAD, RECEIVE, RECEIVE_ALL, DELETE, DELETE_ALL = 1, 3, 5, 7, 9, 11
SAVE_KEYS = ()
KEYS = ("mails", "roles_owned", "role_dupes", "role_base_gone", "role_uid_override", "role_dupe_serial", "role_lv", "role_attr_bonus",
        "role_luck", "role_locked", "orbments", "equip_items", "items", "item_slot_next", "role_max_extra", "role_book", "equip_lv",
        "equip_ovr", "star_plates", "kizuna", "currencies", "backpack_buys", "deploy", "team_sub")


def register(router):
    def reply(ctx, rid, cmd, errno_u32, strs):
        ctx.send(C_MAIL, u32=[[cmd], list(errno_u32)], u64=[[rid]], strs=[list(strs)])

    def rid_of(rpc):
        return rpc.u64[0][0] if rpc.u64 and rpc.u64[0] else 0

    @router.route(S_MAIL, UNREAD)
    def unread(ctx, rpc):
        reply(ctx, rid_of(rpc), 4, [0, ML.unread(ctx.session)], [])

    @router.route(S_MAIL, LIST)
    def listing(ctx, rpc):
        items = [json.dumps(ML.list_item(m), ensure_ascii=False) for m in ctx.session.get("mails") or []]
        chunks, cur, size = [], [], 2
        for text in items:
            if cur and size + len(text.encode("utf-8")) + 1 > SEGMENT:
                chunks.append(cur)
                cur, size = [], 2
            cur.append(text)
            size += len(text.encode("utf-8")) + 1
        chunks.append(cur)
        for i, part in enumerate(chunks):
            reply(ctx, rid_of(rpc), 2, [0, int(i == len(chunks) - 1)], ["[" + ",".join(part) + "]"])

    def finish(ctx, work, result, teams):
        for key in KEYS:
            if key in work:
                ctx.put(key, work[key])
        if result["roles"]:
            ctx.put("_orbment_dirty", True)
        if result["changes"]:
            u32, u64, strs = B.change_rpcs(work, result["changes"], B.equipped_slots(work.get("orbments")))
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        for update in result["updates"]:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)
        if result["roles"]:
            ctx.put("teams", teams)
            ctx.defer(lambda: ctx.legacy["roles_sync"](teams))
            ctx.defer(ctx.legacy["level_messages"])
            ctx.defer(lambda: ctx.legacy["roles_got"](result["roles"]) or [])

    def work_copy(ctx):
        return {k: copy.deepcopy(ctx.session[k]) for k in KEYS if k in ctx.session}

    def rewards(ctx):
        return Rewards(ctx.design.table("giftbox"), ctx.design.table("itemdrop"))

    @router.route(S_MAIL, RECEIVE)
    def receive(ctx, rpc):
        uid = rpc.strs[0][0] if rpc.strs and rpc.strs[0] else ""
        work = work_copy(ctx)
        try:
            result = ML.receive(ctx.design, work, uid, rewards(ctx))
        except ML.Refused as e:
            log.info("领邮件 %s 没成功：%d", uid, e.errno)
            return reply(ctx, rid_of(rpc), 6, [e.errno], [uid])
        except Exception:
            log.exception("领邮件出错")
            return reply(ctx, rid_of(rpc), 6, [ML.UNKNOWN_ERROR], [uid])
        finish(ctx, work, result, ctx.legacy["roles_teams"](ctx.state("teams")) if result["roles"] else None)
        reply(ctx, rid_of(rpc), 6, [0], [uid])

    @router.route(S_MAIL, RECEIVE_ALL)
    def receive_all(ctx, rpc):
        work = work_copy(ctx)
        try:
            errno, uids, result = ML.receive_all(ctx.design, work, rewards(ctx))
        except Exception:
            log.exception("全部领取出错")
            return reply(ctx, rid_of(rpc), 8, [ML.UNKNOWN_ERROR], ["[]"])
        finish(ctx, work, result, ctx.legacy["roles_teams"](ctx.state("teams")) if result["roles"] else None)
        reply(ctx, rid_of(rpc), 8, [errno], [json.dumps(uids)])

    @router.route(S_MAIL, DELETE)
    def delete(ctx, rpc):
        uid = rpc.strs[0][0] if rpc.strs and rpc.strs[0] else ""
        work = {"mails": ctx.state("mails", [])}
        ML.delete(work, uid)
        ctx.put("mails", work["mails"])
        reply(ctx, rid_of(rpc), 10, [0], [uid])

    @router.route(S_MAIL, DELETE_ALL)
    def delete_all(ctx, rpc):
        work = {"mails": ctx.state("mails", [])}
        uids = ML.delete_all(work)
        ctx.put("mails", work["mails"])
        reply(ctx, rid_of(rpc), 12, [0], [json.dumps(uids)])
