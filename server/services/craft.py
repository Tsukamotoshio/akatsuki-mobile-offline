"""战技（Craft）的升级和指挥技能（Aura）开启：训练里「同名角色 / 咪西」素材带来的效果。纯规则，不改存档。

客户端的战技数据（PlayerRole.GetCraft(角色的 _craftGroup) → Craft）= 服务器给的一个技能 id 列表 craft_data {组: {"craft_group", "crafts"}}，
再按 craft_learning 表（每个战技组一批学习行）过滤出这个角色看得见的（Craft.GetCrafts，PC 源码，手游同名）：
  - 学习行条件 _condition1–3 / _condN Param1：Rarity 角色稀有度 ≥ 参数；Aura 这个技能（按技能组比）已经在服务器列表里；
    Avatar 角色的 _avatarId == 参数；Equipment 角色穿着的装备（item 行）里有 _param2 是这个数的，学到的就是表里那个技能，不在服务器列表里；
    Friendship 客户端不检查。
  - 一行对应一个技能组；列表里同技能组的那个才是「当前等级」的技能 id（skill._skillGroup 相同；组号 0 的用自己的 id）。
  - 指挥技能（skill._type 4，Aura）要先「开启」（把它加进服务器列表）才看得见：学习行带 Aura 条件的就是这类。
升级 = 列表里的当前技能换成 skill._nextLevel（等级 skill._skillLV）。

存档（旧实现的格式）：craft_swap {战技组: {原来的技能 id: 现在的技能 id}}，旧实现读列表时把原 id 换成现在的；
craft_extra {战技组: [开启了的指挥技能 id]}（新键，旧实现的列表里没有，由桥在 craft_data 提供者里并进去）。
原版规则（游戏内文本 4048 / 46052）：
  - 用同名角色（同角色组）训练：随机一个战技 +1 级；火焰咪西（_catalyst 带标志 2）：随机一个战技 +1 级。
  - 水蓝咪西（标志 4）：这个角色有还没开启、稀有度够了的指挥战技就必定开启；没有（已经开了或这个角色没有指挥战技）
    就 30% 概率随机一个战技 +1 级。
"""
CATALYST_CRAFT, CATALYST_AURA = 2, 4
COND_RARITY, COND_AURA, COND_AVATAR, COND_EQUIPMENT = 1, 3, 4, 5
SKILL_AURA = 4
AURA_CRAFT_CHANCE = 0.3


def apply_extra(crafts, state):
    """旧实现给的 craft_data（{组: {"craft_group", "crafts"}}）并上开启了的指挥技能（升过级的换成现在的 id，和旧实现换 craft_swap 一样）。
    原地改并返回。"""
    for group, skills in (state.get("craft_extra") or {}).items():
        entry = crafts.get(str(group))
        if entry is not None:
            swap = (state.get("craft_swap") or {}).get(str(group)) or {}
            entry["crafts"] = sorted(set(entry.get("crafts") or []) | {int(swap.get(str(s), s)) for s in skills})
    return crafts


class Crafts:
    def __init__(self, design):
        self._skill, learn = design.table("skill"), design.table("craft_learning")
        self._rows = {}
        for row in sorted(learn.values(), key=lambda r: r["_id"]):
            self._rows.setdefault(row["_group"], []).append(row)

    def group_of(self, skill_id):
        row = self._skill.get(skill_id)
        return (row and row["_skillGroup"]) or skill_id

    def taught(self, group):
        """这个角色组不用另外开启就会的战技、被动（要开启的是指挥技能）。"""
        return sorted({r["_skill"] for r in self._rows.get(group, ()) if COND_AURA not in (r["_condition1"], r["_condition2"], r["_condition3"])})

    def _has(self, server, skill_id):
        group = self.group_of(skill_id)
        return any(self.group_of(s) == group for s in server)

    def _current(self, server, skill_id):
        """学习行的技能在服务器列表里现在是哪个 id；列表里没有给 None。"""
        group = self.group_of(skill_id)
        return next((s for s in server if self.group_of(s) == group), None)

    def _passes(self, row, server, rarity, avatar, learned, worn=()):
        for i in (1, 2, 3):
            cond, param = row["_condition%d" % i], row["_cond%dParam1" % i]
            if cond == COND_RARITY and rarity < param:
                return False
            if cond == COND_AURA and learned != self._has(server, row["_skill"]):
                return False
            if cond == COND_AVATAR and avatar != param:
                return False
            if cond == COND_EQUIPMENT and param not in worn:
                return False
        return True

    def visible(self, group, server, rarity, avatar, worn=()):
        """这个角色战技菜单里的战技（Craft.GetCrafts）：[(学习行的技能, 列表里现在的 id)]。worn：穿着的装备的 item._param2。"""
        out, seen = [], set()
        for row in self._rows.get(group, ()):
            sid = row["_skill"]
            if self.group_of(sid) in seen or sid not in self._skill:
                continue
            if self._passes(row, server, rarity, avatar, True, worn):
                seen.add(self.group_of(sid))
                gear = COND_EQUIPMENT in (row["_condition1"], row["_condition2"], row["_condition3"])
                out.append((sid, self._current(server, sid) or (sid if gear else None)))
        return out

    def upgradable(self, group, server, rarity, avatar):
        """能升一级的战技：[(现在的 id, 下一级的 id)]。服务器列表里没有的、已经满级的不算。"""
        out = []
        for _, current in self.visible(group, server, rarity, avatar):
            nxt = self._skill.get(current, {}).get("_nextLevel") if current else 0
            if nxt and nxt in self._skill:
                out.append((current, nxt))
        return out

    def activatable(self, group, server, rarity, avatar):
        """还没开启、条件够了的指挥技能（Craft.GetActivatableAuras）：[技能 id]。"""
        out, seen = [], set()
        for row in self._rows.get(group, ()):
            sid = row["_skill"]
            if self._skill.get(sid, {}).get("_type") != SKILL_AURA or self.group_of(sid) in seen:
                continue
            if self._passes(row, server, rarity, avatar, learned=False):
                seen.add(self.group_of(sid))
                out.append(sid)
        return out

    def train(self, state, group, server, rarity, avatar, effects, rng):
        """训练的战技效果。effects：每个素材一项，"upgrade"（同名 / 火焰咪西）或 "aura"（水蓝咪西）。
        server：这个战技组现在的列表（这里原地跟着改，下一个素材看到的是上一个之后的）；改的写进 state 的 craft_swap / craft_extra。
        返回 [("upgrade", 旧 id, 新 id) / ("aura", 技能 id)]。没有任何能升的就什么都不发生。"""
        done = []
        for effect in effects:
            if effect == "aura":
                found = self.activatable(group, server, rarity, avatar)
                if found:
                    sid = found[0]
                    server.append(sid)
                    state.setdefault("craft_extra", {}).setdefault(str(group), []).append(sid)
                    done.append(("aura", sid))
                    continue
                if rng.random() >= AURA_CRAFT_CHANCE:
                    continue
            options = self.upgradable(group, server, rarity, avatar)
            if not options:
                continue
            current, nxt = options[rng.randrange(len(options))]
            server[server.index(current)] = nxt
            swap = state.setdefault("craft_swap", {}).setdefault(str(group), {})
            key = next((k for k, v in swap.items() if int(v) == current), str(current))   # 同一个技能升第 2 次：改它已经链到的那一项
            swap[key] = nxt
            done.append(("upgrade", current, nxt))
        return done
