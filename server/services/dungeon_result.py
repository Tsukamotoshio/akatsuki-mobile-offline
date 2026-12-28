"""地城通关结算（6e）：评价、记录、259 的内容。纯函数。

最后一层的出口（Kind 4）= 通关：回 258 之后发 REPLY_REWARD 259，玩法结果 1（Success：客户端播胜利动作、开结算面板，
播完自己发 EXIT 5）。PC 版客户端在出口动画播完后不发任何命令（旧实现等的 cmd 23 是 PC 打过补丁的客户端才有），所以直接发。
259 的整数（手游 8 个）：[结算行 = dgn_section_info._resultId, section, 玩法结果, BC 状态, 奖品类型, 奖品号, 分队经验, BC 数]；
字符串 [评价, ResultData, 礼盒 GiftBoxResultInfo, 评价礼盒]。
  - BC 状态 / BC 数：结算面板「クリアボーナス」右下角的 BC（旧实现实机：0 灰「未達成」、1 显示「+N」）。给这一局拿到的 BC。
  - 奖品类型 1 = 翻牌（dgn_result._giftString 的礼盒，卡面 _giftCardName，内容在礼盒那一项），0 = 没有。
    活动副本只有教学用的ジオフロント 2（section 4–6，礼盒 10901–10903）有，都是七曜石；只发货币，
    礼盒里有物品、角色的 data_check 会报（到时再做：物品要查放不放得下、角色要发）。
  - 分队经验 = dgn_section_info._expValue（wiki：LE 秘境一律 200，和表一致），真的加。
  - ResultData：手游同名类的字段 Mob / Salvage / Quest / Boss / Continue / Perfect / TrapInteract / ItemLost / Currencies / Items / Roles，
    键 "50" – "56"、"60"、"91" – "93"（和 PC 一样）。统计是 [要求, 实际]（UICompleteRecord.SetRecordPartInt / Text 直接取 [0]、[1]）：
    没有的那一行**整个不给键**（null 客户端隐藏那一行）；给空列表会越界，整个面板初始化中断，评价印章停在预制件默认的 B、
    分队经验显示 ???（2026-12-02 实机）。这里只给敌人、宝箱、战斗不能三行（突发任务、头目早期讨伐、不续关、陷阱没有记录）。
    91 – 93 要给字典（空的也要）。
评价、首次 S 的奖励按 rules/dungeon_result.json（说明在那个文件里）。
记录（存档键，和旧实现同名的沿用）：dgn_cleared 通关过的 section 列表、dgn_ranks {section: 最好评价}、
dgn_passes {"day": 业务日, "count": {section: 今天通关几次}}（次数上限 event_dungeon._passLimit 按通关算，2026-12-02 用户定，撤退不算）。
"""
import json
import os

RULES_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "rules", "dungeon_result.json")
SUCCESS = 1
CLEARED, RANKS, PASSES = "dgn_cleared", "dgn_ranks", "dgn_passes"
KEYS = (CLEARED, RANKS, PASSES)
ORDER = "SABCD"
MOB, SALVAGE = 1, 2
_cache = {}


def rules(path=None):
    path = path or RULES_PATH
    if path not in _cache:
        with open(path, encoding="utf-8") as f:
            _cache[path] = json.load(f)
    return _cache[path]


def tally(data, run, mob_done):
    """到当前层为止楼层上的敌人、宝箱：{"mobs": [总数, 打倒], "chests": [总数, 打开]}。
    宝箱 = 楼层文本里的 Kind 2 + 这一局在锚点上刷出来的（run["spawned"]）；打开的看 run["opened"]（"层:uid"）。
    mob_done：旧实现结算时记的打倒的敌人 {楼层名: [uid 字符串]}。"""
    opened = set(run.get("opened") or ())
    spawned = run.get("spawned") or {}
    out = {"mobs": [0, 0], "chests": [0, 0]}
    for i, name in enumerate(run["floors"][:run["floor"] + 1]):
        interacts = (data["floors"].get(name) or {}).get("interacts", ())
        done = {str(u) for u in (mob_done or {}).get(name) or ()}
        mobs = [it[0] for it in interacts if it[1] == MOB]
        chests = [it[0] for it in interacts if it[1] == SALVAGE] + list(spawned.get(str(i)) or ())
        out["mobs"][0] += len(mobs)
        out["mobs"][1] += sum(str(u) in done for u in mobs)
        out["chests"][0] += len(chests)
        out["chests"][1] += sum("%d:%d" % (i, u) in opened for u in chests)
    return out


