"""BC 充值页（design/mall_charge）：补出来的商城行和礼盒行的形状。不依赖游戏数据。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services import mall as ML                                 # noqa: E402

DESIGN = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "design")


def load(name):
    """按路径加载 design/ 下的脚本：不能 import design 包（和旧实现的 design.py 重名）。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("t_" + name, os.path.join(DESIGN, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


C = load("mall_charge")
SCHEMA = None


def test_mall_rows_are_cash_priced_tier_rows_the_server_recognises_as_charge_rows():
    rows = C.mall_rows()
    assert [r["_id"] for r in rows] == list(range(9001, 9001 + len(C.TIERS)))
    for row, (yen, paid, bonus) in zip(rows, C.TIERS):
        assert row["_currency_type"] == 0 and row["_price"] == yen and row["_tab"] == 0 and row["_times_limited"] == 0
        assert ML.charge_of(row) == (paid, bonus) and str(paid + bonus) in row["_name"]
    assert [r["_sort"] for r in rows] == sorted(r["_sort"] for r in rows) and rows[0]["_sort"] < 100        # 排在页签现有的行前面


def test_giftbox_rows_hold_the_bc_total_and_the_ids_match_the_mall_rows():
    boxes = C.giftbox_rows()
    for box, row, (_, paid, bonus) in zip(boxes, C.mall_rows(), C.TIERS):
        assert box["_id"] == row["_goods_box"] and len(box["_typeData"]) == len(box["_pidData"]) == len(box["_amountData"]) == 25
        assert (box["_typeData"][1], box["_pidData"][1], box["_amountData"][1]) == (1, 1, paid + bonus)


def test_the_fields_match_the_schema_so_the_pack_writer_accepts_them():
    import json
    with open(os.path.join(DESIGN, "schema.json"), encoding="utf-8") as f:
        schema = json.load(f)
    for table, rows in (("mall_JAPAN", C.mall_rows()), ("giftbox_JAPAN", C.giftbox_rows())):
        assert [n for n, _, _ in schema[table]] == list(rows[0]) or set(n for n, _, _ in schema[table]) | {"_id"} >= set(rows[0])
        assert all(name in rows[0] for name, _, _ in schema[table])


def test_rerunning_drops_the_old_generated_rows_first():
    old = C.mall_rows() + [{"_id": 5000}, {"_id": 9200}]
    assert [r["_id"] for r in C._keep(old, C.FIRST_ROW)] == [5000, 9200]
