# -*- coding: utf-8 -*-
"""wa233：抽卡重复角色必须生成独立的複製体（D1-D3）。

用户实报："刚明明抽到了 3、4 个玲，怎么角色仓库只有 1 只"。
根因：h_gacha 对每个 rolled rid 都只调 PD.grant_role，且 uid 固定
写成 role-local-<rid>——第 2 只起 grant_role 返回 False，但回包仍是
同一个 uid，客户端结算能看到多张卡，仓库里只有本体。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import handlers as H     # noqa: E402
import player_data as PD  # noqa: E402
import rewards as RW     # noqa: E402

fails = []


def chk(name, cond, detail=""):
    print("%-4s %-46s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


# D1 新角色抽到 3 只：本体 1 + 複製体 2，uid 全部不同
st = {"roles_owned": [201], "deploy": [], "team_sub": []}
c = FakeConn(st)
uids = H._grant_rolled_roles(c, [2405, 2405, 2405])
chk("D1 three uids", len(uids) == 3 and len(set(uids)) == 3, uids)
chk("D1b base+dupes", 2405 in st["roles_owned"]
    and len(st.get("role_dupes", {}).get("2405") or []) == 2,
    st.get("role_dupes"))
chk("D1c uid format", all("#" in u for u in uids)
    and PD.base_uid_of(c, 2405) == uids[0], uids)

# D2 再抽 2 只：继续追加，不覆盖已有複製体
uids2 = H._grant_rolled_roles(c, [2405, 2405])
chk("D2 append", len(st["role_dupes"]["2405"]) == 4
    and len(set(uids + uids2)) == len(uids + uids2),
    st["role_dupes"]["2405"])
chk("D2b serial", uids2[-1].endswith("#5"), uids2)

# D3 已拥有的老角色（201）抽到：每只都进複製体；roles_payload 含全部实例
uids3 = H._grant_rolled_roles(c, [201, 201])
chk("D3 owned dupes", len(st["role_dupes"].get("201") or []) == 2,
    st["role_dupes"].get("201"))
payload = PD.roles_payload(c)
p_uids = {v.get("uid") for v in payload.values() if int(v.get("id") or 0) == 201}
chk("D3b payload instances", set(uids3) <= p_uids,
    sorted(p_uids)[:5])

# D4 等级按实例独立：练本体不会带着複製体一起升
st4 = {"roles_owned": [201], "deploy": [], "team_sub": []}
c4 = FakeConn(st4)
u4 = H._grant_rolled_roles(c4, [2405, 2405, 2405])
RW.add_role_exp(c4, 2405, 100000, u4[0])      # 本体升到高等级
lv_base = RW.role_level(c4, 2405, u4[0])[0]
lv_d1 = RW.role_level(c4, 2405, u4[1])[0]
lv_d2 = RW.role_level(c4, 2405, u4[2])[0]
chk("D4 level per uid", lv_base > 1 and lv_d1 == 1 and lv_d2 == 1,
    "base Lv%s / dupe Lv%s,%s" % (lv_base, lv_d1, lv_d2))
RW.add_role_exp(c4, 2405, 50000, u4[1])       # 只练第 1 只複製体
lv_d1b = RW.role_level(c4, 2405, u4[1])[0]
lv_d2b = RW.role_level(c4, 2405, u4[2])[0]
chk("D4b dupe independent", lv_d1b > 1 and lv_d2b == 1,
    "dupe1 Lv%s / dupe2 Lv%s" % (lv_d1b, lv_d2b))

# D5 2026-10-27：解雇本体不"晋升"複製体——本体 UID 消失，剩下的
#    複製体各自保留 UID（旧行为会让本体 UID 在解雇记录里反复出现）。
st5 = {"roles_owned": [201], "deploy": [], "team_sub": []}
c5 = FakeConn(st5)
u5 = H._grant_rolled_roles(c5, [2405, 2405, 2405])
idx5 = PD.uid_index(c5)
chk("D5 base not dupe", idx5[u5[0]] == (2405, False), idx5.get(u5[0]))
chk("D5 dupes marked", all(idx5[u][1] for u in u5[1:]),
    [idx5[u] for u in u5[1:]])
ok5 = PD.consume_role_instance(c5, 2405, u5[0])
chk("D5 consume base", ok5 and len(st5["role_dupes"]["2405"]) == 2,
    st5.get("role_dupes"))
chk("D5 base gone marker", "2405" in PD.role_base_gone(c5),
    PD.role_base_gone(c5))
ri5 = [u for _p, u, r in PD.role_instances(c5) if r == 2405]
chk("D5 base row removed", ri5 == u5[1:], ri5)
chk("D5 base_uid fallback", PD.base_uid_of(c5, 2405) == u5[1],
    PD.base_uid_of(c5, 2405))
PD.consume_role_instance(c5, 2405, u5[1])
ri5b = [u for _p, u, r in PD.role_instances(c5) if r == 2405]
chk("D5 one left", ri5b == [u5[2]], ri5b)
PD.consume_role_instance(c5, 2405, u5[2])
chk("D5 all gone", 2405 not in PD.roles_owned(c5)
    and not PD.role_dupes(c5).get("2405")
    and "2405" not in PD.role_base_gone(c5),
    (PD.roles_owned(c5), PD.role_dupes(c5), PD.role_base_gone(c5)))

# D6 本体已删、只剩複製体时觉醒/换装：不能把第一只複製体同时当成
#    新形态本体（否则同一个 uid 出现两次）。
st6 = {"roles_owned": [201], "deploy": [], "team_sub": []}
c6 = FakeConn(st6)
u6 = H._grant_rolled_roles(c6, [2405, 2405, 2405])
PD.consume_role_instance(c6, 2405, u6[0])
RW._transform_role(c6, 2405, 2406)
ri6 = [u for _p, u, r in PD.role_instances(c6) if r == 2406]
chk("D6 transform no dup uid", len(ri6) == 2
    and len(set(ri6)) == 2, ri6)
chk("D6 new base gone", "2406" in PD.role_base_gone(c6),
    PD.role_base_gone(c6))

print()
if fails:
    print("FAIL:", fails)
    sys.exit(1)
print("ALL OK")
