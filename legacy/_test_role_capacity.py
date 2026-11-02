# -*- coding: utf-8 -*-
"""角色栏位严格上限（2026-11-01 用户裁定：拒绝入库 + text 83 提示）。

覆盖：
  P1 栏位满：grant_role 拒绝（不入 roles_owned），推 design_8 sysmsg 59990
  P2 剧情固定加入（join_team=True）例外：满员也允许入库
  P3 複製体 add_role_dupe 满员返回 []（不生成）
  P4 抽卡满员：GachaErrno.RolesIsOverflow(7)，不扣费/不入库 + sysmsg
  P5 指名召集满员：65535[1] 拒绝，不扣推薦状
  P6 邮件角色附件满员：MailRpcErrno.RoleIsFull(22)，邮件保持未读
  P7 旧档迁移只跑一次：_ensure_role_fit 首次垫高、之后不再扩
"""
import copy
import json
import os
import sys

os.environ["AKATSUKI_NO_AT_BONUS"] = "1"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import handlers as H      # noqa: E402
import items as IT        # noqa: E402
import player_data as PD   # noqa: E402
import quests as Q        # noqa: E402
import rpc_ids as R       # noqa: E402

Q.persist = lambda conn: None

real = json.load(open(os.path.join(HERE, "save_state.json"), encoding="utf-8"))


class C:
    def __init__(self, state):
        self.state = state
        self.pushes = []
        self.addr = "test"

    def push(self, idx, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append({"idx": idx, "u32": uint32, "u64": uint64,
                            "s32": sint32, "str": strings})


def full_state():
    """真实存档副本，把栏位调到刚好装满（slots_left=0）。"""
    st = copy.deepcopy(real)
    c = C(st)
    n = PD.role_instance_count(c)
    st["role_max_extra"] = max(0, n - PD.ROLE_BASE_MAX)
    st["role_fit_migrated"] = 1          # 跳过旧档迁移
    return c


def has_push(c, idx, u32_head):
    return any(p["idx"] == idx and p["u32"] and p["u32"][0] == u32_head
               for p in c.pushes)


def has_sysmsg(c):
    return has_push(c, R.C_TRIGGER, [512]) and any(
        p["idx"] == R.C_TRIGGER and p["u32"] == [[512], [1, 59990]]
        for p in c.pushes)


# ---- P1 满员拒绝入库 -------------------------------------------------------
c = full_state()
assert PD.role_slots_left(c) == 0, PD.role_slots_left(c)
n0 = PD.role_instance_count(c)
ok = PD.grant_role(c, 2505)
assert ok is False, ok
assert 2505 not in PD.roles_owned(c), "满员不应入库"
assert PD.role_instance_count(c) == n0
assert has_sysmsg(c), c.pushes[-5:]
print("P1 OK：栏位满拒绝入库 + 推 sysmsg 59990")

# ---- P2 剧情固定加入例外 ---------------------------------------------------
c2 = full_state()
ok2 = PD.grant_role(c2, 2505, join_team=True)
assert ok2 is True, ok2
assert 2505 in PD.roles_owned(c2)
assert PD.role_instance_count(c2) == n0 + 1, PD.role_instance_count(c2)
print("P2 OK：join_team=True 满员仍允许（剧情固定加入）")

# ---- P3 複製体满员不生成 ---------------------------------------------------
c3 = full_state()
assert PD.add_role_dupe(c3, 201, 3) == [], "满员不应生成複製体"
assert PD.role_instance_count(c3) == PD.role_instance_count(full_state())
print("P3 OK：add_role_dupe 满员返回 []")

# ---- P4 抽卡满员：errno 7 + 不扣费/不入库 + sysmsg --------------------------
c4 = full_state()
c4.state["gacha_draws"] = {}          # 教学盒可抽
bc_before = int((c4.state.get("currencies") or {}).get("1", [0, 0])[0])
n4 = PD.role_instance_count(c4)
H.h_gacha(c4, [[1], [1, 1, 1]], [], [], [[]])
replies = [p for p in c4.pushes if p["idx"] == R.C_GACHA
           and p["u32"] and p["u32"][0] == [2]]
assert replies, c4.pushes
args = replies[0]["u32"][1]
assert args[0] == 0 and args[1] == 7, args       # [0, RolesIsOverflow]
assert has_sysmsg(c4), "应推 sysmsg 59990"
assert PD.role_instance_count(c4) == n4, "满员抽卡不应入账"
bc_after = int((c4.state.get("currencies") or {}).get("1", [0, 0])[0])
assert bc_before == bc_after, (bc_before, bc_after)
print("P4 OK：抽卡满员 RolesIsOverflow(7)，未扣费未入账 + sysmsg")

# ---- P5 指名召集满员 -------------------------------------------------------
c5 = full_state()
rows = H.role_shop_page_roles("general")
assert rows, "role_shop 一般页为空"
rid = int(rows[0])
soul = None
for r in H._roleshop_data().get("rows") or []:
    if int(r.get("role") or 0) == rid and int(r.get("notify") or 0) & 4:
        soul = (int(r.get("item") or 0), int(r.get("need") or 1))
        break
have_before = IT.count(c5, soul[0]) if soul else None
H.h_role_shop(c5, [[272], [rid, 0, 1]], [], [], [])
assert has_push(c5, R.C_ROLE_SHOP, [65535]), c5.pushes
assert not has_push(c5, R.C_ROLE_SHOP, [528]), "满员不应发放角色"
if soul:
    assert IT.count(c5, soul[0]) == have_before, "满员不应扣推薦状"
assert rid not in PD.roles_owned(c5) or rid in real.get("roles_owned", []), rid
print("P5 OK：指名召集满员拒绝（65535），不扣推薦状")

# ---- P6 邮件角色附件满员 ---------------------------------------------------
c6 = full_state()
c6.state["mails"] = [{"uid": "m-full", "read": False,
                      "role": {"2505": 1}, "subject": "test"}]
H.h_mail(c6, [[5]], [[9001]], [], [["m-full"]])
reps = [p for p in c6.pushes if p["idx"] == R.C_MAIL
        and p["u32"] and p["u32"][0] == [6]]
assert reps, c6.pushes
assert reps[0]["u32"][1] == [22], reps[0]["u32"]   # RoleIsFull
assert c6.state["mails"][0]["read"] is False, "满员时邮件应保持未读"
assert 2505 not in PD.roles_owned(c6)
print("P6 OK：邮件 RoleIsFull(22)，邮件保持未读")

# ---- P7 旧档迁移只跑一次 ---------------------------------------------------
c7 = C(copy.deepcopy(real))
c7.state.pop("role_fit_migrated", None)
c7.state["role_max_extra"] = 0
n7 = PD.role_instance_count(c7)
assert n7 > PD.ROLE_BASE_MAX
H._ensure_role_fit(c7)
exp7 = min(PD.ROLE_EXTRA_MAX, ((n7 - PD.ROLE_BASE_MAX + 4) // 5) * 5)
assert int(c7.state.get("role_max_extra")) == exp7, c7.state.get("role_max_extra")
assert int(c7.state.get("role_fit_migrated")) == 1
# 第二次：即使栏位又被调回 0，也不再自动扩
c7.state["role_max_extra"] = 0
H._ensure_role_fit(c7)
assert int(c7.state.get("role_max_extra")) == 0, "迁移后不应再自动扩容"
print("P7 OK：旧档迁移一次（%d 实例 -> 栏位 %d），之后不再自动扩"
      % (n7, PD.ROLE_BASE_MAX + exp7))

print("ALL OK")
