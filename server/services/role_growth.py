"""角色养成的计算：训练给多少经验、要多少钱、升到几级；觉醒的成功率、变成什么。纯数据，不改存档。

客户端自己有一套预览算法（PlayerRole.CalcTrainingResult / CalcConsumingResult / CalcNormalAdvancingResult /
CalcSpecialAdvancingResult / CalcAdvancingExtraChance，Level.CalcNewLv），点确认之前显示给玩家看；服务器的结果要和它一致，
所以这里照同样的规则算（依据见本地 docs/mobile/08-后续实施手册.md 附录 J.3、A.7）。手游没有活动加成协议，不乘倍率。

角色实例用字典传：{"id": 角色 id, "level": 等级, "xp": 当前等级内的经验, "luck": 运气}。
  - 等级表：level 行（按角色的 _levelGroup）给 _lvMin / _lvMax，第 n 级升下一级要的经验在 level_ival 的
    第 _ivalIdStart + (n − _lvMin) 行（_xpCap）；满级不再涨经验。
  - 训练：每个素材按 role_training 里（素材的 _trainingGroup，素材等级）那一行给 _xp、收 _currency_amount（货币 _currency_type）；
    查不到行的素材不给经验也不收钱。
  - 运气：素材和目标同一个角色组（_roleGroup）时，目标运气加上素材的运气，上限 100。
  - 觉醒成功率 = upgrade 行的 _chance + 加成，上限 100；加成 = 每个「和目标同角色组，或自己的 _catalyst 带标志 1」的
    素材的 _upgradeBonusChance 之和。普通觉醒变成 _next（费用行 _upgradeRequest），特殊觉醒变成 _specialNext
    （_specialUpgradeRequest）。新形态的等级是它等级组的最低级；特殊觉醒且形态不变时是最高级。
  - 觉醒要目标满级；满级时要的素材个数：普通觉醒按稀有度 1 – 5 个（★5 以上都是 5），特殊觉醒 1 个。
和客户端预览不同的一处：level_ival 的 _lvAutoUpdate 为假的等级（834 行里 13 行）经验满了不自动升级。客户端预览在这里把
经验写成「还差多少」（像是笔误），这里停在满经验、多出来的不算溢出。角色用的等级组里没有这种等级。
还没核对的（PC 版没有 ★8，要看手游的函数；接角色模块的觉醒之前先确认）：
  - ★8 角色（301 个）的 _next 是自己。普通觉醒照 PC 的规则会回到等级组的最低级（130 → 120），不像是真有的入口，
    advancing 对「普通觉醒、形态不变」先返回 None，不开放。
  - ★8 觉醒要几个素材（这里按 5）；手游的觉醒预览多了 requiredRarity（对素材稀有度的要求），这里没有算。
  - upgrade 行的条件（_condition1 / _param1）由调用方检查。
"""
LUCK_MAX, CHANCE_MAX, CATALYST_ANY = 100, 100, 1
_training_index = {}


def _role(design, role):
    return design.row("role", role["id"])


def xp_caps(design, level_group):
    """{等级: 升下一级要的经验}，最高级是 0。连同 (最低级, 最高级) 一起返回。"""
    row = design.row("level", level_group)
    ival = design.table("level_ival")
    lo, hi = row["_lvMin"], row["_lvMax"]
    return {lv: (ival[row["_ivalIdStart"] + lv - lo]["_xpCap"] if lv < hi else 0) for lv in range(lo, hi + 1)}, lo, hi


def add_xp(design, level_group, level, xp, gained):
    """加经验：返回 (新等级, 新经验, 溢出的经验)。溢出 = 到满级之后多出来的部分。"""
    caps, lo, hi = xp_caps(design, level_group)
    start, ival = design.row("level", level_group)["_ivalIdStart"], design.table("level_ival")
    while gained > 0 and level < hi:
        need = caps[level] - xp
        if gained < need:
            return level, xp + gained, 0
        if not ival[start + level - lo]["_lvAutoUpdate"]:
            return level, caps[level], 0
        level, xp, gained = level + 1, 0, gained - need
    return (level, 0, gained) if level >= hi else (level, xp, 0)


def luck_after(design, target, materials):
    group = _role(design, target)["_roleGroup"]
    same = sum(m.get("luck", 0) for m in materials if (_role(design, m) or {}).get("_roleGroup") == group)
    return min(target.get("luck", 0) + same, LUCK_MAX)


def _training_row(design, group, level):
    table = design.table("role_training")
    if _training_index.get("table") is not table:                 # 按（组, 等级）建一次索引；换了表（测试）就重建
        _training_index.update(table=table, rows={(r["_group"], r["_lv"]): r for r in table.values()})
    return _training_index["rows"].get((group, level))


def training(design, target, materials):
    """训练的结果：{"level", "xp", "luck", "gained" 得到的经验, "overflow" 溢出的经验, "cost" {货币类型: 数量}}。
    目标不是能养成的角色（查不到行、没有等级组）返回 None。"""
    trow = _role(design, target)
    if not (trow and design.row("level", trow["_levelGroup"])):
        return None
    gained, cost = 0, {}
    for m in materials:
        mrow = _role(design, m)
        row = mrow and _training_row(design, mrow["_trainingGroup"], m["level"])
        if row:
            gained += row["_xp"]
            cost[row["_currency_type"]] = cost.get(row["_currency_type"], 0) + row["_currency_amount"]
    level, xp, overflow = add_xp(design, trow["_levelGroup"], target["level"], target.get("xp", 0), gained)
    return {"level": level, "xp": xp, "luck": luck_after(design, target, materials), "gained": gained,
            "overflow": overflow, "cost": cost}


def extra_chance(design, target, materials):
    group, total = _role(design, target)["_roleGroup"], 0
    for m in materials:
        row = _role(design, m)
        if row and (row["_roleGroup"] == group or row["_catalyst"] & CATALYST_ANY):
            total += row["_upgradeBonusChance"]
    return total


def required_materials(rarity, special=False):
    """满级的角色觉醒要几个素材。"""
    return 1 if special else min(max(rarity, 0), 5)


def advancing(design, target, materials, special=False):
    """觉醒的预期结果；这个角色不能这样觉醒（没有下一形态、表里缺行）返回 None。
    {"id" 新形态, "level" 新等级, "luck", "chance" 成功率（百分数）, "cost" cost 表的行号,
     "ready" 目标满级没有, "required" 要几个素材}"""
    row = _role(design, target)
    if not row:
        return None
    nxt = design.row("role", row["_specialNext" if special else "_next"])
    upgrade = design.row("upgrade", row["_specialUpgradeRequest" if special else "_upgradeRequest"])
    levels = nxt and design.row("level", nxt["_levelGroup"])
    if not (nxt and upgrade and levels):
        return None
    unchanged = nxt["_id"] == target["id"]
    if unchanged and not special:                                  # ★8 的 _next 是自己：没核对，不开放（见文件开头）
        return None
    return {"id": nxt["_id"], "level": levels["_lvMax" if unchanged else "_lvMin"],
            "luck": luck_after(design, target, materials),
            "chance": min(upgrade["_chance"] + extra_chance(design, target, materials), CHANCE_MAX),
            "cost": upgrade["_cost"],
            "ready": target["level"] == design.row("level", row["_levelGroup"])["_lvMax"],
            "required": required_materials(row["_rarity"], special)}
