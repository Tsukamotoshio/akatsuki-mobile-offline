"""試練の道（客户端叫 Conquering，面板 panel_conquering）。纯函数，改的是存档字典 s。

规则（游戏内说明，文本 2432）：
  - 9 个关卡，★4 以上的角色编 3 队，每队最多 8 人（前 4 人出战，后面的替补），第一次出击前三队都要有人。
  - 第一次出击以后编成不能改，能力值固定在那一刻（"kits"，见 battle/start.kits）。
  - 每队出击 3 次，赢了才扣。HP、EP、CP 一直接着用；倒下的退场，下一场后面的人补上；撤退的话前卫 4 人都算倒下。
  - 双方即死无效，别的状态异常、能力低下的耐性提高，回复 HP 的效果减少；不能用道具。
  - 每关的奖励领了才能打下一关（客户端按这个开关）。リセット清掉进度、次数、HP、编成锁定和没领的奖励。
  - 免费リセット每天 06:00 加一次，连同花 BC 的一天最多 5 次；BC 的价格是 progressive_price._conqueringRefreshPrice（175 → 200 → 225），每天复原。
自定的（没有资料）：HP 回复减少 WITHER%、耐性提高到有效率 × RESIST%；免费リセット最多攒 MAX_CREDIT 次、一开始就有这么多；
  敌人（原版是别的玩家的队伍）：随机 4 个不同的可用角色，装备、导力器、クオーツ照自己最强的 TOP 人里的一个按比例缩，再挑等级，战力是自己这 TOP 人平均的 POWER 倍，一关比一关高；第 1–3 关最高 ★4，4–6 关 ★5，7–9 关 ★6（星越高学会的招式和被动越多）。

存档键 conquering：{"day": 业务日, "credit": 免费リセット剩几次, "used": 今天重置了几次, "paid": 其中花 BC 的, "stage": 打过的最后一关, "reward": 领过的最后一关, "count": 出击过几次,
  "teams": {"1": [uid…]…}, "left": {"1": 还能出击几次…}, "status": {uid: {"hp", "ep", "cp"}}, "kits": {uid: kit}, "enemies": [{"score", "gift_box", "kits"}]}。旧实现同名键的格式不同，整个不要。

协议（u32 = [[命令], [错误码, …]]，u64 = [[请求号]]；错误码就是那条命令的 XxxError）：
  - Sync 1 → 17 [0, 第几片（从 1 起）, 一共几片] + [JSON 的一片]；NewRound 2 → 18、Restart 6 → 22、BCRestart 8 → 25：[0] + [同样的 JSON]，不分片。
  - BattleStart 3 [关卡, 队伍] → 19 [0, 关卡]，接着就开战；打完 20 → 客户端清掉这一场的队伍，它把错误码那一格当成关卡，所以后面要跟一次完整同步。
  - Reward 5 [关卡] → 21 [0, 关卡, 礼盒] + [GiftBoxResultInfo]；TeamEdit 7 + 三队 "uid,uid,…" → 23 [0] + [{"team_data", "use_helper_role"}]。
  - RecommendTeam 9 [关卡] → 32，分片同 Sync：别的玩家打过这一关的编成，离线没有。
"""
import json
import random
from datetime import date

from . import bag as B
from . import currency as CUR
from . import kizuna
from .battle import start as BS
from .battle import state as S
from .mail import bag_fits
from .role_data import instances

KEY = "conquering"
STAGES, TEAMS, TRIES, FRONT, TEAM_SIZE, MIN_RARITY = 9, 3, 3, 4, 8, 4
MAX_CREDIT = RESETS_A_DAY = 5
BATTLE_TYPE, MOB_GROUP, SCENE = 5, 1, 1                              # BattleType.Conquering（PC 版是 3）
GIFT, BIG_GIFT = 104601, 104602                                      # 每三关一次大的，和 wiki 一致
SHOP = 302
RESIST, WITHER = 50, 50
TOP = 12
POWER = [0.4 + 0.075 * i for i in range(STAGES)]
RESET_KEYS = (KEY, "currencies")
CLAIM_KEYS = (KEY, "currencies", "items", "item_slot_next")
CLAIM_READ = ("orbments", "backpack_buys")
ATTRS = {"hp": 2, "str": 6, "def": 7, "ats": 8, "adf": 9, "spd": 10}


