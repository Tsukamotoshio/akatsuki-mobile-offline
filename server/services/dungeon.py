"""地城（活动副本）的进出（6b）：开一局、楼层信息、撤退的结算、离开。纯函数。

一局的状态存在存档键 dungeon_run：{"instance", "section", "floors": [普通层, 头目层], "floor": 第几层（0 起）, "ap": 进本 AP, "paid": 扣过没有}。
楼层来自 data/dungeon_floors.json（design/dungeon_floors.py 从 OBB 的楼层文本生成，手游自己的 Kind 编号）：普通层 5 个变体里抽一个，第二层是头目层。

客户端的规则（反汇编手游 PlayerDungeon / EnterDungeonHandler / SectionFloorInfoConverter / RewardHolder / ErrorHandler）：
  - 进本 ENTER_DUNGEON 0 [实例, section] → REPLY_ENTER_DUNGEON 256 [实例, 是否重连, 0] + strs[0] = SectionFloorInfo 的 JSON：
    "1" section、"2" 第几层（0 起，标题显示 +1）、"3" 楼层名（客户端按名字读 OBB 里的楼层文本）、"4" 战斗场景（battle_scene 的行；表里查不到各副本用哪个，
    先用 1 = scene_b01，和旧实现一样，自定）、"6" 动态物件 [{"21": uid, "22": salvage, "23": Kind, "24": 锚点 uid}]（客户端按 "24" 放到锚点上；锚点宝箱的 uid 就用锚点 uid）、"7" 预载的敌人、"12" 是不是最后一层（"1"）、"38" 破坏箱怪（6c）、"99" 出生点 uid（可以没有）。
    PC 版另有 "5" 支援角色、"70" 任务，手游不读。
    strs[1]（不是重连时）= 出战队伍 List<RoleData>[2] 的 JSON [[先发], [替补]]：手游 EnterDungeonHandler.CreateRoleData 把它反序列化后直接
    设成 PlayerBattle.TeamRoles（PC 是客户端自己克隆编成、再加 section 的 _defalutCP；手游改成服务器给）。每人带 "resume": true 和
    "attribute": {"5": _defalutCP}：RoleData 反序列化时按表重算全部属性，resume 为真才把发来的属性盖回去，这样只定开局 CP。
    没有这一段客户端越界报错，停在出击画面。
  - 楼层建好后客户端发 BEGIN_TRIGGER 22（空，不用回；手游 SubSceneFloor.InitGame 建好每一层都发）。进本 AP（dgn_section_info._ap_ticket，
    普通 AP）在第一次收到它时才扣，一局只扣一次：进本时只查够不够，楼层没建好就不扣（旧实现的做法，用户 2026-11-02 定，防止加载失败时
    重点出发被反复扣）。PC 版正常进本先发 GAME_START 18 等 276 再发 22；手游正常进本不发 18，只有重连（BuildRecoonectInfo）发 18 [1]，
    回 REPLY_GAME_START 276（空）。
  - 撤退 RETREAT 7 → REPLY_REWARD 259，整数 [结算行, section, 玩法结果, 耀晶片状态, 奖品类型, 奖品号, 分队经验, 耀晶片数]
    （手游 8 个，PC 多一个 bracerXp）、字符串 [评价, ResultData, 礼盒, 评价礼盒]；玩法结果 3 = 撤退，客户端播失败演出、开惩罚面板，播完自己发 EXIT。
    ResultData 的键和 PC 同名类一样（"50" – "56" 统计、"60" 丢失的物品、"91" – "93" 货币 / 物品 / 角色），91 – 93 要给空字典。
  - 离开 EXIT_DUNGEON 5 → REPLY_EXIT_DUNGEON 261（空）。
  - 错误 REPLY_ERROR 2457 [错误码]：2 进本出错、35 进本出错并提示 AP 不足（手游 ErrorHandler 的跳转表）。
  - 交互 INTERACT 2 [uid, Kind, x, y(, 子类型)] + strs（6c，反汇编 PlayerDungeon.Interact / SubSceneFloor.OnInteractReply）：
    应答 REPLY_INTERACT 258 [uid, Kind, isLock, status]（也可以在 strs[0] 放 [[同样四项], …] 的 JSON 一次回多个）。
    客户端对不是敌人的交互物按它更新状态（status 1 = 开了 / 用掉了）；敌人不看 258，等服务器开战。
    客户端发交互时按 uid 锁住输入，258 不解锁（回 uid 0 的话一直锁着，实机卡住，PC 版旧实现的做法在手游上不行）。
    不处理的交互回 REPLY_ERROR 2457 [5] + strs [uid]：手游 ErrorHandler 的跳转表里 3、4、5、10 – 16 等码都走同一支——
    把 strs 包成事件派给交互应答，SubSceneFloor.OnInteractReply 见码不为 0 就 UnlockInput(strs[0])，不弹提示。5 是 PC 的 DOOR_CANT_OPEN。
    Kind（手游 InteractiveKind）：1 敌人、2 采掘 / 宝箱、3 门、4 出入口、5 出生点、6 破坏箱、7 动态锚点。各 Kind 怎么处理见 INTERACTIONS。
    开宝箱 REPLY_SALVAGE 515 [uid] + strs [salvage_group, GiftBoxResultInfo JSON, 探索技能候选]：客户端按 uid 记下结果，开箱动画播完在日志栏显示。
    第三项是 List<int> 的 JSON，非空就弹探索技能三选一（PanelDungeonBuff，要 1–3 个）；给 "[]" 会以 0 个打开、报错并打断开箱动画，所以给空串。
    破坏箱 REPLY_BREAK_BOX 278 [uid, 6, isLock, status] + strs [成功 "1", 显示类型, giftbox 号]（ReplyBreakBoxHandler；
    成功才播碎掉，否则只解锁输入）。客户端每次碰破坏箱都给计数加一，只有收到成功的 278 才减（旧实现实机：回失败或报错，
    之后采集点、剧情点都点不动），所以打碎过的再碰也回成功，显示类型 4（空），不给东西。显示类型（手游 BreakBoxType）：1 跳出敌人、2 七曜石、3 物品、4 空、5 BC，客户端按那一行 giftbox 飘字。
    下一层 REPLY_GO_TO_NEXT 257 [1 = 摸出口触发, 实例] + strs[0] = 新一层的 SectionFloorInfo；客户端自己切场景，建好后再发 22。
依据见本地 docs/mobile/07-进度与实施手册.md 6b、6c。
"""
import json
import os

