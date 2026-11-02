# -*- coding: utf-8 -*-
"""wa180：角色栏位 1000 + 指名召集「一般推薦」全员直发角色仓库。

T1 登录角色同步包 max/additional → 客户端 MaxNumber=1000
T2 role_shop 页签拆分（一般/衣装強化/指定）与去重
T3 grant_roles_bulk：直接入账、清残留、不动已有、幂等
T4 新入账角色有合法 role 载荷
T5 栏位常量
"""
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import handlers as H  # noqa: E402
import player_data as PD  # noqa: E402


class C:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


# T5：栏位常量
assert H.ROLE_MAX_NUMBER == 1000, H.ROLE_MAX_NUMBER
assert H._ROLE_BASE_MAX + H._ROLE_EXTRA_MAX == 1000
print("T5 OK：角色栏位 %d（%d + %d）"
      % (H.ROLE_MAX_NUMBER, H._ROLE_BASE_MAX, H._ROLE_EXTRA_MAX))

# T1：h_role 257 的 SyncData 载荷
c = C({"roles_owned": [201]})
H.h_role(c, [[257]], [], [], [])
assert len(c.pushes) == 2, c.pushes
assert c.pushes[0][1][0][0] == 513, c.pushes[0]
payload = json.loads(c.pushes[-1][3][0][0])
# 初始 50：max_number = 50 - 800 = -750；additional=800 → MaxNumber=50
assert payload["max_number"] == -750, payload.get("max_number")
assert payload["additional_number"] == 800, payload.get("additional_number")
assert payload["max_number"] + payload["additional_number"] == 50
assert "201" in payload["roles_data"], list(payload["roles_data"])[:5]
print("T1 OK：SyncData max=%s additional=%s → 初始 MaxNumber=%s（上限 %s）"
      % (payload["max_number"], payload["additional_number"],
         payload["max_number"] + payload["additional_number"],
         payload["additional_number"] + 200))

# T2：页签拆分（与客户端 addRoleShopData 同口径）
rows = H._roleshop_data().get("rows") or []
general = H.role_shop_page_roles("general")
avatar = H.role_shop_page_roles("avatar")
special = H.role_shop_page_roles("special")
assert len(general) >= 250 and len(set(general)) == len(general), len(general)
assert len(avatar) >= 150 and len(set(avatar)) == len(avatar), len(avatar)
assert len(special) >= 20 and len(set(special)) == len(special), len(special)
_notify = {int(r.get("role")): int(r.get("notify") or 0) for r in rows}
assert all(_notify[x] & 4 for x in general)
assert all(_notify[x] & 8 for x in avatar)
assert all(not (_notify[x] & 12) for x in special)
print("T2 OK：一般 %d / 衣装強化 %d / 指定 %d（均去重）"
      % (len(general), len(avatar), len(special)))

# T3：批量直发（直接 roles_owned，不走邮件）
st = {
    "roles_owned": [201],
    "deploy": [105, 201],
    "role_lv": {"role-local-105": {"lv": 30, "xp": 1}},
    "orbments": {"role-local-105": {"iids": {"1": 300001}}},
    "equip_lv": {"105": [9, 9]},
    "equip_ovr": {"105": [1, 2]},
    "role_dupes": {"105": ["role-local-105#7"]},
    "role_uid_override": {"999": "role-local-105", "105": "role-local-105"},
    "role_locked": ["role-local-105"],
}
c = C(st)
added = PD.grant_roles_bulk(c, [105, 304, 201])
assert added == [105, 304], added
assert st["roles_owned"] == [201, 105, 304], st["roles_owned"]
assert "role-local-105" not in st["role_lv"]
assert "role-local-105" not in st["orbments"]
assert "105" not in st["equip_lv"] and "105" not in st["equip_ovr"]
assert "105" not in st["role_dupes"]
assert "105" not in st["role_uid_override"]
assert "999" not in st["role_uid_override"]        # 指向该 uid 的旧形态也让位
assert "role-local-105" not in st["role_locked"]
assert 105 not in st["deploy"], st["deploy"]       # 新入账不自动进队
assert PD.grant_roles_bulk(c, [105, 304, 201]) == []   # 幂等
print("T3 OK：新增 [105,304]、已拥有 201 跳过；残留清理 + 幂等")

# T4：新角色载荷
d = PD.role_def(105, c)
assert d and int(d["id"]) == 105, d
assert d["uid"] == "role-local-105", d.get("uid")
assert len(d.get("equipment") or []) == 3, d.get("equipment")
assert int(d.get("level") or 0) >= 1, d.get("level")
print("T4 OK：role 105 载荷合法（uid=%s, lv=%s）"
      % (d["uid"], d["level"]))

# T6：379 只角色的 SyncData 必须分片（单帧 >65535 会被 Titan 拒绝）
st = {"roles_owned": list(H.role_shop_page_roles("general")),
      "deploy": list(H.role_shop_page_roles("general"))[:3]}
c = C(st)
H.h_role(c, [[257]], [], [], [])
# 第一包是片数头，之后每包一片
assert len(c.pushes) >= 3, len(c.pushes)
n_chunks = int(c.pushes[0][3][0][0])
assert n_chunks == len(c.pushes) - 1, (n_chunks, len(c.pushes))
body = []
for i, p in enumerate(c.pushes[1:]):
    seg = p[3][0][0]
    assert len(seg.encode("utf-8")) <= 60000, (i, len(seg.encode("utf-8")))
    body.append(seg)
# 最后一片必须带队伍顺序（非空）
assert c.pushes[-1][3][0][1], c.pushes[-1][3]
payload = json.loads("".join(body))
assert len(payload["roles_data"]) >= 290, len(payload["roles_data"])
# 旧档角色数超过 50 时自动把栏位垫到刚好装下；总和 = 当前容量
_cap = payload["max_number"] + payload["additional_number"]
assert _cap >= len(payload["roles_data"]), (_cap, len(payload["roles_data"]))
assert _cap <= H.ROLE_MAX_NUMBER, (_cap, H.ROLE_MAX_NUMBER)
# 多字节字符不被切断：构造 120KB 含中文的串
s = "角色同步" * 9000
parts = H._utf8_chunks(s)
assert "".join(parts) == s
assert all(len(x.encode("utf-8")) <= 60000 for x in parts)
print("T6 OK：SyncData 分 %d 片（每片 <=60000B），重组 JSON %d 个角色"
      % (n_chunks, len(payload["roles_data"])))

print("ALL OK（wa180）")
