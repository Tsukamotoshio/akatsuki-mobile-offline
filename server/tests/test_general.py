"""通用：同步载荷、教程记账、改名 / 自己紹介 / 个人资料后补推同步。"""
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_GENERAL, S_GENERAL                        # noqa: E402
from server.modules import general as N                            # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.save import Store                                      # noqa: E402


class Design:
    def table(self, name):
        assert name == "tutorial"
        return {7: {}, 101: {}}


def run(session, cmd, ints=(), text=None):
    r = Router()
    N.register(r)
    q = Rpc.make(S_GENERAL, u32=[[cmd], list(ints)], strs=[[text]] if text is not None else [[]])
    out = r.dispatch(Ctx(FixedClock(datetime(2026, 11, 4, tzinfo=timezone.utc)), session, design=Design()), q)
    assert all(o.index == C_GENERAL for o in out)
    return out


def synced(out):
    assert out[-1].u32 == ((512,), ())
    return json.loads(out[-1].strs[0][0])


def test_sync_and_tutorials():
    new = {}
    d = synced(run(new, 256))
    assert d["checkpoint_id"] == 16 and d["name"] == "Player" and d["tutorial"] == "{}" and d["age"] == 0
    assert json.loads(synced(run(new, 272, [101]))["tutorial"]) == {"101": 1}
    d = synced(run({"login_times": {"first": 1, "last": 2, "login": 3}}, 256))
    assert (d["first_login"], d["last_login"], d["login"]) == (1, 2, 3)
    played = {"quests": {"1": 1}}                                   # 玩过的旧存档：补成全部已读
    assert json.loads(synced(run(played, 256))["tutorial"]) == {"7": 1, "101": 1}


def test_empty_tutorials_survive_save(tmp_path):
    """新号还没看过教程、但有了任务进度：存盘读回后不能被当成旧存档补满。"""
    store = Store(str(tmp_path / "save.json"), ["quests", *N.SAVE_KEYS])
    s = {}
    run(s, 256)                                                     # 新号第一次同步：空表
    s["quests"] = {"1": 1}
    store.save(s)
    restored = {k: v for k, v in store.load().items() if v}         # 旧 restore 只装回有值的键
    assert synced(run(restored, 256))["tutorial"] == "{}"


def test_profile_changes_push_sync():
    s = {}
    out = run(s, 275, text=" エステル ")
    assert out[0].u32 == ((529,), (1,)) and out[0].strs == (("", "エステル"),)
    assert synced(out)["name"] == "エステル" and s["change_name_cnt"] == 1
    assert run(s, 275, text="  ")[0].u32 == ((529,), (0,)) and s["change_name_cnt"] == 1
    assert synced(run(s, 274, text="よろしく"))["context"] == "よろしく"
    d = synced(run(s, 276, [20, 1, 5, 13], text="遊撃士"))
    assert (d["age"], d["sex"], d["icon"], d["area"], d["teamname"]) == (20, 1, 5, 13, "遊撃士")
