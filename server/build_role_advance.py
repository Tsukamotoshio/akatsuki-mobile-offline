# -*- coding: utf-8 -*-
"""导出覚醒/昇格（advancing）数据 → role_advance.json。

用户实机：S_ROLE 262（AdvanceRole）没处理 → 一直 loading。协议与语义
（反编译 RoleAdvancingType=L339316 / CalcNormalAdvancingResult=L340638 /
AdvanceRole=L340200）：
    收 262 u32=[consumeChanceItem?1:0, advancingType(1=Normal/2=Special/3=Avatar)]
        + strs=[base_uid, 素材uid...]
    回 518 [1=成功 / 0=失败]（HandleServerAdvanceRole L339868）
    Normal：base 满级（LevelMax）且 role._next != 0；素材=**同稀有度**角色，
        数量 requiredCount（N=1 HN=2 R=3 SR=4 SSR/UR/LE=5）；
        成功率 = upgrade 行 _chance + Σ素材升级加成（_upgradeBonusChance，
        条件：同 role_group 或素材 _catalyst 带 bit1），封顶 100；
        米拉费用 = upgrade 行 _cost → cost 表 _currType=16 的行；
        成功 → base **变身成 _next 角色**（新等级组，LvMin 起）。
    本表导出：role（_next/_upgradeRequest/_rarity/_roleGroup/_catalyst/
    _upgradeBonusChance 等）+ upgrade（_chance/_cost）+ cost 全表。

用法: uv run --with UnityPy python servers/build_role_advance.py
"""
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESIGN = os.path.join(ROOT, "webroot", "design")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "role_advance.json")


def find_rows(want):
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
                if (d.get("m_Name") or "").lower() == want:
                    return d.get("_rows") or []
    return None


def _i(row, *names):
    """宽容取值：typetree 字段名对不上时按候选名逐个试。"""
    for n in names:
        v = row.get(n)
        if isinstance(v, (int, float)):
            return int(v)
        if isinstance(v, bool):
            return int(v)
    return 0


