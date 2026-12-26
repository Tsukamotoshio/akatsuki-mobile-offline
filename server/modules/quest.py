"""任务（PlayerQuest）：同步、接取、报告、放弃。规则见 services/quest（状态机）和 services/story（剧情引擎，任务和触发器一起跑）。

上行 u32 [[命令], [任务]]：256 Sync、257 Start、258 Complete（「報告」）、259 Abort。
下行 u32 [[命令], 参数] + strs [字符串…]：
  512 任务表（DataSegment 分片，{"quests": {任务号: Quest}}）；513 / 514 / 516 / 517 [任务]；528 / 530 [任务, 步]；
  529 [任务] + [pending_step_data 的 JSON]；544 [任务, 时区, 周期分钟] + [开始, 结束]（覆盖表里的期限，要在 512 之前到，客户端收到 512 就按期限重算列表）；
  65535 [16 / 17 / 18] 接取 / 报告 / 放弃失败。
能接的任务客户端自己按表算，512 只发存档里有的。
剧情触发器开的战斗（来源 story）打完了的事也归这里：赢了接着往下演，输了送回城。
"""
import json
import logging
from collections import Counter

from ..ids import C_QUEST, S_QUEST
from ..proto import MODULES
from ..services import battle_flow as BF
from ..services import cities as CT
from ..services import dungeon as DG
from ..services import quest as Q
from ..services import story as ST

M = MODULES["quest"]
SAVE_KEYS = ()
TOWN_DELAY = 1.5                                     # 秒。客户端切回街区要一会儿，剧情晚一点发
GACHA_DELAY = 20                                     # 秒。抽卡之后隔这么久才开下一个教学：翻卡动画约 10 秒，指引在抽到的角色那一页上开会挡住「確認」
STORY_IN_DUNGEON, STORY_PROLOGUE = 2.0, 3.5          # 秒。打赢剧情战之后隔多久往下演，别的是 battle_flow.BACK
PROLOGUE, PROLOGUE_BATTLE = 101, 60004               # 序章的任务、打完接着播剧情的那一场
CLEARING = "story_battle_clearing"                   # 只在会话里：打赢了还没往下演的触发器，这时不能再点同一个任务点开战（modules/exploration 看它）
log = logging.getLogger(__name__)


def new_day(ctx, day, previous):
    """每日任务重置。登录时（同步之前）客户端还没有任务，收到 517 会忽略。"""
    if ctx.design is None:
        return
    work = ctx.work(Q.SAVE_KEYS)
    gone = Q.new_day(ctx.design, work)
    if gone:
        ctx.put_work(work)
        for command, qid in gone:
            ctx.send(C_QUEST, u32=[[command], [qid]], strs=[[]])
        log.info("每日任务重置：%s 个", len(gone))


def settle(ctx):
    """看看有没有步骤的条件满足了（打够了魔兽、拿到了东西）、有没有教学该开。忙着的时候不看，下次再说。"""
    if not any(ctx.session.get(key) for key in (BF.IN, DG.RUN, CLEARING)):
        ST.play(ctx, "refresh")


def gacha_drawn(ctx):
    """抽卡教学看的是抽没抽过。"""
    ctx.attempt("抽卡后的剧情", ST.play, ctx, "happened", "event", "gacha")
    ctx.after(GACHA_DELAY, settle, key="gacha")


def counted(ctx, what):
    """教学要看的：探索完了一个素材探索地。"""
    if what.get("material_stage"):
        ctx.attempt("探索后的教学", ST.play, ctx, "happened", "event", "explore")


def battle_over(ctx, booked, battle, how, reward):
    """打倒的魔兽记到狩猎任务上。"""
    if how == BF.WON:
        ST.play(ctx, "killed", Counter(booked["roles"]))


def go_on(ctx):
    """打赢了剧情战，往下演。"""
    if trigger := ctx.state(CLEARING):
        ctx.attempt("剧情战 %s 打赢以后" % trigger, ST.play, ctx, "won", trigger)
        ctx.put(CLEARING, None)


def quests_moved(ctx, finished):
    """能去的城市重发一次；完成了的：数每日任务，序章剧情播完送进城（客户端没有可以回的场景）。"""
    ctx.after(0, lambda later: later.defer(lambda: CT.sync_rpcs(later)), key="cities")
    if daily := sum(ctx.design.row("quest", qid)["_type"] == Q.DAILY for qid in finished):
        ctx.emit("count", what={"daily_quest": daily})
    if PROLOGUE in finished:
        ctx.after(TOWN_DELAY, CT.go_home)


def battle_closed(ctx, booked, result):
    trigger = booked["trigger_id"] if booked["source"] == "story" else 0
    if trigger and result["how"] == BF.WON:
        ctx.put(CLEARING, trigger)
        ctx.after(STORY_IN_DUNGEON if ctx.session.get(DG.RUN) else STORY_PROLOGUE if trigger == PROLOGUE_BATTLE else BF.BACK, go_on, always=True)
    elif trigger and not ctx.session.get(DG.RUN) and (Q.get(ctx.session, PROLOGUE) or {}).get("status") != Q.COMPLETED:
        ctx.after(BF.BACK, CT.go_home)                      # 序章里还没有可以回去的地方；之后客户端自己回得去，再推会把街区加载两遍
    ctx.after(TOWN_DELAY, settle)


def subscribe(events):
    events.on("new_day", new_day)
    events.on("arrived", lambda ctx: ctx.after(TOWN_DELAY, settle))
    events.on("gacha_drawn", gacha_drawn)
    events.on("count", counted)
    events.on("battle_over", battle_over)
    events.on("battle_closed", battle_closed)
    events.on("dungeon_resumed", lambda ctx: ctx.after(STORY_IN_DUNGEON, go_on, always=True))      # 打赢了还没往下演就断了
    events.on("quests_moved", quests_moved)
    events.on("story", lambda ctx, ask, args: ST.play(ctx, ask, *args))


def register(router):
    @router.route(S_QUEST, M.up["Sync"])
    def sync(ctx, rpc):
        try:
            ST.play(ctx, "tutorials", tell=False)
        except Exception:                                   # 教学开不了不能让玩家拿不到任务
            log.exception("登录补教学失败")
        book = ctx.state("quests", {})
        if len(marked := Q.marked(book)) > len(book):
            ctx.put("quests", marked)
        for qid, start, end in Q.date_overrides(ctx.design, ctx.state("quests", {})):
            ctx.send(C_QUEST, u32=[[Q.DATE], [qid, 9, 0]], strs=[[start, end]])
        ctx.send_segment(C_QUEST, M.down["Sync"], json.dumps(Q.sync_data({"quests": ctx.state("quests", {})}), separators=(",", ":")))
        ctx.defer(lambda: CT.sync_rpcs(ctx))

    def command(name, ask, errno):
        @router.route(S_QUEST, M.up[name])
        def run(ctx, rpc):
            qid = rpc.u32[1][0] if len(rpc.u32) > 1 and rpc.u32[1] else 0
            try:
                ST.play(ctx, ask, qid)
            except (Q.Refused, ST.Refused) as e:
                log.info("任务 %s %s 没成功：%s", qid, name, e)
                return ctx.send(C_QUEST, u32=[[M.down["Error"]], [errno]], strs=[[]])
            log.info("任务 %s：%s", qid, name)

    command("Start", "accept", Q.START_ERROR)
    command("Complete", "report", Q.COMPLETE_ERROR)
    command("Abort", "abort", Q.ABORT_ERROR)

