# -*- coding: utf-8 -*-
"""客户端 RoleData 属性重建（AT 时间轴用）。

2026-10-17 用户报"AT 条预览说下一次还是我动，放完战技变成敌方动"：
根因是服务器的出手队列用固定速度（`ROLE_SPD`/1000÷spd）算 delay，而客户端
`TimeLineCtrl.CalcDelay(tarry, spd) = floor(tarry*100/Spd)` 用的是
**角色实际 Spd**（RoleData.SetBaseRole/SetRoleGrow/SetRoleFormula 把装备、
石英、衣装、潜在力全算进去后的整数）+ 技能自身的 `_delay`/`_spellDelay`。
两边永远对不上 → `CheckNeedSync` 每回合 Restart 时间轴 → 预览和实际打架。

本模块按反编译逻辑复刻同一套公式（2026-10-17 与客户端日志实机核对：
Order 0 的 Spd 显示 95，本模块算出 95）。只读 role_attrs.json（导表见
build_attr_tables.py）。

RoleAttribute：Hp=1 MaxHp=2 Ep=3 MaxEp=4 Cp=5 Str=6 Def=7 Ats=8 Adf=9
Spd=10 Mov=11 Dex=12 Agl=13 Rng=14 …
ValueType：Point=1 Percent=2 ToPoint=3 ToPercent=4
"""
import io
import json
import math
import os

HERE = os.path.dirname(os.path.abspath(__file__))
_T = None


def _tables():
    global _T
    if _T is None:
        with io.open(os.path.join(HERE, "role_attrs.json"),
                     encoding="utf-8") as f:
            _T = json.load(f)
    return _T


def _floor(x):
    """Mathf.FloorToInt / (int)Math.Floor(...)"""
    return int(math.floor(x))


def _floor4(x):
    """MathUtil.SafeFloor(v, 4) → Math.Floor(Math.Round(v, 4)).

    C# Math.Round 默认银行家舍入，Python round 同语义。"""
    return int(math.floor(round(float(x), 4)))


# ATTBUTE_MIN（客户端只列了这几项；未列出的下限 = 0）
_MIN = {10: 1, 2: 1}

# 1=Hp 2=MaxHp 3=Ep 4=MaxEp 5=Cp 6=Str 7=Def 8=Ats 9=Adf
# 10=Spd 11=Mov 12=Dex 13=Agl 14=Rng


def _base_attrs(rid, level):
    """SetBaseRole + SetRoleGrow：不含装备/石英的成长基础值。"""
    T = _tables()
    row = T["roles"].get(str(int(rid)))
    if not row:
        return None
    lg, rarity = int(row[0]), int(row[1])
    lvmin = int(T["levels"].get(str(lg), 1) or 1)
    grow = 0.0 if rarity == 0 else 1.0
    d = int(level) - lvmin
    hp = _floor(row[8] + d * row[9] * grow * 25.0)
    a = {
        1: hp, 2: hp,
        3: int(row[10]), 4: int(row[10]),
        5: 0,
        6: _floor(row[11] + d * row[12] * grow),
        7: _floor(row[13] + d * row[14] * grow),
        8: _floor(row[15] + d * row[16] * grow),
        9: _floor(row[17] + d * row[18] * grow),
        10: _floor4(row[19] + d * row[20] * grow),
        11: int(row[25]),
        12: _floor(row[21] + d * row[22] * grow),
        13: _floor(row[23] + d * row[24] * grow),
        14: int(row[26]),
    }
    return a


def _mob_attrs(rid, level):
    """SetMobRole + SetMobGrow（敌方公式，与玩家不同）。"""
    T = _tables()
    row = T["roles"].get(str(int(rid)))
    if not row:
        return None
    lv = max(1, int(level))
    hp = _floor(row[8] + row[9] * (lv ** 1.8 + lv * 20.0 + 100.0)) \
        if lv <= 25 else _floor(row[8] + row[9] *
                                (lv ** 1.6 + lv * 40.0 + 100.0))
    return {
        1: hp, 2: hp,
        3: int(row[10]), 4: int(row[10]),
        5: 0,
        6: _floor(row[11] + row[12] * float(lv) * 9.15),
        7: _floor(row[13] + row[14] * (lv ** 1.1 + lv * 3.75 + 15.0)),
        8: _floor(row[15] + row[16] * (lv ** 1.1 + lv * 10.0 + 30.0)),
        9: _floor(row[17] + float(lv - 1) * row[18]),
        10: _floor4(row[19] + float(lv - 1) * row[20]),
        11: int(row[25]),
        12: _floor(row[21] + float(lv - 1) * row[22]),
        13: _floor(row[23] + float(lv - 1) * row[24]),
        14: int(row[26]),
    }


