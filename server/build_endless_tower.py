# -*- coding: utf-8 -*-
"""导出无限之塔表（design_2 endless_tower + design_8 trigger）→ endless_tower.json。

为什么单独导出：design_data.json 没带 endless_tower，而塔的每层
「消耗钥匙数 / 通关成就 / wipeout 礼盒」只在这张表里；trigger 里的
mob_group/scene 可以从 design_data 的 trigger 表拿，但导出到一起更省事。

客户端设计实锤（2026-10-21 反编译 + design dump）：
    endless_tower 200 行：_id 1..200, _quest 60501..60700,
    _trigger 200001..200200, _costKey 1/2, _attr 1-7（1-70 每 10 层
    一个属性，71 以后 0）, _stageAchvs 3 个/层, _wipeOutGift。
    trigger 2000xx: _aBattleMobGroup 23570+id, _aBattleScene 208。
    ⚠️ mob_group 23571-23770 的 _skin 全是占位 nm001_05，没有角色列表
    —— 原版每层真正编成在关服时随服务器数据丢失（与战斗训练同源问题）。

输出：servers/endless_tower.json
    {"floors": {"1": {id, quest, trigger, mob_group, scene, cost, attr,
                      stage_achvs, wipe_gift, r_exp, battle_score,
                      reward_trigger}, ...}}

用法（stageA 目录）:
    uv run --offline --with "UnityPy==1.25.4" python servers\\build_endless_tower.py
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools", "loc"))
import unitypy_fix  # noqa: F401
import UnityPy

DESIGN = os.path.join(ROOT, "webroot", "design")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "endless_tower.json")


def rows(fname, name):
    env = UnityPy.load(os.path.join(DESIGN, fname))
    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        try:
            d = o.read_typetree()
        except Exception:
            continue
        if (d.get("m_Name") or "").lower() == name:
            return d.get("_rows") or []
    return []


def main():
    et = rows("design_2.unity3d", "endless_tower")
    triggers = {int(r["_id"]): r for r in rows("design_8.unity3d",
                                               "trigger")}
    quests = {int(r["_id"]): r for r in rows("design_4.unity3d", "quest")}
    out = {}
    for r in et:
        i = int(r.get("_id") or 0)
        if not i:
            continue
        trig = int(r.get("_trigger") or 0)
        t = triggers.get(trig) or {}
        qid = int(r.get("_quest") or 0)
        q = quests.get(qid) or {}
        out[str(i)] = {
            "id": i,
            "quest": qid,
            "trigger": trig,
            "mob_group": int(t.get("_aBattleMobGroup") or 0),
            "scene": int(t.get("_aBattleScene") or 0),
            "cost": int(r.get("_costKey") or 1),
            "attr": int(r.get("_attr") or 0),
            "stage_achvs": [int(x) for x in (r.get("_stageAchvs") or [])
                            if int(x or 0)],
            "wipe_gift": int(r.get("_wipeOutGift") or 0),
            "r_exp": int(r.get("_rExp") or 0),
            "battle_score": str(r.get("_battleScore") or ""),
            "reward_trigger": int(q.get("_triggerOnReward") or 0),
            # 2026-10-21：说明里的「【ドロップ】…」= _rRewardTextId，
            # 同时就是该层的 itemdrop 池 id（86101…），每次通关抽 1 格。
            "drop_id": int(r.get("_rRewardTextId") or 0),
            # _rTypes/_rIds/_rAmounts = 通关预览（RewardReportItemType:
            # 0=Level 1=Role 2=Item 3=Currency 4=Energy）。
            "clear_rewards": [
                [int(t), int(i), int(a)]
                for t, i, a in zip(r.get("_rTypes") or [],
                                   r.get("_rIds") or [],
                                   r.get("_rAmounts") or [])
                if int(a or 0) > 0],
        }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"floors": out}, f, ensure_ascii=False,
                  separators=(",", ":"))
    print("endless_tower: %d 层 -> %s (%.1f KB)"
          % (len(out), OUT, os.path.getsize(OUT) / 1024.0))
    print("  floor1:", out.get("1"))
    print("  floor200:", out.get("200"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
