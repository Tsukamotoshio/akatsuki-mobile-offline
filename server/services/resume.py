"""断线续玩：战斗中掉线回到同一场的同一手，副本中掉线回到同一层。纯函数。

存什么（存档键 resume_runtime = {"battle": 是不是在战斗里, "state": {键: repr}}）：会话里不进存档的状态整体存下——
战斗账本、地城里打掉的怪都在里面，不按键挑；下划线开头的键只属于这条连接，不存。有整数键和元组，JSON 存不下，所以每个值存 repr，用 literal_eval 读（不会执行代码）。
战斗里每次轮到下一手（客户端 StartTurn 109）存一次；地城里不在战斗时，每个请求之后有变化就存。

客户端的规则（反汇编手游 SceneSync.GetSwitchSceneModule、SceneExploration.OnPanelLoaded、PlayerBattle.HandleResume、BattleDataInitializer.ResumeGame）：
  - 通用同步的检查点是地城（32）时，登录后先弹「戦闘を再開しますか」，回 S_DUNGEON 20 [0 继续 / 1 放弃]，不进街区。
  - 探索同步 3 [地图, 城市, 是否重连]：重连为 1 时（教学任务 101 做完之后）弹「戦闘を再開しますか」，
    回 Reconnected 144 [0 继续 / 1 放弃]。
  - Resume 214 用 DataSegment：先发片数，再发 [全部战斗单位 List<RoleData>（按 Order，我方先发、替补、敌人）, BattleInput, BattleInfo]。
    RoleData 带 "resume": true 时，按表算完属性之后用发来的 "attribute" 盖回去；status_flag、咏唱、技能延迟率也在 RoleData 里。
    客户端按它重建战场，跳过开场，直接发 109 要这一手。
  - 状态图标不在 214 里：重建时读状态池，所以先发状态同步 512。
"""
import ast
import json
import logging

from ..ids import S_BATTLE
from . import dungeon as DG

log = logging.getLogger(__name__)
KEY = "resume_runtime"
OFFER = "_resume_offer"                          # 登录时有可以续的，还没等到客户端选继续还是放弃
NOW = "_resume_now"                              # 这条请求处理完就存一份战斗，不等下一个 109
START_TURN = 109
RESUME = 214
HP, MAX_HP, EP, MAX_EP, CP = "1", "2", "3", "4", "5"
PLAYER, ENEMY = 0, 1
# 敌人重建时只按表算能力值和属性，下面这些靠 RoleData._attribute 的初值（RoleDefine.ATTRIBUTE_DEFAULT）；发来的 "attribute" 会整个换掉初值，
# 所以要自己带上，少了客户端报 KeyNotFound。24 总伤害率、41–47 各属性 EP 消耗率、48 CP 消耗率是百分比，其余 0。我方由客户端自己补全。
MOB_DEFAULTS = {**{str(a): 0 for a in (*range(15, 24), 25, 26, 27, 31, 32, 49)}, **{str(a): 100 for a in (24, *range(41, 49))}}
PIECES = ["1"]                                   # DataSegment 的片数


def freeze(state, saved_keys):
    skip = {*saved_keys, KEY}
    return {"battle": bool(state.get("in_battle")), "state": {k: repr(v) for k, v in state.items() if k not in skip and not k.startswith("_")}}


def _keep(state, frozen):
    changed = state.get(KEY) != frozen
    state[KEY] = frozen
    return changed


def before(state, saved_keys, rpcs):
    """处理请求之前：轮到下一手（回合边界）就存下这场战斗，在处理 109 之前，续战时客户端会重发它。返回要不要落盘。"""
    if not state.get("in_battle") or not any(r.index == S_BATTLE and r.u32 and START_TURN in r.u32[0] for r in rpcs):
        return False
    state[OFFER] = None
    return _keep(state, freeze(state, saved_keys))


