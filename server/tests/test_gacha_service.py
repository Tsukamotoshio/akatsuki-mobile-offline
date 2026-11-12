"""扭蛋的抽取规则（services/gacha.py）：概率池的稀有度比例和 UP 权重、归一、限定格候选；BOX 池不放回。手写的小表。"""
import os
import random
import sys
from collections import Counter

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services import gacha                                  # noqa: E402


def row(rarity, roles, ratios, numbers=None, limited=0):
    pad = lambda xs: list(xs) + [0] * (10 - len(xs))
    return {"_gachaRarity": rarity, "_role": pad(roles), "_roleRatio": pad(ratios),
            "_roleNumber": pad(numbers or [1] * len(roles)), "_limitedSectionCheck": limited}


# 和 2023-06 的 UP 池同样的结构：★5 5%，一个 UP（权重 6950）和两个普通的（各 1483）；★4 13%，★3 82%
BOX = {"_id": 9, "_r_ratio": 8200, "_sr_ratio": 1300, "_ssr_ratio": 500}
ROWS = [row(5, [501], [6950], limited=1), row(5, [502, 503], [1483, 1483]), row(4, [401, 402], [1, 1]), row(3, [301], [1])]


def test_pool_groups_slots_by_rarity_and_skips_empty_ones():
    slots = gacha.pool(ROWS + [row(5, [504, 0], [0, 5])])          # 权重 0 的格、没有 id 的格都不算
    assert slots[5] == [(501, 6950), (502, 1483), (503, 1483)] and len(slots[4]) == 2 and len(slots) == 3
    assert gacha.pool(ROWS, limited_only=True) == {5: [(501, 6950)]}            # 限定格的候选：只有带标记的行
    assert gacha.pool(ROWS[1:], limited_only=True) == {}


def test_odds_follow_box_ratios_then_role_weights():
    o = gacha.odds(BOX, gacha.pool(ROWS))
    assert sum(o.values()) == pytest.approx(1)
    assert o[(3, 301)] == pytest.approx(0.82) and o[(4, 401)] == pytest.approx(0.065)
    assert o[(5, 501)] == pytest.approx(0.05 * 6950 / 9916) and o[(5, 502)] == o[(5, 503)]
    twice = gacha.odds(BOX, gacha.pool(ROWS + [row(5, [502], [1483])]))         # 同一个角色占两格：权重相加
    assert twice[(5, 502)] == pytest.approx(2 * twice[(5, 503)])


def test_ratios_without_slots_or_not_summing_to_10000_are_normalised():
    slots = gacha.pool(ROWS)
    box = dict(BOX, _ur_ratio=500)                                 # 比例里有 ★6、组里没有：★6 不参与
    assert gacha.rarity_weights(box, slots) == {3: 8200, 4: 1300, 5: 500}
    assert gacha.odds(box, slots) == gacha.odds(BOX, slots)
    assert gacha.odds({"_sr_ratio": 2500}, slots) == {(4, 401): 0.5, (4, 402): 0.5}     # 只有 ★4 2500：必出 ★4


def test_draws_match_the_odds():
    slots, rng, n = gacha.pool(ROWS), random.Random(7), 40000
    got = Counter(gacha.draw(BOX, slots, rng) for _ in range(n))
    assert set(got) == set(gacha.odds(BOX, slots))
    for key, p in gacha.odds(BOX, slots).items():
        assert got[key] / n == pytest.approx(p, rel=0.15)          # 最小的格 0.75%，期望 300 次
    assert got[(5, 501)] > 3 * got[(5, 502)]                       # UP 明显更多


def test_a_probability_box_with_nothing_to_draw_is_an_error():
    with pytest.raises(ValueError):
        gacha.draw({"_id": 3, "_ssr_ratio": 500}, gacha.pool(ROWS[2:]))


def test_box_gacha_takes_one_copy_at_a_time_until_empty():
    rows = [row(5, [91], [1], [1]), row(2, [73, 53], [1, 1], [3, 2]), row(2, [73], [1], [2]), row(3, [73], [1], [1])]
    stock = gacha.box_stock(rows)
    assert stock == {(5, 91): 1, (2, 73): 5, (2, 53): 2, (3, 73): 1}            # 同档同角色的格相加；不同档分开
    taken, rng = {}, random.Random(3)
    for _ in range(sum(stock.values())):
        key = gacha.draw_box(stock, taken, rng)
        taken[key] = taken.get(key, 0) + 1
    assert taken == stock                                          # 抽 9 次正好抽空，唯一的一份大奖一定出、只出一次
    with pytest.raises(ValueError):
        gacha.draw_box(stock, taken, rng)
    first = Counter(gacha.draw_box(stock, {}, random.Random(s)) for s in range(3000))
    assert first[(2, 73)] / 3000 == pytest.approx(5 / 9, abs=0.03)              # 每一份等概率
