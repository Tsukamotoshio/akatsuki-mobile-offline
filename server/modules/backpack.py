"""背包（PlayerBackpack）：物品存储、全量同步（81 → 82）、变更推送（145）、发放 / 扣除。

规则按原版（2026-11-04 查证，见本地 docs/mobile/03-开发计划.md 5.2.2）：
  - 叠加上限按 item 表：リュック里 `_backpack_stack`，倉庫里 `_storage_stack`（装备、大师石英、星石都是 1，一件一格）；
  - 探索中获得的进リュック（客户端教学文本 4010），但 item_setting `_backpack_group` 为 0 的不能进リュック，进倉庫；
    离开探索地**不**自动搬回倉庫（旧实现那样做是原作者加的）；
  - 其他获得进倉庫。倉庫的分类页签由客户端按 item_setting `_storage_group` 自己分，服务器给哪个倉庫页签号都行，
    这里沿用旧实现的 3 普通 / 4 装备 / 5 素材；
  - 新装备不滚随机词条（原作者的自创体系）。
容量（BackpackType 顺序，82 / 145 的 info 串）：リュック 20（每次 +1、最多 20 次，PC wiki）、倉庫 150（每次 +5，手游 wiki）、
  キューブ 10（手游 wiki）；其余几个包没查到，沿用旧实现的 100。倉庫最多扩几次 wiki 两处说法不一（PC +150、手游最大 700），
  2c 做扩容时核对；满了拿不到（原版文本 2000104）也在 2c 做。飞行船的容量加成留了参数（bonus），第 8 组接上。

和旧实现共用存档 `items`（2f 导力器、2e 装备、第 3 组星石还在旧代码里，按这个格式读写，所以格式不变）：
  {键: {"a": 数量, "slot": 背包槽, "bp": 客户端页签, "loc": 石英所在处, "attr": {...}}}，键 = 物品 id，同 id 第二条起 "<id>@<槽>"；
  槽号来自 item_slot_next，单调递增；客户端物品 uid = "item-<槽>"。
  石英暂时照旧实现：bp 恒 8，另按 loc（2 リュック / 3 倉庫）发一份展示镜像，装在导力器上的只发 8。
  原版是没装的石英放倉庫、装上才进石英包（服务端 Quartz=5 → 客户端 8），2f 做导力器时改过来。
下面的函数只操作装着 items / item_slot_next 的字典 s；发生变化的记录作为 (类型列表, 槽, 物品 id, 数量, attr) 返回，
由调用方组 145 推送（change_json）。删除 = 物品 id 0（客户端按 Id==0 移除）。
"""
import json

from ..core.context import utf8_chunks
from ..ids import C_BACKPACK, S_BACKPACK

SYNC, SYNC_REPLY, CHANGE, BUY_CAPACITY, BUY_CAPACITY_REPLY = 81, 82, 145, 29, 30
BUY_CAPACITY_FAIL = 26          # BackpackRpcErrno
QUEST, DUNGEON, STORAGE, STORAGE_EQ, STORAGE_MAT, REMAINS, QUARTZ, SOUL, STAR = 1, 2, 3, 4, 5, 6, 8, 9, 16
QUARTZ_CLASSES = (6, 7, 15)
EQUIP_CLASSES = (4, 5, 12, 13, 14)
# 客户端页签 → 服务端 BackpackType（反汇编 PlayerBackpack.ClientBackpackTypeTransferToBackpackType 的跳转表）
SERVER_TYPE = {1: 3, 2: 1, 3: 2, 4: 2, 5: 2, 6: 6, 7: 4, 8: 5, 9: 7, 10: 2, 11: 2, 12: 2, 13: 2, 14: 2, 16: 8}
BASE_CAP = {1: 20, 2: 150, 3: 100, 4: 100, 5: 100, 6: 10, 7: 100, 8: 100}
BUY_STEP = {1: 1, 2: 5}
BUY_LIMIT = {1: 20, 2: 110}


