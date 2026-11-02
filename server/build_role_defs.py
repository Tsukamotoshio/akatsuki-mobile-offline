"""导出 role / orbment / craft_learning 三张表（剪成游戏服可用的紧凑 JSON）。

游戏服没有 UnityPy，所以预导出。抽卡抽到任意角色后，服务器要能构造
它的 role sync 载荷（player_data.role_def 的兜底路径）。

输出 role_defs.json：
    roles     : {id: {"orbment":.., "weapon":.., "armor":.., "craftGroup":.., "rarity":..}}
    orbments  : {id: [主石英, slot1..6]}   （_defaultMasterQuartz + _slotDefaultQuartzs 原值）
    crafts    : {craftGroup: [skill id...]}（craft_learning 按 _group 全量）

⚠️ 槽号是 1 基（客户端 DesignOrbmentRow.ParseSlots: key = i+1）。
   `_slotDefaultQuartzs[0]` 是**槽1**的默认普通石英，不是主石英；
   主石英来自 `_defaultMasterQuartz`（本服只有 orbment 1001 = 91001）。
   旧版导出的 [0] 被 player_data 当成主石英 → 把普通石英塞进 quartz[0]，
   客户端 RoleData.HasMasterQuartz 误判为 true（用户"原本有核心回路"）。


用法: uv run --with UnityPy python servers/build_role_defs.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESIGN = os.path.join(ROOT, "webroot", "design")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "role_defs.json")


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


def main():
    roles = {}
    for row in find_rows("role") or []:
        rid = int(row.get("_id") or 0)
        if not rid:
            continue
        roles[str(rid)] = {
            "orbment": int(row.get("_orbment") or 0),
            "weapon": int(row.get("_weapon") or 0),
            "armor": int(row.get("_armor") or 0),
            "craftGroup": int(row.get("_craftGroup") or 0),
            "rarity": int(row.get("_rarity") or 0),
        }
    orbments = {}
    for row in find_rows("orbment") or []:
        oid = int(row.get("_id") or 0)
        if oid:
            # [0] = _defaultMasterQuartz；[1..6] = 槽1..6 的默认普通石英
            master = int(row.get("_defaultMasterQuartz") or 0)
            slots = [int(x) for x in (row.get("_slotDefaultQuartzs") or [])]
            orbments[str(oid)] = [master] + (slots + [0] * 6)[:6]
    crafts = {}
    for row in find_rows("craft_learning") or []:
        g = int(row.get("_group") or 0)
        sk = int(row.get("_skill") or 0)
        if g and sk:
            crafts.setdefault(str(g), []).append(sk)
    for g in crafts:
        crafts[g] = sorted(set(crafts[g]))
    data = {"roles": roles, "orbments": orbments, "crafts": crafts}
    with open(OUT, "w", encoding="utf-8") as fp:
        json.dump(data, fp, ensure_ascii=False, separators=(",", ":"))
    print("roles=%d orbments=%d craftGroups=%d -> %s (%.1f KB)"
          % (len(roles), len(orbments), len(crafts), OUT,
             os.path.getsize(OUT) / 1024.0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