def main():
    roles = find_rows("role")
    if roles is None:
        print("role table not found!")
        return 1
    out_roles = {}
    adv = 0
    # 着替查表：AvatarLookUp[roleGroup][avatarSwitchGroup][avatarId] = roleId
    # （客户端 DesignRoleForm.OnParsed 原样构造，UIAvatarMenu 用它列可换装扮 +
    # 点选预览）。同键冲突保留先出现者（数据里每档同 avatarId 唯一）。
    lookup = {}
    conflicts = 0
    for row in roles:
        rid = _i(row, "_id")
        if not rid:
            continue
        def _idlist(v):
            if isinstance(v, str):
                v = [x for x in v.replace(" ", "").split(",") if x]
            elif not isinstance(v, list):
                v = []
            try:
                return [int(x) for x in v if x]
            except (TypeError, ValueError):
                return []
        sur = _idlist(row.get("_specialUpgradeRoles"))
        av_roles = _idlist(row.get("_avatarUpgradeRoles"))
        av_id = _i(row, "_avatarId")
        sg = _i(row, "_avatarSwitchGroup")
        grp = _i(row, "_roleGroup")
        if av_id and sg and grp:
            d1 = lookup.setdefault(str(grp), {})
            d2 = d1.setdefault(str(sg), {})
            if str(av_id) in d2:
                conflicts += 1
            else:
                d2[str(av_id)] = rid
        rec = {
            "rarity": _i(row, "_rarity"),
            "role_group": _i(row, "_roleGroup"),
            "level_group": _i(row, "_levelGroup"),
            "craft_group": _i(row, "_craftGroup"),
            "catalyst": _i(row, "_catalyst"),
            "next": _i(row, "_next"),
            "upgrade_request": _i(row, "_upgradeRequest"),
            "special_next": _i(row, "_specialNext"),
            "special_upgrade_request": _i(row, "_specialUpgradeRequest"),
            "special_upgrade_roles": sur,
            # 究极觉醒素材规则的第二条（同组+rank 比较）要用它：
            # 客户端 IsSpecialConsumable = id∈special_upgrade_roles
            #   **或** 同 role_group 且双方 _specialUpgradeMaterialRank!=0
            #   且 base 的 rank >= 素材的 rank（2026-10-12 实锤）
            "special_upgrade_material_rank": _i(row,
                                                "_specialUpgradeMaterialRank"),
            "avatar_upgrade_request": _i(row, "_avatarUpgradeRequest"),
            # 着替/衣装強化（2026-10-12 深夜，用户报"着替不能换装"）：
            # AvatarId=装扮系列内 id（如 62101=制服/6601=普通），
            # AvatarSwitchGroup=可互换档位组（=同稀有度+同覚醒深度的装扮们，
            # 如 6606 档 = {6601普通, 62101制服, 13201月の姫, ...}），
            # AvatarLvMax=衣装強化上限（0=不可强化），
            # AvatarUpgradeRoles=衣装強化素材（如 62106→'62135'），
            # AvatarBonus=DesignAttributeUpRow 行 id（属性加成按装扮等级取）。
            "avatar_id": av_id,
            "avatar_switch_group": sg,
            "avatar_lv_max": _i(row, "_avatarLvMax"),
            "avatar_upgrade_roles": av_roles,
            "avatar_bonus": _i(row, "_avatarBonus"),
            "upgrade_bonus_chance": _i(row, "_upgradeBonusChance"),
            "non_regular": _i(row, "_nonRegular"),
        }
        if rec["next"] or rec["special_next"]:
            adv += 1
        out_roles[str(rid)] = rec

    upgrades = {}
    for row in find_rows("upgrade") or []:
        uid = _i(row, "_id")
        if not uid:
            continue
        upgrades[str(uid)] = {
            "chance": _i(row, "_chance"),
            "chance_item": _i(row, "_chanceItem"),
            "cost": _i(row, "_cost"),
            "upgrade_type": _i(row, "_upgradeType"),
            "condition1": _i(row, "_condition1"),
            "param1": _i(row, "_param1"),
            "condition2": _i(row, "_condition2"),
            "param2": _i(row, "_param2"),
        }

    costs = {}
    for row in find_rows("cost") or []:
        cid = _i(row, "_id")
        if not cid:
            continue
        curr, item = [], []
        ts = row.get("_currType") or []
        ams = row.get("_currAmount") or []
        for i, t in enumerate(ts):
            t = int(t or 0)
            a = int(ams[i]) if i < len(ams) else 0
            if t and a:
                curr.append([t, a])
        ids = row.get("_itemId") or []
        ams2 = row.get("_itemAmount") or []
        for i, x in enumerate(ids):
            x = int(x or 0)
            a = int(ams2[i]) if i < len(ams2) else 0
            if x and a:
                item.append([x, a])
        costs[str(cid)] = {"curr": curr, "item": item}

    data = {"roles": out_roles, "upgrades": upgrades, "costs": costs,
            "avatar_lookup": lookup}
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print("role %d 行（可进阶 %d）/ upgrade %d 行 / cost %d 行 / "
          "avatar_lookup 组 %d（冲突 %d）-> %s (%.1f KB)"
          % (len(out_roles), adv, len(upgrades), len(costs), len(lookup),
             conflicts, OUT, os.path.getsize(OUT) / 1024.0))
    for probe in (62105, 55, 66, 62106, 6606, 62107):
        r = out_roles.get(str(probe))
        if r:
            u = upgrades.get(str(r["upgrade_request"])) if r["upgrade_request"] else None
            print("  role", probe, "->", r, "| upgrade:", u)
    lk = lookup.get("6601") or {}
    for sg in ("6605", "6606", "6607"):
        print("  AvatarLookUp[6601][%s]: %s" % (sg, lk.get(sg)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