class Refused(Exception):
    pass


def _cleared():
    """リセット清掉的部分。"""
    return {"stage": 0, "reward": 0, "count": 0, "left": {str(t): TRIES for t in range(1, TEAMS + 1)}, "status": {}, "kits": {}, "enemies": []}


def roll(saved, day):
    """今天的状态（新字典）。隔了几天就加几次免费リセット。"""
    today = day.isoformat()
    if not saved or "kits" not in saved:
        return {"day": today, "credit": MAX_CREDIT, "used": 0, "paid": 0, "teams": {str(t): [] for t in range(1, TEAMS + 1)}, **_cleared()}
    if saved["day"] == today:
        return dict(saved)
    days = max(0, (day - date.fromisoformat(saved["day"])).days)
    return {**saved, "day": today, "credit": min(MAX_CREDIT, saved["credit"] + days), "used": 0, "paid": 0}


def living(st, team):
    """这一队还没倒下的，按编成的顺序。"""
    return [uid for uid in st["teams"][str(team)] if st["status"].get(uid, {"hp": 1})["hp"] > 0]


# ---- 敌人 ----
def _score(sheet, kit):
    attrs = sheet.sheet(kit["role"], kit["plate"]).attrs
    return kizuna.score({key: int(attrs[a]) for key, a in ATTRS.items()})


def team_score(scores):
    """客户端显示的一队战力：最高的一个，加上别人的十分之一。"""
    return max(scores) + (sum(scores) - max(scores)) // 10


def _lines(design):
    """能当敌人的角色：{(角色组, 装扮): [从 ★4 起的各阶]}。"""
    levels, out = design.table("level"), {}
    for rid, row in sorted(design.table("role").items()):
        if row["_craftGroup"] and row["_avatarId"] and not row["_nonRegular"] and row["_rarity"] >= MIN_RARITY and row["_levelGroup"] in levels:
            out.setdefault((row["_roleGroup"], row["_avatarId"]), []).append(rid)
    return {key: sorted(rids, key=lambda r: (design.row("role", r)["_rarity"], levels[design.row("role", r)["_levelGroup"]]["_lvMin"], r)) for key, rids in out.items()}


def _enemy(design, crafts, rid, lv, uid, model, rate):
    """rid 这个角色 lv 级，装备等级、导力器、クオーツ照 model（自己的一个角色的 RoleData）的 rate 倍。"""
    row = design.row("role", rid)
    data = {"id": rid, "uid": uid, "level": lv, "equipment": [row["_weapon"], row["_armor"], 0], "equipment_lv": [int(n * rate) for n in model.get("equipment_lv", (0, 0, 0))],
            "orbment": [int(n * rate) for n in model.get("orbment", (0,) * 7)], "locked": False, "faction": 0, "avatar": {str(row["_avatarId"]): 0},
            "quartz": [iid if i <= 6 * rate else 0 for i, iid in enumerate(model.get("quartz", (0,) * 7))]}
    group = row["_craftGroup"]
    return {"role": data, "plate": None, "lines": [], "book": {str(group): {"craft_group": group, "crafts": crafts.taught(group)}}}


def _fit(design, sheet, crafts, rids, uid, model, target, rate):
    """这个角色的哪一阶、哪一级最接近 target：先找满级够得着的最低一阶，再在里面找等级。"""
    def make(rid, lv):
        kit = _enemy(design, crafts, rid, lv, uid, model, rate)
        return _score(sheet, kit), kit

    def bounds(rid):
        group = design.row("level", design.row("role", rid)["_levelGroup"])
        return group["_lvMin"], group["_lvMax"]

    rid = next((r for r in rids if make(r, bounds(r)[1])[0] >= target), rids[-1])
    low, high = bounds(rid)
    while low < high:
        middle = (low + high) // 2
        low, high = (low, middle) if make(rid, middle)[0] >= target else (middle + 1, high)
    return make(rid, low)


