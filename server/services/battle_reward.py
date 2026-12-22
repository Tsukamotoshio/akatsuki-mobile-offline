"""打赢一场战斗的奖励，哪种来源都有的部分：经验、セピス、ミラ。纯函数，改的是存档字典 s。
关卡、塔、地城自己的奖励由各自的模块发。手游的敌人 _dropGroup 全是 0、_giftGroup 里没有物品，所以没有物品掉落；
itemdrop 里和敌人组（mob_group）编号相同的池是给礼盒、容器用的，和战斗无关。

  - 经验：每个敌人 role._exp +（等级 − 1）× 2（客户端 RoleData.ProvideExp），连续战每一战的都算，先发和替补每人都拿全额。
  - セピス：敌人的 role._giftGroup；主石英「敵を倒した時」的记在 battle["sepith"]（turn.py），七种各加这么多。
  - ミラ：先发身上带 GIFT 的被动，按 rules/battle.json 的 gift_chance 开它参数里的礼盒（文本 200020656）。
主石英没有经验：手游的 quartz._xpOnUpgrade 都是 0，升级不看它（PC 版才看）。
"""
from . import role_growth as G
from .battle import start as BS
from .battle import state as S
from .rewards import empty
from .role_data import RoleData, base_uid
from .role_training import unit

SEPITH = range(32, 39)
GIFT = 1282                                                        # StatusCase：参数第 2 个是礼盒


def gifts(design, sid):
    """技能的附加项里 GIFT 的礼盒。"""
    row, out = design.row("skill", sid) or {}, []
    for i in range(1, 13):
        status = design.row("status", row.get("_add%d" % i) or 0)
        if status and status["_case"] == GIFT:
            out.append(row["_add%d_param" % i][1])
    return out


def earned(design, rewards, battle, chance, rng):
    """→（每人的经验, {货币: 数}）。chance：gift_chance。"""
    exp, got = 0, empty()
    for wave in battle["waves"]:
        for row in (design.row("role", rid) for rid in wave["roles"]):
            exp += row["_exp"] + (max(1, wave["lv"]) - 1) * 2
            rewards.open_giftbox(row["_giftGroup"], got)
    for gift in (gift for u in battle["units"].values() if u["side"] == S.PLAYER for sid in u["passives"] for gift in gifts(design, sid)):
        if rng.random() * 100 < chance:
            rewards.open_giftbox(gift, got)
    for t in SEPITH if battle.get("sepith") else ():
        got["currency"][t] = got["currency"].get(t, 0) + battle["sepith"]
    return exp, got["currency"]


def level_up(design, s, battle, exp):
    """我方全员加经验。返回 [(Order, uid, 角色, 旧等级, 新等级)]。"""
    builder, levels, out = RoleData(design), s.setdefault("role_lv", {}), []
    for order, u in sorted(BS.members(battle).items()):
        if u["side"] != S.PLAYER:
            continue
        me = unit(design, builder, s, u["uid"], u["role"])
        lv, xp, _ = G.add_xp(design, design.row("role", u["role"])["_levelGroup"], me["level"], me["xp"], exp)
        levels[u["uid"]] = {"lv": lv, "xp": xp}
        if u["uid"] == base_uid(s, u["role"]):
            levels.pop(str(u["role"]), None)                       # 很老的存档按角色 id 记的那条，已经迁过来了
        out.append((order, u["uid"], u["role"], me["level"], lv))
    return out


def result_json(exp, currency, levels):
    """202 的 Reward。exps 每人必须两项：角色、主石英（客户端直接取第二项）。"""
    return {"items": {}, "sepiths": {str(t): n for t, n in currency.items()}, "death": 0,
            "exps": {str(order): [{"old_lv": old, "new_lv": new, "exp": exp}, {"old_lv": 1, "new_lv": 1, "exp": 0}]
                     for order, _, _, old, new in levels}}
