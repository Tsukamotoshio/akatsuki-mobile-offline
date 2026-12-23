"""地城里放回复アーツ（客户端 DungeonSkillMenu 列的是 skill._costDungeon > 0、不对敌人放的）。纯函数。

S_DUNGEON USE_SKILL 16 [技能] + strs[0] = [[施法者 uid], [目标 uid…]] 的 JSON → 272 []，strs[0] = List<RoleUpdate> 的 JSON：
按位置对应 TeamRoles（0–3 先发，4 起替补），没变的是 null。目标由客户端按范围挑好。客户端收不到应答，菜单会一直锁着。
回多少和战斗里一样，EP 消耗用 _costDungeon，同样算消耗率。
"""
from .battle import damage, effect
from .battle import skill as K
from .battle import start as BS
from .battle.hero import Heroes
from .craft import Crafts
from .role_data import RoleData

BENCH_AT = 4


def cast(design, session, team, book, condition, sid, caster, targets):
    """team：[先发, 替补]，各是 [(角色, uid)]；book：craft_data；condition：每人现在的血量、EP（没有的是满的）。
    返回 (272 的列表, 新的 condition)；放不出来的返回 ([], condition)。"""
    members, crafts = [*team[0], *team[1]], Crafts(design)
    kits = BS.kits(design, RoleData(design), session, members, crafts, book)
    units = {u["uid"]: u for u in BS.heroes(design, Heroes(design), kits, condition, 0, BS.deployment(None, len(members), 0), 0, crafts)}
    me = units.get(caster)
    if not me or sid not in me["skills"]:
        return [], condition
    skill = K.load(design, sid)
    _, price = K.cost(me, {**skill, "_costBattle": skill["_costDungeon"]})
    if not skill["_costDungeon"] or skill["cast"] & K.FOE or me["ep"] < price:
        return [], condition
    changed = {caster: {BS.EP: me["ep"] - price}}
    for uid in targets:
        if uid in units and (gain := effect.healing(me, units[uid], skill, damage.load())) > 0:
            changed.setdefault(uid, {})[BS.HP] = units[uid]["hp"] + gain
    names = {BS.HP: "hp", BS.EP: "ep"}
    places = {uid: i for i, (_, uid) in enumerate(team[0])} | {uid: BENCH_AT + i for i, (_, uid) in enumerate(team[1])}
    out = [None] * (1 + max(places[uid] for uid in changed))
    for uid, now in changed.items():
        out[places[uid]] = {names[key]: value for key, value in now.items()}
    return out, {**condition, **{uid: {**condition.get(uid, {}), **now} for uid, now in changed.items()}}