def enemies(design, sheet, crafts, own, rng):
    """九关的敌人。own：自己最强的 TOP 人的 kit。"""
    scored = [(_score(sheet, kit), kit["role"]) for kit in own] or [(0, {})]
    base, lines, out = sum(score for score, _ in scored) / len(scored), _lines(design), []
    groups = sorted({group for group, _ in lines})
    for stage, power in enumerate(POWER, 1):
        team = []
        for i, group in enumerate(rng.sample(groups, min(FRONT, len(groups))), 1):
            line = lines[rng.choice(sorted(key for key in lines if key[0] == group))]
            rids = [r for r in line if design.row("role", r)["_rarity"] <= MIN_RARITY + (stage - 1) // 3] or line[:1]
            team.append(_fit(design, sheet, crafts, rids, "conquering-%d-%d" % (stage, i), rng.choice(scored)[1], base * power, power))
        out.append({"score": team_score([score for score, _ in team]), "gift_box": BIG_GIFT if stage % 3 == 0 else GIFT, "kits": [kit for _, kit in team]})
    return out


def eligible(design, s):
    """能编进队伍的 {uid: 角色}。"""
    return {uid: rid for _, uid, rid in instances(s) if (design.row("role", rid) or {}).get("_rarity", 0) >= MIN_RARITY}


def fill(design, sheet, crafts, builder, book, s, st, rng=random):
    """还没有敌人就排好。s：能读到全部角色数据的会话。"""
    if st["enemies"]:
        return
    lv = {uid: builder.level(s, design.row("role", rid), rid, uid) for uid, rid in eligible(design, s).items()}
    strong = sorted(eligible(design, s).items(), key=lambda m: (-design.row("role", m[1])["_rarity"], -lv[m[0]], m[0]))[:2 * TOP]
    kits = BS.kits(design, builder, s, [(rid, uid) for uid, rid in strong], crafts, book)
    st["enemies"] = enemies(design, sheet, crafts, sorted(kits, key=lambda kit: -_score(sheet, kit))[:TOP], rng)


# ---- 操作 ----
def edit(design, s, st, teams):
    """换三队的编成。teams：[[uid…]…]。"""
    known, every = eligible(design, s), [uid for team in teams for uid in team]
    if st["count"]:
        raise Refused("已经出击过，编成锁定了")
    if len(teams) != TEAMS or any(len(team) > TEAM_SIZE for team in teams) or len(set(every)) != len(every) or any(uid not in known for uid in every):
        raise Refused("编成不对 %s" % teams)
    st["teams"] = {str(t): list(team) for t, team in enumerate(teams, 1)}


def check(st, stage, team):
    """能不能用这一队打这一关。"""
    if stage != st["stage"] + 1 or stage > STAGES:
        raise Refused("现在该打第 %d 关，不是 %d" % (st["stage"] + 1, stage))
    if st["reward"] < st["stage"]:
        raise Refused("第 %d 关的奖励还没领" % st["stage"])
    if not 1 <= team <= TEAMS or not all(st["teams"].values()) or not living(st, team) or st["left"][str(team)] <= 0:
        raise Refused("第 %d 队不能出击" % team)


def sortie(design, st, stage, team):
    """开战要的 (spec, side)：side 是我方，见 modules/battle.open_battle；没有 "places"，由桥排站位。st["kits"] 要先冻结好。"""
    st["count"] += 1
    kits = [st["kits"][uid] for uid in living(st, team)]
    foes = st["enemies"][stage - 1]["kits"]
    roles = [kit["role"]["id"] for kit in foes]
    rows = [design.row("role", r) for r in roles]
    spec = {"roles": roles, "uids": [kit["role"]["uid"] for kit in foes], "group": MOB_GROUP, "lv": 1, "spds": [float(r["_spd"]) for r in rows], "hps": [float(r["_hp"]) for r in rows],
            "atk": rows[0]["_commonAtk"], "atk_list": [r["_commonAtk"] for r in rows], "cls": 0, "scene": SCENE, "trigger_id": 0, "source": KEY, "type": BATTLE_TYPE, "continue": False,
            "kits": foes, "harden": [RESIST, WITHER], "stage": stage, "team": team}
    members = [(kit["role"]["id"], kit["role"]["uid"]) for kit in kits]
    now = {uid: {BS.HP: v["hp"], BS.EP: v["ep"], BS.CP: v["cp"]} for uid, v in st["status"].items()}
    return spec, {"starters": members[:FRONT], "bench": members[FRONT:], "condition": now, "kits": kits}


def settle(st, battle, won):
    """打完一场。won：state.winner 的结果，None 是撤退、中途放弃。跨了リセット的不记。"""
    spec = battle["waves"][0]
    if spec["stage"] != st["stage"] + 1 or not st["count"]:
        return
    first = {o for o, u in battle["units"].items() if u["side"] == S.PLAYER}
    for order, u in BS.members(battle).items():
        if u["side"] == S.PLAYER:
            fled = won is None and order in first
            st["status"][u["uid"]] = {"hp": 0, "ep": u["ep"], "cp": 0} if fled else {key: u[key] for key in ("hp", "ep", "cp")}
    if won == S.PLAYER:
        st["stage"] = spec["stage"]
        st["left"][str(spec["team"])] -= 1


def claim(design, s, st, stage, rewards):
    """领第 stage 关的奖励。返回 (礼盒, 奖励, 背包变化, 货币更新)。"""
    if stage != st["reward"] + 1 or stage > st["stage"]:
        raise Refused("第 %d 关的奖励现在不能领" % stage)
    gift = BIG_GIFT if stage % 3 == 0 else GIFT
    got, equipped = rewards.resolve(gift, force=1), B.equipped_slots(s.get("orbments"))
    if not got:
        raise Refused("没有礼盒 %d" % gift)
    if not bag_fits(design, s, got["items"], equipped):
        raise Refused("仓库放不下")
    s.setdefault("currencies", {})
    changes, updates, rules = [], [], B.Rules(design)
    for iid, n in sorted(got["items"].items()):
        changes += B.grant(s, rules, iid, n, False, None, equipped)
    for kind, n in sorted(got["currency"].items()):
        updates += CUR.grant(s, kind, n)[1]
    st["reward"] = stage
    return gift, got, changes, updates


def reset(design, s, st, paid):
    """リセット。返回货币更新。编成留着，倒下的、已经不在了的都算回来 / 去掉由调用方的 prune 做。"""
    if st["used"] >= RESETS_A_DAY:
        raise Refused("今天已经重置 %d 次" % st["used"])
    updates = []
    if paid:
        price = (design.row("progressive_price", st["paid"] + 1) or {}).get("_conqueringRefreshPrice") or 0
        ok, updates = CUR.spend(s, [(CUR.BC, price)]) if price > 0 else (False, [])
        if not ok:
            raise Refused("花 BC 重置不行，价格 %s" % price)
        st["paid"] += 1
    elif st["credit"] <= 0:
        raise Refused("没有免费次数")
    else:
        st["credit"] -= 1
    st["used"] += 1
    st.update(_cleared())
    return updates


def prune(design, s, st):
    """编成里已经不在的角色去掉（锁定以后按冻结的打，不动）。"""
    if not st["count"]:
        known = eligible(design, s)
        st["teams"] = {t: [uid for uid in team if uid in known] for t, team in st["teams"].items()}


# ---- 发给客户端的 ----
def dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def credit(st):
    return min(st["credit"], RESETS_A_DAY - st["used"])


def team_data(st):
    return {t: {"id": int(t), "credit": st["left"][t], "ori_role_uids": team, "cur_role_uids": living(st, t)} for t, team in st["teams"].items()}


def team_json(st):
    return dumps({"team_data": team_data(st), "use_helper_role": {}})


def sync_json(st):
    foes = [{"score": e["score"], "gift_box": e["gift_box"], "roles": [k["role"]["id"] for k in e["kits"]], "levels": [k["role"]["level"] for k in e["kits"]]} for e in st["enemies"]]
    return dumps({"in_period": 1, "max_credit": MAX_CREDIT, "cur_credit": credit(st), "stage": st["stage"], "reward": st["reward"], "count": st["count"],
                  "roles_prototype": {uid: BS.role_data(kit) for uid, kit in st["kits"].items()}, "roles_status": st["status"], "enemy_data": foes, "team_data": team_data(st),
                  "bc_refresh_count": st["paid"], "stage_wave": 1, "shop_id": SHOP, "team_credit_max": TRIES, "helper_role_data": {}, "use_helper_role": {}})


def recommend_json(stage):
    return dumps({"stage_id": stage, "stage_wave": 1, "team_data": {}, "player_data": {}, "player_level": {}})
