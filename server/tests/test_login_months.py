"""design/login_months.py：7–11 月的登录奖励组补进表和显示名单；重复运行不变。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from design import login_months as LM  # noqa: E402


def test_missing_months_are_filled_from_the_mails_in_order():
    rows = [{"_group": LM.LIKE, "_day": d, "_grade": d % 2, "_mail": 1, "_id": 50 + d} for d in (1, 2)]
    mails = [{"_id": i, "_subject": LM.TITLES[207]} for i in (903, 901, 902)] + [{"_id": 5, "_subject": 1}]
    assert LM.convert(rows, mails) == 3
    assert [(r["_id"], r["_group"], r["_day"], r["_grade"], r["_mail"]) for r in rows[2:]] == [(53, 207, 1, 1, 901), (54, 207, 2, 0, 902), (55, 207, 3, 0, 903)]
    assert LM.convert(rows, mails) == 0 and len(rows) == 5


def test_the_panel_list_gets_one_line_per_month():
    text = LM.display("2   1  N  Y\r\n113   32      Y        Y\r\n")
    assert [line.split()[0] for line in text.splitlines()] == ["2", "113", "207", "208", "209", "210", "211"]
    assert LM.display(text) == text
