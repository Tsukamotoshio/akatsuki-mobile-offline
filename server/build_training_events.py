"""导出快速战斗（QuickBattle「战斗训练」）表 → training_events.json。

客户端 PanelQuickBattle 的每一关 = design 的 training_event 行：
    _id              关卡 id（客户端 Execute(2) 上报的就是它）
    _type            0 = AVG 演出关 / 1 = 战斗关 / 2 = 领奖关
    _quest           对应任务（战斗关：胜利后服务器补推
                     quest._stepTriggersOnCheck[0] —— 如 41012 → 30059：
                     _aQuestAtype=1 完成 41012 + _triggerOnReward 1041012）
    _trigger         战斗定义（如 70010 → _aBattleEnable: mob_group 5010 /
                     scene 205）
    _ap / _grade / _book / _chapter / _difficulty / _sort / _dailyTimes
                     入场体力 / 星级 / 书·章·难度分组 / 排序 / 每日次数
非零字段才保留（体积）。

用法： uv run --with UnityPy python servers/build_training_events.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESIGN = os.path.join(ROOT, "webroot", "design")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "training_events.json")

KEEP = ("_id", "_type", "_quest", "_trigger", "_ap", "_grade", "_book", "_chapter",
        "_difficulty", "_sort", "_dailyTimes", "_stageAchv",
        # 关卡奖励（2026-10-11：用户报"说明界面显示经验450只给了40"——
        # 分隊经验 = 行里的 _rewardExp；r_type/r_id/r_amount = 奖励展示列表
        # （货币/道具，客户端 RewardReportItemList））
        "_rewardExp", "_rewardType", "_rewardId", "_rewardAmount", "_rewardText",
        # 2026-10-18（用户："2章第25场的战斗说明里的推荐状等没拿到"）：
        # _rushGift = 该关的完整奖励礼盒（giftbox id）。直接槽 = _rewardType
        # 的超集，**额外还有战斗说明里的"ドロップ"**（1077 遊撃士・剣の
        # 推薦状 ×1~5、type4 抽取池 79/80 = セプチウム）。旧的只发
        # _rewardType 会漏掉这些（日志 12:24:34 关卡 1225 实锤）。
        "_rushGift",
        # 关卡怪种（2026-10-11 用户报"不可能每场都是两只蝙蝠"）：_icon 是
        # sprite 表（atlas item/atlas_icon_mob）行号，_sprite = 该关敌人皮肤名
        # （nm003_04/bm002_01…）——build_trigger_mobs.py 用它钉死每关真怪。
        "_icon",
        # 章节成就组（achv 训练评价 100001/2/3 的进度=组内星节点达成数；
        # 组 id*100+1 = 奖励行基号，序章=1000 -> 100001）。
        "_chapterAchvGroup")


def main():
    rows = None
    src = None
    for r, _, fs in os.walk(DESIGN):
        for f in sorted(fs):
            p = os.path.join(r, f)
            try:
                env = UnityPy.load(p)
            except Exception:
                continue
            for o in env.objects:
                if o.type.name != "MonoBehaviour":
                    continue
                try:
                    d = o.read_typetree()
                except Exception:
                    continue
                if (d.get("m_Name") or "").lower() == "training_event" and d.get("_rows"):
                    rows = d["_rows"]
                    src = f
                    break
            if rows:
                break
        if rows:
            break
    if not rows:
        print("!! training_event 表没找到")
        return 1
    out = {}
    for row in rows:
        out[str(row["_id"])] = {k: row[k] for k in KEEP if row.get(k)}
    with open(OUT, "w", encoding="utf-8") as fp:
        json.dump(out, fp, ensure_ascii=False, separators=(",", ":"))
    print("写出 %s：%d 关（from %s）" % (OUT, len(out), src))
    print("样例 1012:", json.dumps(out.get("1012"), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
