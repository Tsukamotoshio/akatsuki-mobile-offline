"""扭蛋的抽取规则：一抽出什么。纯数据，不改存档；扣费、发放、历史、箱子的重置和上限由扭蛋模块做。

卡池（gacha_box 行）有两种，看 _boxType（客户端 IsProbabilityBox 只认 1）：

概率池（_boxType 1，日服最终数据里 17 个）——draw：
  1. 先定稀有度：七个比例列 _n_ratio … _le_ratio 对应稀有度 1 – 7（万分比）；
  2. 再在这个稀有度里选一格：组（gacha 表里 _gachaGroupId 等于卡池行 _gachaGroupId 的行，卡池号和组号可以不同）里
     该稀有度所有行的格子，按 _roleRatio 加权。当期 UP 就是权重更大的格子，不需要另外的 UP 逻辑；
  3. 每抽给 1 个角色，放回（抽到过的还能再抽到）。
  已核对 2023-06 的几期：UP 角色的概率和 wiki「提供割合」一致。

BOX 池（_boxType 0：1、11 – 15、30032 – 30034、30464，和补出来的单头奖池）——draw_box：
  箱子里每个奖品有固定份数（_roleNumber；各格之和等于卡池行的 _boxLimited），抽一次拿走 1 份，不放回；
  客户端的卡池详情显示「剩余 / 总数」。这种池的 _gachaRarity 是奖品档位，不是角色的星级（档位 2 的行里有 ★3、★4 角色）。
  剩下的份数里怎么抽，原版读不到，自定：每一份等概率（不看比例列和 _roleRatio）。
  箱子抽空、_lastOne（最后一个的奖励）、花钱重置（resetCost）是模块的事。

十连的限定格（还没实现，做 4e-2 时确认后接上）：抽法行 _limitedGroupB = 1 的十连里，推断有一格只从
  _limitedSectionCheck = 1 的行里抽。证据：卡池 30347 只有十连、价格是 1 张券，组里唯一带标记的行装着 7 个 ★6 角色
  （行的 _gachaRarity 写的是 5），比例列有 ★6 5% 但组里没有稀有度 6 的行——像「★6 確定」券；别的池带标记的也只有 ★4 / ★5 行。
  pool(rows, limited_only=True) 给出只含标记行的候选，为这一格留的。带 _limitedGroupB 但组里没有标记行的池
  （30032 – 30034）候选为空，要退回普通抽取。除此之外十连每抽独立，手游 wiki 的卡池页没有别的保底说法。

自定的归一（概率池）：比例列有值、但组里没有这个稀有度的格子（30347 的 ★6），或比例加起来不是 10000 的，
  只在真能抽到的稀有度之间按比例分。
依据见本地 docs/mobile/07-进度与实施手册.md 附录 J.1。
"""
import random

RATIO_COLUMNS = ("_n_ratio", "_hn_ratio", "_r_ratio", "_sr_ratio", "_ssr_ratio", "_ur_ratio", "_le_ratio")   # 稀有度 1 – 7


def pool(rows, limited_only=False):
    """概率池的候选：{稀有度: [(角色 id, 权重)]}。
    rows 由调用方挑好：同一个组、没上锁的（客户端的条件：_gachaLocked 不是 1，或玩家已解锁）。"""
    out = {}
    for row in rows:
        if limited_only and not row.get("_limitedSectionCheck"):
            continue
        for rid, weight in zip(row["_role"], row["_roleRatio"]):
            if rid and weight > 0:
                out.setdefault(row["_gachaRarity"], []).append((rid, weight))
    return out


def rarity_weights(box, slots):
    """{稀有度: 比例}，只含这个卡池真能抽到的稀有度。"""
    return {n: box[col] for n, col in enumerate(RATIO_COLUMNS, 1) if box.get(col, 0) > 0 and slots.get(n)}


def odds(box, slots):
    """{(稀有度, 角色 id): 概率}，概率池一抽里每个角色的概率。核对 wiki 的「提供割合」和测试用。"""
    rarities = rarity_weights(box, slots)
    total, out = sum(rarities.values()), {}
    for rarity, ratio in rarities.items():
        weights = sum(w for _, w in slots[rarity])
        for rid, w in slots[rarity]:
            out[(rarity, rid)] = out.get((rarity, rid), 0) + ratio / total * w / weights
    return out


def draw(box, slots, rng=random):
    """概率池抽一次：返回 (稀有度, 角色 id)。卡池里什么都抽不到（配置错）就抛 ValueError。"""
    rarities = rarity_weights(box, slots)
    if not rarities:
        raise ValueError("卡池 %s 没有可抽的内容" % box.get("_id"))
    rarity = rng.choices(list(rarities), weights=list(rarities.values()))[0]
    rid, _ = rng.choices(slots[rarity], weights=[w for _, w in slots[rarity]])[0]
    return rarity, rid


def box_stock(rows):
    """BOX 池一箱的内容：{(档位, 角色 id): 份数}。同一个角色在同一档占多格的加在一起。"""
    out = {}
    for row in rows:
        for rid, number in zip(row["_role"], row["_roleNumber"]):
            if rid and number > 0:
                key = (row["_gachaRarity"], rid)
                out[key] = out.get(key, 0) + number
    return out


def draw_box(stock, taken, rng=random):
    """BOX 池抽一次：从剩下的份数里等概率拿 1 份，返回 (档位, 角色 id)。taken 是这一箱已经抽走的 {(档位, 角色 id): 份数}，
    由调用方记在存档里、抽完自己加 1。箱子空了抛 ValueError（调用方应该先看剩余、回「已抽完」的错误码）。"""
    left = {key: n - taken.get(key, 0) for key, n in stock.items() if n > taken.get(key, 0)}
    if not left:
        raise ValueError("箱子已经抽空")
    return rng.choices(list(left), weights=list(left.values()))[0]