class Rules:
    def __init__(self, design):
        self._items, self._settings = design.table("item"), design.table("item_setting")

    def row(self, iid):
        return self._items.get(iid) or {}

    def page(self, iid):
        """获得时进倉庫的哪个页签（客户端 ClientBackpackType）。"""
        cls = self.row(iid).get("_class", 0)
        if cls in QUARTZ_CLASSES:
            return QUARTZ
        return {1: QUEST, 3: STORAGE_MAT, 8: REMAINS, 9: SOUL, 16: STAR}.get(cls, STORAGE_EQ if cls in EQUIP_CLASSES else STORAGE)

    def rucksack_ok(self, iid):
        return bool(self._settings.get(self.row(iid).get("_setting"), {}).get("_backpack_group"))

    def stack(self, iid, in_rucksack):
        r = self.row(iid)
        return max(1, r.get("_backpack_stack" if in_rucksack else "_storage_stack", 1))


def key_iid(key):
    return int(str(key).split("@", 1)[0])


def equipped_slots(orbments):
    """装在导力器上的石英的背包槽（旧导力器账本：master_sid / slots）。2f 迁导力器后换成那边的接口。"""
    out = set()
    for m in (orbments or {}).values():
        if isinstance(m, dict):
            out |= {int(v) for v in [m.get("master_sid"), *(m.get("slots") or {}).values()] if v}
    return out


def push_types(rec, equipped):
    bp = rec.get("bp") or DUNGEON
    if bp != QUARTZ:
        return [bp]
    return [QUARTZ] if rec["slot"] in equipped else [QUARTZ, rec.get("loc") or STORAGE]


def _in_rucksack(rec):
    return (rec.get("loc") if rec.get("bp") == QUARTZ else rec.get("bp")) == DUNGEON


def _recs(s, iid):
    """该物品的全部记录 [(键, 记录)]，按槽排序。"""
    k0 = str(iid)
    items = s.setdefault("items", {})
    return sorted(((k, r) for k, r in items.items() if k == k0 or k.startswith(k0 + "@")), key=lambda kr: kr[1]["slot"])


def _new_rec(s, iid, rec):
    slot = s.get("item_slot_next") or 1
    s["item_slot_next"] = slot + 1
    rec["slot"] = slot
    items = s.setdefault("items", {})
    items[str(iid) if str(iid) not in items else "%d@%d" % (iid, slot)] = rec
    return rec


def _change(rec, iid, equipped):
    return push_types(rec, equipped), rec["slot"], iid, rec["a"], rec.get("attr") or {}


def count(s, iid, equipped=()):
    """持有数（装在导力器上的石英不算）。"""
    return sum(r["a"] for _, r in _recs(s, iid) if r["slot"] not in equipped)


def grant(s, rules, iid, amount, in_dungeon, attr=None, equipped=()):
    """发放：先补满同页签已有的叠层，再开新格。给了 attr = 按实例发放（脱下归还等），每件一格不合并。
    返回 [变化]。"""
    rucksack = in_dungeon and rules.rucksack_ok(iid)
    page = rules.page(iid)
    if page == QUARTZ:
        fields = {"bp": QUARTZ, "loc": DUNGEON if rucksack else STORAGE}
    else:
        fields = {"bp": DUNGEON if rucksack else page}
    limit = 1 if attr is not None else rules.stack(iid, rucksack)
    changes, left = [], amount
    for _, rec in _recs(s, iid):
        if left <= 0 or attr is not None:
            break
        if all(rec.get(k) == v for k, v in fields.items()) and rec["slot"] not in equipped and rec["a"] < limit:
            add = min(left, limit - rec["a"])
            rec["a"] += add
            left -= add
            changes.append(_change(rec, iid, equipped))
    while left > 0:
        add = min(left, limit)
        rec = _new_rec(s, iid, {"a": add, **fields, **({"attr": dict(attr)} if attr else {})})
        left -= add
        changes.append(_change(rec, iid, equipped))
    return changes


def _take_from(s, key, rec, n, iid, equipped):
    if rec["a"] > n:
        rec["a"] -= n
        return _change(rec, iid, equipped)
    del s["items"][key]
    return push_types(rec, equipped), rec["slot"], 0, 0, {}


