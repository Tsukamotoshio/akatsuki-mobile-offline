# -*- coding: utf-8 -*-
"""wa244：实战 vs 计算器 被动作用域一致性回归。

用户实报「实战测试队伍的伤害跟计算器里相比出入较大」。两类根因：
  ① 测试阵容把战技列表拉到满级，但 `craft_swap` 仍停在真实账号的升级账
     → `_passive_skill_ids` 一直取根 id（Lv1）。已修为走技能链末端。
  ② type3 且说明文本标注「味方全体」的 Passive（サポートショット /
     清らかなる加護 / 鉄壁の守護者 …）：属性类 case 走 passive_status_params
     给全队，但**非属性数值**（会心 538/678、暴伤 676、伤害% 702、1068 …）
     以前只写 pers —— 队友只有图标、伤害不吃加成，计算器却按说明文本给
     全队 → 实战明显偏低。已改为写 aura（_fx_party 给全队）。

本测试逐个先发成员比较：
  服务器 _passive_fx_build + _fx_party_at   vs   计算器 party_passive_context
比较项：crit / crit_extra / dmg_pct / 1068 伤害行 / 队伍属性%。

另验证：
  * 替补的「味方全体」被动不参与队伍光环（与 _passive_fx_build 只遍历
    先发的口径一致；计算器 party_passive_context 也只算前 4 人）。
  * 持有者自己的味方全体效果只算一次（aura 一次，pers 不再重复）。
"""
import contextlib
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools", "studio"))

import battle as B          # noqa: E402
import damage_model as M    # noqa: E402

FAILED = []


def check(label, cond, extra=""):
    if cond:
        print("  OK  %s" % label)
    else:
        print("  FAIL %s %s" % (label, extra))
        FAILED.append(label)


class FakeConn:
    def __init__(self, starters, bench):
        self.state = {
            "roles_owned": list(starters) + list(bench),
            "deploy": list(starters),
            "team_sub": list(bench),
            "test_lineup": {"active": True, "members": {}},
            "player_name": "Tester",
        }
        for rid in list(starters) + list(bench):
            self.state["test_lineup"]["members"][str(int(rid))] = {
                "level": 80, "attrs": {}, "skills": [],
            }
        self.pushes = []
        self.addr = "test"

    def push(self, *a, **k):
        self.pushes.append((a, k))


def _rows(seq):
    out = []
    for row in seq or []:
        try:
            out.append((int(row[0]), int(row[1]),
                        round(float(row[2]), 3), round(float(row[3]), 3)))
        except (TypeError, ValueError, IndexError):
            continue
    return sorted(out)


def _build_fx(conn):
    """跑一遍 passive_inject（会建 passive_fx + passive_status_params）。

    日志很多，测试里静音 stdout。
    """
    with contextlib.redirect_stdout(io.StringIO()):
        B.passive_inject(conn)
    return conn.state.get("passive_fx") or {}


def _server_ctx(conn, order, fx):
    """服务器口径：个人 fx + 味方 aura（_fx_party_at 已跳过持有者属性）。

    属性：持有者自己的 Command 由 passive_status_params → _attr_mods 结算，
    队友的由 _fx_party_at.str_pct 结算 → 两者相加才是完整 STR%。
    """
    pers = (fx.get("roles") or {}).get(str(int(order))) or {}
    pt = B._fx_party_at(conn, int(order))
    flat, pct = B._attr_mods(conn, int(order))
    return {
        "crit": round(float(pers.get("crit") or 0)
                      + float(pt.get("crit") or 0), 3),
        "crit_extra": round(float(pers.get("crit_extra") or 0)
                            + float(pt.get("crit_extra") or 0), 3),
        "dmg_pct": round(float(pers.get("dmg_pct") or 0)
                         + float(pt.get("dmg_pct") or 0), 3),
        "rows": _rows(list(pers.get("dmg_by_skill_type") or [])
                      + list(pt.get("dmg_by_skill_type") or [])),
        "str_pct": round(float(pct.get(6, 0))
                         + float(pt.get("str_pct") or 0), 3),
    }


def _calc_ctx(starters, bench):
    members = []
    for rid in list(starters) + list(bench):
        members.append(M.new_member(int(rid), 80))
    eff, _tgt, _details = M.party_passive_context(members, {}, enabled=True)
    return eff