from . import bag as B
from . import energy as EN
from . import event_dungeon as ED
from . import team as TM
from .role_data import instances

FLOORS_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "data", "dungeon_floors.json")
RUN = "dungeon_run"
KEYS = (RUN, *EN.KEYS)
READ = ("player_lv",)                                                    # AP 上限按分队等级算
BATTLE_SCENE = 1
STARTERS = 4
REPLY_ENTER = 256                                                        # 进本和重连进本的应答
RETREAT = 3
ERR_ENTER, ERR_INTERACT, ERR_AP = 2, 5, 35
MOB, SALVAGE, GATE, ENTRANCE, PLAYER, BREAK_BOX, ANCHOR = 1, 2, 3, 4, 5, 6, 7
# Kind → 处理办法：battle 开战、open 回 status 1（门打开）、next 去下一层、salvage 开宝箱、break 打碎破坏箱（services/dungeon_loot，
# 这两样一局里每个只能用一次）；不在表里的回 ERR_INTERACT（只解锁输入，什么都不变）。最后一层的出口是 clear（通关结算，services/dungeon_result）
INTERACTIONS = {MOB: "battle", GATE: "open", ENTRANCE: "next", SALVAGE: "salvage", BREAK_BOX: "break"}
ONCE = ("salvage", "break")                                              # 一局里每个只能用一次
LOOT_KEYS = (RUN, *B.STORE, "currencies", "dungeon_bc_water")
LOOT_READ = ("orbments", "backpack_buys", "ship_bonus")
_cache = {}