def _add(attr, base, aid, vtype, value):
    """RoleData.AddAttribute 的逐字复刻。"""
    if aid not in attr:
        return
    b = base.get(aid, attr[aid])
    cur = attr[aid]
    if int(vtype) == 2:                      # Percent
        val = cur + b * float(value) / 100.0
    else:
        val = cur + float(value)
    val = math.floor(val) if float(value) < 0 else math.ceil(val)
    mn = _MIN.get(aid, 0)
    if val < mn:
        val = mn
    attr[aid] = val
    if aid == 1 and attr[1] > attr[2]:
        attr[1] = attr[2]
    elif aid == 3 and attr[3] > attr[4]:
        attr[3] = attr[4]
    elif aid == 5 and attr[5] > 200:         # MaxCp（客户端 200；本场一致）
        attr[5] = 200
    if aid in (2, 4):
        attr[aid - 1] = attr[aid - 1] + (attr[aid] - cur)


def _get_attrs(arrs, lv):
    """DesignAttrsRow.GetAttrs(lv)：同一 (attr,type) 累加 floor(init+lv*grow)。"""
    attrs, vtypes, init, grow = arrs
    out = {}
    for i, aid in enumerate(attrs):
        aid = int(aid or 0)
        if aid <= 0:
            continue
        vt = int(vtypes[i] or 1) if i < len(vtypes) else 1
        val = _floor(float(init[i] or 0) + float(lv) * float(grow[i] or 0))
        out[(aid, vt)] = out.get((aid, vt), 0) + val
    return out


def _apply(attr, base, d, rate=1.0):
    for (aid, vt), val in (d or {}).items():
        _add(attr, base, aid, vt, float(val) * rate)


def _orbment_ep(rid, orbment, conn):
    """OrbmentUtil.GetSlotEp 求和（SetRoleFormula 的 MaxEp += num）。"""
    try:
        import player_data as PD
        row = PD.orbment_row(PD.orbment_id_of(rid))
    except Exception:
        return 0
    total = 0
    for slot in range(1, 7):
        rank = int(orbment[slot] or 0) if slot < len(orbment) else 0
        if rank <= 0:
            continue
        total += int((row.get("unlock_eps") or {}).get(str(slot)) or 0)
        ups = (row.get("upgrade_eps") or {}).get(str(slot)) or []
        for k in range(min(rank - 1, len(ups))):
            total += int(ups[k] or 0)
    return total


