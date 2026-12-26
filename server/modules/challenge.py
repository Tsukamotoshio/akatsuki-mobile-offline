"""レイドバトル（Challenge）：同步和排行 272、出击 528、领奖 529。规则和协议见 services/challenge。
打完的记账和参加赏在 battle_closed：输了还能续战，点完结算才算打完。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 6g。命令号和错误码：proto.MODULES["challenge"]（从客户端枚举生成）。
"""
import json
import logging

from ..core.clock import business_day
from ..core.context import uid_of, utf8_chunks
from ..core.errors import GameError
from ..ids import C_BACKPACK, C_CHALLENGE, S_CHALLENGE
from ..proto import MODULES
from ..services import achievement_count as AN
from ..services import bag as B
from ..services import battle_flow as BF
from ..services import challenge as CH
from ..services import currency as CUR
from ..services import guild as G
from ..services import role_data as RD
from ..services import team as TM
from ..services.gifts import give
from ..services.strength import total

M = MODULES["challenge"]
D = M.down
SAVE_KEYS = (CH.KEY,)
log = logging.getLogger(__name__)


def subscribe(events):
    events.on("battle_closed", battle_closed)


def battle_closed(ctx, booked, result):
    """赢、输、撤退都算：记伤害、发参加赏、推 786（客户端重开面板）、记成就。在公会里打的另给ギルドポイント，重发成员名单。"""
    if booked["source"] != "raid":
        return
    now, hurt, member = ctx.clock.now(), result["damage"], ctx.session.get(G.KEY)
    st = CH.settle(ctx.state(CH.KEY), business_day(now), hurt, bool(member))
    ctx.put(CH.KEY, st)
    got = CH.fight_reward(ctx.design)
    give(ctx, {"items": dict(got), "currency": {G.POINTS: G.RAID_POINTS} if member else {}})
    AN.record(ctx, AN.raid, hurt)
    if member:
        for index, u32, strs in G.member_rpcs({**ctx.session, CH.KEY: st}, now, total(ctx.design, ctx.session)):
            ctx.send(index, u32=u32, strs=strs)
    _send_sync(ctx, st)
    ctx.send(C_CHALLENGE, u32=[[D["battle_end_reply"]]], s32=[[]], strs=[[CH.items_json(got)]])
    log.info("レイドバトル打完：伤害 %s，今天累计 %s", hurt, st["damage"])


def sync_rpc(st, now):
    return C_CHALLENGE, [[D["sync_reply"]]], [CH.sync_ints(st, now)], [[st["day"]]]


def _send_sync(ctx, st):
    index, u32, s32, strs = sync_rpc(st, ctx.clock.now())
    ctx.send(index, u32=u32, s32=s32, strs=strs)


def _team(ctx):
    """总榜点开看的阵容：当前主编成 [[先发 RoleData…], [替补…]]。"""
    state, builder = ctx.session, RD.RoleData(ctx.design)
    owned = {uid: rid for _, uid, rid in RD.instances(state)}
    rows, doing = [], TM.positions(state)
    for row in TM.members(state):
        members = []
        for rid, uid in row:
            data = builder.build(state, rid, uid, owned)
            if data:
                members.append({**data, "behavior": RD.behavior(doing[uid])})
        rows.append(members)
    return rows


def _send_rankings(ctx, st):
    """离线只有自己：今天打出过伤害才上榜。788 的 strs = [阵容分段, 玩家列表 JSON]，阵容 = 每个玩家一段 JSON 的列表，
    第一条只给片数，客户端收齐最后一片才读整数和玩家列表。"""
    mine = st["best"] > 0
    dumps = lambda v: json.dumps(v, ensure_ascii=False, separators=(",", ":"))
    ctx.send(C_CHALLENGE, u32=[[D["ranking_reply"]]], s32=[[]], strs=[[dumps({"uid": uid_of(ctx.session), "rank": 0, "hs": st["best"]})] if mine else []])
    players = [dumps({"uid": uid_of(ctx.session), "playername": ctx.session.get("player_name") or "Player", "otype": 0, "oid": "",
                      "alv": int(ctx.session.get("player_lv") or 1)})] if mine else []
    chunks, ints = utf8_chunks(dumps([dumps(_team(ctx))] if mine else [])), [0, st["best"]] if mine else []
    ctx.send(C_CHALLENGE, u32=[[D["t_ranking_reply"]]], s32=[[]], strs=[[str(len(chunks)), ""]])
    for i, c in enumerate(chunks):
        last = i == len(chunks) - 1
        ctx.send(C_CHALLENGE, u32=[[D["t_ranking_reply"]]], s32=[ints if last else []], strs=[[c, dumps(players) if last else ""]])
    guild, score = ctx.session.get("guild"), CH.guild_score(st["guild_damage"])
    entry = ["%s@%s@0@" % (str(guild.get("name") or "").replace("@", "#"), guild.get("uid"))] if guild and score else []
    ctx.send(C_CHALLENGE, u32=[[D["g_ranking_reply"]]], s32=[[0, score] if entry else []], strs=[entry])


def _refuse(ctx, e):
    log.info("レイドバトル：%s", e)
    ctx.send(C_CHALLENGE, u32=[[D["error"]]], s32=[[e.text]], strs=[[]])


def register(router):
    @router.route(S_CHALLENGE, M.up["sync"])
    def sync(ctx, rpc):
        st = CH.roll(ctx.state(CH.KEY), business_day(ctx.clock.now()))
        ctx.put(CH.KEY, st)
        _send_sync(ctx, st)
        _send_rankings(ctx, st)

    @router.route(S_CHALLENGE, M.up["fight"])
    def fight(ctx, rpc):
        paid = bool(rpc.s32 and rpc.s32[0] and rpc.s32[0][0] == 1)
        day = business_day(ctx.clock.now())
        work = ctx.work(CH.FIGHT_KEYS, read=("in_battle",))
        if work.get("in_battle"):
            return log.info("レイドバトル：正在战斗，忽略重复的出击")
        spec = CH.battle_spec(ctx.design, day)
        if not spec:
            return log.error("レイドバトル：角色表里没有今天的 BOSS")
        try:
            updates = CH.fight(work, day, paid)
        except CH.Refused as e:
            return _refuse(ctx, e)
        ctx.put_work(work)
        for update in updates:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)
        _send_sync(ctx, work[CH.KEY])
        log.info("レイドバトル出击：敌人 %s，免费用了 %s 次，BC 打了 %s 次", spec["roles"], work[CH.KEY]["free"], work[CH.KEY]["paid"])
        if not BF.begin(ctx, spec):
            raise GameError("开不了战")

    @router.route(S_CHALLENGE, M.up["reward_get"])
    def reward_get(ctx, rpc):
        work = ctx.work(CH.CLAIM_KEYS, read=CH.CLAIM_READ)
        try:
            got = CH.claim(ctx.design, work, business_day(ctx.clock.now()))
        except CH.Refused as e:
            return _refuse(ctx, e)
        ctx.put_work(work)
        if got:
            ints, texts, changes = got
            if changes:
                u32, u64, strs = B.change_rpcs(work, changes, B.equipped_slots(work.get("orbments")))
                ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
            ctx.send(C_CHALLENGE, u32=[[D["reward_get_reply"]]], s32=[ints], strs=[texts])
            log.info("レイドバトル领奖：世界 / 公会合计 %s，奖励 %s", ints, texts)
        _send_sync(ctx, work[CH.KEY])