def rank(configured, counts, ko):
    """评价字母。"""
    total = counts["mobs"][0] + counts["chests"][0]
    got = counts["mobs"][1] + counts["chests"][1]
    rate = got / total if total else 1.0
    if rate >= 1.0:
        return configured["ko_cap"] if ko else "S"
    return next((letter for letter, need in configured["rank"] if rate >= need), configured["below"])


def better(a, b):
    """两个评价里好的那个（空 = 没有）。"""
    return min((r for r in (a, b) if r), key=ORDER.index, default="")


def today_counts(passes, day):
    """今天各 section 通关几次 {section 字符串: 次数}；记的不是今天就是空的。"""
    passes = passes or {}
    return dict(passes.get("count") or {}) if passes.get("day") == day else {}


def best_rank(cleared, ranks, section):
    """section 的最好评价（选关列表 "11"、首次 S 的判断）。旧存档里通关过、但没记评价的（评价系统之前通关的）算 S，
    和旧实现的 rank_of 一致（那时列表已经显示 S，也不该再发一次首次 S 的奖励）。没通关过是空串。"""
    got = (ranks or {}).get(str(section))
    if got:
        return str(got)
    return "S" if int(section) in {int(x) for x in cleared or ()} else ""


def record(s, section, letter, day):
    """记下这次通关：通关过、最好评价、今天的次数。返回这是不是这个难度第一次拿到 S。"""
    before = best_rank(s.get(CLEARED), s.get(RANKS), section)
    first_s = letter == "S" and before != "S"
    s[CLEARED] = sorted({*(int(x) for x in s.get(CLEARED) or ()), int(section)})
    s[RANKS] = dict(s.get(RANKS) or {}, **{str(section): better(before, letter)})
    counts = today_counts(s.get(PASSES), day)
    counts[str(section)] = counts.get(str(section), 0) + 1
    s[PASSES] = {"day": day, "count": counts}
    return first_s


def gift_ids(result_row):
    """dgn_result 行的翻牌礼盒号列表（_giftString，逗号分隔；空 = 没有翻牌）。"""
    return [int(x) for x in str((result_row or {}).get("_giftString") or "").split(",") if x.strip()]


def clear_items(configured, section, rng):
    """通关给的物品 {物品: 数}（rules 的 clear，数量在最少和最多之间；写成几份的抽一份）。"""
    items = (configured.get("clear") or {}).get(str(section)) or {}
    return {int(i): rng.randint(lo, hi) for i, (lo, hi) in (rng.choice(items) if isinstance(items, list) else items).items()}


def gift_json(got):
    """翻牌礼盒的 GiftBoxResultInfo（三个键都要有）。"""
    return json.dumps({"currency": {str(k): v for k, v in (got.get("currency") or {}).items()},
                       "item": {str(k): v for k, v in (got.get("items") or {}).items()},
                       "role": {str(k): v for k, v in (got.get("roles") or {}).items()}}, separators=(",", ":"))


def add(total, *gots):
    """把 {"currency", "items", "roles"} 的 got 加进 total（就地）。"""
    for got in gots:
        for kind in ("currency", "items", "roles"):
            bucket = total.setdefault(kind, {})
            for k, v in (got.get(kind) or {}).items():
                bucket[str(k)] = bucket.get(str(k), 0) + int(v)
    return total


def result_data(counts, ko, loot):
    """ResultData 的 JSON。loot：这一局拿到的 {"currency", "items", "roles"}。"""
    data = {"50": counts["mobs"], "51": counts["chests"], "55": [1, 0 if ko else 1], "60": [],
            "91": {str(k): v for k, v in (loot.get("currency") or {}).items() if v},
            "92": {str(k): v for k, v in (loot.get("items") or {}).items() if v},
            "93": {str(k): v for k, v in (loot.get("roles") or {}).items() if v}}
    return json.dumps(data, separators=(",", ":"))


def reply(section_row, section, letter, data_json, exp, bc, gift):
    """259 的 (整数, 字符串)。gift：翻牌礼盒的 GiftBoxResultInfo，空串 = 没有翻牌。"""
    ints = [int(section_row.get("_resultId") or 0), int(section), SUCCESS, 1 if bc > 0 else 0, 1 if gift else 0, 0, int(exp), int(bc)]
    return ints, [letter, data_json, gift, ""]
