"""时钟。业务日按 JST 06:00 换日（每日 / 每周 / 每月重置都以它为准，见 docs/mobile/04-上游知识台账.md）。"""
from datetime import date, datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))
DAY_START = timedelta(hours=6)


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class FixedClock:
    """固定时间：测试用，以后管理界面"固定今天是哪天"也用它。要传带时区的时间。"""

    def __init__(self, at: datetime):
        self.at = at

    def now(self) -> datetime:
        return self.at


def business_day(at: datetime) -> date:
    return (at.astimezone(JST) - DAY_START).date()
