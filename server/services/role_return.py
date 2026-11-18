"""强化返还（手游新增）的计算：哪些角色能返还、返还后变成什么、退回哪些东西。纯数据，不改存档。

游戏里的说明（文本 200011219）：角色回到 ★5 1 级，装备熟练度、战技等级、导力器的开孔和强化、潜在力、换装都重置；
从 ★5 1 级起用掉的素材退回八成；★8 和 LE 角色不能返还。
退回的东西客户端有预览（UIRoleReturn 的五个 Return…Reward 函数，礼物盒号是写死在客户端里的算法），服务器发的要和预览
一致，所以这里照同样的规则给出礼物盒和角色（规则从手游的函数反汇编读出，依据见本地
docs/mobile/07-进度与实施手册.md 附录 J.3）。礼物盒的内容已经是八成的量，照发即可。

角色实例用字典传：{"id", "level", "equipment": [武器 id, 防具 id], "equipment_lv": [武器强化, 防具强化],
  "orbment": [各孔的等级，第 0 格不用、1 起是孔 1 – 6：0 没开、1 开了、2 以上强化过],
  "crafts": [(战技现在的技能等级 _skillLV, 是不是光环技)], "attr_bonus": {属性 id: 加点}}。
  「是不是光环技」由调用方按 craft_learning 判断（客户端 IsAuraSkill，接模块时读）。

六部分：
  1. 等级：★5 等级 ≥ 2 → 礼物盒 100010000 + 等级；★6 → 100010030 + 等级；★7 → 100013100 + 等级。
  2. 觉醒：形态号 = 角色 id 的后两位（6 是 ★6 的第一个形态）。returnType 0 的角色当初是吃同名 ★6 觉醒的，退 ★6 角色；
     returnType 1 的是用道具，只退礼物盒。
       ★6、形态号 ≥ 7：returnType 0 → 100010104 + 形态号，退（形态号 − 6）个 ★6；returnType 1 → 100010094 + 形态号。
       ★7、形态号 ≥ 12：returnType 0 → 100010119 + 形态号，退（形态号 × 2 − 14）个 ★6；
                        returnType 1 → 100010109 + 形态号，退 5 个 ★6。
  3. 装备：武器、防具各算「强化次数」=（装备 id 后两位 − 1）× 10 + 强化等级，≥ 1 时给 按属性的基数 + 次数 + 1。
     基数：武器 100010200 +（属性 − 1）× 100，防具 100010900 +（属性 − 1）× 100，属性 1 – 7。
  4. 战技：每个 2 级以上的战技算（等级 − 1）次，合计 n ≥ 1 时：returnType 0 → 100012800 + n，另退 n 个 ★1 形态的自己；
     returnType 1 → 100012600 + n。另外每个 1 级以上的光环技各给一个 100013000。
  5. 导力器：按连线的形状选一组礼物盒（开孔的一组、强化的一组，后者号码大 100）；
     默认没开、现在开了的孔有 k 个 → 开孔组的第 1 … k 个；等级 ≥ 2 且默认等级 ≤ 1 的孔有 k 个 → 强化组的第 1 … k 个。
  6. 潜在力：物理三项（role_attribute_bonus 第 2 行列的属性）加点之和 p ≥ 1 → 100012000 + p；
     魔法三项（第 3 行）之和 m ≥ 1 → 100012300 + m。
个别角色算出来的礼物盒表里没有（角色组 19601 的换装形态 422xx 的一部分、95020），客户端的预览也是跳过，调用方同样跳过。
"""
LEVEL_GIFT = {5: 100010000, 6: 100010030, 7: 100013100}
AWAKE_GIFT = {(6, 0): 100010104, (6, 1): 100010094, (7, 0): 100010119, (7, 1): 100010109}
WEAPON_GIFT, ARMOR_GIFT, ELEMENTS = 100010200, 100010900, range(1, 8)
CRAFT_GIFT = {0: 100012800, 1: 100012600}
AURA_GIFT = 100013000
ORBMENT_OPEN_GIFT, ORBMENT_UPGRADE_OFFSET = 100011800, 100
# 导力器连线的形状（每条线上的孔数，从多到少）→ 礼物盒组的偏移
ORBMENT_SHAPES = {(6,): 0, (5, 1): 10, (4, 2): 20, (3, 3): 30, (4, 1, 1): 40, (3, 2, 1): 50, (2, 2, 2): 60,
                  (3, 1, 1, 1): 70, (2, 2, 1, 1): 80}
PHYSICAL_GIFT, MAGIC_GIFT, PHYSICAL_ROW, MAGIC_ROW = 100012000, 100012300, 2, 3
COST_ROW = 40000                                                    # cost 表的行：800 BC
BASE_RARITY = 5


