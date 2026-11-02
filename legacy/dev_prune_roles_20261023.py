# -*- coding: utf-8 -*-
"""2026-10-23 用户要求：角色仓库只留「素材咪西 + 莉夏 + 当前编队」。

保留条件：
  * 在 save['deploy']（当前编队）
  * 名字含「みっしぃ」（各类素材咪西）
  * 名字含「リーシャ」（莉夏全版本）
其余从 roles_owned 移除；role_dupes 同步裁剪（只保留保留角色的複製体）。
role_lv / orbments / star_plates / avatar 等按 uid 的缓存**不删**（角色以后
重新发放时保留等级/装备数据）。
"""
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SAVE = os.path.join(HERE, "save_state.json")
DRY = "--apply" not in sys.argv


def load(n):
    with io.open(os.path.join(HERE, n), encoding="utf-8") as f:
        return json.load(f)


names = (load("role_names.json").get("roles") or {})


def name_of(rid):
    return (names.get(str(int(rid))) or {}).get("name") or ""


with io.open(SAVE, encoding="utf-8") as f:
    st = json.load(f)

deploy = [int(x) for x in (st.get("deploy") or [])]
owned = [int(x) for x in (st.get("roles_owned") or [])]


def keep(rid):
    if int(rid) in deploy:
        return True
    nm = name_of(rid)
    return ("みっしぃ" in nm) or ("リーシャ" in nm)


keep_set = set(r for r in owned if keep(r))
drop = [r for r in owned if r not in keep_set]
print("deploy:", deploy)
print("owned %d -> keep %d / drop %d"
      % (len(owned), len(keep_set), len(drop)))
print("--- keep ---")
for r in sorted(keep_set):
    print("  KEEP", r, name_of(r))
print("--- drop (first 60) ---")
for r in sorted(drop)[:60]:
    print("  DROP", r, name_of(r))
print("... total drop", len(drop))

dupes = st.get("role_dupes") or {}
dupes2 = {k: v for k, v in dupes.items() if int(k) in keep_set}
print("role_dupes %d -> %d keys" % (len(dupes), len(dupes2)))

if not DRY:
    st["roles_owned"] = sorted(keep_set)
    st["role_dupes"] = dupes2
    with io.open(SAVE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    print("APPLIED")
else:
    print("DRY RUN（加 --apply 才写盘）")