def _parity(label, starters, bench):
    print("[%s] starters=%s bench=%s" % (label, starters, bench))
    conn = FakeConn(starters, bench)
    fx = _build_fx(conn)
    eff = _calc_ctx(starters, bench)
    for i, rid in enumerate(starters):
        srv = _server_ctx(conn, i, fx)
        calc = eff[i] if i < len(eff) else {}
        # 计算器里的百分比效果已经乘进属性；crit/crit_extra/dmg_pct 直接比。
        c_crit = round(float(calc.get("crit") or 0), 3)
        c_cx = round(float(calc.get("crit_extra") or 0), 3)
        c_dmg = round(float(calc.get("dmg_pct") or 0), 3)
        c_rows = _rows(calc.get("dmg_by_skill_type") or [])
        check("%s o%s(%s) crit %s == %s" % (label, i, rid,
                                            srv["crit"], c_crit),
              abs(srv["crit"] - c_crit) < 1e-6,
              "server=%s calc=%s" % (srv["crit"], c_crit))
        check("%s o%s(%s) crit_extra %s == %s" % (label, i, rid,
                                                  srv["crit_extra"], c_cx),
              abs(srv["crit_extra"] - c_cx) < 1e-6,
              "server=%s calc=%s" % (srv["crit_extra"], c_cx))
        check("%s o%s(%s) dmg_pct %s == %s" % (label, i, rid,
                                               srv["dmg_pct"], c_dmg),
              abs(srv["dmg_pct"] - c_dmg) < 1e-6,
              "server=%s calc=%s" % (srv["dmg_pct"], c_dmg))
        check("%s o%s(%s) 1068 rows %s == %s" % (label, i, rid,
                                                 srv["rows"], c_rows),
              srv["rows"] == c_rows,
              "server=%s calc=%s" % (srv["rows"], c_rows))
        # 计算器的 STR 是乘算后的绝对值，反推百分比再比 aura str_pct。
        base = M.new_member(int(rid), 80)
        base_str = float(base.get("str") or 0)
        calc_str_pct = ((float(calc.get("str") or 0) / base_str - 1.0) * 100.0
                        if base_str else 0.0)
        # 服务器 aura.str_pct 不含持有者自己的 aura 属性（在 passive 属性账本），
        # 这里只比较「来自队友」的那部分，允许 0.01 误差。
        check("%s o%s(%s) STR%%(队友) %s == %s"
              % (label, i, rid, srv["str_pct"],
                 round(calc_str_pct, 3)),
              abs(srv["str_pct"] - calc_str_pct) < 0.05,
              "server=%.3f calc=%.3f" % (srv["str_pct"], calc_str_pct))


def main():
    print("== G1 当前测试阵容（4 先发 + 4 替补）==")
    _parity("G1",
            [1806, 1106, 6606, 3206],
            [2706, 1606, 5406, 5306])

    print("== G2 ティータ(1606) 先发：サポートショット Ⅲ 味方全体会心+20 ==")
    _parity("G2",
            [1606, 1806, 1106, 6606],
            [3206, 2706, 5406, 5306])

    print("== G3 ティータ替补：队伍光环不计入（与服务器一致）==")
    conn3 = FakeConn([1806, 1106, 6606, 3206],
                     [2706, 1606, 5406, 5306])
    _build_fx(conn3)
    crit3 = [B._fx_party_at(conn3, o).get("crit") or 0 for o in range(4)]
    check("G3 替补ティータ的会心+20 不进队伍光环",
          all(abs(float(c) - 23.0) < 1e-6 for c in crit3),
          "crits=%s" % crit3)

    print("== G4 味方全体非属性效果只算一次（aura 一次，pers 不重复）==")
    conn4 = FakeConn([1606, 1806, 1106, 6606],
                     [3206, 2706, 5406, 5306])
    fx4 = _build_fx(conn4)
    pers_tita = (fx4.get("roles") or {}).get("0") or {}
    check("G4 ティータ pers.crit == 0（会心在 aura）",
          abs(float(pers_tita.get("crit") or 0)) < 1e-6,
          "pers.crit=%s" % pers_tita.get("crit"))
    aura20 = [a for a in fx4.get("auras") or []
              if int(a.get("order")) == 0 and
              abs(float(a.get("crit") or 0) - 20.0) < 1e-6]
    check("G4 ティータ aura.crit == 20", len(aura20) == 1,
          "auras=%s" % [(a.get("order"), a.get("crit"))
                        for a in fx4.get("auras") or []])
    tita_crit = float(B._fx_party_at(conn4, 0).get("crit") or 0)
    # 阵容 = 1606 + 1806 + 1106 + 6606：サポートショット 20 + 月光の凶刃 8
    #（キリカ 3206 在替补，次の一手 15 不计）。
    check("G4 ティータ自身也只吃一次 +20（不算自己 aura 两次）",
          abs(tita_crit - 28.0) < 1e-6, "tita_crit=%s" % tita_crit)

    print()
    if FAILED:
        print("FAILED %d 项：" % len(FAILED))
        for x in FAILED:
            print("  -", x)
        sys.exit(1)
    print("ALL OK")


if __name__ == "__main__":
    main()