def player_attrs(conn, rid, uid=None, rd=None, apply_test=True):
    """复刻 RoleData.ConstructRole（SetBaseRole/SetRoleGrow/SetRoleFormula）。

    rd 给了就直接用（player_data.role_def 生成测试阵容 attribute 时避免
    递归调用）；apply_test=False 时不叠加 test_lineup 覆盖。
    返回 {RoleAttribute(int): int}；拿不到角色行时返回 None。"""
    T = _tables()
    if rd is None:
        try:
            import player_data as PD
            rd = PD.role_def(int(rid), conn, uid)
        except Exception:
            rd = None
    if not rd:
        return None
    level = int(rd.get("level") or 1)
    base = _base_attrs(rid, level)
    if base is None:
        return None
    base = dict(base)
    attr = dict(base)

    # MaxEp += 回路槽 EP（在其它加成之前；客户端也是先加这个）
    attr[4] += _orbment_ep(int(rid), rd.get("orbment") or [], conn)
    attr[3] = min(attr[3], attr[4])

    # 衣装（attribute_up 行 = role._avatarBonus，等级 = Avatar[avatarId]）
    row = T["roles"][str(int(rid))]
    ab, aid = int(row[2]), int(row[3])
    av = rd.get("avatar") or {}
    avlv = int(av.get(str(aid)) or 0)
    au = T["attr_up"].get(str(ab))
    if au:
        _apply(attr, base, _get_attrs(au, avlv))

    # 潜在力（role_attribute_bonus_rule：indicate_value × 点数）
    for k, pt in (rd.get("attr_bonus") or {}).items():
        try:
            a = int(k)
        except (TypeError, ValueError):
            continue
        ind = int(T["bonus"].get(str(a)) or 0)
        if ind:
            _add(attr, base, a, 1, ind * int(pt))

    # 设计装备槽（equipment[0]=武器 / [1]=防具 / [2]=饰品(item→equipment)）
    eq = list(rd.get("equipment") or [])
    eq += [0] * (3 - len(eq))
    elv = list(rd.get("equipment_lv") or [0, 0, 0])
    eq_ids = T["eq_ids"]
    eq_set = None
    for i in (0, 1):
        eid = int(eq[i] or 0)
        if eid not in eq_ids:               # form3.HasRow 失败 → 回落 role.Weapon/Armor
            eid = int(row[4] if i == 0 else row[5])
        er = T["equipment"].get(str(eid))
        if er:
            lv = int(elv[i] or 0) if i < len(elv) else 0
            _apply(attr, base, _get_attrs(er[2:], lv))
    eid2 = int(eq[2] or 0)
    if eid2 and str(eid2) in T["items"]:     # form2.HasRow（item 表）
        er = T["equipment"].get(str(T["items"][str(eid2)][1]))
        if er:
            lv = int(elv[2] or 0) if len(elv) > 2 else 0
            _apply(attr, base, _get_attrs(er[2:], lv))

    # 实际穿着的装备实例（equipment_item）
    for k, item in (rd.get("equipment_item") or {}).items():
        try:
            iid = int((item or {}).get("iid") or 0)
        except (TypeError, ValueError):
            iid = 0
        irow = T["items"].get(str(iid))
        if not irow:
            continue
        er = T["equipment"].get(str(irow[1]))
        if not er:
            continue
        enh = (((item or {}).get("attr") or {}).get("enhancement") or {})
        lv = int((enh.get("level") or {}).get("lv") or 0)
        lid = int((enh.get("level") or {}).get("id") or 0)
        lvmin = int(T["levels"].get(str(lid), 0) or 0)
        rate = 1.0
        try:
            ik = int(k)
        except (TypeError, ValueError):
            ik = 0
        if ik in (1, 2):                    # 非 master 武器/防具 ×0.7
            main_type = int(er[0])
            sub_type = int(er[1])
            master = int(row[6] if ik == 1 else row[7])
            if main_type == ik and master != 0 and sub_type != 0 \
                    and master != sub_type:
                rate = 0.7
        _apply(attr, base, _get_attrs(er[2:], lv - lvmin), rate)

    # 原生随机词条（eq_extra_attr）：客户端 SetRoleFormula 在
    # equipmentItem.GetAttrs() 之后调用 item.GetEqExtraAttrs()。
    # role_def 的 equipment_item 用 attrs（复数）；旧账本/其它调用方可能
    # 用 attr（单数），两处都读。属性 id 19=クリティカル率（flat）、
    # 24=ダメージ%、26=被ダメージ%、21=クリティカルダメージ 不在
    # _base_attrs 里，首次出现时补默认值。
    for _k, _item in (rd.get("equipment_item") or {}).items():
        if not isinstance(_item, dict):
            continue
        _ia = _item.get("attr")
        if not isinstance(_ia, dict):
            _ia = _item.get("attrs")
        if not isinstance(_ia, dict):
            continue
        _ex = _ia.get("eq_extra_attr")
        if not isinstance(_ex, dict):
            continue
        for _rec in (_ex.get("attrs") or {}).values():
            try:
                _aid = int(_rec.get("id") or 0)
                _vt = int(_rec.get("value_type") or 1)
                _val = float(_rec.get("value") or 0)
            except (TypeError, ValueError, AttributeError):
                continue
            if _aid <= 0 or not _val:
                continue
            if _aid not in attr:
                attr[_aid] = 100.0 if _aid == 24 else 0.0
            _add(attr, base, _aid, _vt, _val)

    # 石英（quartz 数组 = item id；quartz_lv 缺省 0，class15 按 enhanced 扣 LvMin）
    qlv = list(rd.get("quartz_lv") or [])
    for i, qid in enumerate(rd.get("quartz") or []):
        try:
            qid = int(qid or 0)
        except (TypeError, ValueError):
            continue
        irow = T["items"].get(str(qid))
        if not irow:
            continue
        qrow = T["quartz"].get(str(irow[1]))
        if not qrow:
            continue
        minlv = 0
        if int(irow[0]) == 15:              # OrbmentUtil.GetMinLv
            lg = T["enhanced"].get(str(irow[2]))
            if lg is not None:
                minlv = int(T["levels"].get(str(lg), 0) or 0)
        lv = (int(qlv[i]) if i < len(qlv) else 0) - minlv
        _apply(attr, base, _get_attrs(qrow, lv))

    # 星盘/星石合计（③⁸⁷）：客户端 SetRoleFormula 里
    # `PlayerStarPlate.GetAttrs(uid)` 直接返回 attr_sum_list（= 所有已镶嵌
    # 星石的 attr_list 合计，见 starstone.recalc_attr_sum），逐条 AttrPlus。
    # 絆百分比（CalculateKizunaAdditionPercent）本服还没有账本，暂跳过。
    try:
        if conn is not None:
            u = str(rd.get("uid") or uid or "")
            sp = ((conn.state.get("star_plates") or {}).get(u) or {})
            for it in (sp.get("attr_sum_list") or {}).values():
                if not isinstance(it, dict):
                    continue
                _add(attr, base, int(it.get("id") or 0),
                     int(it.get("value_type") or 1),
                     float(it.get("value") or 0))
    except Exception:
        pass
    # ── 计算器测试阵容：只覆盖本次属性计算（不写 role_lv/设计表）──
    try:
        if conn is not None and apply_test:
            _tl = conn.state.get("test_lineup") or {}
            _e = ((_tl.get("members") or {}).get(str(int(rid)))
                  if _tl.get("active") else None)
            if _e:
                for k, v in (_e.get("attrs") or {}).items():
                    try:
                        attr[int(k)] = int(round(float(v)))
                    except (TypeError, ValueError):
                        continue
    except Exception:
        pass
    return {k: int(v) for k, v in attr.items()}


