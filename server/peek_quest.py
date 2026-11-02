"""任务链 + 触发器解码。

为什么需要：
    城镇那五张菜单卡（协会/队列/所持物/飞行船）**不是按钮坏了，是主线没到所以没解锁**。
    客户端判定"下一个主线能不能接"是 QuestUtil.GetStatus：

        if (designQuestRow.HasTriggerOnQualify()
            && !TriggerUtil.CheckAllConditions(designQuestRow.TriggerOnQualify))
            return QuestStatus.Unstartable;
        return QuestStatus.Startable;

    而 trigger 表里既有条件也有动作：
        条件 `_cFunctionActiveEnabled` / `_cFunctionActive`   —— 功能是否已解锁
        条件 `_cQuestEnabled` / `_cQuestId` / `_cQuestStatus` —— 某任务是否达成某状态
        动作 `_aQuestEnabled` / `_aQuestId` / `_aQuestAtype`  —— 开始/完成某个任务
        动作 `_aFunctionActive...`                            —— 解锁功能
    所以"主线进不去"要顺着 reward 触发器往下捋。

用法：
    uv run --with UnityPy python peek_quest.py                 # 主线链 + 101 的 reward
    uv run --with UnityPy python peek_quest.py 101 102 103     # 看指定任务的 qualify/reward
    uv run --with UnityPy python peek_quest.py --trigger 12345 # 解一个触发器
"""
import os
import sys
import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESIGN = os.path.join(ROOT, "webroot", "design")

_CACHE = {}


def table(name):
    if name in _CACHE:
        return _CACHE[name]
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
                if (d.get("m_Name") or "").lower() == name:
                    rows = d.get("_rows") or []
                    if rows:
                        _CACHE[name] = (f, {row["_id"]: row for row in rows})
                        return _CACHE[name]
    _CACHE[name] = (None, {})
    return _CACHE[name]


def text_of(tid):
    _, texts = table("text")
    row = texts.get(tid)
    if not row:
        return None
    return row.get("_text") or row.get("_name")


def decode_trigger(tid):
    """把一行 trigger 翻成人话：先列生效的条件，再列生效的动作。

    字段命名规则（见 Game.Design 里 trigger 表的 schema）：
        `_c<组><字段>`   条件；`_c<组>Enabled` 是这一组的开关
        `_a<组><字段>`   动作；`_a<组>Enabled` 同理
    组名从所有 `*Enabled` 字段反推（取最长前缀匹配），这样不用硬编码组名表。
    """
    _, trig = table("trigger")
    t = trig.get(tid)
    if not t:
        return [f"  (trigger {tid} 不存在)"]

    groups = {"c": [], "a": []}
    for k in t:
        if k.startswith("_c") and k.endswith("Enabled"):
            groups["c"].append(k[2:-len("Enabled")])
        elif k.startswith("_a") and k.endswith("Enabled"):
            groups["a"].append(k[2:-len("Enabled")])
    for v in groups.values():
        v.sort(key=len, reverse=True)

    out = [f"trigger {tid}:"]
    for owner, label in (("c", "条件"), ("a", "动作")):
        prefix = "_" + owner
        pairs = []
        for k, v in t.items():
            if not k.startswith(prefix) or k.endswith("Enabled"):
                continue
            rest = k[2:]
            grp = next((g for g in groups[owner] if rest.startswith(g)), None)
            if grp is None:
                continue
            if not t.get(f"{prefix}{grp}Enabled"):
                continue          # 这一组没开，字段是脏数据
            if v in (0, None, "", False):
                continue
            pairs.append((k, v))
        if pairs:
            out.append(f"  [{label}]")
            for k, v in pairs:
                out.append(f"    {k} = {v!r}")
    if len(out) == 1:
        out.append("  (没有任何生效的条件/动作)")
    return out


def show_quest(qid):
    _, quests = table("quest")
    q = quests.get(qid)
    if not q:
        print(f"任务 {qid} 不存在")
        return
    print(f"[{qid}] {text_of(q.get('_name'))!r}  type={q.get('_type')} "
          f"steps={q.get('_stepCount')} client={q.get('_client')} "
          f"levels={q.get('_levelManual')}")
    for label, key in (("接取条件 trigger_on_qualify", "_triggerOnQualify"),
                       ("完成动作 trigger_on_reward", "_triggerOnReward")):
        tid = q.get(key)
        print(f"  {label}: {tid}")
        if tid:
            for line in decode_trigger(tid):
                print("  " + line)
    print()


def main(argv):
    if argv and argv[0] == "--trigger":
        for line in decode_trigger(int(argv[1])):
            print(line)
        return 0

    if argv:
        for a in argv:
            show_quest(int(a))
        return 0

    _, quests = table("quest")
    main_ids = sorted(q["_id"] for q in quests.values() if q.get("_type") == 1)
    print(f"主线任务 {len(main_ids)} 条: {main_ids[:20]} ...")
    print()
    for qid in main_ids[:3]:
        show_quest(qid)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
