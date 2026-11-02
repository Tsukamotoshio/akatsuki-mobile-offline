# -*- coding: utf-8 -*-
"""把 quest 455（行方不明の学芸員）重置为"未接取"（2026-10-20 用户要求）。

必须在服务器停止时运行。

做法：
  * 备份 save_state.json；
  * 删除 quests["455"] → 客户端的任务列表回到设计表，显示可接取；
  * 清掉 455 全链的 fired_interact_triggers 记账（否则重玩时
    145526/145529-534 的推进和 50063/50064/50065/50067/50109
    会被当成"已播/已执行"跳过）；
  * 清 q455_story（若存在）。
奖励已发过的不回收（granted_giftbox_triggers 里的 1000455 保留，
重玩不会再重复发礼盒）。
"""
import datetime
import io
import json
import os
import shutil
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
P = os.path.join(HERE, "save_state.json")
QID = "455"
# 455 全链触发器（design trigger 表 _cQuestId=455 / _aQuestId=455）
DROP_FIRED = {
    145503, 145511, 145526,
    145529, 145530, 145531, 145532, 145533, 145534,
    50063, 50064, 50065, 50067, 50109,
}

with io.open(P, encoding="utf-8") as f:
    st = json.load(f)

qs = st.setdefault("quests", {})
if QID in qs:
    print("delete quests[%s] = %s" % (
        QID, json.dumps(qs[QID], ensure_ascii=False)))
    del qs[QID]
else:
    print("quests[%s] 本来就不存在" % QID)

fired = st.get("fired_interact_triggers") or []
kept, removed = [], []
for x in fired:
    try:
        n = int(x)
    except (TypeError, ValueError):
        kept.append(x)
        continue
    if n in DROP_FIRED:
        if n not in removed:
            removed.append(n)
    else:
        kept.append(x)
st["fired_interact_triggers"] = kept
print("fired 移除:", sorted(removed), "剩余", len(kept))

st.pop("q455_story", None)

ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
bak = P + ".bak_q455_unaccepted_" + ts
shutil.copy2(P, bak)
with io.open(P, "w", encoding="utf-8") as f:
    json.dump(st, f, ensure_ascii=False, indent=1)
print("已备份", bak)
print("已写", P)

with io.open(P, encoding="utf-8") as f:
    chk = json.load(f)
assert QID not in (chk.get("quests") or {})
left = {int(x) for x in (chk.get("fired_interact_triggers") or [])
        if str(x).lstrip("-").isdigit()}
assert not (DROP_FIRED & left)
print("校验 OK：455 已删除，相关 fired 已清空")
