# -*- coding: utf-8 -*-
"""把单个在线存档的引导进度回退到 quest 102（遊撃士の認定試験）完成之后。

用途（2026-10-31 用户要求）：
  * 保留等级/货币/物品/角色/装备等资产；
  * 保留 101/102 与考试期标记 9001/9002/9003、42999、9017、41001；
  * 删除 102 之后的引导链：160 / 9004 / 9010 / 9013 / 9018 / 9021 /
    9035 / 9046 / 9047 / 9048；
  * 删除 9501/9502 成就（让「新人訓練 01」可以重新做）；
  * deploy 收回 [201, 302]，这样登录自愈不会立刻重新授予 9501；
  * 置 guide_replay_after_102=True，阻止 exam_flags_apply 的
    「领过成就奖 = 9018 已完成」老档自愈把 9018 直接跳过。
    9018 完成后 quests.exam_flags_apply 会自动清除该旗标。

用法：
  python dev_rollback_guide_102.py <save.json> [--apply]

不带 --apply 只打印改动（dry-run）。带 --apply 会先写
<save>.bak_guide102_<UTC时间> 再原子替换。**必须在服务器停止 / 玩家离线时跑**，
否则服务器内存里的旧 state 会在下一次 persist 覆盖回去。
"""
import json
import os
import shutil
import sys
import time

# 102 之后的教学链（全部删除，让玩家重新走）
DROP_QUESTS = (
    160,      # 市区地図作成（9010 完成后解锁的支线）
    9004,     # 抽卡教程
    9010,     # 编成教程
    9013,     # 训练面板第二遍
    9018,     # 实绩/手帐教程
    9021,     # 依頼选关教程
    9035,     # 新人訓練按钮教程
    9046,     # 鉴定教程
    9047,     # 训练教程
    9048,     # オーブメント店购买教程
)

# 102 时点之前/考试期本身的状态，保留
KEEP_QUESTS = (101, 102, 9001, 9002, 9003, 9017, 41001, 42999)


def rollback(d):
    qs = d.setdefault("quests", {})
    removed = []
    for qid in DROP_QUESTS:
        if str(qid) in qs:
            qs.pop(str(qid), None)
            removed.append(qid)
    for qid in KEEP_QUESTS:
        # 101/102/9001/9002/9003 应该已经在；9017/41001/42999 也一样。
        # 不主动补状态，缺失时由服务器自愈/客户端触发。
        pass

    ach = d.setdefault("achievements", {})
    ach_removed = []
    for aid in ("9501", "9502"):
        if aid in ach:
            ach.pop(aid, None)
            ach_removed.append(int(aid))
    reopened = []
    rw = d.get("achv_rewarded")
    if isinstance(rw, list):
        d["achv_rewarded"] = [x for x in rw if int(x) not in (9501, 9502)]
        # 9018（実績教程）的客户端完成触发 95189 挂在「一括受取」按钮上，
        # 而 UIBracerJournal.ActivateReceiveAllButton 只在
        # HasNormalUnrewarded() 时显示按钮。当前 3001/3091 都已领过，
        # 若 9501/9502 也删掉，按钮会隐藏 → 9018 永远点不到 95189。
        # 把レベル達成-Ⅰ(3001) 恢复成未领取（奖励 79001×1，很小），
        # 让玩家重走 9018 时手帐里有一个可点的「受取」。
        if 3001 in d["achv_rewarded"]:
            d["achv_rewarded"].remove(3001)
            reopened.append(3001)

    # 队伍收回到考试结束时的两人（201 ナハト / 302 クロエ）。5903 等角色
    # 仍保留在 roles_owned，玩家可以在编成里重新加回来 —— 加第 3 人时
    # handlers 258 会实时授予 9501。
    old_deploy = d.get("deploy")
    d["deploy"] = [201, 302]
    d.pop("team_sub", None)
    d.pop("deploy_slots", None)

    # 9018 的“领过奖 = 已完成”自愈只对老档生效；重走期间必须放行。
    d["guide_replay_after_102"] = True

    return {
        "removed_quests": removed,
        "removed_achievements": ach_removed,
        "reopened_reward": reopened,
        "old_deploy": old_deploy,
        "new_deploy": d["deploy"],
    }


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    path = os.path.abspath(argv[1])
    apply = "--apply" in argv[2:]
    with open(path, encoding="utf-8-sig") as f:
        d = json.load(f)
    info = rollback(d)
    print(json.dumps(info, ensure_ascii=False, indent=2))
    if not apply:
        print("dry-run（未写盘）；确认无误后加 --apply")
        return 0
    ts = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
    bak = path + ".bak_guide102_" + ts
    shutil.copy2(path, bak)
    tmp = path + ".tmp_guide102"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    print("written:", path)
    print("backup :", bak)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