class Refused(Exception):
    def __init__(self, code, why):
        super().__init__(why)
        self.code = code


def floors(path=None):
    """data/dungeon_floors.json（读到了就缓存）。没有文件或读不出来就是空的（进本会被拒，data_check 会报），不缓存：生成之后不用重启。
    生成：python tools/jp_mobile/design/dungeon_floors.py --obb <手游 OBB>。"""
    path = path or FLOORS_PATH
    if path not in _cache:
        try:
            with open(path, encoding="utf-8") as f:
                _cache[path] = json.load(f)
        except (OSError, ValueError):
            return {"sections": {}, "floors": {}}
    return _cache[path]


def known(design, data, run):
    """这一局的难度和楼层现在的数据里还有没有（PC 版移来的副本可能换成了没装的数据）。"""
    return design.row("dgn_section_info", run["section"]) is not None and run["floors"][run["floor"]] in data["floors"]


def listed_row(design, instance, day):
    """这个实例今天在活动列表里的那一行（services/event_dungeon.listed）；不在列表里是 None。"""
    return next((row for row in ED.listed(design, day) if row["_instanceId"] == instance), None)


def start(design, data, s, rules, instance, section, day, now_ts, rng, counts=None):
    """开一局：校验，抽普通层的变体，写 s[RUN]。不行抛 Refused。AP 这里只查够不够，扣在楼层建好的 BEGIN_TRIGGER（paid）。
    counts：今天各 section 通关几次（services/dungeon_result.today_counts），这个难度的次数用完了进不去。"""
    row = design.row("dgn_section_info", section)
    chain = data["sections"].get(str(section))
    event = listed_row(design, instance, day)
    if event is None or section not in ED.SECTIONS.get(instance, []) or row is None or not chain:
        raise Refused(ERR_ENTER, "副本 %s / %s 现在进不了" % (instance, section))
    if ED.remaining(event, counts or {})[ED.SECTIONS[instance].index(section)] == 0:
        raise Refused(ERR_ENTER, "副本 %s / %s 今天的通关次数用完了" % (instance, section))
    if EN.get(s, rules, EN.ACTION, now_ts) < row["_ap_ticket"]:
        raise Refused(ERR_AP, "AP 不够")
    s[RUN] = {"instance": instance, "section": section, "floors": [rng.choice(chain["pool"]), chain["boss"]], "floor": 0,
              "ap": row["_ap_ticket"], "paid": False}
    return s[RUN]


def floor_json(data, run):
    name = run["floors"][run["floor"]]
    born = (data["floors"].get(name) or {}).get("born") or 0
    dynamic = [{"21": str(it[0]), "22": str(it[2]), "23": str(it[1]), "24": str(it[0])} for it in run.get("dynamic") or ()]
    info = {"1": str(run["section"]), "2": str(run["floor"]), "3": name, "4": str(BATTLE_SCENE), "6": dynamic, "7": [],
            "12": "1" if run["floor"] == len(run["floors"]) - 1 else "0", "38": []}
    if born:
        info["99"] = str(born)
    return json.dumps(info, separators=(",", ":"))


CP = "5"                                                                 # RoleAttribute.Cp


def team_rows(design, run, team):
    """team = [[先发 RoleData 原型], [替补]]（旧实现给）。每人开局 CP = section 的 _defalutCP。"""
    cp = float(design.row("dgn_section_info", run["section"])["_defalutCP"])
    return [[dict(r, resume=True, attribute={CP: cp}) for r in row] for row in team]


def team_json(design, run, team):
    """进本应答 strs[1]。"""
    return json.dumps(team_rows(design, run, team), ensure_ascii=False, separators=(",", ":"))


def team_uids(run, main):
    """这一局的先发、替补 [[uid…], [uid…]]：地城里换过人的看 run["team"]，没换过就是主编成 main。"""
    team = (run or {}).get("team")
    return [team[:STARTERS], team[STARTERS:]] if team else main


