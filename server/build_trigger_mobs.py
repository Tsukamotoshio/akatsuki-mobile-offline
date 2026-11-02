"""离线生成 trigger_mobs.json：剧情战斗（_aBattleEnable）的 mob_group -> 战斗参数表。

背景：
    trigger 表的战斗动作只有 mob_group + battle_scene 两个参数，没有 role。
    服务器要把它翻译成 StartBattle 的 mob_ids（role 表行），翻译规则：

        mob_group._skin（如 bc003_01）
            -> role_model_info._battleModel 前缀相同的 mid
            -> 用这些 mid 的 role 行，取 **hp 最低的档**（战斗一拳头 60 伤害，
               低档保证可打；序章那场 vs 猟兵用的就是这个）。

    资源校验：一个角色模型要能在战斗里出现，webroot 里必须有
        artchar_{族} / databattleasset_{族}_atk / databattleasset_{族}_ctk /
        nguiatlases_battle_char_{族}
    （族 = 模型名去掉最后的 _NN）。缺一个就是 404 + 演出卡死（实测过）。
    家族不齐就替换：bc003（序章军用魔獣的野外模型，只有 artchar）-> uc003；
    再不行 -> nm001。

    ⚠️ 114/119（skin bc003_01）本来走 bc003->uc003 替换，实机教学战会看到
    **猟兵**（uc003 role 10901）而不是原版的**軍用魔獣**（2026-10-10 对照国服
    首测视频实锤：教学战敌人是 1 只軍用魔獣，LV1/EXP0）。这两组用
    ROLE_OVERRIDE 钉死到 role 100099（mid 100099「軍用魔獣」，nm023_01 战斗
    模型，lv1 hp100/exp0——和视频敌情面板 "EXP 0" 一致）。

    battleKind（= BattleInput.deployment）按客户端 DesignMobGroupRow
    .GetDeploymentCheckValue() 的规则算：_deployment!=0 取它本身；
    否则 _combatState==3 取 1，其它取 0。

输出： servers/trigger_mobs.json
    {"119": {"skin":"bc003_01","sub":true,"role":10201,"hp":181.0,
             "spd":16.8,"atk":8112,"cls":0,"deployment":1,"count":2}, ...}

用法： uv run --with UnityPy python servers/build_trigger_mobs.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import peek_quest as P

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEBROOT = os.path.join(ROOT, "webroot")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "trigger_mobs.json")

# 家族 -> 替身家族（缺战斗资源时用）
SUB_FAMILY = {"bc003": "uc003"}
FALLBACK_FAMILY = "nm001"

# 剧情战斗默认敌人数量（触发器里没有这个信息；2 只是序章后战斗的常见规模）
DEFAULT_COUNT = 2

# 按剧情逐个校正的敌人数量（默认 2 不适用时）。
#   1501：quest104 第 6 步伏击战（60102）——AVG 10011/10012 实机台词：ナハト+
#   クロエ 两个人埋伏"尾行者"一个（「ふたりでかかるぞ」「追い詰めましたよ」），
#   战后对方自报「ロナード・グリフィン、警察だ」——敌人就是 1 个 ロナード
#   （oc003 的 mob 版 role 105001），不是 2 个。
#   1502/1503：quest203 王都地下水路两连战（60201/60202）——AVG 20041/20042
#   全文实锤：两场都是打「ギルバート・スタイン」**一个人**（20041 结尾他喊
#   「改・ギルバートの力を見るがいい！」→ 20042 被揍→抓莉芙当人质→放"翅膀"
#   失败 → 尾 = 60202 第二场），skin sc027_01 就是他的战斗模型。各 1 只。
#   1623：quest259 第 2 步（60255）——AVG 12189：逃跑中的ギルバート被**一头**
#   魔獣『アイツ』追杀（「『アイツ』がどこまでも追いかけてくる」「ま、魔獣！」），
#   玩家打的就是那 1 头魔獣（bm002），不是 2 头。2026-10-16 用户实机反馈修正。
COUNT_OVERRIDE = {1501: 1, 1502: 1, 1503: 1, 1623: 1}

# 剧情专用 role 覆盖（按 mob_group id）。见文件头：114/119 是序章军用魔獣，
# 必须打 role 100099（nm023_01 战斗模型），不能用 uc003（猟兵）。
ROLE_OVERRIDE = {
    114: {"role": 100099, "count": 2},   # 另一场序章战斗
    119: {"role": 100099, "count": 1},   # 教学战：视频里只有 1 只
}

# ★ 序章 ノーマル 30 关的官方编成（用户 2026-10-11 提供的资料表截图照抄，
#   省略 ×N 的按 ×1）。名字 → 皮肤走魔獣図鑑 booktabs 60001-60016 自动解析；
#   皮肤 → role 用该模型下 hp 最低的正档。键 = バトル序号（书0/章0/难度0 的
#   战斗关按 sort 排序 1..30，对应游戏内【序章】バトル（N））。
PROLOGUE_NORMAL = {
    1: [("フラム・ポー", 1), ("ニードル・ポー", 1)],
    2: [("スカイバット", 1), ("グレイブバット", 1)],
    3: [("グレイブバット", 2), ("フラム・ポー", 2)],
    4: [("スカイバット", 2), ("ニードル・ポー", 2)],
    5: [("メガロバット", 1), ("スカイバット", 1), ("グレイブバット", 1),
        ("フラム・ポー", 1), ("ニードル・ポー", 1)],
    6: [("マロン・ポー", 2)],
    7: [("ヤ・カー", 2)],
    8: [("ヤ・カー", 2), ("マロン・ポー", 1)],
    9: [("マロン・ポー", 2), ("ヤ・カー", 3)],
    10: [("スペリオルア・カー", 1), ("マロン・ポー", 2), ("ヤ・カー", 2)],
    11: [("ヴォジャノーイ", 2)],
    12: [("マロン・ポー", 2), ("ヴォジャノーイ", 1)],
    13: [("ヴォジャノーイ", 2), ("マロン・ポー", 2)],
    14: [("スペリオルア・カー", 1), ("ヴォジャノーイ", 2)],
    15: [("フェアリークイン", 1)],
    16: [("マロン・ポー", 1), ("ヴォジャノーイ", 2), ("ヤ・カー", 1)],
    17: [("マロン・ポー", 1), ("ヴォジャノーイ", 2), ("ヤ・カー", 2)],
    18: [("スペリオルア・カー", 2), ("ヴォジャノーイ", 2)],
    19: [("スペリオルア・カー", 2), ("ヴォジャノーイ", 3)],
    20: [("フェアリークイン", 1), ("ヴォジャノーイ", 2)],
    21: [("遊撃士・棍", 2)],
    22: [("遊撃士・棍", 3)],
    23: [("遊撃士・棍", 2), ("遊撃士・銃", 2)],
    24: [("スコット", 1)],
    25: [("スコット", 1), ("遊撃士・棍", 2)],
    26: [("ヴェンツェル", 1)],
    27: [("ヴェンツェル", 1), ("遊撃士・棍", 2)],
    28: [("スコット", 1), ("ヴェンツェル", 1)],
    29: [("遊撃士・棍", 4), ("遊撃士・銃", 2)],
    30: [("スコット", 1), ("ヴェンツェル", 1), ("遊撃士・棍", 2),
         ("遊撃士・銃", 2)],
}


def family_of(model_name):
    """nm006_03 -> nm006；uc003 -> uc003。"""
    return model_name.rsplit("_", 1)[0] if "_" in model_name else model_name


def has_battle_assets(fam):
    need = [
        "art/char/artchar_%s.unity3d" % fam,
        "data/battle_asset/databattleasset_%s_atk.unity3d" % fam,
        "data/battle_asset/databattleasset_%s_ctk.unity3d" % fam,
        "ngui/atlases/nguiatlases_battle_char_%s.unity3d" % fam,
    ]
    return all(os.path.exists(os.path.join(WEBROOT, n)) for n in need)


def main():
    # 1) trigger 表里所有战斗动作的 mob_group
    _, triggers = P.table("trigger")
    groups = set()
    for row in triggers.values():
        if row.get("_aBattleEnable"):
            mg = int(row.get("_aBattleMobGroup") or 0)
            if mg:
                groups.add(mg)
    print("战斗触发器涉及 mob_group: %d 个" % len(groups))

    # 2) 表数据
    _, mg_rows = P.table("mob_group")
    _, mis = P.table("role_model_info")
    _, roles = P.table("role")

    # ★ 战斗训练（quickbattle）每关怪种 + 数量（2026-10-11 用户报"不可能
    #   每场都是两只蝙蝠 / BOSS 不可能也是两只"）：
    #
    #   数据考证结论（不要再翻客户端表了）：**每关的完整敌人编成（怪种×数量）
    #   不在客户端 design 里**。客户端点出战时只发 trainingEventID+trigger
    #   （PanelQuickBattle.SendExecuteReq）；真正的怪单是**原服务器**算好后随
    #   BattleInput(mob_ids/mob_uids/mob_lv) 下发的（该 JSON 的字段见反编译
    #   BattleInput 类），服务器没了 → 那份编成永远拿不到了。已经把能翻的都
    #   翻过，全部排除：
    #     - trigger 行：只有 _aBattleMobGroup/_aBattleScene；
    #     - mob_group 5xxx 行：_skin 全是占位蝙蝠 nm001_05（设计就没填）；
    #     - battle_scene 205/221：只有布局/音乐；quest/trigger 的 _cQuestMob*
    #       击杀条件全 0；training_event 全字段只有 _icon；
    #     - 70xxx/60xxx/71xxx mob_group 行是**副本怪目录**（floor_generating
    #       楼层生成表引用，如 70001 层刷 70001-70003 三只）——与训练无关；
    #     - 关卡星级成就/关卡详情面板也都不含敌人数据。
    #   唯一真实存在的每关数据 = _icon（sprite 表 → 皮肤名，如 1002→nm003_04
    #   / 1006→bm002_01。用户自己也说"看每条训练最前面的头像"）。
    #   → 重建口径：**怪种 = 图标皮肤**（真实数据）；数量：普通关 2 只，
    #   BOSS 系图标（bm*，大型魔獣）1 只（对标序章教学战 1 只軍用魔獣的
    #   官方先例）。用户若从视频/截图发现出入，改 COUNT_OVERRIDE 即可。
    training_skin = {}
    training_boss = set()
    try:
        _, te_rows = P.table("training_event")
        _, spr_rows = P.table("sprite")
        for te in te_rows.values():
            if int(te.get("_type") or 0) != 1:
                continue                       # 只钉战斗关（0=AVG 演出关）
            icon = int(te.get("_icon") or 0)
            spr = (spr_rows.get(icon) or {}).get("_sprite") or ""
            if not spr:
                continue
            trg = int(te.get("_trigger") or 0)
            # 教学关（30003 之类）不是战斗触发器，没有 mob_group，跳过
            mg = int((triggers.get(trg) or {}).get("_aBattleMobGroup") or 0)
            if mg:
                training_skin[mg] = spr
            if spr.startswith("bm"):           # bm* = 大型魔獣 BOSS
                training_boss.add(mg)
        print("训练关皮肤覆盖: %d 个 mob_group（其中 BOSS 关 %d 个）"
              % (len(training_skin), len(training_boss)))
    except Exception as e:
        print("!! 训练关皮肤覆盖构建失败：%s %s" % (type(e).__name__, e))

    # mid -> 家族；家族 -> [role 行]
    mid_fam = {}
    for mid, row in mis.items():
        bm = (row.get("_battleModel") or "").split("/")[0]
        if bm:
            mid_fam[mid] = family_of(bm)
    fam_roles = {}
    for rid, row in roles.items():
        fam = mid_fam.get(row.get("_modelInfo"))
        if fam:
            fam_roles.setdefault(fam, []).append(row)

    def pick_role(fam):
        """该家族 hp 最低的 role。"""
        cands = [r for r in fam_roles.get(fam, [])
                 if float(r.get("_hp") or 0) > 0]
        if not cands:
            return None
        return min(cands, key=lambda r: float(r.get("_hp") or 0))

    out = {}
    n_sub = 0
    n_fail = 0
    for mg in sorted(groups):
        row = mg_rows.get(mg) or {}
        skin = training_skin.get(mg) or row.get("_skin") or ""
        fam = family_of(skin) if skin else ""
        dep = int(row.get("_deployment") or 0)
        cs = int(row.get("_combatState") or 0)
        kind = dep if dep else (1 if cs == 3 else 0)
        ov = ROLE_OVERRIDE.get(mg)
        if ov:
            orow = roles.get(int(ov["role"])) or {}
            out[str(mg)] = {
                "skin": skin,
                "sub": True,
                "role": int(ov["role"]),
                "hp": float(orow.get("_hp") or 100.0),
                "spd": float(orow.get("_spd") or 15.0),
                "atk": int(orow.get("_commonAtk") or 0),
                "cls": int(row.get("_mobClass") or 0),
                "deployment": kind,
                "count": int(ov["count"]),
            }
            n_sub += 1
            print("· mob_group %s (skin=%s) 用剧情覆盖 -> role %s count %s"
                  % (mg, skin, ov["role"], ov["count"]))
            continue
        sub = False
        role = pick_role(fam) if fam and has_battle_assets(fam) else None
        if role is None:
            alt = SUB_FAMILY.get(fam, FALLBACK_FAMILY)
            if not has_battle_assets(alt):
                alt = FALLBACK_FAMILY
            role = pick_role(alt)
            sub = True
        if role is None:
            n_fail += 1
            print("!! mob_group %s (skin=%s) 找不到任何替身 role" % (mg, skin))
            continue
        if sub:
            n_sub += 1
        dep = int(row.get("_deployment") or 0)
        cs = int(row.get("_combatState") or 0)
        kind = dep if dep else (1 if cs == 3 else 0)
        if mg in training_boss:
            cnt = 1                        # 训练 BOSS 关：单只
        else:
            cnt = int(COUNT_OVERRIDE.get(mg, DEFAULT_COUNT))
        out[str(mg)] = {
            "skin": skin,
            "sub": sub,
            "role": int(role["_id"]),
            "hp": float(role.get("_hp") or 100.0),
            "spd": float(role.get("_spd") or 15.0),
            "atk": int(role.get("_commonAtk") or 0),
            "cls": int(row.get("_mobClass") or 0),
            "deployment": kind,
            "count": cnt,
        }

    # ------------------------------------------------------------------
    # ★ 序章 ノーマル 训练关的真实编成（2026-10-11 用户提供官方资料表截图）
    # ------------------------------------------------------------------
    # 用户拿到了官方资料站的两张表（バトル(1)-(30) 每关怪种×数量）——
    # 这是唯一可信的编成源（客户端表里没有、服务器那份随关服消失，见文件头）。
    # 怪名 -> 皮肤：魔獣図鑑 booktabs 60001-60016（_text=名字文本，
    # _param=role_model_info），皮肤 -> role：该皮肤 battleModel 前缀下
    # hp 最低的正档 role（与其余关卡同一套挑法）。
    # 键 = バトル序号：书0/章0/难度0 的战斗关按 _sort 排序的序号（1..30），
    # 与游戏内「【序章】バトル（N）」一一对应（1002←N1 ... 1034←N30）。
    # 省略 ×N 的一律按 ×1。
    try:
        _, bts = P.table("booktabs")
        _, txs = P.table("text")
        book_skin = {}
        for i in range(60001, 60017):      # 60017+ 是重复/差异档，无模型
            r = bts.get(i)
            if not r:
                continue
            nm = (txs.get(int(r.get("_text") or 0)) or {}).get("_text") or ""
            bm = (mis.get(int(r.get("_param") or 0)) or {}).get("_battleModel") or ""
            skin_b = bm.split("/")[0]
            if nm and skin_b and nm not in book_skin:
                book_skin[nm] = skin_b

        def role_of_skin(skin_b):
            mids = {mid for mid, row in mis.items()
                    if (row.get("_battleModel") or "").split("/")[0] == skin_b}
            cands = [r for r in roles.values()
                     if r.get("_modelInfo") in mids and float(r.get("_hp") or 0) > 0]
            if not cands:
                fam2 = family_of(skin_b)
                return pick_role(fam2) if fam2 else None
            return min(cands, key=lambda r: float(r.get("_hp") or 0))

        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "training_events.json"), encoding="utf-8") as f:
            te = json.load(f)
        stages0 = sorted(
            (r for r in te.values()
             if int(r.get("_type") or 0) == 1 and int(r.get("_book") or 0) == 0
             and int(r.get("_chapter") or 0) == 0
             and int(r.get("_difficulty") or 0) == 0),
            key=lambda r: int(r.get("_sort") or 0))
        n_ok = 0
        for idx, st in enumerate(stages0, start=1):
            enemies = PROLOGUE_NORMAL.get(idx)
            if not enemies:
                continue
            trg = int(st.get("_trigger") or 0)
            mg = int((triggers.get(trg) or {}).get("_aBattleMobGroup") or 0)
            if not mg:
                print("!! 序章 バトル%s：trigger %s 无 mob_group" % (idx, trg))
                continue
            roster = []
            for nm, cnt in enemies:
                skin_b = book_skin.get(nm) or ""
                role_b = role_of_skin(skin_b) if skin_b else None
                if role_b is None:
                    print("!! 序章 バトル%s：%s 名字/模型解析失败（skin=%s）"
                          % (idx, nm, skin_b))
                    continue
                for _j in range(int(cnt)):
                    roster.append({
                        "name": nm,
                        "skin": skin_b,
                        "role": int(role_b["_id"]),
                        "hp": float(role_b.get("_hp") or 100.0),
                        "spd": float(role_b.get("_spd") or 15.0),
                        "atk": int(role_b.get("_commonAtk") or 0),
                    })
            if not roster:
                continue
            g_row = mg_rows.get(mg) or {}
            lead = roster[0]
            out.setdefault(str(mg), {}).update({
                "skin": lead["skin"], "sub": False,
                "role": lead["role"], "hp": lead["hp"], "spd": lead["spd"],
                "atk": lead["atk"],
                "cls": int(g_row.get("_mobClass") or 0),
                "deployment": int(g_row.get("_deployment") or 0),
                "count": len(roster),
                "roster": roster,
            })
            n_ok += 1
        print("序章 ノーマル 编成覆盖: %d 关（roster；资料表 30 关）" % n_ok)
        print("  样例 バトル5 mob_group：",
              json.dumps(out.get("5005"), ensure_ascii=False)[:220])
    except Exception as e:
        import traceback
        print("!! 序章编成构建失败：%s %s" % (type(e).__name__, e))
        traceback.print_exc()

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("写出 %s：%d 个 mob_group（替身 %d，失败 %d）"
          % (OUT, len(out), n_sub, n_fail))
    # 抽查序章那只
    print("119 ->", json.dumps(out.get("119"), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
