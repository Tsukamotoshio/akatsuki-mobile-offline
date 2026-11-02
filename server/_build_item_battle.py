# -*- coding: utf-8 -*-
"""一次性：从 design_3 item + design_5 skill 抽"战斗用道具"表 → servers/item_battle.json。

客户端战斗用道具链路（反编译）：
    UIItemMenu.OnClick(ItemStruct)（ItemUIState.OnClick）拿 item.Param1 当技能
    (GetSkillInfo(item.Param1), IsItem=true) → 选目标 → RPCItem.OnSendRPC
    → PlayerBattleServerCmd(106) [intargs=[slotId,itemId]]
    → 服务器须回 203/225/226（RPCType=Item → RPCAttack.OnHandleItem →
    BattleAttackInfoOption.Item → nrm_useitem 动画）。
    所以服务器要知道 item._param1（客户端 GetSkillInfo 用的技能 id，
    **填 0 客户端 GetSkill(0) 直接 NRE 崩**）与该技能效果：
    skill._add1：**508=HP回复 / 510=EP回复 / 512=CP回复 / 538=「戦闘不能」解除**
    （_add1_param=[模式,数值,…]；模式 1=固定值、2=百分比）。
    ⚠️ 2026-10-13 晚⑦ 修正：此前表把 510 当 CP、538 当 EP——**全错**。
    实证：30005「EPチャージⅠ」add1=510 [1,50]；item12「測試增加戰技值」
    add1=512 [1,150]；30007「セラスの薬」add1=538 [1,300,2,0,1,0]。
    538 的"解除"= 给目标挂 **status 设计行 id 538**（其 _case=1057=StatusCase.
    Resurrect，客户端 DamageArgs.IsResurrect → PlayRecover 复活演出）。
    _add2 也捕获（ゼラムパウダー：538 revive + _add2=540 CP+100）。
输出：{ "<itemId>": {"skill": param1, "kind": "hp|hp_pct|ep|cp|revive|other",
                    "value": 数值, "mode": 模式, "params": [...],
                    "kind2": "cp|…"（add2 可选）, "value2": N,
                    "delay": item._delay} }
"""
import collections
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
import UnityPy

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # 仓库根目录


def load_tbl(design, name):
    env = UnityPy.load(os.path.join(BASE, "webroot", "design", design))
    for o in env.objects:
        try:
            if o.type.name != "MonoBehaviour":
                continue
            d = o.read_typetree()
            if (d.get("m_Name") or "") == name:
                return d
        except Exception:
            pass
    return None


items = load_tbl("design_3.unity3d", "item")
skills = load_tbl("design_5.unity3d", "skill")
assert items and skills
sk_by_id = {str(r.get("_id")): r for r in skills["_rows"]}

KIND = {508: "hp", 510: "ep", 512: "cp", 538: "revive", 540: "cp"}
ADD2_KIND = {540: "cp", 512: "cp", 508: "hp", 510: "ep"}
out = {}
kinds = collections.Counter()
for r in items["_rows"]:
    try:
        iid = int(r.get("_id"))
        p1 = int(r.get("_param1") or 0)
    except (TypeError, ValueError):
        continue
    if not iid or p1 <= 0:
        continue
    s = sk_by_id.get(str(p1)) or {}
    if not s:
        continue
    add1 = int(s.get("_add1") or 0)
    params = list(s.get("_add1_param") or [])
    if not add1:
        continue
    val = int(params[1]) if len(params) > 1 else 0
    mode = int(params[0]) if params else 0
    if add1 == 508 and mode == 2:
        kind = "hp_pct"
    else:
        kind = KIND.get(add1, "other")
    rec = {"skill": p1, "kind": kind, "value": val, "mode": mode,
           "params": [int(x) for x in params], "delay": float(r.get("_delay") or 0)}
    a2 = int(s.get("_add2") or 0)
    if a2:
        p2 = list(s.get("_add2_param") or [])
        k2 = ADD2_KIND.get(a2)
        if k2:
            rec["kind2"] = k2
            rec["value2"] = int(p2[1]) if len(p2) > 1 else 0
            rec["params2"] = [int(x) for x in p2]
    kinds[kind] += 1
    out[str(iid)] = rec

p = os.path.join(BASE, "servers", "item_battle.json")
json.dump(out, open(p, "w", encoding="utf-8"), ensure_ascii=False)
print("item_battle.json 写入 %d 行 -> %s" % (len(out), p))
print("kind 分布:", dict(kinds))

_, texts = None, None
sys.path.insert(0, os.path.join(BASE, "servers"))
import peek_quest as P
_, texts = P.table("text")


def T(tid):
    row = texts.get(int(tid)) or {} if tid else {}
    return row.get("_text") or ""


def show(iid):
    r = items["_rows"]
    row = next((x for x in r if int(x.get("_id") or 0) == iid), {})
    print("  %s %-16s -> %s" % (iid, T(row.get("_itemName"))[:16],
                                json.dumps(out.get(str(iid)), ensure_ascii=False)))


for iid in (30002, 30005, 30006, 30007, 30008, 30009, 12):
    show(iid)
# 抽查几个 512（CP）物品
n = 0
for iid, v in sorted(out.items(), key=lambda kv: int(kv[0])):
    if v["kind"] == "cp":
        show(int(iid))
        n += 1
        if n >= 5:
            break
