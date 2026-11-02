# -*- coding: utf-8 -*-
"""生成大乱闘（training_event book=2）每关的敌人阵容 → royale_rosters.json。

用户 2026-10-18：**攻略 guide 里每一场战斗都写了阵容，按这里头的阵容分配怪物**。
数据源就是 quest._descOnPending（客户端 QuickBattleData.Description =
DesignQuestRow.DescOnPending）：
    ＢＯＳＳ：サラ
    協力者：ハロウィン・ブルブラン、教官・ミレイユ、…
    ※このバトルは敵先制。
所以敌人 = BOSS 1 只 + 協力者 N 只，顺序按文本（BOSS 先、協力者按列出的顺序）。
原先 build_trigger_mobs.py 只能拿到 training_event._icon 的皮肤头像，做不出
多人阵容；这里补上真正的编成。

角色名 → role_model_info → role 表：
    * 取 _faction=0（可操作角色）且 _modelInfo 匹配的 role 行；
    * 按关卡难度（敌人数量 + _sort）选 role 的等级档：
        tier 0 = _levelGroup 111（rank1）
        tier 1 = _levelGroup 121（rank3）
        tier 2 = _levelGroup 131（rank5）
        tier 3 = _levelGroup 136（rank6）
        tier 4 = _levelGroup 206（rank6 高难档）
      BOSS 比同关協力者高一档（封顶 tier 4），让 BOSS 更耐打；
    * hp/spd/atk 直接取 role 行的 _hp/_spd/_commonAtk。

输出按 mob_group（8011-8068，每关一个）：
    {"8011": {"roster": [{"role":…, "hp":…, "spd":…, "atk":…, "name":…}, …],
              "atk": 8140, "source_te": 3011}}
battle._load_trigger_mobs() 会把它覆盖到 trigger_mobs.json 的同名条目上，
trigger_mob_spec() 的 roster 分支直接使用。

用法：uv run --offline --with UnityPy==1.25.4 python servers/build_royale_rosters.py
"""
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import peek_quest as P  # noqa: E402

OUT = os.path.join(HERE, "royale_rosters.json")

# 攻略文本里的名字 → role_model_info id（2026-10-18 从 model_info 名称反查）
NAME_MODEL = {
    "サラ": 18801,
    "ハロウィン・ブルブラン": 14501,
    "教官・ミレイユ": 12701,
    "リゾート・サーシャ": 13401,
    "エオリア": 6001,
    "シャロン": 18901,
    "マジカル・レン": 14701,
    "お祭り・シャーリィ": 14001,
    "パーティー・ルシオラ": 14201,
    "トヴァル": 19001,
    "キリカ": 3201,
    "ユーシス": 18701,
    "ツァイト": 5101,
    "エリオット": 19201,
}
TIER_LG = [111, 121, 131, 136, 206]


def _text(tid):
    try:
        return P.text_of(int(tid)) or ""
    except Exception:
        return ""


def _parse_lineup(desc):
    """ＨＯＳＳ／協力者 文本 → (boss_name, [collab names])。"""
    boss = ""
    collabs = []
    for ln in (desc or "").splitlines():
        ln = ln.strip()
        if ln.startswith("ＢＯＳＳ：") or ln.startswith("BOSS：") or \
                ln.startswith("ボス："):
            boss = ln.split("：", 1)[1].strip()
        elif ln.startswith("協力者："):
            body = ln.split("：", 1)[1].strip()
            collabs = [x.strip() for x in body.split("、") if x.strip()]
    return boss, collabs


def _role_variant(roles, model_id, level_group):
    """同 model 的 playable role 里选 _levelGroup 最接近目标的一行。"""
    cands = []
    for row in roles.values():
        if int(row.get("_modelInfo") or 0) != int(model_id):
            continue
        if int(row.get("_faction") or 0) != 0:
            continue
        if int(row.get("_rarity") or 0) <= 0:
            continue
        cands.append(row)
    if not cands:
        return None
    exact = [r for r in cands
             if int(r.get("_levelGroup") or 0) == int(level_group)]
    if exact:
        return min(exact, key=lambda r: int(r.get("_id") or 0))
    cands.sort(key=lambda r: (abs(int(r.get("_levelGroup") or 0)
                                  - int(level_group)),
                              -int(r.get("_levelGroup") or 0),
                              int(r.get("_id") or 0)))
    return cands[0]


def _entry(roles, name, level_group):
    model = NAME_MODEL.get(name)
    if not model:
        return None
    row = _role_variant(roles, model, level_group)
    if not row:
        return None
    return {
        "role": int(row.get("_id") or 0),
        "name": name,
        "hp": round(float(row.get("_hp") or 0), 2),
        "spd": round(float(row.get("_spd") or 0), 3),
        "atk": int(row.get("_commonAtk") or 0),
        "level_group": int(row.get("_levelGroup") or 0),
    }


def main():
    _, roles = P.table("role")
    _, quests = P.table("quest")
    with io.open(os.path.join(HERE, "training_events.json"), encoding="utf-8") as f:
        te = json.load(f)

    out = {}
    missing = []
    for tid in sorted((int(k) for k in te), key=int):
        row = te[str(tid)]
        if int(row.get("_book") or 0) != 2 or int(row.get("_type") or 0) != 1:
            continue
        qid = int(row.get("_quest") or 0)
        q = quests.get(qid) or {}
        desc = _text(q.get("_descOnPending"))
        boss, collabs = _parse_lineup(desc)
        if not boss:
            missing.append((tid, "no BOSS", desc))
            continue
        n = 1 + len(collabs)
        tier = 0 if n <= 2 else 1 if n == 3 else 2 if n == 4 else 3
        if int(row.get("_sort") or 0) >= 8:
            tier = 4
        boss_tier = min(tier + 1, 4)
        roster = []
        e = _entry(roles, boss, TIER_LG[boss_tier])
        if e:
            roster.append(e)
        else:
            missing.append((tid, "no role for boss", boss))
        for name in collabs:
            e = _entry(roles, name, TIER_LG[tier])
            if e:
                roster.append(e)
            else:
                missing.append((tid, "no role for collab", name))
        if not roster:
            continue
        trig = int(row.get("_trigger") or 0)
        t = P.table("trigger")[1].get(trig) or {}
        mg = int(t.get("_aBattleMobGroup") or 0)
        if not mg:
            missing.append((tid, "no mob_group", trig))
            continue
        out[str(mg)] = {
            "roster": roster,
            "atk": roster[0]["atk"],
            "source_te": tid,
            "source_quest": qid,
            "lineup": [e["name"] for e in roster],
        }

    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print("写出 %s：%d 关（%d 个 mob_group）" %
          (OUT, len(out), len({k for k in out})))
    for mg in sorted(out, key=int)[:5]:
        print(" ", mg, out[mg]["lineup"])
    if missing:
        print("!! 缺数据：")
        for m in missing:
            print("   ", m)
    return 0


if __name__ == "__main__":
    sys.exit(main())
