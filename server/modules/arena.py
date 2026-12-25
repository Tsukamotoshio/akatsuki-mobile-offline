"""武術大会（竞技场）：同步、参加、编成、换对手、挑战、排名、战绩、报酬表。规则和存档见 services/arena。
开成了才扣次数，分出胜负就记账，客户端回面板之前要的消息等玩家点完结算再推。

上行 PlayerArenaServerCmd(cmd, 赛制, List<int>, List<string>)；下行都是 [[命令], [赛制]] + 整数 + 字符串：
  272 / 274（登录）同步 → 784 [名次（从 0 数）, 分数, 总人数, 上周名次, 上周分数, 赛制名的文本, 今天打了几场]
      [胜, 负, 防守胜, 防守负, 期号, "スコア特攻角色组,…", "禁止角色组,…"]，再加 786、785。分数 0 = 还没参加，显示「参戦」
  273 → 785 [名次, 胜负]… [选手]…：对手；531 [强制] [uid…] → 786 [选手]：自己的编成；528 参加 → 784、786、785；530 换对手 → 785
  529 [花不花 BC] [uid] → 790 [场地, 场地名, 说明, 0, 0] [对战]：播 VS 动画，播完客户端发 534，这时开战，开成了才扣次数或者 BC。
      免费次数用完 → 1042 [价格, 花过几次, 最多几次] 问要不要花 BC；都用完 → 1045
  536 [0] [uid] 战绩里的「再挑戦」，同 529；打完 1040、1041 [加几分, 0, 原来几分, 0] [对战]，全赢再加 1044 [50]
  532 [从, 到] → 787 [名次, 分数]… [选手]…；533 → 788 [对战]…；535 → 789 [四页报酬]；544 [uid] → 1046 [{"1": RoleData…}]
  537 领报酬：这里报酬走邮件，不用领。失败弹文本用 1043 [文本]。

命令号和错误码：proto.MODULES["arena"]（从客户端枚举生成）。
"""
import logging

from ..core.clock import business_day
from ..ids import C_ARENA, C_BACKPACK, C_ENERGY, C_MAIL, S_ARENA
from ..proto import MODULES
from ..services import arena as AR
from ..services import bag as B
from ..services import battle_flow as BF
from ..services import currency as CUR
from ..services import energy as EN
from ..services import mail, rival
from ..services import resume as RS
from ..services.battle import start as BS
from ..services.battle import state as S
from ..services.battle.hero import Heroes
from ..services.craft import Crafts, craft_data
from ..services.role_data import RoleData

M = MODULES["arena"]
D = M.down
SAVE_KEYS = (AR.KEY,)
DONE = "arena_done"                                              # 只在会话里：(赛制, 刚打完的一场的结算)，等玩家点完结算
KEYS = (AR.KEY, "currencies", "mails", *B.STORE, *EN.KEYS)
READ = ("player_lv", "orbments", "backpack_buys", "ship_bonus")
log = logging.getLogger(__name__)


def result_messages(mode, done):
    """打完一场要推的 [(u32, s32, strs)]。"""
    out = [([[D["battle_end"]], [mode]], [[]], [[]]), ([[D["vs_end"]], [mode]], [[done["add"], 0, done["before"], 0]], [[AR.record_json(done["record"])]])]
    return out + ([([[D["arena_bonus"]], [mode]], [[done["sweep"]]], [[]])] if done["sweep"] else [])


def finish(ctx, mode, done):
    for u32, s32, strs in result_messages(mode, done):
        ctx.send(C_ARENA, u32=u32, s32=s32, strs=strs)


def battle_over(ctx, booked, battle, how, reward):
    """分出胜负就记：分数、AP、成就和戦闘手帳。客户端回面板之前要的消息留到点完结算。"""
    if booked["source"] != AR.KEY:
        return
    now, won = ctx.clock.now(), S.winner(battle)
    work = ctx.work((AR.KEY, *EN.KEYS), read=("player_lv",))
    st = AR.roll(work, booked["mode"], business_day(now))
    ctx.put(DONE, (booked["mode"], AR.settle(st, booked, won)))
    if booked["fight"]:                                            # 练习、跨了周的不算
        if won:
            for text in EN.grant(work, EN.Rules(ctx.design), EN.ACTION, 1, now.timestamp())[1]:
                ctx.send(C_ENERGY, u32=[[EN.UPDATE], []], strs=[[text]])
        rank = AR.rank(st["score"], AR.passed(st, business_day(now))) + 1 if st["joined"] else 0       # 打到一半跨了周的不看
        ctx.emit("combat", what={"arena": 1, "arena_wins": int(won == S.PLAYER)}, rank=rank)
        ctx.emit("count", what={"arena": 1})
    ctx.put_work(work)