def members(s, run=None):
    """[(角色, uid)] 先发、替补各一排：run 这一局的；不给就是主编成。"""
    rid_of = {uid: rid for _, uid, rid in instances(s)}
    return [[(rid_of[uid], uid) for uid in row if uid in rid_of] for row in team_uids(run, TM.main_uids(s))]


def reorder(s, main, order):
    """地城里改编成：order 是现在这支队伍里的下标，前 4 个是先发。对不上的返回 False。"""
    now = [uid for row in team_uids(s[RUN], main) for uid in row]
    if not order or len(set(order)) < len(order) or not set(order) <= set(range(len(now))):
        return False
    s[RUN] = dict(s[RUN], team=[now[i] for i in order])
    return True


def reconnect_strings(data, run, team, condition, done):
    """重连进本 256 [实例, 1, 0] 的字符串（反汇编手游 EnterDungeonHandler / ReconnectBuilder）：
    [楼层信息, 交互物 [[uid, Kind, isLock, status], …], 队伍, 位置 x, 位置 y, 传送目标 uid, 要接着打的敌人]。
    位置是格子坐标：这一层上次交互时队长站的格子（run["at"]），没交互过的给出生点；一定要给，不给会站到房间外面。交互物只列变了样子的：打掉的敌人、用过的宝箱和破坏箱、开了的门。
    condition：每人现在的血量、EP、CP（services/resume），没有的照进本时的样子；done：这一层打掉的敌人 uid。"""
    interacts = [[int(uid), MOB, 1, 0] for uid in done]
    floor = data["floors"][run["floors"][run["floor"]]]
    for uid, kind, *_ in (*floor["interacts"], *(run.get("dynamic") or ())):
        if opened_key(run, uid) in (run.get("opened") or ()):
            interacts.append(interact_reply(uid, kind, True, lock=kind != GATE))
    for row in team:
        for role in row:
            role["attribute"] = {**role["attribute"], **condition.get(role["uid"], {})}
    return [floor_json(data, run), json.dumps(interacts, separators=(",", ":")), json.dumps(team, ensure_ascii=False, separators=(",", ":")),
            *map(str, run.get("at") or floor["born_at"]), "0", "[]"]


def pay(s, rules, now_ts):
    """楼层建好了（BEGIN_TRIGGER）：扣进本 AP，一局只扣一次。返回 AP 更新推送的列表；没有进行中的一局或已经扣过返回 []。
    AP 不够（进本之后又被改少了，比如 GM 工具）抛 Refused：这一局留着（没扣过），撤退时还报得出 section（结算行查不到时惩罚面板会崩）。"""
    run = s.get(RUN)
    if not run or run.get("paid"):
        return []
    updates = []
    if run["ap"] > 0:
        if EN.get(s, rules, EN.ACTION, now_ts) < run["ap"]:
            raise Refused(ERR_AP, "AP 不够")
        updates = EN.spend(s, rules, EN.ACTION, run["ap"], now_ts)[1]
    s[RUN] = dict(run, paid=True)
    return updates


def find(data, run, uid, kind):
    """这一局当前这层上、这个 Kind、这个 uid 的交互物 [uid, Kind, Sid, 模型, 参数]（楼层文本里的，加上锚点上刷的 run["dynamic"]）；
    没有返回 None。"""
    floor = data["floors"].get(run["floors"][run["floor"]]) or {}
    return next((it for it in (*floor.get("interacts", ()), *(run.get("dynamic") or ())) if it[0] == uid and it[1] == kind), None)


def set_dynamic(s, objs):
    """这一层锚点上刷的东西（services/dungeon_loot.anchor_chests 的结果）记进 s[RUN]，楼层信息的 "6" 和交互都按它；
    刷出来的宝箱 uid 另按层记在 spawned（通关评价数宝箱用，下一层时 dynamic 会换掉）。"""
    run = s[RUN]
    spawned = dict(run.get("spawned") or {}, **{str(run["floor"]): [it[0] for it in objs if it[1] == SALVAGE]})
    s[RUN] = dict(run, dynamic=objs, spawned=spawned)
    return s[RUN]