def spd(conn, rid, uid=None):
    """角色实际 Spd（客户端时间轴用的整数速度）。拿不到 → None。"""
    a = player_attrs(conn, rid, uid)
    if a:
        return int(a.get(10) or 0)
    return None


def mob_spd(rid, level):
    a = _mob_attrs(rid, level)
    return int(a.get(10) or 0) if a else None


def mob_max_hp(rid, level):
    a = _mob_attrs(rid, level)
    return int(a.get(2) or 0) if a else 0


def skill_delay(sid):
    """技能的时间轴 tarry：返回 (Delay, SpellDelay)。未知技能 → (30, 20)。"""
    T = _tables()
    row = T["skills"].get(str(int(sid or 0)))
    if not row:
        return 30.0, 20.0
    return float(row[0]), float(row[1])


def calc_delay(tarry, spd):
    """TimeLineCtrl.CalcDelay(tarry, spd)。"""
    spd = max(0, min(130, int(spd)))
    if not tarry or spd == 0:
        return 0
    return int(math.floor(round(float(tarry) * 100.0 / float(spd), 4)))


def item_delay(iid):
    row = _tables()["items"].get(str(int(iid or 0)))
    return float(row[3]) if row else 0.0


def at_bonus_row(bid):
    row = _tables()["at_bonus"].get(str(int(bid or 0)))
    if not row:
        return {"case": 0, "icon": 0, "num": 0}
    return {"case": int(row[0]), "icon": int(row[1]), "num": int(row[2])}
