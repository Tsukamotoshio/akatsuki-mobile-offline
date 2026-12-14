"""开发档：玩法入口全开。把客户端各入口按钮的解锁条件里「某任务已完成」的任务在存档里标完成（不发任务奖励、不改等级）。

客户端的入口按钮由界面预制体上的 TriggerTogglable 按触发器显隐；下面 GATES 是从预制体里读出的「触发器 → 入口」
（扫描方法和整张表见本地 docs/mobile/07-进度与实施手册.md 附录 L）。90000 段里尾数为 0 的是「某教学已完成」，
同样挡着按钮（编成、公会、オーブメント…）；尾数不为 0 的是教学步骤，不算入口。
每个触发器要什么从 trigger 表读：只收「任务已完成」条件，触发器条件按组合方式展开（全满足：都展开；有一个满足：展开第一个；
全不满足：不展开）。等级等别的条件不动。这些任务完成后会开的教学任务一并标完成（反复展开到不再多出）。
写完用 services/trigger.check 按客户端的规则复核每个入口，列出仍然没开的（等级不够之类）。

用法：停游戏服 → python dev_unlock.py [--save 存档] [--dry-run] → 启动游戏服。
改之前的档另存为 <存档>.before_unlock_<时间>（游戏服每次落盘都会覆盖 <存档>.bak，不能拿它回退）。
"""
import argparse
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from server.data import Design  # noqa: E402
from server.save import Store  # noqa: E402
from server.services import trigger as T  # noqa: E402

SAVE = os.environ.get("AKATSUKI_SAVE_PATH") or os.path.join(HERE, "legacy", "save_state.json")    # 和 legacy/server_config 一致

GATES = {
    # 据点「イベント」→「場所選択」
    3100008: "ダンジョン探索", 120500: "試練の道", 110700: "武術大会", 3100002: "無限の塔", 3100005: "レイドバトル",
    30031: "連続戦、場所選択列表", 110400: "大乱闘", 120100: "素材探索地", 110500: "デイリークエスト", 96004: "活动入口",
    # 主菜单、委托、快捷栏
    12006: "快捷栏", 12007: "委托列表", 12008: "ギルド、任务按钮、手帐", 12079: "委托：战斗", 12080: "委托：商店、掉落链接",
    90110: "委托功能列表", 90100: "公会、好友", 12004: "聊天", 12010: "飛行船", 12011: "飛行船：船室、生产",
    12012: "キャラクター、所持物、训练", 12015: "进阶", 3100007: "星盘", 90200: "オーブメント", 90210: "装备强化",
    90440: "羁绊", 90480: "ドラフト", 90140: "编成、图鉴、单抽", 90030: "编成保存 / 编辑",
    # 抽卡、战斗、其他
    90050: "抽卡按钮、商店选项", 90180: "友情抽卡", 30006: "十连招募", 30007: "战斗：自动", 110200: "战斗：倍速",
    110234: "战斗结算：点击标记", 3099998: "角色介绍", 12073: "副本内编成", 12050: "出发前补给商店",
    12039: "支援栏 1", 12040: "支援栏 2", 12041: "支援栏 3", 12042: "支援栏 4",
}
QUEST_DONE = 4
QUEST_BY_STATUS = 1                                 # _cQuestCtype：看任务状态
QUEST_START = 2                                     # 触发器 _aQuestAtype：开始任务
TUTORIAL = 32                                       # quest _type：教学
ALL, NONE_OF, ANY = 1, 2, 3                         # _cTriggerCtype


def requirements(design, tid, quests, seen=None):
    """触发器 tid 通过要完成的任务（加进 quests）。只收「任务已完成」条件。"""
    seen = seen if seen is not None else set()
    if tid in seen:
        return
    seen.add(tid)
    r = design.row("trigger", tid)
    if not r:
        return
    if r["_cQuestEnabled"] and r["_cQuestCtype"] == QUEST_BY_STATUS and r["_cQuestStatus"] == QUEST_DONE:
        quests.add(int(r["_cQuestId"]))
    if r["_cTriggerEnabled"] and r["_cTriggerCtype"] in (ALL, ANY):
        subs = [int(r["_cTrigger%dId" % k]) for k in (1, 2, 3) if r["_cTrigger%dId" % k]]
        for sub in subs if r["_cTriggerCtype"] == ALL else subs[:1]:
            requirements(design, sub, quests, seen)


def tutorials(design, quests):
    """quests 完成后客户端会开的教学任务（类型 32，由「开始任务」触发器开，条件里有 quests 中的任务），反复展开。"""
    starts = []
    for tid, r in design.table("trigger").items():
        qid = int(r["_aQuestId"] or 0)
        if r["_aQuestEnabled"] and r["_aQuestAtype"] == QUEST_START and (design.row("quest", qid) or {}).get("_type") == TUTORIAL:
            needs = set()
            requirements(design, tid, needs)
            starts.append((qid, needs))
    out = set()
    while True:
        more = {qid for qid, needs in starts if qid not in out and needs & (quests | out)}
        if not more:
            return out
        out |= more


class View:
    """trigger.check 要的玩家状态，从存档读（只用来复核入口：等级只认玩家等级，货币、道具按 0）。"""
    platform = 0

    def __init__(self, state):
        self._quests = state.get("quests") or {}
        self._lv = int(state.get("player_lv") or 1)

    def quest(self, qid):
        q = self._quests.get(str(qid))
        return dict(q, killed_mobs={}) if q else None

    def quest_closed(self, qid):
        return False

    def level(self, ltype):
        return (self._lv, 0) if ltype == 1 else None

    def currency(self, ctype):
        return 0

    def energy(self):
        return 0

    def item_count(self, item, backpack):
        return 0


def unlock(state, design, gates=GATES):
    """改 state（就地），返回 (新完成的任务, 仍然没开的入口触发器)。"""
    quests = set()
    for tid in gates:
        requirements(design, tid, quests)
    quests |= tutorials(design, quests)
    qs = state.setdefault("quests", {})
    done = []
    for qid in sorted(quests):
        if (qs.get(str(qid)) or {}).get("status") == QUEST_DONE:
            continue
        steps = int((design.row("quest", qid) or {}).get("_stepCount") or 1)
        qs[str(qid)] = {"id": qid, "status": QUEST_DONE, "completed_step": steps, "pending_step": 0, "pending_step_data": {}}
        state.pop("q%d" % qid, None)
        done.append(qid)
    view = View(state)
    return done, [tid for tid in sorted(gates) if not T.check(design, tid, view)]


def main():
    ap = argparse.ArgumentParser(description="开发档：玩法入口全开（先停游戏服）")
    ap.add_argument("--save", default=SAVE)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    store = Store(a.save, [])
    state = store.load()
    done, closed = unlock(state, Design())
    for qid in done:
        print("完成任务 %d" % qid)
    for tid in closed:
        print("仍没开：%s（触发器 %d）" % (GATES[tid], tid))
    if a.dry_run or not done:
        print("没有写入" if done else "任务都已完成，不用改")
        return
    backup = "%s.before_unlock_%s" % (a.save, time.strftime("%Y%m%d_%H%M%S"))
    shutil.copyfile(a.save, backup)
    store.keys = list(state)
    store.save(state)
    print("已写入 %s（改之前的档：%s）" % (a.save, backup))


if __name__ == "__main__":
    main()