def returnable(row):
    """role 行能不能返还（★5 – ★7、不是非常规角色、returnType 不是负数——LE 和绝大多数 ★8 是 −1）。
    ★8 一律不行：表里有 7 个 ★8 形态（1318 – 1323、95018）returnType 是 0，客户端的检查会放行，但等级和觉醒部分
    对 ★8 什么都不退，和游戏说明「★8 不能返还」也矛盾，所以这里多挡一条。
    锁定、在队伍 / 远征 / 生产 / 船舱 / 讨伐里、有羁绊关系的也不行，那些由调用方看存档。"""
    return bool(row) and BASE_RARITY <= row["_rarity"] <= 7 and not row["_nonRegular"] and row["_returnType"] >= 0


def form_id(role_id, form):
    """同一个角色的第 form 个形态（1 = ★1 … 5 = ★5，6 起是 ★6 以后的各个形态）。"""
    return role_id // 100 * 100 + form


def _add(out, key, n=1):
    out[key] = out.get(key, 0) + n


def _level(row, role, gifts, roles):
    rarity, rtype = row["_rarity"], row["_returnType"]
    if rarity == BASE_RARITY and role["level"] < 2:
        return
    if rarity in LEVEL_GIFT:
        _add(gifts, LEVEL_GIFT[rarity] + role["level"])
    form, first = role["id"] % 100, {6: 7, 7: 12}.get(rarity)
    if first is None or form < first or (rarity, rtype) not in AWAKE_GIFT:
        return
    _add(gifts, AWAKE_GIFT[rarity, rtype] + form)
    copies = {(6, 0): form - 6, (7, 0): form * 2 - 14, (7, 1): 5}.get((rarity, rtype), 0)
    if copies > 0:
        _add(roles, form_id(role["id"], 6), copies)


def _equipment(row, role, gifts):
    if row["_element"] not in ELEMENTS:
        return
    for slot, base in enumerate((WEAPON_GIFT, ARMOR_GIFT)):
        tier = role["equipment"][slot] % 100
        count = max(tier - 1, 0) * 10 + role["equipment_lv"][slot]
        if count >= 1:
            _add(gifts, base + (row["_element"] - 1) * 100 + count + 1)


def _crafts(row, role, gifts, roles):
    total = sum(lv - 1 for lv, _ in role["crafts"] if lv >= 2)
    auras = sum(1 for lv, aura in role["crafts"] if aura and lv > 0)
    if auras:
        _add(gifts, AURA_GIFT, auras)
    if total >= 1 and row["_returnType"] in CRAFT_GIFT:
        _add(gifts, CRAFT_GIFT[row["_returnType"]] + total)
        if row["_returnType"] == 0:
            _add(roles, row["_roleGroup"], total)                   # ★1 形态的 id 就是角色组号


def orbment_shape(orbment_row):
    """连线的形状：每条线（_links 的一项，如 "0,3,2"，0 是中心）上的孔数，从多到少。"""
    return tuple(sorted((len(line.split(",")) - 1 for line in orbment_row["_links"] if line), reverse=True))


def _orbment(design, row, role, gifts):
    orb = design.row("orbment", row["_orbment"])
    offset = orb and ORBMENT_SHAPES.get(orbment_shape(orb))
    if offset is None:
        return
    opened = upgraded = 0
    for slot in range(1, len(role["orbment"])):
        level, default = role["orbment"][slot], orb["_slotDefaultRanks"][slot - 1]
        if default == 0 and level < 1:
            continue
        opened += default == 0
        upgraded += level >= 2 and default <= 1
    for n in range(1, opened + 1):
        _add(gifts, ORBMENT_OPEN_GIFT + offset + n)
    for n in range(1, upgraded + 1):
        _add(gifts, ORBMENT_OPEN_GIFT + ORBMENT_UPGRADE_OFFSET + offset + n)


def _attr_bonus(design, role, gifts):
    for row_id, base in ((PHYSICAL_ROW, PHYSICAL_GIFT), (MAGIC_ROW, MAGIC_GIFT)):
        row = design.row("role_attribute_bonus", row_id)
        attrs = [row["_attrID_%d" % n] for n in range(1, 11) if row["_attrID_%d" % n]]
        points = sum(max(role["attr_bonus"].get(a, 0), 0) for a in attrs)
        if points >= 1:
            _add(gifts, base + points)


def preview(design, role):
    """返还的结果：{"id" 返还后的形态（★5）, "level" 1, "cost" cost 表的行号,
    "giftboxes" {礼物盒: 个数}, "roles" {退回的角色 id: 个数}}。这个角色不能返还给 None。"""
    row = design.row("role", role["id"])
    base = form_id(role["id"], BASE_RARITY)
    if not returnable(row) or (design.row("role", base) or {}).get("_rarity") != BASE_RARITY:
        return None                                                 # 测试用的角色（1、2、9000x、9999x）没有 ★5 形态
    gifts, roles = {}, {}
    _level(row, role, gifts, roles)
    _equipment(row, role, gifts)
    _crafts(row, role, gifts, roles)
    _orbment(design, row, role, gifts)
    _attr_bonus(design, role, gifts)
    return {"id": base, "level": 1, "cost": COST_ROW, "giftboxes": gifts, "roles": roles}
