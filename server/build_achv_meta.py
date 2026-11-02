"""导出成就元数据 → achv_meta.json（服务器判断"这条成就有没有奖励"用）。

achievement 表里 `_rewardType != 0` 的行有奖励（领奖界面/InitData 的 reward
列表需要）。5549 行里大多数没奖励（type 7 的星节点等），只导出有奖励的 id。

用法： uv run --with UnityPy python servers/build_achv_meta.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESIGN = os.path.join(ROOT, "webroot", "design")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "achv_meta.json")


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
                if (d.get("m_Name") or "").lower() == "achievement" and d.get("_rows"):
                    rows = d["_rows"]
                    src = f
                    break
            if rows:
                break
        if rows:
            break
    if not rows:
        print("!! achievement 表没找到")
        return 1
    rewarded = []
    rewards = {}
    notifs = {}
    check_counts = {}
    points = {}
    for r in rows:
        aid = int(r["_id"])
        # 2026-10-20：成就手账右上角奖杯分数 = 已达成成就的 r_point 合计。
        # 客户端只在 InitData flag 带 HasPoint(1) 时更新 point（反编译 310097）。
        try:
            pv = int(r.get("_rewardPoint") or 0)
            if pv:
                points[str(aid)] = pv
        except (TypeError, ValueError):
            pass
        nid = int(r.get("_achvNotification") or 0)
        if nid:
            # 成就达成时官方往"通知"列表塞的行（如 3001→5203001
            # 「【実績】「レベル達成 - Ⅰ」報酬が受取可能です。」）
            notifs[str(aid)] = nid
        # 2026-10-19：战斗训练的星级奖励成就（a_type=6）里 _checkCount 是
        # **该组自己的**门槛（普通 45/82/90，困难 18/27/30，噩梦 19/26/30…）。
        # 服务器进度曾写死 45/82/90 → 困难/噩梦的宝箱永远到不了 100%。
        try:
            if int(r.get("_achvType") or 0) == 6:
                cc = int(r.get("_checkCount") or 0)
                if cc > 0:
                    check_counts[str(aid)] = cc
        except (TypeError, ValueError):
            pass
        rt = int(r.get("_rewardType") or 0)
        if not rt:
            continue
        rewarded.append(aid)
        rewards[str(aid)] = [rt, int(r.get("_rewardID") or 0),
                             int(r.get("_rewardAmount") or 0)]
    rewarded = sorted(rewarded)
    with open(OUT, "w", encoding="utf-8") as fp:
        json.dump({"rewarded_ids": rewarded, "rewards": rewards,
                   "notifications": notifs, "check_counts": check_counts,
                   "points": points},
                  fp, ensure_ascii=False, separators=(",", ":"))
    print("写出 %s：有奖励的成就 %d 个 / 带通知的 %d 个 / 训练星级门槛 %d 个"
          " / 带分数 %d 个（from %s）"
          % (OUT, len(rewarded), len(notifs), len(check_counts),
             len(points), src))
    return 0


if __name__ == "__main__":
    sys.exit(main())
