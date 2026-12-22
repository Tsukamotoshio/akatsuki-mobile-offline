"""APボーナス（PlayerLimitedReward，AP 补充面板上的「APボーナス受取」）。纯函数。

limited_reward 表：每行一个时段（12:00–14:00、18:00–20:00，日本时间，文本 200005432 起）和给的 AP。每个时段每天领一次（客户端 LimitedRewardUtil.IsRewardReceiveable）。
存档键 limited_reward：{id: 上次领的时间（epoch 秒）}；下发给客户端的是 panel_seconds（客户端拿它和日本时间的时段直接比）。
"""
import json
from datetime import datetime

from .training_event import panel_seconds

KEY = "limited_reward"


def window(row, now):
    """今天这个时段的 (开始, 结束)。now 带时区（日本时间）。"""
    at = lambda text: datetime.strptime(text, "%H%M%S").replace(year=now.year, month=now.month, day=now.day, tzinfo=now.tzinfo)
    return at(row["_startTimeStr"]), at(row["_endTimeStr"])


def receivable(row, taken, now):
    start, end = window(row, now)
    return start <= now <= end and not start.timestamp() <= taken <= end.timestamp()


def sync_json(taken):
    return json.dumps({"received_time": {rid: panel_seconds(ts) for rid, ts in taken.items()}}, separators=(",", ":"))
