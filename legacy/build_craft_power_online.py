# -*- coding: utf-8 -*-
"""导出原皮伤害战技/S技**整条技能链**的在线增强威力。

源：`exports/craft_balance_A_B_1200.json`（A+B 组，目标 1200）。
规则（2026-10-31 用户确认）：
  * 同一角色的所有通常战技 + S技共用倍率 M = 1200 / 满级最高威力；
  * 不只末端满级技能，**技能链的每一级都乘同一个 M**；
  * S技同样按同一 M 整链放大（sub_type=1、cost>=100、cost_type=1）；
  * 回复/辅助战技/S技（battle_meta formulaType=1）整条保持原样；
  * 通常战技限 sub_type=2、0 < cost < 100、cost_type=0。

产物：`servers/craft_power_online.json`：

    {
      "source": "exports/craft_balance_A_B_1200.json",
      "target": 1200,
      "counts": {"A": 20, "B": 104},
      "excluded_heal": 53,
      "excluded_heal_s": 1,
      "s_characters": 77,
      "s_skills": 185,
      "chain_skills": 1322,
      "skill_new_power": {"120011": 536, ...}
    }

只在 `server_config.ONLINE_RULES` 下由 `battle._skill_power()` 使用；
离线/普通模式完全走原 battle_meta。
"""
import io
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "exports", "craft_balance_A_B_1200.json")
META = os.path.join(HERE, "battle_meta.json")
CHAINS = os.path.join(HERE, "skill_chains.json")
COSTS = os.path.join(HERE, "skill_cost.json")
LEARN = os.path.join(HERE, "craft_learning.json")
ADV = os.path.join(HERE, "role_advance.json")
OUT = os.path.join(HERE, "craft_power_online.json")
TARGET = 1200.0
# 2026-10-31 用户：アーサー（role_group 801）所有倍率保持原样，不参与增强。
EXCLUDE_ROLE_GROUPS = {801}


def _regular(cost_row):
    if not cost_row:
        return False
    return (int(cost_row.get("sub_type") or 0) == 2
            and 0 < int(cost_row.get("cost") or 0) < 100
            and int(cost_row.get("cost_type") or 0) == 0)


def _is_s(cost_row, meta_row):
    """S技：sub_type=1、cost>=100、cost_type=1、威力>0。"""
    if not cost_row or not meta_row:
        return False
    if float(meta_row[0] or 0) <= 0:
        return False
    return (int(cost_row.get("sub_type") or 0) == 1
            and int(cost_row.get("cost") or 0) >= 100
            and int(cost_row.get("cost_type") or 0) == 1)


def _chain_end(chains, sid):
    seen, cur = set(), int(sid)
    while cur and cur not in seen:
        seen.add(cur)
        nxt = int((chains.get(str(cur)) or {}).get("next") or 0)
        if not nxt:
            break
        cur = nxt
    return cur


def _cond_ok(row, rarity, avatar):
    for i in (1, 2, 3):
        try:
            c, p = int(row[i * 2 - 1]), int(row[i * 2])
        except (IndexError, TypeError, ValueError):
            continue
        if c == 0:
            continue
        if c == 1 and rarity < p:
            return False
        if c == 4 and avatar != p:
            return False
        if c == 5:
            return False
    return True


def _s_finals(rid, adv, learn, chains, meta, costs):
    """该角色原皮可用的 S技末端 {skill_id: power}。"""
    rr = adv.get(str(rid)) or {}
    g = int(rr.get("craft_group") or 0)
    rarity = int(rr.get("rarity") or 0)
    avatar = int(rr.get("avatar_id") or 0)
    out = {}
    for row in (learn.get(str(g)) or []):
        if not isinstance(row, list) or not row:
            continue
        if not _cond_ok(row, rarity, avatar):
            continue
        end = _chain_end(chains, int(row[0]))
        mrow = meta.get(str(end)) or []
        if _is_s(costs.get(str(end)), mrow):
            out[end] = float(mrow[0] or 0)
    return out


