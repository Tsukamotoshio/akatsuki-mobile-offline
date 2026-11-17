"""扭蛋（PlayerGacha）。规则和存档见 services/gacha_pools（清单、同步数据）、services/gacha_draw（抽）和 services/gacha（概率）。
现在接管的：1 抽、5 有效池、12 池数据、3 抽过的角色、25 次数记录；BOX 的最后一个奖励 / 重置（7 – 10）、每日特价 / 进度次数、保底券、引き直し、预抽还在旧实现，4e-3 接。

上行 PlayerGachaServerCmd(uint cmd, List<uint>, List<string>)；下行 Invoke：
  5 → 6 [0, 池号…]      有效池。不能回空（客户端会走关闭路径并空引用），清单里至少有常驻池
  12 → 13 [0, 1] + [GachaDatas JSON]
  3 → 4 [0, 1] + [GachaBoxDic JSON]
  25 → 26 [0, 1] + [TimesRecord JSON]
  1 [池, 抽法, 次数, 保底券, 自动补购, 引き直し] → 2 [0, 0, 角色…] + [获得实例的 uid 数组 JSON, "", ""]；失败 2 [0, 错误码] + ["[]", "", ""]
    （1 不在开放时间、2 抽法不对、3 付不起、7 角色栏满（另弹文本 83）、11 箱子剩的不够）
    先同步角色表（新角色和複製体）再回 2：结算界面对每个 uid 取角色，表里没有会空引用。
命令号和错误码：proto.MODULES["gacha"]（从客户端枚举生成）。
"""
import copy
import json
import logging
import random

from ..core.clock import JST, business_day
from ..ids import C_BACKPACK, C_GACHA, S_GACHA
from ..proto import MODULES
from ..services import bag as B
from ..services import currency as CUR
from ..services import gacha_draw as GD
from ..services import gacha_pools as GP
from ..services.role_instances import GRANT_KEYS, full_message

M = MODULES["gacha"]
log = logging.getLogger(__name__)
SAVE_KEYS = ("gacha_draws", "gacha_role_draws", "gacha_box_taken")
KEYS = (*SAVE_KEYS, *GRANT_KEYS)
DRAW, VALID_IDS, DATA, HISTORY, TIMES_RECORD = 1, 5, 12, 3, 25
DRAW_REPLY, VALID_IDS_REPLY, DATA_REPLY, HISTORY_REPLY, TIMES_RECORD_REPLY = 2, 6, 13, 4, 26


def register(router):
    def reply(ctx, errno, rolled=(), uids=(), gift=""):
        ctx.send(C_GACHA, u32=[[DRAW_REPLY], [0, errno, *rolled]], strs=[[json.dumps(list(uids)) if errno == 0 else "[]", "", gift]])

    @router.route(S_GACHA, DRAW)
    def draw(ctx, rpc):
        a = [int(x) for x in (rpc.u32[1] if len(rpc.u32) > 1 else [])] + [0] * 6
        box_id, kind, number, sp_ticket, _auto_buy, retry = a[:6]
        at = ctx.clock.now()
        work = {k: copy.deepcopy(ctx.session[k]) for k in KEYS if k in ctx.session}
        work["quests"] = ctx.session.get("quests")                # 卡池和行的解锁条件要读；只读，不在 KEYS 里，不会写回
        try:
            if sp_ticket or retry:                       # 保底券和引き直し：4e-3
                raise GD.GachaError(GD.WRONG_METHOD, "保底券 / 引き直し还没做")
            result = GD.draw(ctx.design, work, box_id, kind, number, at.astimezone(JST).strftime("%Y%m%d%H%M"), business_day(at), random)
        except GD.GachaError as e:
            log.info("抽卡失败：%s（%s）", e, a[:6])
            if e.errno == GD.OVERFLOW:
                msg = full_message()
                ctx.send(msg[0], u32=msg[1], strs=msg[2])
            return reply(ctx, e.errno)
        except Exception:
            log.exception("抽卡出错")
            return reply(ctx, GD.WRONG_METHOD)
        for key in KEYS:
            if key in work:
                ctx.put(key, work[key])
        ctx.put("_orbment_dirty", True)
        teams = ctx.legacy["roles_teams"](ctx.state("teams"))
        ctx.put("teams", teams)
        if result["changes"]:
            u32, u64, strs = B.change_rpcs(work, result["changes"], B.equipped_slots(work.get("orbments")))
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        for update in result["updates"]:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)
        ctx.defer(lambda: ctx.legacy["roles_sync"](teams))
        ctx.defer(ctx.legacy["level_messages"])
        if result["new_roles"]:
            ctx.defer(lambda: ctx.legacy["roles_got"](result["new_roles"]) or [])
        reply(ctx, 0, result["rolled"], result["uids"])
        ctx.defer(lambda: ctx.legacy["gacha_drawn"](result["rolled"]) or [])

    @router.route(S_GACHA, VALID_IDS)
    def valid_ids(ctx, rpc):
        at = ctx.clock.now()
        ids = GP.valid_ids(ctx.design, ctx.session, at.astimezone(JST).strftime("%Y%m%d%H%M"), business_day(at))
        ctx.send(C_GACHA, u32=[[VALID_IDS_REPLY], [0, *ids]], strs=[[]])

    @router.route(S_GACHA, DATA)
    def data(ctx, rpc):
        ctx.send(C_GACHA, u32=[[DATA_REPLY], [0, 1]], strs=[[GP.data_json(ctx.design, ctx.session)]])

    @router.route(S_GACHA, HISTORY)
    def history(ctx, rpc):
        ctx.send(C_GACHA, u32=[[HISTORY_REPLY], [0, 1]], strs=[[GP.history_json(ctx.session)]])

    @router.route(S_GACHA, TIMES_RECORD)
    def times_record(ctx, rpc):
        ctx.send(C_GACHA, u32=[[TIMES_RECORD_REPLY], [0, 1]], strs=[[GP.times_record_json(ctx.session)]])
