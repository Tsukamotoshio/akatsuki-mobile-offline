"""用真实的手游表和本地存档，给每条已接管的路由喂一批乱填的请求，查三条每个处理器都该守住的规矩：

  1. 有应答：每个请求至少回一条消息（不回客户端就一直转圈）。没有应答是原版行为的列在 NO_REPLY 里，写明原因。
  2. 不崩：没有走到分发层的「出错」（未预料的异常，包括工作副本读写了没声明的存档键）。
     旧实现的函数在这里换成什么都不做的替身（返回值形状和真的一样）。
  3. 乱填的请求不改存档：请求的形状和客户端一样（参数个数够），但 id 都是不存在的（999999 这类）或数值乱填，处理器应该拒绝，存档原样。
     空值和没有这个键视为相同（存档层也不存空值）。本来就会改的（同步时按时间推进、接受任意文本的改名等）列在 MAY_CHANGE 里，写明原因。

单元测试用假表查规则对不对；这里用真表查这些通用的规矩有没有漏（新路由写好了跑一次，审查前跑一次）。
要读导出的游戏数据和本地存档（只读，不写回），所以不进 CI。

用法：python tools/jp_mobile/route_check.py [每条路由的请求数，默认 60]   有问题时列出并以 1 退出
"""
import json
import logging
import os
import pickle
import random
import sys
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from server.core.clock import SystemClock                        # noqa: E402
from server.core.context import Ctx                              # noqa: E402
from server.core.dispatch import Router                          # noqa: E402
from server.data import Design                                   # noqa: E402
from server.modules import register_all                          # noqa: E402
from server.modules import role as R                             # noqa: E402
from server.net.rpc import Rpc                                   # noqa: E402
from server.proto import MODULES                                 # noqa: E402