def battle_closed(ctx, booked, result):
    if booked["source"] == AR.KEY:
        finish(ctx, *ctx.state(DONE))
        ctx.put(DONE, None)


def subscribe(events):
    events.on("battle_over", battle_over)
    events.on("battle_closed", battle_closed)


class Hall:
    """一次请求里的一种赛制：状态，和要用到时才算的自己的队伍、角色表。"""

    def __init__(self, ctx, work, mode):
        self.ctx, self.work, self.mode, self.design = ctx, work, mode, ctx.design
        now = ctx.clock.now()
        self.ts, self.day = now.timestamp(), business_day(now)
        self.st = AR.roll(work, mode, self.day)
        self.mailed = mail.deliver(work, self.st["owed"], self.ts)
        self.known, self.sheet, self.crafts = rival.lines(self.design), Heroes(self.design), Crafts(self.design)
        self.plus, self.banned = AR.special(self.known, self.st, mode)

    def kits(self, members=None):
        team = AR.members(self.ctx.session, self.st) if members is None else members
        return BS.kits(self.design, RoleData(self.design), self.ctx.session, team, self.crafts, craft_data(self.design, self.ctx.session)) if team else []

    def scored(self, kits):
        return [(rival.score(self.sheet, kit), kit["role"]) for kit in kits]

    def best(self):
        return AR.best(self.design, self.scored(self.kits(AR.eligible(self.design, self.ctx.session, self.banned))))

    def me(self, kits, full=False):
        s = self.ctx.session
        return AR.info("me", {"name": s.get("player_name") or "Player", "alv": int(s.get("player_lv") or 1)}, rival.team_score([score for score, _ in self.scored(kits)] or [0]),
                       [kit["role"]["id"] for kit in kits], AR.teams_json(kits) if full else None)

    def draw(self):
        AR.draw(self.design, self.sheet, self.crafts, self.known, self.st, self.mode, self.day, self.best())

    # ---- 应答 ----
    def send(self, name, ints=(), strs=()):
        self.ctx.send(C_ARENA, u32=[[D[name]], [self.mode]], s32=[list(ints)], strs=[list(strs)])

    def sync(self):
        ints, strs = AR.sync_args(self.st, self.day, self.plus, self.banned)
        self.send("sync_reply", [*ints, AR.THEME[self.mode], self.st["used"]], strs)

    def team(self):
        kits = self.kits()
        if kits:
            self.send("sync_teams_reply", [], [AR.dumps(self.me(kits, True))])

    def foes(self):
        self.send("sync_enemy_reply", [x for foe in self.st["foes"] for x in (foe["index"] - 1, foe["win"])], [AR.dumps(AR.foe_info(foe)) for foe in self.st["foes"]])

    def versus(self, foe, practice=False):
        """播 VS 动画，对手先记下，等 534。"""
        self.st["pending"] = {"foe": foe, "practice": practice, "week": self.st["week"]}
        record = {"result": 0, "me": self.me(self.kits()), "foe": foe}
        self.send("vs_begin_reply", [1, AR.FIELD, AR.FIELD_INFO, 0, 0], [AR.record_json(record)])


