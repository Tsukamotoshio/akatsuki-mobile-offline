"""地城（活动副本）的进出（6b）：开一局、楼层信息、撤退的结算、离开。纯函数。

一局的状态存在存档键 dungeon_run：{"instance", "section", "floors": [普通层, 头目层], "floor": 第几层（0 起）, "ap": 进本 AP, "paid": 扣过没有}。
楼层来自 data/dungeon_floors.json（legacy_data/floors.py 从 OBB 的楼层文本生成，手游自己的 Kind 编号）：普通层 5 个变体里抽一个，第二层是头目层。

客户端的规则（反汇编手游 PlayerDungeon / EnterDungeonHandler / SectionFloorInfoConverter / RewardHolder / ErrorHandler）：
  - 进本 ENTER_DUNGEON 0 [实例, section] → REPLY_ENTER_DUNGEON 256 [实例, 是否重连, 0] + strs[0] = SectionFloorInfo 的 JSON：
    "1" section、"2" 第几层（0 起，标题显示 +1）、"3" 楼层名（客户端按名字读 OBB 里的楼层文本）、"4" 战斗场景（battle_scene 的行；表里查不到各副本用哪个，
    先用 1 = scene_b01，和旧实现一样，自定）、"6" 动态物件（6d）、"7" 预载的敌人、"12" 是不是最后一层（"1"）、"38" 破坏箱怪（6c）、"99" 出生点 uid（可以没有）。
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
依据见本地 docs/mobile/07-进度与实施手册.md 6b。
"""
import json
import os

from . import energy as EN
from . import event_dungeon as ED

FLOORS_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "data", "dungeon_floors.json")
RUN = "dungeon_run"
KEYS = (RUN, *EN.KEYS)
READ = ("player_lv",)                                                    # AP 上限按分队等级算
BATTLE_SCENE = 1
RETREAT = 3
ERR_ENTER, ERR_AP = 2, 35
_cache = {}


class Refused(Exception):
    def __init__(self, code, why):
        super().__init__(why)
        self.code = code


def floors(path=None):
    """data/dungeon_floors.json（读到了就缓存）。没有文件或读不出来就是空的（进本会被拒，data_check 会报），不缓存：生成之后不用重启。
    生成：python tools/jp_mobile/legacy_data/floors.py --obb <手游 OBB>。"""
    path = path or FLOORS_PATH
    if path not in _cache:
        try:
            with open(path, encoding="utf-8") as f:
                _cache[path] = json.load(f)
        except (OSError, ValueError):
            return {"sections": {}, "floors": {}}
    return _cache[path]


def allowed(design, instance, day):
    """这个实例今天能不能进：活动列表里今天开着的副本（services/event_dungeon.listed）。"""
    return any(row["_instanceId"] == instance for row in ED.listed(design, day))


def start(design, data, s, rules, instance, section, day, now_ts, rng):
    """开一局：校验，抽普通层的变体，写 s[RUN]。不行抛 Refused。AP 这里只查够不够，扣在楼层建好的 BEGIN_TRIGGER（paid）。"""
    row = design.row("dgn_section_info", section)
    chain = data["sections"].get(str(section))
    if not allowed(design, instance, day) or section not in ED.SECTIONS.get(instance, []) or row is None or not chain:
        raise Refused(ERR_ENTER, "副本 %s / %s 现在进不了" % (instance, section))
    if EN.get(s, rules, EN.ACTION, now_ts) < row["_ap_ticket"]:
        raise Refused(ERR_AP, "AP 不够")
    s[RUN] = {"instance": instance, "section": section, "floors": [rng.choice(chain["pool"]), chain["boss"]], "floor": 0,
              "ap": row["_ap_ticket"], "paid": False}
    return s[RUN]


def floor_json(data, run):
    name = run["floors"][run["floor"]]
    born = (data["floors"].get(name) or {}).get("born") or 0
    info = {"1": str(run["section"]), "2": str(run["floor"]), "3": name, "4": str(BATTLE_SCENE), "6": [], "7": [],
            "12": "1" if run["floor"] == len(run["floors"]) - 1 else "0", "38": []}
    if born:
        info["99"] = str(born)
    return json.dumps(info, separators=(",", ":"))


CP = "5"                                                                 # RoleAttribute.Cp


def team_json(design, run, team):
    """进本应答 strs[1]：team = [[先发 RoleData 原型], [替补]]（旧实现给）。每人开局 CP = section 的 _defalutCP。"""
    cp = float(design.row("dgn_section_info", run["section"])["_defalutCP"])
    return json.dumps([[dict(r, resume=True, attribute={CP: cp}) for r in row] for row in team], ensure_ascii=False, separators=(",", ":"))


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


def retreat_reply(design, run):
    """撤退的 259：(整数, 字符串)。没有进行中的一局也照回（section 0），客户端在等它（不过 section 查不到行时惩罚面板会崩，
    所以一局只在离开时清）。"""
    section = run["section"] if run else 0
    row = design.row("dgn_section_info", section) if section else None
    result = {"50": [], "51": [], "52": [], "53": [], "54": [], "55": [], "56": [], "60": [], "91": {}, "92": {}, "93": {}}
    return ([row["_resultId"] if row else 0, section, RETREAT, 0, 0, 0, 0, 0],
            ["D", json.dumps(result, separators=(",", ":")), "", ""])