SAVE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "legacy", "save_state.json")
INTS = (0, 1, 2, 3, 999999, 4294967295)
TEXTS = ("", "x", "1,2", "999999", "{}", "[]", "role-local-999999")
# 乱填的请求也会改存档的路由："模块/命令号" → 原因（整条路由豁免：这些路由的乱填值里 999999 改了存档也不会报，加路由前想清楚）
MAY_CHANGE = {
    "chatroom/338": "公屏发言：任何文字都能说（只留在会话状态里，不存档）",
    "achievement/18": "轮询：把达成的成就记进待领（achv_pending），和请求参数无关",
    "achievement/20": "全部领取：不看参数，领所有能领的",
    "backpack/29": "买背包格子：次数 1、2、3 是合法的",
    "mail/7": "全部领取：不看参数，领所有能领的",
    "mail/11": "全部删除：不看参数，删所有已读的",
    "mall/1": "同步：记商品第一次出现的时间（mall_start）",
    "mall/3": "记录：回一份同步，同上",
    "guild/278": "退会：不看参数", "guild/279": "解散：不看参数",
    "guild/288": "发动技术：开着的设施是合法的",
    "guild/308": "编辑：介绍和掲示板接受任意文本",
    "market/272": "同步：到了换货时间就换货（markets）",
    "market/273": "花 BC 换货：店号 2、3、4 是合法的",
    "general/272": "教学已读：任意教学 id 都记",
    "shop/262": "买 AP：不看参数；AP 低于上限时（打过战斗之后）买得起就会买，改货币和体力",
    "training_event/1": "同步：记下这个会话发过的 hidden（_te_hidden，只在会话里，不落盘），换日时按它推 Activate / Inactivate",
    "role/263": "选编成：1 – 5 套是合法的（超出的钳到最近的一套）",
    "role/264": "扩充角色栏：次数 1、2、3 是合法的",
    "role/266": "阵形：偶数个整数就收下，位置按格子范围归一化（客户端只发合法格子）",
    "role/271": "图鉴同步：把现有角色记进图鉴",
    "energy/256": "同步：按时间推进回复周期",
    "general/274": "自我介绍：任意文本都接受",
    "general/275": "改名：任意文本都接受（次数和名字）",
    "general/276": "个人资料：任意文本都接受",
    "login_bonus/1": "同步：新的一天推进天数",
    "login_bonus/17": "领取：组号 1、2 这类小数字是真实存在的组",
    "notification/1": "同步：记已同步的标记",
    "notification/2": "添加通知：任意文本都接受",
    "dungeon/5": "离开地城：不看参数，有进行中的一局就结束它（客户端撤退 / 通关后自己发）",
    "dungeon/20": "断线重连：1 = 放弃是合法的选择，结束进行中的一局",
    "endless_tower/1": "开战：层号 1（主塔第 1 层）是真实存在、总能打的层，钥匙够就扣",
    "challenge/272": "同步：换日时把状态翻到今天",
    "challenge/528": "出击：有免费次数就扣，不看参数",
    "challenge/529": "领奖：不看参数，领以前各天没领的；换日同上",
    "conquering/1": "同步：换日时加免费リセット，敌人没排的排好，编成去掉不在的角色",
    "conquering/2": "要敌人数据：同上",
    "conquering/3": "出击：第 1 关、1 – 3 队是合法的，出击就冻结编成",
    "conquering/6": "リセット：不看参数，有免费次数就用",
    "conquering/7": "编成：空的队是合法的",
    "conquering/8": "BC リセット：不看参数，买得起就扣",
    **{"arena/%d" % cmd: "换日、换周时把状态翻到今天" for cmd in (272, 273, 274, 532, 533, 535)},
    "offline_reward/1": "同步：换日时把状态翻到今天",
    "offline_reward/2": "领取：-1 和到点的那几份都是合法的",
    "limited_reward/2": "领取：在时段里就给 AP",
    "arena/528": "参加：不看参数，没参加就参加",
    "arena/530": "换对手：不看参数，全赢了或者有次数、券就换",
    "arena/531": "编成：不满 4 人是合法的",
}
# 乱填的请求没有应答是原版行为的
NO_REPLY = {
    **{"battle/%d" % cmd: "没有在打的时候晚到的、重复的战斗命令，不管" for cmd in (*range(101, 107), *range(108, 112), 114, 117)},
    "battle/107": "209 由桥推（legacy_battle.closed），这里是替身，看不到",
    "star_stone/1": "失败时推的是请求里那颗星石的当前状态；星石不存在就没有可推的（客户端发的都是自己列表里的 uid）",
    "star_stone/2": "同上", "star_stone/3": "同上",
    "star_plate/1": "同上（星盘）", "star_plate/2": "同上（星盘）",
    "trigger/257": "新手教学的 Skip：应答就是各教学完成的消息，没有说到教学的什么都不做",
    "dungeon/22": "BEGIN_TRIGGER 只是告诉服务器楼层建好了，原版没有应答；没有进行中的一局什么都不扣",
    "guild/306": "没有公会时不回（客户端登录后不看有没有公会就问，回错误会弹窗）", "guild/307": "同上",
    "exploration/144": "断线续玩的选择：放弃没有应答；继续时没有可续的，由旧实现重发一次探索同步（这里是替身，看不到）",
    "exploration/16": "同步由旧实现的连接推（这里是替身，看不到）",
    "exploration/96": "上报位置：原版没有应答，客户端不等",
}


class Providers(dict):
    """旧实现的函数换成什么都不做的替身，返回值的形状和真的一样（乱填的请求应该在用到它们之前就被拒绝）。"""

    def __init__(self):
        super().__init__(
            capacity=lambda: (-750, 800), deployment=lambda: R.DEFAULT_DEPLOY, team=lambda: R.EMPTY_TEAM, craft_data=lambda: {},
            roles_teams=lambda saved: R.load_teams(saved, R.EMPTY_TEAM, R.DEFAULT_DEPLOY), behavior=lambda uid, rid: 0,
            team_power=lambda: 0, recent_power=lambda: 0, event_shop=lambda event: 0, role_extra=lambda rid, uid, data: None, orbment_resync=lambda: None,
            save_team=lambda raw: None, save_deployment=lambda slots: None)          # 旧实现收不下（真的会校验队员）

    def __missing__(self, key):
        return lambda *a, **k: []


