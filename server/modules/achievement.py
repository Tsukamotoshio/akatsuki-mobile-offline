"""成就（PlayerAchievement）：同步、轮询、领奖、一键领奖、角色交换数据、分享。规则和存档见 services/achievement。

上行 PlayerAchievementServerCmd(uint cmd, ulong id, List<uint>)；id 是客户端托管 AsyncOp 的 id，原样回传（u64）：
  17 InitData → 33（分包，见服务说明）；18 Poll → 34 [Result 的 JSON]，没有排队的结果回 35（客户端隔 5 秒再问）
  19 Reward [成就 id] → 36 [0] + [id 的文本]（客户端据此标已领）；放不下 / 没达成 / 没奖励回 36 [3]
  20 RewardAll → 37 [0] + [{"all_success": 1, "list": [领成功的 id]}]（放不下的留着，有没领成的 all_success 为 0 客户端会提示）
  21 RoleExchangeData → 38 [0] + ["[]"]（手游新增的角色交换数据，没有内容）；22 Sharing → 39 [0]（分享成就，回成功即可）
计数和达成在 services/achievement_count：各模块发 count 事件，同步和轮询的时候结算。
"""
import json
import logging

from ..ids import C_ACHIEVEMENT, C_BACKPACK, C_ENERGY, S_ACHIEVEMENT
from ..proto import MODULES
from ..services import achievement as AC
from ..services import achievement_count as AN
from ..services import bag as B
from ..services import currency as CUR
from ..services import energy as EN
from ..services import level as LV
from ..services import strength as ST
from ..services.role_sync import push as push_roles

M = MODULES["achievement"]
log = logging.getLogger(__name__)
INIT, POLL, REWARD, REWARD_ALL, EXCHANGE, SHARING = 17, 18, 19, 20, 21, 22
INIT_ERROR, POLL_ERROR = 1, 2
SAVE_KEYS = (AN.SEEN,)
KEYS = ("achievements", "achv_rewarded", *B.STORE, "currencies", "backpack_buys", "ship_bonus", "orbments",
        "roles_owned", "role_dupes", "role_base_gone", "role_uid_override", "role_dupe_serial", "role_lv", "role_attr_bonus", "role_luck", "role_avatars",
        "role_locked", "equip_items", "role_max_extra", "role_book", "equip_lv", "equip_ovr", "star_plates", "kizuna", "deploy", "team_sub", "_orbment_dirty")


def subscribe(events):
    events.on("count", count)


def count(ctx, what, best=None):
    """best：记历来最高的 {计数: 值}。"""
    s = AN.books(ctx)
    AN.count(s, ctx.clock.now(), what)
    AN.best(s, best or {})
    for key, value in s.items():
        ctx.put(key, value)


def register(router):
    def reply(ctx, rid, cmd, errno, payload=""):
        ctx.send(C_ACHIEVEMENT, u32=[[cmd], [errno]], u64=[[rid]], strs=[[payload]])

    def rid_of(rpc):
        return rpc.u64[0][0] if rpc.u64 and rpc.u64[0] else 0

    @router.route(S_ACHIEVEMENT, INIT)
    def init(ctx, rpc):
        try:
            s = AN.run(ctx, silent=True)
            packets = AC.init_packets(ctx.design, s, AN.progress(ctx.design, s, lambda: ST.recent(ctx)), ctx.clock.now())
        except Exception:
            log.exception("成就同步出错")
            return reply(ctx, rid_of(rpc), 33, INIT_ERROR)
        for packet in packets:
            reply(ctx, rid_of(rpc), 33, 0, json.dumps(packet, ensure_ascii=False, separators=(",", ":")))

    @router.route(S_ACHIEVEMENT, POLL)
    def poll(ctx, rpc):
        try:
            work = AN.run(ctx)
            payload = AC.poll(work)
        except Exception:
            log.exception("成就轮询出错")
            return reply(ctx, rid_of(rpc), 34, POLL_ERROR)
        ctx.put("achv_pending", work["achv_pending"])
        reply(ctx, rid_of(rpc), 34 if payload else 35, 0, payload or "")

    def work_copy(ctx):
        return ctx.work(KEYS)

    def finish(ctx, work, results):
        for key in KEYS:
            if key in work:
                ctx.put(key, work[key])
        changes = [c for r in results for c in r["changes"]]
        if changes:                                                 # 合并成一条 145（每条都带整个背包的容量信息）
            u32, u64, strs = B.change_rpcs(work, changes, B.equipped_slots(work.get("orbments")))
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        for r in results:
            for update in r["updates"]:
                index, u32, s32, strs = CUR.update_rpc(update)
                ctx.send(index, u32=u32, s32=s32, strs=strs)
        AN.claimed(ctx, [r["aid"] for r in results])
        if any(r["gave_roles"] for r in results):
            push_roles(ctx)
        LV.push(ctx, sum(r["level"] for r in results))
        got = [r["energy"] for r in results if r["energy"]]
        if got:
            work, rules, now = ctx.work(EN.KEYS, read=LV.KEYS), EN.Rules(ctx.design), ctx.clock.now().timestamp()
            for kind, n in got:
                for update in EN.grant(work, rules, kind, n, now)[1]:
                    ctx.send(C_ENERGY, u32=[[EN.UPDATE], []], strs=[[update]])
            ctx.put_work(work)

    @router.route(S_ACHIEVEMENT, REWARD)
    def reward(ctx, rpc):
        aid = rpc.u32[1][0] if len(rpc.u32) > 1 and rpc.u32[1] else 0
        work = work_copy(ctx)
        try:
            result = AC.claim(ctx.design, work, aid)
        except AC.Already:
            return reply(ctx, rid_of(rpc), 36, 0, str(aid))              # 已领过：回成功让客户端刷新（同邮件）
        except AC.Refused as e:
            log.info("领成就 %s 失败：%s", aid, e)
            return reply(ctx, rid_of(rpc), 36, AC.REWARD_ERROR, str(aid))
        except Exception:
            log.exception("领成就出错")
            return reply(ctx, rid_of(rpc), 36, AC.REWARD_ERROR, str(aid))
        finish(ctx, work, [result])
        reply(ctx, rid_of(rpc), 36, 0, str(aid))

    @router.route(S_ACHIEVEMENT, REWARD_ALL)
    def reward_all(ctx, rpc):
        work = work_copy(ctx)
        try:
            done, results, failed = AC.claim_all(ctx.design, work, AC.manual_ids(ctx.design))
        except Exception:
            log.exception("一键领取成就出错")
            return reply(ctx, rid_of(rpc), 37, 4, "")
        finish(ctx, work, results)
        reply(ctx, rid_of(rpc), 37, 0, json.dumps({"all_success": 0 if failed else 1, "list": done}, separators=(",", ":")))

    @router.route(S_ACHIEVEMENT, EXCHANGE)
    def exchange(ctx, rpc):
        reply(ctx, rid_of(rpc), 38, 0, "[]")

    @router.route(S_ACHIEVEMENT, SHARING)
    def sharing(ctx, rpc):
        reply(ctx, rid_of(rpc), 39, 0, "")