def after(state, saved_keys):
    """请求处理完：不在战斗里（或者有 NOW）时，地城里存一份，别的地方清掉。登录后还没决定续不续时不动。返回要不要落盘。"""
    if state.get(OFFER) or state.get("in_battle") and not state.get(NOW):
        return False
    state.pop(NOW, None)
    return _keep(state, freeze(state, saved_keys) if in_dungeon(state.get(DG.RUN)) or state.get("in_battle") else None)


def load(ctx):
    """继续：把存下的状态装回会话（重复的请求不再装）。返回掉线时是不是在战斗里。"""
    frozen = ctx.state(KEY) if ctx.state(OFFER) else None
    ctx.put(OFFER, None)
    for key, value in (thaw(frozen) if frozen else {}).items():
        ctx.put(key, value)
    return bool(ctx.state("in_battle"))


def drop(ctx):
    """放弃。"""
    ctx.put(OFFER, None)
    ctx.put(KEY, None)


def thaw(frozen):
    out = {}
    for key, text in frozen["state"].items():
        try:
            out[key] = ast.literal_eval(text)
        except (ValueError, SyntaxError):
            log.warning("续玩状态 %s 读不回来，略过", key)
    return out


def in_dungeon(run):
    """有一局没通关的地城：登录后从检查点进重连，不走探索同步。"""
    return bool(run and not run.get("cleared"))


def wanted(state, run):
    """登录时有没有可以续的：一局没通关的地城，或者掉线时在战斗里。教学任务 101 没做完时探索同步不弹选择，战斗不续。"""
    if in_dungeon(run):
        return True
    return int((state.get("quests") or {}).get("101", {}).get("status") or 0) == 4 and bool((state.get(KEY) or {}).get("battle"))


def unit(order, base, faction, appear, hp, ep=None, cp=None, max_hp=None, max_ep=None, flags=None, tarry=(), spelling=None):
    """214 的一个单位。base：RoleData 原型（至少有 id、uid、level）。属性以原型里的为底，血量、EP、CP 用现值。
    tarry：[(1 技能 / 2 咏唱, 键, 延迟率)]；spelling：正在咏唱的 {"skill", "target", "point"}。"""
    attrs = dict(base.get("attribute") or {})
    attrs.update({k: v for k, v in ((MAX_HP, max_hp), (MAX_EP, max_ep), (HP, hp), (EP, ep), (CP, cp)) if v is not None})
    out = dict(base, faction=faction, appear=appear, resume=True, attribute=attrs)
    if flags:
        out["status_flag"] = flags
    for kind, name in ((1, "skill_tarry_change"), (2, "spelling_tarry_change")):
        rates = {str(key): rate for k, key, rate in tarry if k == kind}
        if rates:
            out[name] = rates
    if spelling:
        out["spelling_info"] = spelling_info(spelling)
    return out


def spelling_info(spelling):
    """客户端的 SpellingInfo。spelling：{"skill", "point" 或 "target"}。
    目标是格子还是单位只能给一样：两样都给时客户端当成格子，发动时强转单位报 InvalidCastException、整场卡住。"""
    info = {"skill_id": spelling["skill"], "target_uid": "", "target_battle_order": 0, "target_point": None}
    if spelling.get("point"):
        info["target_point"] = {"x": spelling["point"][0], "y": spelling["point"][1]}
    elif spelling.get("target") is not None:
        info["target_battle_order"] = spelling["target"] + 1                                           # 从 1 起，客户端减 1
    return info


def resume_strings(units, battle_input, total_damage, continued_times, sbreaking=False):
    """214 第二条（唯一一片）的字符串。sbreaking：队首是抢 S 插进来的，只能放 S クラフト。"""
    info = {"is_battle_finish": False, "is_game_win": False, "is_retreat": False, "is_sbreaking": sbreaking, "changed": False,
            "total_damage": int(total_damage), "continued_times": int(continued_times), "resume_opening": False}
    return [json.dumps(x, ensure_ascii=False, separators=(",", ":")) for x in (units, battle_input, info)]