def take(s, iid, amount, equipped=()):
    """扣数量（不够就不扣）。先扣リュック外的。返回 (是否扣成, [变化])。"""
    recs = [(k, r) for k, r in _recs(s, iid) if r["slot"] not in equipped]
    if sum(r["a"] for _, r in recs) < amount:
        return False, []
    changes, left = [], amount
    for k, rec in sorted(recs, key=lambda kr: _in_rucksack(kr[1])):
        if left <= 0:
            break
        n = min(left, rec["a"])
        changes.append(_take_from(s, k, rec, n, iid, equipped))
        left -= n
    return True, changes


def take_slot(s, slot, amount, equipped=()):
    """按背包槽扣（同 id 多格时只动这一格；装备强化、錬成的素材按 uid 指定）。"""
    for k, rec in s.setdefault("items", {}).items():
        if rec["slot"] == slot:
            if rec["a"] < amount:
                return False, []
            return True, [_take_from(s, k, rec, amount, key_iid(k), equipped)]
    return False, []


def info_json(s, bonus=None):
    """容量信息：BackpackType 1..8 各 [容量, 已用格数, 最多扩几次, 已扩几次]。"""
    used = {}
    for rec in (s.get("items") or {}).values():
        t = SERVER_TYPE.get(rec.get("bp") or DUNGEON, 1)
        used[t] = used.get(t, 0) + 1
    buys = s.get("backpack_buys") or {}
    out = []
    for t, base in BASE_CAP.items():
        bought = int(buys.get(str(t), 0))
        cap = base + bought * BUY_STEP.get(t, 0) + (bonus or {}).get(t, 0)
        out.append([cap, used.get(t, 0), BUY_LIMIT.get(t, 0), bought])
    return json.dumps(out, separators=(",", ":"))


def _item_json(slot, iid, amount, attr):
    return {"sid": slot, "iid": iid, "amount": amount, "uid": "item-%d" % slot, "attr": attr}


def sync_json(s, equipped=()):
    by_type = {}
    for k, rec in (s.get("items") or {}).items():
        for t in push_types(rec, equipped):
            by_type.setdefault(str(t), {"sid": {}})["sid"][str(rec["slot"])] = \
                _item_json(rec["slot"], key_iid(k), rec["a"], rec.get("attr") or {})
    return json.dumps({"backpack_type": by_type}, ensure_ascii=False, separators=(",", ":"))


def change_json(changes):
    by_type = {}
    for types, slot, iid, amount, attr in changes:
        for t in types:
            by_type.setdefault(str(t), {"sid": {}})["sid"][str(slot)] = _item_json(slot, iid, amount, attr)
    return json.dumps({"backpack_type": by_type}, ensure_ascii=False, separators=(",", ":"))


def change_rpcs(s, changes):
    """145 推送的参数（u32, u64, strs）。客户端 82 之前收到的 145 会丢掉，所以登录时以 82 全量为准。"""
    return [[CHANGE], [0, 1]], [[0]], [[change_json(changes), info_json(s)]]


def register(router):
    def rid(rpc):
        return rpc.u64[0][0] if rpc.u64 and rpc.u64[0] else 0

    @router.route(S_BACKPACK, SYNC)
    def sync(ctx, rpc):
        s = {"items": ctx.state("items", {}), "backpack_buys": ctx.state("backpack_buys", {})}
        equipped = equipped_slots(ctx.state("orbments"))
        info = info_json(s)
        chunks = utf8_chunks(sync_json(s, equipped))
        for i, c in enumerate(chunks):                 # 客户端按请求 id 拼接，u32 参数 [错误码, 1 = 最后一片]
            ctx.send(C_BACKPACK, u32=[[SYNC_REPLY], [0, int(i == len(chunks) - 1)]], u64=[[rid(rpc)]], strs=[[c, info]])

    @router.route(S_BACKPACK, BUY_CAPACITY)
    def buy_capacity(ctx, rpc):
        """扩容 2c 按原版重做（要扣 BC，跨货币模块）。在那之前一律回失败、不扣：
        旧实现按它自己的上限和步长扣 BC，和上面的容量信息对不上，会白扣。"""
        ctx.send(C_BACKPACK, u32=[[BUY_CAPACITY_REPLY], [0, BUY_CAPACITY_FAIL]], u64=[[rid(rpc)]], strs=[[]])
