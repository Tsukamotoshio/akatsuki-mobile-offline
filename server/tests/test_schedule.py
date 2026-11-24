"""排期服务：cron 表的星期轮换、按日期的塔、配置文件。用手写的小表，不读游戏数据。"""
import json
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services import schedule                               # noqa: E402


def row(rid, action, ints, wday="", ymd=("", "", "")):
    return {"_id": rid, "_action": action, "_intargs": ints + [0] * (4 - len(ints)), "_wday": wday,
            "_year": ymd[0], "_month": ymd[1], "_day": ymd[2]}


class Design:
    """和原版 cron 表同样形状的几行：常开的主塔、过期的活动塔、按星期的烈巌之塔，一个按星期的秘境，每周重置。"""
    rows = [
        row(101, 1, [0], "5"),
        row(201, 3, [101, 24], "1,2,3,4,5,6,7"),
        row(1001, 3, [1001, 17], ymd=("2019", "10", "24")),
        row(1002, 3, [1001, 24], ymd=("2019", "10", "25")),
        row(1057, 3, [1003, 24], "1,2,5"),
        row(5001, 4, [0], ymd=("2019", "12", "19")),
        row(5002, 5, [0], ymd=("2030", "12", "31")),
        row(5003, 4, [1], ymd=("2020", "5", "14")),
        row(5004, 5, [1], ymd=("2020", "6", "4")),
        row(5005, 4, [2], "1,2,5"),
        row(5006, 5, [2], "2,3,6"),
    ]

    def table(self, name):
        assert name == "cron"
        return {r["_id"]: r for r in self.rows}


SUN, MON, TUE, WED, THU = (date(2026, 11, d) for d in (8, 9, 10, 11, 12))


def test_weekday_numbering_starts_at_sunday():
    assert [schedule.weekday(d) for d in (SUN, MON, THU, date(2026, 11, 14))] == [1, 2, 5, 7]


def test_towers_follow_the_cron_table():
    d = Design()
    assert schedule.open_towers(d, SUN) == [0, 2] and schedule.open_towers(d, MON) == [0, 2]
    assert schedule.open_towers(d, TUE) == [0] and schedule.open_towers(d, THU) == [0, 2]
    assert schedule.open_towers(d, date(2020, 5, 16)) == [0, 1] and schedule.open_towers(d, date(2020, 6, 4)) == [0, 2]
    assert schedule.open_towers(d, date(2019, 12, 18)) == []       # 主塔开放之前（周三）


def test_is_active_uses_cron_for_rotations_and_config_for_the_rest(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule, "CONFIG_PATH", str(tmp_path / "schedule.json"))
    d = Design()
    assert schedule.is_active(d, "event_dungeon", 1003, SUN) and not schedule.is_active(d, "event_dungeon", 1003, TUE)
    assert schedule.is_active(d, "event_dungeon", 101, TUE)
    assert not schedule.is_active(d, "event_dungeon", 1001, SUN)   # 一次性的：没选就不开（手册 E.1）
    assert schedule.is_active(d, "gacha_limited", 30471, SUN) and not schedule.campaign("材料探索地次数")   # 默认值

    (tmp_path / "schedule.json").write_text(json.dumps({"event_dungeon": [1001], "campaign": ["x"]}), encoding="utf-8")
    assert schedule.is_active(d, "event_dungeon", 1001, TUE) and schedule.campaign("x")
    assert not schedule.is_active(d, "event_dungeon", 1002, TUE)   # 配置里写了就只开写了的
    assert schedule.is_active(d, "gacha_limited", 30471, SUN)      # 文件里没写的项用默认值
    assert not schedule.is_active(d, "event_dungeon", 1003, TUE)   # 轮换的秘境不受配置影响


def test_bad_config_keeps_the_last_good_one(tmp_path, monkeypatch, caplog):
    path = tmp_path / "schedule.json"
    monkeypatch.setattr(schedule, "CONFIG_PATH", str(path))
    path.write_text(json.dumps({"gacha_limited": [7]}), encoding="utf-8")
    assert schedule.config()["gacha_limited"] == [7]
    bads = ('{"gacha_limited": [8', '{"gacha": [8]}', '{"gacha_limited": 8}', '[]', 'null', '{"gacha_limited": ["8"]}',
            '{"campaign": [8]}', '{"training_event": ["3-5"]}', '{"training_event": {"3-5": 7}}', '{"training_event": {"3-5": "2026-13-01"}}')
    for n, bad in enumerate(bads):
        path.write_text(bad, encoding="utf-8")
        os.utime(path, (1000 + n, 1000 + n))                       # 保证修改时间变了
        assert schedule.config()["gacha_limited"] == [7]
    assert len([r for r in caplog.records if "排期配置" in r.getMessage()]) == len(bads)    # 每次改坏只报一次


def test_training_event_config_maps_activity_keys_to_open_days(tmp_path, monkeypatch):
    path = tmp_path / "schedule.json"
    monkeypatch.setattr(schedule, "CONFIG_PATH", str(path))
    assert schedule.config()["training_event"] == {}
    path.write_text(json.dumps({"gacha_limited": [7], "training_event": []}), encoding="utf-8")       # 旧格式的空列表当 {}，别的项照读
    assert schedule.config()["training_event"] == {} and schedule.config()["gacha_limited"] == [7]
    path.write_text(json.dumps({"training_event": {"3-5": "2026-11-20"}}), encoding="utf-8")
    assert schedule.config()["training_event"] == {"3-5": "2026-11-20"}


def test_crossed_weekly_reset():
    d = Design()
    assert not schedule.crossed_weekly_reset(d, None, THU)         # 第一次登录
    assert schedule.crossed_weekly_reset(d, "2026-11-11", THU)     # 周三 → 周四
    assert not schedule.crossed_weekly_reset(d, "2026-11-12", date(2026, 11, 14))   # 周四 → 周六：周四当天已经重置过
    assert not schedule.crossed_weekly_reset(d, SUN, WED)
    assert schedule.crossed_weekly_reset(d, "2026-11-01", THU)     # 隔了一周以上
