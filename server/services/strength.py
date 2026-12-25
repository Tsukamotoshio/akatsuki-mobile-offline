"""队员的最终能力值和总战力（客户端的算法），以及直接能当战斗单位的 RoleData。都从会话里的角色、装备、导力器按手游的表现算。"""
from . import team as TM
from .battle import start as BS
from .battle.hero import Heroes
from .craft import Crafts, craft_data
from .kizuna import score
from .role_data import RoleData

ATTRS = (("hp", 2), ("str", 6), ("def", 7), ("ats", 8), ("adf", 9), ("spd", 10))
FRESH, SEEN = 60, "_power_seen"                      # 秒；上次算的总战力和时刻，只在内存里


def kits(design, s, members):
    """[(角色, uid)] → 战斗单位的原料（BS.kits）；表里没有的角色跳过。"""
    known = [m for m in members if design.row("role", m[0])]
    return BS.kits(design, RoleData(design), s, known, Crafts(design), craft_data(design, s)) if known else []


def roles(design, s, members):
    """[(角色, uid)] → 客户端直接拿来当战斗单位的 RoleData（带战技）。"""
    return [BS.role_data(kit) for kit in kits(design, s, members)]


def attrs(design, s, uid, rid):
    """最终能力值，取整；算不出给 None。"""
    for kit in kits(design, s, [(rid, uid)]):
        final = Heroes(design).sheet(kit["role"], kit["plate"]).attrs
        return {name: int(final[a]) for name, a in ATTRS}


def total(design, s):
    """总战力，和客户端显示的一样：最高的一个 + 其余的一成。只看主编成的先发。"""
    team = [attrs(design, s, uid, rid) for rid, uid in TM.members(s)[0]]
    scores = [score(a) for a in team if a]
    return max(scores) + (sum(scores) - max(scores)) // 10 if scores else 0


def recent(ctx):
    """算成就用的总战力：战斗中、一分钟以内用上次算的（客户端每 5 秒问一次，算一遍要拼全队的能力值）。"""
    now, (value, at) = ctx.clock.now().timestamp(), ctx.state(SEEN) or (0, None)
    if at is None or not 0 <= now - at <= FRESH and not ctx.session.get("in_battle"):
        value = total(ctx.design, ctx.session)
        ctx.put(SEEN, (value, now))
    return value