class Errors(logging.Handler):
    def __init__(self):
        super().__init__(logging.ERROR)
        self.records = []

    def emit(self, record):
        self.records.append(record)


def request(index, cmd, bucket, rng):
    args = [rng.choice(INTS) for _ in range(8)]
    texts = [rng.choice(TEXTS) for _ in range(4)]
    if bucket == "s32":
        return Rpc.make(index, s32=[[cmd], [a % 1000 for a in args]], u64=[[rng.choice(INTS)]], strs=[texts])
    return Rpc.make(index, u32=[[cmd], args], u64=[[rng.choice(INTS)]], strs=[texts])





def check(per_route, part, parts):
    """第 part 份路由（按名字排好后每 parts 条取一条）→ (问题, 路由总数)。"""
    design = Design()
    with open(SAVE, encoding="utf-8") as f:
        save = json.load(f)
    router = Router()
    register_all(router)
    # 先做一次登录时的角色、任务、成就同步：按现有角色整理编成（去掉已经不在的实例）、补上该开的教学、结算成就，这是存档本身的整理，不算乱填请求改的
    for module, cmd in (("role", 257), ("quest", 256), ("achievement", 17)):
        router.dispatch(Ctx(SystemClock(), save, design=design, legacy=Providers()), Rpc.make(MODULES[module].up_index, u32=[[cmd], []], strs=[[]]))
    blob = pickle.dumps(save)                                       # 每个请求还原一份，比深拷贝快
    buckets = {m.up_index: m.bucket for m in MODULES.values()}
    names = {m.up_index: n for n, m in MODULES.items()}
    errors = Errors()
    logging.getLogger("server").addHandler(errors)
    logging.getLogger("server").setLevel(logging.INFO)
    logging.getLogger("server").propagate = False
    problems = []
    for index, cmd in sorted(router.routes(), key=lambda r: (names.get(r[0], ""), r[1]))[part::parts]:
        name = "%s/%d" % (names.get(index, index), cmd)
        found = {}
        rng = random.Random(name)                                  # 每条路由自己的随机序列：加了别的路由不影响这条
        for _ in range(per_route):
            session = pickle.loads(blob)
            rpc = request(index, cmd, buckets.get(index, "u32"), rng)
            if not router.handles(rpc, session):                   # 不归这个处理器的（没有在打的战斗），真的不会送到
                break
            errors.records.clear()
            out = router.dispatch(Ctx(SystemClock(), session, design=design, legacy=Providers()), rpc)
            if errors.records:
                exc = errors.records[0].exc_info[1] if errors.records[0].exc_info else None
                found.setdefault("出错：%s" % (("%s: %s" % (type(exc).__name__, exc)) if exc else errors.records[0].getMessage())[:160], rpc)
            elif not out:
                if name not in NO_REPLY:
                    found.setdefault("没有应答", rpc)
            elif name not in MAY_CHANGE:
                changed = sorted(k for k in set(session) | set(save) if (session.get(k) or None) != (save.get(k) or None))
                if changed:
                    found.setdefault("乱填的请求改了存档：%s" % ", ".join(changed[:6]), rpc)
            if len(found) >= 3:
                break
        problems += ["%s  %s  （例：u32=%s s32=%s strs=%s）" % (name, p, list(q.u32), list(q.s32), list(q.strs)) for p, q in sorted(found.items())]
    return problems, len(router.routes())


def main(per_route, parts=4):
    with ProcessPoolExecutor(parts) as pool:
        done = list(pool.map(check, [per_route] * parts, range(parts), [parts] * parts))
    problems = sorted(p for found, _ in done for p in found)
    print("\n".join(problems) or "%d 条路由都守住了" % done[0][1])
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 60))
