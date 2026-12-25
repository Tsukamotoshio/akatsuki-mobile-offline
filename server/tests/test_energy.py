"""体力规则（不依赖游戏数据：用假的 energy 表，数值照手游表）。"""
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_ENERGY, S_ENERGY                          # noqa: E402
from server.services import energy as EN                           # noqa: E402
from server.modules import energy as N                             # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402


class FakeDesign:
    ROWS = {1: (40, 40, "360"), 16: (8, 8, "3600"), 17: (3, 3, "3600"), 256: (3, 3, "21600"), 4096: (10, 10, "900")}

    def table(self, name):
        return {t: {"_energyDefault": d, "_energyCapDefault": c, "_energyAutoFillType": 0, "_energyAutoFillParam": p}
                for t, (d, c, p) in self.ROWS.items()}


R = N.Rules(FakeDesign())
T0 = 1_700_000_000.0


def test_new_player_starts_at_table_default():
    s = {}
    assert N.get(s, R, 1, T0) == 40 and N.get(s, R, 256, T0) == 3


def test_spend_from_full_starts_cycle_and_regen():
    s = {}
    v, upd = N.spend(s, R, 1, 10, T0)
    assert v == 30 and s["energy_cycle"]["1"] == T0
    assert json.loads(upd[0]) == {"type": 1, "energy": 30, "energy_cap": 40, "refresh_time_bias": 0, "autofill_enabled": True}
    assert N.get(s, R, 1, T0 + 360 * 3 + 100) == 33                 # 3 个周期，余 100 秒
    assert json.loads(EN._json(s, R, 1, T0 + 360 * 3 + 100))["refresh_time_bias"] == 100
    assert N.get(s, R, 1, T0 + 360 * 100) == 40 and "1" not in s["energy_cycle"]        # 到上限停表


def test_grant_can_exceed_cap():
    s = {}
    assert N.grant(s, R, 256, 5, T0)[0] == 8                         # 钥匙 3 + 5，超过上限 3


def test_sync_handler_commits_state():
    r = Router()
    N.register(r)
    session = {"energies": {"1": 30}, "energy_cycle": {"1": T0}, "quests": {"1": 1}}
    when = datetime.fromtimestamp(T0 + 400, timezone.utc)
    out = r.dispatch(Ctx(FixedClock(when), session, design=FakeDesign()), Rpc.make(S_ENERGY, u32=[[256]]))
    assert out[0].index == C_ENERGY and out[0].u32 == ((512,), ())
    energies = json.loads(out[0].strs[0][0])["energies"]
    assert energies["1"] == {"type": 1, "energy": 31, "energy_cap": 40, "refresh_time_bias": 40, "autofill_enabled": True}
    assert session["energies"]["1"] == 31 and session["energy_cycle"]["1"] == T0 + 360


def test_sync_on_empty_session():
    r = Router()
    N.register(r)
    session = {"quests": {"1": 1}}                                 # 新号：存档里还没有体力键
    out = r.dispatch(Ctx(FixedClock(datetime.fromtimestamp(T0, timezone.utc)), session, design=FakeDesign()),
                     Rpc.make(S_ENERGY, u32=[[256]]))
    assert json.loads(out[0].strs[0][0])["energies"]["1"]["energy"] == 40 and session["energies"]["1"] == 40


def test_ap_cap_follows_squad_level():
    """手游 wiki 分隊レベル経験値表：Lv1 40、Lv2 46、Lv5 58、Lv10 76、Lv72 298。"""
    assert [N.ap_cap(40, lv) for lv in (1, 2, 3, 4, 5, 10, 72)] == [40, 46, 49, 52, 58, 76, 298]
    s = {"energies": {"1": 12}, "player_lv": 5}
    assert N.cap(s, R, 1) == 58
    assert N.level_up(s, R, T0)[0] == 58 and s["energies"]["1"] == 58
    s = {"energies": {"1": 101}, "player_lv": 5}
    assert N.level_up(s, R, T0)[0] == 101                         # 溢出的 AP 不压掉
    s = {"energies": {"1": 101}, "player_lv": 2}                   # 旧实现的上限 100+1：超过上限的照留，不回复
    assert N.get(s, R, 1, T0 + 3600) == 101
    N.fill_all(s, R, None, T0)
    assert s["energies"]["1"] == 101         # GM 补满不往下压