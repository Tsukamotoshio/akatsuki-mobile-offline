"""建【探索】任务 -> (instance, section, 出击准备触发器) 映射表（v2）。

v1 用"任务名 ↔ section 名"字符串比对，9 个对不上就兜底考试场——被用户点名
"不要再偷懒统一替换为新手考验地图"。v2 改用设计表自己的**编号约定**：

    quest 105xx 的出击准备触发器 = trigger 2000+xx
        （同族证据：quest 105xx 的 _triggerOnBrowse = 203xx、奖励 = 10105xx，
          三条序列全部共享后两位；2001..2021 正好 21 条全对上）
    例：10505 -> trigger 2005 -> _aPanelParams [12, 5031] ジオフロントB区画・中級-1

产物 explore_sections.json：
    { "10505": {"trigger": 2005, "instance": 12, "section": 5031,
                "name": "ジオフロント・Ｂ区画・中級－１", "ap": 15}, ... }
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import peek_quest as P

HERE = os.path.dirname(os.path.abspath(__file__))


def norm(s):
    """全角->半角 + 去空格（『Ｂ』『B』、『・』两边空格等）。"""
    if not s:
        return ""
    out = []
    for ch in s:
        o = ord(ch)
        if 0xFF01 <= o <= 0xFF5E:
            out.append(chr(o - 0xFEE0))
        elif o == 0x3000:
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out).replace(" ", "").replace("・", "").strip()


def main():
    _, Q = P.table("quest")
    _, SI = P.table("dgn_section_info")
    _, TR = P.table("trigger")

    # 准备触发器表：trigger id -> [inst, sec]
    prep = {}
    for k, t in TR.items():
        if t.get("_aPanelName") == "panel_dungeon_prepare":
            p = t.get("_aPanelParams") or []
            if len(p) >= 2 and p[1]:
                prep[int(k)] = (p[0], p[1])

    # 名字兜底表（v1 的匹配，保底用）
    sec_by_name = {}
    for r in SI.values():
        t = P.text_of(r.get("_secNameId"))
        if t:
            sec_by_name.setdefault(norm(t), r["_id"])

    out = {}
    print("qid  | trigger(2000+xx) -> inst/sec 名字")
    for qid in range(10501, 10522):
        q = Q.get(qid)
        if not q:
            continue
        trig = 2000 + (qid - 10500)
        inst_sec = prep.get(trig)
        if not inst_sec:
            # 兜底：按名字找
            name = (P.text_of(q.get("_name")) or "").replace("【探索】", "")
            sec = sec_by_name.get(norm(name))
            if sec:
                for t2, (i2, s2) in prep.items():
                    if s2 == sec:
                        trig, inst_sec = t2, (i2, s2)
                        break
        if not inst_sec:
            out[str(qid)] = {"trigger": None, "instance": None, "section": None,
                             "name": "", "ap": 0}
            print("  %s | 找不到（保持 null）" % qid)
            continue
        inst, sec = inst_sec
        r = SI.get(sec) or {}
        nm = P.text_of(r.get("_secNameId")) or ""
        out[str(qid)] = {"trigger": trig, "instance": inst, "section": sec,
                         "name": nm, "ap": int(r.get("_ap_ticket") or 0)}
        print("  %s | %s [%s, %s] %s (AP %s)" % (qid, trig, inst, sec, nm, r.get("_ap_ticket")))

    dst = os.path.join(HERE, "explore_sections.json")
    with open(dst, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("写出", dst)


if __name__ == "__main__":
    main()