def register(router):
    def route(name):
        """fn(ctx, hall, 整数, 字符串)；抛 Refused 不提交：要弹文本的回 1043，别的回一次现在的对手。"""
        def wrap(fn):
            @router.route(S_ARENA, M.up[name])
            def handler(ctx, rpc):
                mode = int(rpc.u32[1][0]) if len(rpc.u32) > 1 and rpc.u32[1] else AR.NORMAL
                work = ctx.work(KEYS, read=READ)
                hall = Hall(ctx, work, mode if mode in AR.MODE_NAME else AR.NORMAL)
                try:
                    fn(ctx, hall, [int(x) for x in rpc.s32[0]] if rpc.s32 else [], [x for x in rpc.strs[0] if x] if rpc.strs else [])
                except AR.Refused as e:
                    log.info("武術大会 %s：%s", name, e)
                    return hall.send("send_note", [e.note]) if e.note else hall.foes()
                ctx.put_work(work)
                if hall.mailed:
                    ctx.send(C_MAIL, **mail.notice(work))
            handler.__qualname__ = "arena." + name
            return fn
        return wrap

    def everything(ctx, hall, ints, strs):
        hall.sync()
        hall.team()
        hall.foes()

    route("sync")(everything)
    route("sync_login")(everything)

    @route("sync_enemy")
    def sync_enemy(ctx, hall, ints, strs):
        hall.foes()

    @route("season_start")
    def season_start(ctx, hall, ints, strs):
        AR.join(hall.st)
        hall.draw()
        everything(ctx, hall, ints, strs)
        log.info("武術大会 %s 参加", AR.MODE_NAME[hall.mode])

    @route("set_arena_team")
    def set_team(ctx, hall, ints, strs):
        AR.set_team(ctx.design, ctx.session, hall.st, strs, hall.banned)
        hall.team()

    @route("refresh_enemy")
    def refresh(ctx, hall, ints, strs):
        st, work = hall.st, hall.work
        if not st["joined"]:
            raise AR.Refused("还没参加")
        if any(foe["win"] <= 0 for foe in st["foes"]):
            rules = EN.Rules(ctx.design)
            if EN.get(work, rules, AR.REFRESH, hall.ts) > 0:
                for text in EN.spend(work, rules, AR.REFRESH, 1, hall.ts)[1]:
                    ctx.send(C_ENERGY, u32=[[EN.UPDATE], []], strs=[[text]])
            else:
                equipped = B.equipped_slots(work.get("orbments"))
                if not B.count(work, AR.TICKET, equipped):
                    raise AR.Refused("更新次数和券都没有了", AR.NO_REFRESH)
                u32, u64, strs = B.change_rpcs(work, B.take(work, AR.TICKET, 1, equipped)[1], equipped)
                ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        hall.draw()
        hall.foes()

    @route("fight_apply")
    def fight_apply(ctx, hall, ints, strs):
        foe, cost = AR.challenge(ctx.design, ctx.session, hall.st, strs[0] if strs else "", hall.banned), AR.price(ctx.design, hall.st)
        if cost is None:
            return hall.send("arena_energy_no_more")
        if cost and not (ints and ints[0]):
            return hall.send("arena_energy_less", [cost, hall.st["used"] - AR.FREE, AR.limit(ctx.design)])
        if cost and not CUR.can_pay(hall.work, [(CUR.BC, cost)]):
            raise AR.Refused("BC 不够", AR.NO_BC)
        hall.versus(foe)

    @route("sim_fight_apply")
    def practice(ctx, hall, ints, strs):
        hall.versus(AR.challenge(ctx.design, ctx.session, hall.st, strs[0] if strs else "", hall.banned, True), True)

    @route("fight_begin")
    def fight_begin(ctx, hall, ints, strs):
        if ctx.session.get("in_battle"):
            raise AR.Refused("正在战斗，忽略重复的开战")
        kits = hall.kits()
        plus = sum(ctx.design.row("role", kit["role"]["id"])["_roleGroup"] in hall.plus for kit in kits)
        spec, side = AR.begin(hall.st, hall.mode, kits, hall.me(kits), sum(score for score, _ in hall.scored(kits)) // max(1, len(kits)), plus)
        log.info("武術大会 %s 开战：%s（%d）对 %s（%d）", AR.MODE_NAME[hall.mode], [rid for rid, _ in side["starters"]], spec["me"]["tbp"], spec["roles"], spec["foe"]["tbp"])
        if BF.begin(ctx, spec, side):                              # 开成了才扣次数或者 BC
            ctx.put(RS.NOW, True)                                  # 这时断线也要能接着打
            for update in AR.charge(ctx.design, hall.work, hall.st, spec):
                index, u32, s32, texts = CUR.update_rpc(update)
                ctx.send(index, u32=u32, s32=s32, strs=texts)
        else:                                                      # 没开成也要结束，客户端才离得开 VS 画面
            finish(ctx, hall.mode, AR.settle(hall.st, {**spec, "fight": 0}, None))

    @route("ranking_board")
    def ranking(ctx, hall, ints, strs):
        own = hall.best()
        low, high = sorted(ints[:2]) if len(ints) > 1 else (0, 49)
        rows = AR.board(ctx.design, hall.known, hall.st, hall.mode, hall.day, low, min(high, low + 99), sum(n for n, _ in own) / len(own), hall.me(hall.kits()))
        hall.send("ranking_reply", [x for place, score, _ in rows for x in (place, score)], [AR.dumps(who) for *_, who in rows])

    @route("fight_record")
    def records(ctx, hall, ints, strs):
        hall.send("record_reply", [], [AR.record_json(record) for record in hall.st["records"]])

    @route("reward_list")
    def reward_list(ctx, hall, ints, strs):
        hall.send("reward_list_reply", [], [AR.dumps(AR.reward_blocks(hall.mode))])

    @route("reward_get")
    def reward_get(ctx, hall, ints, strs):
        raise AR.Refused("报酬走邮件")

    @route("query_team")
    def query_team(ctx, hall, ints, strs):
        uid = strs[0] if strs else ""
        kits = hall.kits() if uid == "me" else AR.lineup(ctx.design, hall.sheet, hall.crafts, hall.known, hall.st, hall.mode, uid, hall.best())
        hall.send("query_team_reply", [], [AR.dumps(AR.teams_json(kits))])
