"""遠征：派船员去探索地，到时间收经验和物品。纯函数，改的是 services/airship 的 Ship 手里的存档；拒绝时抛 airship.Refused。

存档：airship["expeditions"][舱位] = {"eid", "start", "end", "members": [uid], "luck", "level", "rate"}（沿用旧实现）；成员就是这个舱现在的船员，遠征中船员不能动。

规则来自客户端和游戏内文本：
  - 能去的地方：遠征行的 _sectionID 是 training_event 里这个探索地这个难度最后一层的头目关，打过就行（面板文本 200008765；帮助文本 4096 的 S 评价是 PC 版的，手游这些关没有评价）。许可列表里每个地方只发第一条，几种时长由客户端自己列。
  - 戦力 = 成员战斗评价：最高的全额，其余的合计 × 0.1（RoleUtil.GetTeamScore）；幸運値 = 成员 luck 相加（_lockMode 1 才是取最高的，表里全是 2）。
  - 另付 _costMira「ミラ, 幸運値」、_costItem「物品, 个数, 幸運値」加幸運値。
  - 舱室加成（文本 801009–801011）：チーム幸運値 +n、必要戦力減少 n%、ドロップアップ（確率 n%）。
  - 报告里大成功显示「50」；印章按得到几种掉落从 D 到 S（4 种以上）。

自己定的（原版在服务器上，已经没有了）：
  - 達成率 = 戦力 ÷ 推荐戦力（_sectionLV，减去舱室的 n%），最高 100%。大成功的概率 = 幸運値 %，大成功时達成率按多 50 点算。
  - _dropID 的每一格各得 達成率 +（大成功 50）+ ドロップアップ 的 %：满 100 必得一份，超出的部分是再得一份的概率。
  - _getID1、_getID2 固定给 _getCount 个（_getLimit 不知道是什么，没有用）。
  - 背包放不下时物品改寄邮件：报告书不处理失败应答，会一直等。信箱也满了才拒绝，遠征留着。
  - 召回什么都拿不到，也不退费（文本 800172 只说失去一部分物资）。
"""
from . import airship as AS
from .airship import Refused
from .conquering import team_score
from .mail import full
from .training_event import cleared

KEYS = ("mails",)
READ = ("training_cleared",)
ROOMS = (410, 420, 430)                                            # 遠征準備室
LUCK, POWER_DOWN, DROP_UP = 9, 10, 11                              # BonusType
GREAT = 50
SENDER, SUBJECT = "運営チーム", "遠征の獲得アイテム"
CONTENT = "リュックに空きがなかったため、遠征で獲得したアイテムをお送りします。"


def permitted(design, s):
    """{地区: [每个能去的地方的第一条遠征]}。"""
    out, seen = {}, set()
    for eid, row in sorted(design.table("expedition").items()):
        places = out.setdefault(row["_worldID"], [])
        if row["_sectionID"] not in seen and cleared(design, s, row["_sectionID"]):
            seen.add(row["_sectionID"])
            places.append(eid)
    return out


def tasks(ship):
    return ship.st.get("expeditions") or {}


def left(ship, task):
    return max(0, round(task["end"] - ship.now))


def task_json(ship, task):
    return {"eid": task["eid"], "left_time": left(ship, task), "luck_v": task["luck"], "level_v": task["level"], "members": {uid: True for uid in task["members"]}}


def _extra(text):
    """"物品,个数,幸運値" → [数]；空的是 []。"""
    return [int(x) for x in text.split(",") if x.strip()]


def start(ship, slot, eid, use_mira, use_item):
    cab, row = ship.cabin(slot), ship.design.row("expedition", eid)
    if cab["origin_id"] not in ROOMS or not cab["crew"] or not ship.alive(cab) or AS.busy(ship.st, slot):
        raise Refused("舱位 %s 现在不能遠征" % slot)
    if not row or not cleared(ship.design, ship.s, row["_sectionID"]) or ship.st["rank"] < row["_lockCLV"]:
        raise Refused("遠征 %s 还不能去" % eid)
    people = [ship.member(uid) for uid in cab["crew"]]
    luck, curr, items = sum(p[AS.CREW_LUCK] for p in people) + ship.bonus(cab, LUCK), [], []
    if use_mira and row["_costMira"]:
        n, more = _extra(row["_costMira"])
        curr, luck = [(AS.MIRA, n)], luck + more
    if use_item and row["_costItem"]:
        iid, n, more = _extra(row["_costItem"])
        items, luck = [(iid, n)], luck + more
    ship.pay((curr, items))
    level = team_score([p[AS.CREW_SCORE] for p in people])
    need = max(1, row["_sectionLV"] * (100 - ship.bonus(cab, POWER_DOWN)) // 100)
    task = {"eid": eid, "start": ship.now, "end": ship.now + row["_costTime"] * 60, "members": list(cab["crew"]), "luck": luck, "level": level,
            "rate": min(100, level * 100 // need)}
    ship.st.setdefault("expeditions", {})[str(slot)] = task
    ship.count("cum_expedition")
    return task


def _task(ship, slot):
    task = tasks(ship).get(str(slot))
    if not task:
        raise Refused("舱位 %s 没有遠征" % slot)
    return task


def cancel(ship, slot):
    """召回。返回成员。"""
    members = _task(ship, slot)["members"]
    del tasks(ship)[str(slot)]
    return members


def claim(ship, slot):
    """收取。还没回来返回 (剩余秒, None)；回来了返回 (0, {"task", "exp", "great", "fixed": [(物品, 数)], "drops": [(物品, 数)]})，物品已经进包或信箱，经验由调用方加。"""
    task = _task(ship, slot)
    if task["end"] - ship.now > AS.DONE_TOLERANCE:
        return max(1, left(ship, task)), None
    row = ship.design.row("expedition", task["eid"])
    great = ship.rng.random() * 100 < task["luck"]
    chance = task["rate"] + (GREAT if great else 0) + ship.bonus(ship.cabin(slot), DROP_UP)
    fixed = [(row["_getID%d" % i], row["_getCount%d" % i]) for i in (1, 2)]
    pool, drops = ship.design.row("itemdrop", row["_dropID"]) or {"_item": [], "_amount": []}, []
    for iid, n in ((iid, n) for iid, n in zip(pool["_item"], pool["_amount"]) if iid):
        times = chance // 100 + (ship.rng.random() * 100 < chance % 100)
        if times:
            drops.append((iid, n * times))
    got = {}
    for iid, n in fixed + drops:
        if iid:
            got[iid] = got.get(iid, 0) + n
    try:
        ship.give({}, got)
    except Refused:
        if full(ship.s):
            raise
        ship.s.setdefault("mails", []).append({"uid": "expedition-%s-%d" % (slot, task["start"]), "format": 1, "read": False, "ts": int(ship.now), "subject": SUBJECT, "sender": SENDER,
                                               "content": CONTENT, "giftbox": 0, "items": {str(iid): n for iid, n in got.items()}})
    del tasks(ship)[str(slot)]
    return 0, {"task": task, "exp": row["_getExp"], "great": great, "fixed": fixed, "drops": drops}
