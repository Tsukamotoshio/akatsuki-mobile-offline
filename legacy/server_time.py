# -*- coding: utf-8 -*-
"""服务器时间 / 业务日（JST 06:00 换日）。

在线服的系统时区是 UTC；所有「每日 / 每周 / 每月」重置必须按 **JST 06:00**
（日本时间早上 6 点）切期，而不是按服务器本地时间或 UTC 0 点。

本模块只做纯函数，所有模块共用，避免各写一份 epoch 偏移算错。
"""
import datetime as _dt
import time as _time

JST = _dt.timezone(_dt.timedelta(hours=9))
RESET_HOUR = 6


def jst_now(ts=None):
    """当前（或指定 epoch）的 JST aware datetime。"""
    return _dt.datetime.fromtimestamp(
        _time.time() if ts is None else float(ts), JST)


def business_day(ts=None):
    """业务日（date）：JST 06:00 之前算前一天。"""
    return (jst_now(ts) - _dt.timedelta(hours=RESET_HOUR)).date()


def day_key(ts=None):
    """每日键：YYYYMMDD（JST 06:00 换日）。"""
    return business_day(ts).strftime("%Y%m%d")


def week_key(ts=None):
    """每周键：ISO 周（以 JST 06:00 业务日为准）。"""
    return business_day(ts).strftime("%G-W%V")


def month_key(ts=None):
    """每月键：YYYY-MM（以 JST 06:00 业务日为准）。"""
    return business_day(ts).strftime("%Y-%m")


def weekday(ts=None):
    """业务日星期（0=周一 … 6=周日），JST 06:00 换日。"""
    return business_day(ts).weekday()


def next_reset_seconds(ts=None):
    """距下一个 JST 06:00 的秒数（正数）。"""
    now = jst_now(ts)
    nxt = now.replace(hour=RESET_HOUR, minute=0, second=0, microsecond=0)
    if nxt <= now:
        nxt += _dt.timedelta(days=1)
    return int((nxt - now).total_seconds())