def add_loot(s, given):
    """这一局拿到的东西（宝箱、破坏箱实际给到的 {"currency", "items"}）累计进 s[RUN]["loot"]，通关结算面板列出来。"""
    loot = {kind: dict(v) for kind, v in (s[RUN].get("loot") or {}).items()}
    for kind in ("currency", "items"):
        bucket = loot.setdefault(kind, {})
        for k, v in (given.get(kind) or {}).items():
            bucket[str(k)] = bucket.get(str(k), 0) + int(v)
    s[RUN] = dict(s[RUN], loot=loot)


def interaction(data, run, uid, kind):
    """这次交互怎么处理：INTERACTIONS 里的办法；没有进行中的一局、uid 不在这层上、或者 Kind 不处理的回 "ignore"。
    出口在最后一层时是 "clear"（通关）。"""
    if not run or run.get("cleared") or not find(data, run, uid, kind):            # 通关之后到离开之间什么都不处理
        return "ignore"
    how = INTERACTIONS.get(kind, "ignore")
    if how == "next" and run["floor"] >= len(run["floors"]) - 1:
        return "clear"
    opened = opened_key(run, uid) in (run.get("opened") or ())
    if how in ONCE and opened:
        return "broken" if how == "break" else "ignore"
    # 开了的封门再点，照样回打开：开门的推送到的时候，客户端可能还没切回地城
    return "ignore" if how == "open" and uid in sealed(data, run) and not opened else how


def here(data, run):
    """这一层楼层文本里的交互物。"""
    return (data["floors"].get(run["floors"][run["floor"]]) or {}).get("interacts", ())


def sealed(data, run):
    """这一层的封门 [uid]：参数「触发器 & 循环 & 能不能点 & 一开始就开着」后两项都是 0 的门，敌人清完才开。"""
    return [uid for uid, kind, _, _, params in here(data, run) if kind == GATE and params[2:4] == ["0", "0"]]


def swept(data, run, done):
    """这一层的敌人都打完了。done：打掉的敌人 uid（字符串）。"""
    return all(str(uid) in done for uid, kind, *_ in here(data, run) if kind == MOB)


def opened_key(run, uid):
    return "%d:%d" % (run["floor"], uid)


def mark_opened(s, uid):
    """这一局这层的这个宝箱开过了、破坏箱打碎了、门开了（存进 s[RUN]["opened"]）。"""
    run = s[RUN]
    if opened_key(run, uid) in (run.get("opened") or ()):
        return
    s[RUN] = dict(run, opened=[*(run.get("opened") or ()), opened_key(run, uid)])


def interact_reply(uid, kind, status, lock=False):
    """258 的整数：[uid, Kind, isLock, status]。用掉了的（开过的宝箱）lock 为真：客户端按 isLock 决定还能不能交互（头上的图标、
    外观停在打开的样子），重连还原时也只把 isLock 1 + status 1 的宝箱算作「宝物発見」（FloorReconnectBuilder）。"""
    return [uid, kind, 1 if lock else 0, 1 if status else 0]


def next_floor(s):
    """去下一层：s[RUN] 的 floor + 1，返回新的一局。调用方先确认不是最后一层（interaction 返回 "next"）。"""
    s[RUN] = dict(s[RUN], floor=s[RUN]["floor"] + 1, at=None)
    return s[RUN]


def retreat_reply(design, run):
    """撤退的 259：(整数, 字符串)。没有进行中的一局也照回（section 0），客户端在等它（不过 section 查不到行时惩罚面板会崩，
    所以一局只在离开时清）。"""
    section = run["section"] if run else 0
    row = design.row("dgn_section_info", section) if section else None
    result = {"50": [], "51": [], "52": [], "53": [], "54": [], "55": [], "56": [], "60": [], "91": {}, "92": {}, "93": {}}
    return ([row["_resultId"] if row else 0, section, RETREAT, 0, 0, 0, 0, 0],
            ["D", json.dumps(result, separators=(",", ":")), "", ""])
