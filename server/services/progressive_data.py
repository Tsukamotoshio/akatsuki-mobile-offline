"""进度数据（手游独有，PlayerProgressiveData）：同一件东西第几次买、按次数涨价。纯函数，改的是存档字典 s。

表 progressive_data：_sequence 是逗号分隔的价格，第 n 次（从 0 起）取第 n 个。
  - 最后一个是 -1：用完以后一直用倒数第二个（客户端 CheckMaxId 把 _maxId 设成它的下标，GetSequenceData 超过 _maxId 就取 _maxId）；
  - 没有 -1：用完就没有价格（GetSequenceData 回 -1），买不了。
_resetMode / _resetParam 是次数的重置周期：现在用到的行（无限之塔 1、限定塔 11，cron action 4 的 _intargs[3]）都是 0（不重置）；
1、2 两种只有行 2、3 用，还没有玩法用到，不做。
存档键 progressive {设计号: {"count": 买过几次, "last_update": 最后一次的时间戳}}。
客户端（反汇编 PlayerProgressiveData、ProgressiveData 的 JsonProperty）：
  - 同步 Sync 1 → 99：strs[0] = {设计号: ProgressiveData}；
  - 更新 Update 2 [设计号] → 98：strs[0] = 这一个 ProgressiveData；
  - ProgressiveData 的 JSON：{"id", "count", "last_update"}。
"""
import json

KEY = "progressive"


def sequence(design, pid):
    row = design.row("progressive_data", pid) or {}
    return [int(v) for v in str(row.get("_sequence") or "").split(",") if v.strip()]


def price(design, pid, times):
    """第 times 次（从 0 起）的单价；没有价格（行不存在、序列用完）返回 -1。"""
    seq = sequence(design, pid)
    if seq and seq[-1] == -1:
        seq = seq[:-1]
        return seq[min(times, len(seq) - 1)] if seq else -1
    return seq[times] if 0 <= times < len(seq) else -1


def count(s, pid):
    return int(((s.get(KEY) or {}).get(str(pid)) or {}).get("count") or 0)


def bump(s, pid, now_ts):
    """记一次购买。"""
    book = s.setdefault(KEY, {})
    book[str(pid)] = {"count": count(s, pid) + 1, "last_update": int(now_ts)}


def entry(s, pid):
    e = (s.get(KEY) or {}).get(str(pid)) or {}
    return {"id": int(pid), "count": int(e.get("count") or 0), "last_update": int(e.get("last_update") or 0)}


def entry_json(s, pid):
    return json.dumps(entry(s, pid), separators=(",", ":"))


def sync_json(s):
    return json.dumps({k: entry(s, int(k)) for k in sorted(s.get(KEY) or {}, key=int)}, separators=(",", ":"))
