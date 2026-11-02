# 一次性：把 design_9 的 world_event 表抽进 design_data.json（键 "world_event"）。
# 字段规范化为 district_event 同款（_quest_id/_city_id/_npc_icon/_step_npc_*），
# 供 design.world_event(evid) 在 on_district_marker 里做"故事点"回退查询。
# 背景（2026-10-13 晚）：20513「クロスベル警察学校の依頼(1)」的交付点
# （ホアン/警察学校 = 6004）只存在于 world_event（id 20527），mock 不认表 →
# 点击"没反应"（用户实机）。
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
import UnityPy

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # 仓库根目录

env = UnityPy.load(os.path.join(BASE, "webroot", "design", "design_9.unity3d"))
we = None
for o in env.objects:
    try:
        if o.type.name != "MonoBehaviour":
            continue
        d = o.read_typetree()
        if (d.get("m_Name") or "") == "world_event":
            we = d
    except Exception:
        pass
assert we, "world_event 表未找到"

out = {}
for r in we["_rows"]:
    try:
        rid = int(r.get("_id"))
    except (TypeError, ValueError):
        continue
    out[str(rid)] = {
        "_id": rid,
        "_map_id": int(r.get("_mapID") or 0),
        "_city_id": int(r.get("_storyPoint") or 0),
        "_quest_id": int(r.get("_questID") or 0),
        "_npc_icon": int(r.get("_storyIcon") or 0),
        "_story_name": int(r.get("_storyName") or 0),
        "_step_npc_enabled": int(r.get("_stepNpcEnabled") or 0),
        "_step_npc_closed": int(r.get("_stepNpcClosed") or 0),
        # 2026-10-18：保留原始 _actionTime（1=世界地图到达即触发 AVG /
        # 2=先进城市再触发）——排查世界事件时机用。
        "_action_time": int(r.get("_actionTime") or 0),
    }
print("world_event rows:", len(out))

p = os.path.join(BASE, "servers", "design_data.json")
d = json.load(open(p, encoding="utf-8"))
old = len(d.get("world_event") or {})
d["world_event"] = out
json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False)
print("写入 design_data.json：旧 %d -> 新 %d" % (old, len(out)))
print("抽查 20527:", json.dumps(d["world_event"]["20527"], ensure_ascii=False))
print("抽查 20526（若世界表也有）:", json.dumps(d["world_event"].get("20526"), ensure_ascii=False))
