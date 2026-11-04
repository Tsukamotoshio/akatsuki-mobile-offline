"""奖励组解析：giftbox（确定内容 + 抽取池）和 itemdrop（抽取池）。纯数据，不改存档，发放由调用方做。

规则（2026-11-04 按原版数据和物品描述核对，见本地 docs/mobile/03-开发计划.md 5.2.3）：
  - giftbox 行 25 格平行数组（type / pid / amount）：1 货币、2 物品、3 角色**全部给**；
    4 = 抽取池（pid 是 itemdrop 行），**每个池都抽**，抽 amount 次。
    依据：301 毎日補給ボックス 四个池各抽一次，说明列了 AP 药、耀晶、EXPみっしぃ、料理四类；
    714 熟練度福袋 池是七种耀晶 ×100、amount 5，说明「ランダム属性セピス 500個」；9901–9903 每个池只有一格（各一种耀晶）。
    旧实现默认"随机挑一个池"，只给四个礼盒开了例外，不符合原版。326 装備ボックス 的说明写"紫或绿一个"，是唯一对不上的。
  - itemdrop 行 30 格：一次抽取等概率挑一个非空格（表里没有权重，说明都写「ランダム」；概率是自定），
    格的 type 4 是嵌套池，接着往下抽一次。
  - 和数据对不上的说明（301「料理x2」、705–707「白装備を3つ」，数据都是 ×1）按数据走。
  - 同一个 id 在两张表里都有时：giftbox 有内容就用 giftbox；giftbox 是空壳（行在、没有格）就试 itemdrop（采集点 70001 就是这样）。
数据源由调用方给（gift / drop 两张表，键是 int）：现在的调用方都在旧代码里，奖励组 id 来自旧实现 PC 导出的表
（训练、敌人、物品、触发器），所以桥给的也是旧实现的表；各调用方迁到手游数据时，id 来源和这两张表一起换成手游表。
只换一边会对不上（审查实测：敌人掉落、170 个容器鉴定查不到）。
旧实现的 box_overrides（原作者工具改盒子内容）这里不认：只按原版数据（jp_mobile 下也没有那个覆盖文件）。
结果格式沿用旧实现：{"currency": {类型: 数}, "items": {物品: 数}, "roles": {角色: 数}}。
"""
import random

CURRENCY, ITEM, ROLE, POOL = 1, 2, 3, 4
MAX_DEPTH = 8
_KEYS = {CURRENCY: "currency", ITEM: "items", ROLE: "roles"}


def empty():
    return {"currency": {}, "items": {}, "roles": {}}


def _slots(row, *keys):
    """平行数组 → 非空格 [(type, id, amount)]。旧实现的表有空壳行（只有 _id，或缺一两列），缺的列当空。"""
    types, ids, amounts = (row.get(k) or [] for k in keys)
    return [(t, i, a) for t, i, a in zip(types, ids, amounts) if t and i]


def _add(out, t, i, a):
    if t in _KEYS and a > 0:
        d = out[_KEYS[t]]
        d[i] = d.get(i, 0) + a


class Rewards:
    def __init__(self, gift, drop, rng=random):
        self._gift, self._drop, self._rng = gift, drop, rng

    def roll(self, pool, out, depth=0):
        """从 itemdrop 池抽一次，结果累加进 out，返回抽中的 (type, id, amount)；池不存在或是空的返回 None。"""
        row = self._drop.get(pool)
        slots = _slots(row, "_type", "_item", "_amount") if row else []
        if not slots or depth > MAX_DEPTH:
            return None
        t, i, a = self._rng.choice(slots)
        if t == POOL:
            return self.roll(i, out, depth + 1)
        _add(out, t, i, a)
        return t, i, a

    def open_giftbox(self, gid, out):
        """giftbox：确定内容全给，每个池抽 amount 次。行不存在返回 False。"""
        row = self._gift.get(gid)
        if not row:
            return False
        for t, i, a in _slots(row, "_typeData", "_pidData", "_amountData"):
            if t == POOL:
                for _ in range(a):
                    self.roll(i, out)
            else:
                _add(out, t, i, a)
        return True

    def resolve(self, gid, force=None):
        """奖励组 id → 结果；force 0 只查 itemdrop、1 只查 giftbox。两张表都查不到返回 None。"""
        out = empty()
        gift = force in (None, 1) and self.open_giftbox(gid, out)
        if gift and any(out.values()):
            return out
        if force in (None, 0) and self.roll(gid, out) is not None:
            return out
        return out if gift else None

    def identify(self, item_row):
        """鉴定一个容器（item 表 _class 8）：_param2 1 = giftbox（确定内容 + 每个池都抽），0 = itemdrop 抽一次。
        依据：容器说明多写「鑑定するとランダムで…一個」；没写的（セピス箱、プレゼント箱、原木の破片……）池里是同类的几种，
        一次给一种才说得通（旧实现"说明没写ランダム就整池全给"是原作者按他用户的要求改的，不是原版）。
        池不存在（手游表里两百多个这样的旧容器，多是当前拿不到的）返回 None，调用方不要扣掉它。"""
        p1, out = item_row.get("_param1"), empty()
        if item_row.get("_param2") == 1:
            return out if self.open_giftbox(p1, out) else None
        return out if self.roll(p1, out) is not None else None