def main():
    with io.open(SRC, encoding="utf-8") as f:
        d = json.load(f)
    with io.open(META, encoding="utf-8") as f:
        meta = json.load(f)
    with io.open(CHAINS, encoding="utf-8") as f:
        chains = json.load(f)
    with io.open(COSTS, encoding="utf-8") as f:
        costs = json.load(f)
    with io.open(LEARN, encoding="utf-8") as f:
        learn = json.load(f)
    with io.open(ADV, encoding="utf-8") as f:
        adv = (json.load(f) or {}).get("roles") or {}

    # grp -> 该技能链的全部等级（按 lv 排序）
    members = {}
    for k, v in chains.items():
        g = int(v.get("grp") or 0)
        if g:
            members.setdefault(g, []).append(int(k))
    for g in members:
        members[g].sort()

    tiers = d.get("tiers") or {}
    out = {}
    heal = set()
    heal_s = set()
    s_skills = set()
    s_chars = 0
    terminal_bad = []
    for tier, rows in tiers.items():
        for r in rows:
            if int(r.get("role_group") or 0) in EXCLUDE_ROLE_GROUPS:
                continue
            mx = float(r["max_power"])
            mult = TARGET / mx
            for s in r.get("skills") or []:
                sid = int(s["skill_id"])
                row = meta.get(str(sid)) or []
                ft = int(row[2]) if len(row) > 2 else 0
                if ft == 1:
                    heal.add(sid)
                    continue
                grp = int((chains.get(str(sid)) or {}).get("grp") or 0)
                if not grp or grp not in members:
                    raise SystemExit("skill %s 找不到技能链 grp=%s" % (sid, grp))
                for mid in members[grp]:
                    mrow = meta.get(str(mid)) or []
                    if not mrow:
                        raise SystemExit("技能链成员 %s 不在 battle_meta" % mid)
                    mft = int(mrow[2]) if len(mrow) > 2 else 0
                    if mft == 1:
                        continue
                    power = float(mrow[0] or 0)
                    if power <= 0:
                        continue
                    if not _regular(costs.get(str(mid))):
                        raise SystemExit(
                            "技能链成员 %s 不是通常战技（%s）"
                            % (mid, costs.get(str(mid))))
                    np = int(round(power * mult))
                    old = out.get(mid)
                    if old is not None and old != np:
                        raise SystemExit(
                            "技能 %s 冲突：%s vs %s（%s）"
                            % (mid, old, np, r["name"]))
                    out[mid] = np
                # 末端必须与清单给出的 new_power 一致
                want = int(s["new_power"])
                if out.get(sid) != want:
                    terminal_bad.append((sid, out.get(sid), want, r["name"]))

            # ---- S技：同一角色同一个 M，整条 S技链放大 ----
            sf = _s_finals(int(r["role_id"]), adv, learn, chains, meta, costs)
            if sf:
                s_chars += 1
            for sid in sf:
                row = meta.get(str(sid)) or []
                ft = int(row[2]) if len(row) > 2 else 0
                if ft == 1:
                    heal_s.add(sid)
                    continue
                grp = int((chains.get(str(sid)) or {}).get("grp") or 0)
                if not grp or grp not in members:
                    raise SystemExit("S技 %s 找不到技能链 grp=%s" % (sid, grp))
                for mid in members[grp]:
                    mrow = meta.get(str(mid)) or []
                    if not mrow:
                        continue
                    mft = int(mrow[2]) if len(mrow) > 2 else 0
                    if mft == 1:
                        continue
                    if not _is_s(costs.get(str(mid)), mrow):
                        continue
                    power = float(mrow[0] or 0)
                    if power <= 0:
                        continue
                    np = int(round(power * mult))
                    old = out.get(mid)
                    if old is not None and old != np:
                        raise SystemExit(
                            "S技 %s 冲突：%s vs %s（%s）"
                            % (mid, old, np, r["name"]))
                    out[mid] = np
                    s_skills.add(mid)
    if terminal_bad:
        raise SystemExit("末端威力与清单不一致：%s" % terminal_bad[:10])

    result = {
        "source": "exports/craft_balance_A_B_1200.json",
        "target": int(TARGET),
        "counts": {k: len(v) for k, v in tiers.items()},
        "excluded_heal": len(heal),
        "excluded_heal_s": len(heal_s),
        "excluded_role_groups": sorted(EXCLUDE_ROLE_GROUPS),
        "s_characters": s_chars,
        "s_skills": len(s_skills),
        "chain_skills": len(out),
        "skill_new_power": {str(k): out[k]
                            for k in sorted(out)},
    }
    with io.open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print("wrote %s：%d 个技能等级（普通链 %d + S技 %d/%d人；"
          "排除回复末端 %d + S回复 %d）"
          % (OUT, len(out), len(out) - len(s_skills), len(s_skills),
             s_chars, len(heal), len(heal_s)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
