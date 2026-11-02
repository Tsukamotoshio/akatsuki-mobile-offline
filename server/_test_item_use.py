# -*- coding: utf-8 -*-
"""一次性功能测试（2026-10-13 晚）：战斗中用道具（106 Use → 203/225/226）。

覆盖：
  ① ティアの薬（kind=hp，+300）→ 扣1件、203+225×2+226、diff_hp 正数、
     roles_data_update 绝对值落地、role_hp 账本更新、上限截断；
  ② hp_pct（50%）→ 按上限百分比回复；
  ③ 表外道具 / meta 缺失 → skill 兜底 40001、不炸、仍演出；
  ④ handlers.h_battle 的 106 分发接线；
  ⑤ CP 药（kind=cp）→ cp 账本 + CP_MAX=200 截断、diff_cp 飘字；
  ⑥ EP 药（kind=ep）→ role_ep 账本（MaxEp=设计 80+回路槽）+ 截断、diff_ep；
  ⑦ アーツ施法（103）扣 EP（服务器=EP 账本主人，cost=skill._cost_battle）；
  ⑧ 复活药（kind=revive）→ 死目标复活 + AttackeeInfo.status 挂 538
     （case_params=物品 _add1_param）+ ATB 滞留解除；活目标=普通回复；
     百分比复活 + kind2=cp（ゼラムパウダー型）；
  ⑨ 训练08 挂钩：用复活药 → cum_revive +1 → 9508「戦闘中にセラスの薬を
     使用」授予（3441 模範的メディック 20 回不受影响）。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import achv as A
import battle as B
import handlers as H
import items as IT
import rpc_ids as R


class FakeConn:
    def __init__(self, state=None):
        self.state = dict(state or {})
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))

    def battle_pushes(self):
        return [p for p in self.pushes if p[0] == R.C_BATTLE]


def base_state():
    return {
        "deploy": [201, 302],
        "role_lv": {"role-local-201": {"lv": 1}, "role-local-302": {"lv": 1}},
        "role_hp": [100, 900, 700, 700, 500, 500],
        "player_pos": (3, 3),
        "atb": [[0, 10, 0], [1, 10, 2], [4, 10, 5]],
        "items": {"30002": {"a": 3, "slot": 1, "bp": 2}},
        "item_slot_next": 2,
    }


st201 = A._role_stats()["201"]
MX = int(st201["hp"])          # lv1 血上限（base + hpr×0 = base）

# ---------- ① ティアの薬：cur = MX-100 → +300 截到 MX ----------
c = FakeConn(base_state())
c.state["role_hp"][0] = MX - 100
ok = H.h_battle(c, [[106]], [[0]], [[1, 30002]],
                [['[1]', '[1]', '{"x":3,"y":4}']])
assert ok is None or True
assert IT.count(c, 30002) == 2, "应扣 1 件，剩 2"
bp = c.battle_pushes()
assert [p[1][0][0] for p in bp] == [203, 225, 225, 226], \
    "战斗包应为 203/225/225/226，实际 %s" % [p[1][0][0] for p in bp]
infos = json.loads(bp[2][4][0][0])
info = infos[0]
assert info["skill"] == 40001, "skill 应为 item._param1=40001"
assert info["attackees_info"]["0"]["diff_hp"] == 100, \
    "diff 应为 100（截到上限），实际 %s" % info["attackees_info"]
assert info["roles_data_update"]["role_update"]["0"]["hp"] == MX, \
    "HP 落地应为上限 %d" % MX
assert c.state["role_hp"][0] == MX, "账本应更新"
tl = json.loads(bp[3][4][0][0])
assert "timeline_infos" in tl and "0" in tl["timeline_infos"], "226 应带时间轴"
print("① ティアの薬 OK：+100（截断），扣1件，203/225/226 全到位")

# ---------- ② hp_pct 50% ----------
B._ITEM_BATTLE = {"999": {"skill": 40002, "kind": "hp_pct", "value": 50,
                          "delay": 20}}
c2 = FakeConn(base_state())
c2.state["role_hp"][0] = 40
B.on_player_use(c2, [1, 999], ['[1]', '[1]', '{"x":3,"y":4}'])
bp2 = c2.battle_pushes()
assert len(bp2) == 4
info2 = json.loads(bp2[2][4][0][0])[0]
heal2 = MX * 50 // 100
expect2 = min(40 + heal2, max(MX, 40))
assert info2["skill"] == 40002
assert info2["attackees_info"]["0"]["diff_hp"] == expect2 - 40, \
    "50%% 回复应为 %d，实际 %s" % (expect2 - 40, info2["attackees_info"])
assert c2.state["role_hp"][0] == expect2
print("② hp_pct OK：+%d（50%% 上限截断，%d -> %d）" % (expect2 - 40, 40, expect2))

# ---------- ③ 表外道具（meta 缺失）→ skill 兜底 40001、不炸 ----------
B._ITEM_BATTLE = {}
c3 = FakeConn(base_state())
c3.state["items"] = {"30003": {"a": 1, "slot": 2, "bp": 2}}
B.on_player_use(c3, [2, 30003], ['[1]', '[1]', '{"x":3,"y":4}'])
bp3 = c3.battle_pushes()
assert len(bp3) == 4, "即使没效果也要把动画走完（否则客户端卡等）"
info3 = json.loads(bp3[2][4][0][0])[0]
assert info3["skill"] == 40001, "skill 兜底应为 40001"
assert info3["attackees_info"]["0"]["diff_hp"] == 0
assert IT.count(c3, 30003) == 0, "表外道具也应被消耗"
print("③ 表外道具 OK：兜底 40001，演出照发，扣件成功")

# ---------- ④ 多目标（全体药）：两个目标各自算 ----------
B._ITEM_BATTLE = None      # 恢复真实表加载
st302 = A._role_stats()["302"]
mx302 = int(st302["hp"])
c4 = FakeConn(base_state())
cur0 = max(1, MX - 200)          # 距上限 200 → +300 截成 200
cur1 = max(1, mx302 - 200)       # 同上
c4.state["role_hp"][0] = cur0
c4.state["role_hp"][1] = cur1
c4.state["items"] = {"30002": {"a": 1, "slot": 1, "bp": 2}}
B.on_player_use(c4, [1, 30002], ['[1]', '[1, 2]', '{"x":3,"y":4}'])
info4 = json.loads(c4.battle_pushes()[2][4][0][0])[0]
ai = info4["attackees_info"]
assert ai["0"]["diff_hp"] == MX - cur0, "0 号位应截到上限"
assert ai["1"]["diff_hp"] == mx302 - cur1, "1 号位应截到上限"
assert info4["total_damage"] == (MX - cur0) + (mx302 - cur1)
assert c4.state["role_hp"][0] == MX and c4.state["role_hp"][1] == mx302
print("④ 多目标 OK：%s" % {k: v["diff_hp"] for k, v in ai.items()})

# ---------- ⑤ CP 药（kind=cp）：cp 账本 + CP_MAX 截断 ----------
B._ITEM_BATTLE = {"998": {"skill": 40003, "kind": "cp", "value": 80, "delay": 20}}
c5 = FakeConn(base_state())
c5.state["cp"] = {0: 150, 1: 40}      # 0 号近上限（200），1 号低
c5.state["items"] = {"30098": {"a": 1, "slot": 1, "bp": 2}}
B.on_player_use(c5, [1, 998], ['[1]', '[1, 2]', '{"x":3,"y":4}'])
info5 = json.loads(c5.battle_pushes()[2][4][0][0])[0]
ru5 = info5["roles_data_update"]["role_update"]
assert ru5["0"]["cp"] == B.CP_MAX, "0 号 150+80 应截到 %d，实际 %s" % (B.CP_MAX, ru5)
assert ru5["1"]["cp"] == 120, "1 号 40+80=120，实际 %s" % ru5
# 晚⑥：CP 飘字改走 diff_cp/show_cp_diff（不再借 diff_hp）
assert info5["attackees_info"]["0"]["diff_cp"] == B.CP_MAX - 150
assert info5["attackees_info"]["1"]["diff_cp"] == 80
assert "diff_hp" not in info5["attackees_info"]["0"], "CP 药不应借 HP 飘字"
assert c5.state["cp"][0] == B.CP_MAX and c5.state["cp"][1] == 120
B._ITEM_BATTLE = None      # 恢复真实表加载
print("⑤ CP 药 OK：0 号 150→%d（截断），1 号 40→120（diff_cp）" % B.CP_MAX)

# ---------- ⑥ EP 药（kind=ep）：role_ep 账本 + MaxEp 截断 ----------
B._ITEM_BATTLE = {"997": {"skill": 40004, "kind": "ep", "value": 60, "delay": 20}}
c6 = FakeConn(base_state())
mx0 = B._max_ep(c6, 0)                 # 201：设计 80 + 回路槽 EP
assert mx0 >= 80, "MaxEp 应 >= 设计 base（80），实际 %s" % mx0
c6.state["role_ep"] = {0: max(0, mx0 - 200), 1: 30}
c6.state["items"] = {"30097": {"a": 1, "slot": 1, "bp": 2}}
B.on_player_use(c6, [1, 997], ['[1]', '[1, 2]', '{"x":3,"y":4}'])
info6 = json.loads(c6.battle_pushes()[2][4][0][0])[0]
ru6 = info6["roles_data_update"]["role_update"]
exp0 = min(mx0, max(0, mx0 - 200) + 60)
assert ru6["0"]["ep"] == exp0, "0 号应 %d，实际 %s" % (exp0, ru6)
assert ru6["1"]["ep"] == 90, "1 号 30+60=90，实际 %s" % ru6
assert info6["attackees_info"]["0"]["diff_ep"] == 60
assert info6["attackees_info"]["1"]["diff_ep"] == 60
assert "diff_hp" not in info6["attackees_info"]["0"]
assert c6.state["role_ep"][0] == exp0 and c6.state["role_ep"][1] == 90
# 上限截断：满 EP 再吃不加
c6b = FakeConn(base_state())
c6b.state["role_ep"] = {0: mx0}
c6b.state["items"] = {"30097": {"a": 1, "slot": 1, "bp": 2}}
B.on_player_use(c6b, [1, 997], ['[1]', '[1]', '{"x":3,"y":4}'])
ru6b = json.loads(c6b.battle_pushes()[2][4][0][0])[0]
assert ru6b["roles_data_update"]["role_update"]["0"]["ep"] == mx0
B._ITEM_BATTLE = None      # 恢复真实表加载
print("⑥ EP 药 OK：账本 %s→%s（截断），满 EP 不溢出（diff_ep）" % (mx0 - 200, exp0))

# ---------- ⑦ アーツ两段式（③⁶¹）：103=吟唱开始（扣 EP）→ 101=发动（伤害） ----------
cost7 = int((B._ep_data()[1].get("180") or {}).get("cost") or 0)   # ファイアボルト
assert cost7 > 0, "skill 180 应在 skill_cost.json 里（cost>0）"
c7 = FakeConn(base_state())
ep0 = B._ep_get(c7, 0)
assert ep0 == B._max_ep(c7, 0), "首次访问应种下 MaxEp"
ok7 = B.on_player_spell(c7, [1, 180], ['{"x":7,"y":5}'])
assert ok7
assert c7.state["role_ep"][0] == ep0 - cost7, "吟唱开始即扣 EP（账本）"
pend7 = B._spelling_get(c7, 0)
assert pend7 and int(pend7["skill"]) == 180, ("应记下待发动アーツ", pend7)
bp7 = c7.battle_pushes()
assert any(p[1][0][0] == B.C2_SPELL for p in bp7), "103 应推 205 吟唱开始"
# 发动：时间轴轮到施法者 → 客户端 ArtCastState 自动发 101（skill=同一アーツ）
n7 = len(c7.pushes)
tgt7 = B.enemy_orders(c7)[0]
strs7 = [json.dumps([1]), json.dumps([tgt7 + 1]),
         json.dumps(180), json.dumps({"x": 7, "y": 5})]
assert B.on_player_attack(c7, strs7, is_spell=True)
assert not B._spelling_get(c7, 0), "发动后待发动记录应清掉"
found7 = None
for p in c7.battle_pushes():
    for row in (p[4] or []):
        for frag in row:
            if frag and "roles_data_update" in frag:
                try:
                    infos = json.loads(frag)
                except ValueError:
                    continue
                if isinstance(infos, list) and infos and "roles_data_update" in infos[0]:
                    found7 = infos[0]
assert found7, "发动那一手应带 roles_data_update"
assert found7["roles_data_update"]["role_update"]["0"]["ep"] == ep0 - cost7, \
    "发动时 ep 应为账本现值 %d" % (ep0 - cost7)
assert c7.state["role_ep"][0] == ep0 - cost7
print("⑦ アーツ两段式 OK：103 扣 EP %d→%d，101 发动清账" % (ep0, ep0 - cost7))

# ---------- ⑧ 复活药（kind=revive）：死目标复活 + status 538 载荷 ----------
B._ITEM_BATTLE = {"30096": {"skill": 40006, "kind": "revive", "value": 300,
                            "mode": 1, "params": [1, 300, 2, 0, 1, 0],
                            "delay": 20}}
c8 = FakeConn(base_state())
c8.state["role_hp"][0] = 0                                # 0 号（201）倒地
c8.state["atb"] = [[0, 10, 9000000], [1, 10, 2], [4, 10, 5]]   # 已滞留
c8.state["items"] = {"30096": {"a": 1, "slot": 1, "bp": 2}}
ok8 = B.on_player_use(c8, [1, 30096], ['[2]', '[1]', '{"x":3,"y":4}'])
assert ok8
need8 = min(300, MX)          # 300 固定值截到设计上限（201=MX）
info8 = json.loads(c8.battle_pushes()[2][4][0][0])[0]
ai8 = info8["attackees_info"]["0"]
assert ai8["show_hp_diff"] is True and ai8["diff_hp"] == need8, \
    "复活血量应为 %d（300 截上限），实际 %s" % (need8, ai8)
st8 = ai8.get("status") or []
assert len(st8) == 1 and st8[0]["status_change"] == 1, "应带 Add 的 status"
assert st8[0]["status"]["id"] == 538, "status 行应为 538（_case=1057 Resurrect）"
assert st8[0]["status"]["case_params"] == [1, 300, 2, 0, 1, 0], \
    "case_params 应为物品 _add1_param 原值"
assert st8[0]["status"]["tick_counter"] == -1 and st8[0]["status"]["event_counter"] == -1
assert info8["roles_data_update"]["role_update"]["0"]["hp"] == need8
assert c8.state["role_hp"][0] == need8, "账本应记为复活血量"
u0 = [u for u in c8.state["atb"] if u[0] == 0][0]
assert u0[2] < 9000000, "复活后应解除 ATB 滞留（delay 重置），实际 %s" % u0
# ⑨ 训练08 挂钩（放在同一场景验证）：
acc8 = c8.state.get("achievements") or {}
assert "9508" in acc8, "用复活药应授予 9508「08 戦闘中にセラスの薬を使用」"
assert "3441" not in acc8, "3441（20 回）不应被 1 次使用蹭掉"
assert int((c8.state.get("achv_cum") or {}).get("cum_revive") or 0) == 1
assert int((c8.state.get("achv_cum") or {}).get("cum_medic") or 0) == 1
print("⑧ 复活药 OK：hp 0→%d（300 截上限），status[538] 载荷，ATB 解滞留" % need8)
print("⑨ 训练08 挂钩 OK：cum_revive=1 → 9508 授予（3441 需 20 回不受影响）")

# ---------- ⑧b 百分比复活 + kind2=cp（ゼラムパウダー型 538+540） ----------
B._ITEM_BATTLE = {"30095": {"skill": 40009, "kind": "revive", "value": 50,
                            "mode": 2, "params": [2, 50, 2, 0, 1, 0],
                            "kind2": "cp", "value2": 100, "delay": 20}}
c8b = FakeConn(base_state())
c8b.state["role_hp"][1] = 0                                # 1 号（302）倒地
c8b.state["cp"] = {1: 20}
c8b.state["items"] = {"30095": {"a": 1, "slot": 1, "bp": 2}}
B.on_player_use(c8b, [1, 30095], ['[1]', '[2]', '{"x":3,"y":4}'])
info8b = json.loads(c8b.battle_pushes()[2][4][0][0])[0]
mx302b = int(A._role_stats()["302"]["hp"])
half = mx302b * 50 // 100
ai8b = info8b["attackees_info"]["1"]
assert ai8b["diff_hp"] == half, "50%% 复活应回 %d，实际 %s" % (half, ai8b)
assert ai8b["status"][0]["status"]["case_params"] == [2, 50, 2, 0, 1, 0]
ru8b = info8b["roles_data_update"]["role_update"]["1"]
assert ru8b["hp"] == half, "复活血量应为上限的 50%"
assert ru8b["cp"] == 120, "ゼラムパウダー应附加 CP 20→120，实际 %s" % ru8b
assert ai8b["diff_cp"] == 100, "CP 飘字应同时发（revive 不跳过 HP 载荷）"
assert c8b.state["cp"][1] == 120
print("⑧b 百分比复活+CP OK：%d→%d（50%%），CP 20→120" % (0, half))

# ---------- ⑧c 活目标吃复活药 → 当普通回复，无 status ----------
B._ITEM_BATTLE = {"30094": {"skill": 40006, "kind": "revive", "value": 300,
                            "mode": 1, "params": [1, 300, 2, 0, 1, 0],
                            "delay": 20}}
c8c = FakeConn(base_state())
c8c.state["role_hp"][0] = 50
c8c.state["items"] = {"30094": {"a": 1, "slot": 1, "bp": 2}}
B.on_player_use(c8c, [1, 30094], ['[2]', '[1]', '{"x":3,"y":4}'])
ai8c = json.loads(c8c.battle_pushes()[2][4][0][0])[0]["attackees_info"]["0"]
exp8c = min(50 + 300, max(MX, 50))
assert "status" not in ai8c, "活目标不该带复活 status"
assert ai8c["diff_hp"] == exp8c - 50 and c8c.state["role_hp"][0] == exp8c
B._ITEM_BATTLE = None      # 恢复真实表加载
print("⑧c 活目标 OK：50→%d（普通回复，无 status）" % exp8c)

print("ALL OK")
