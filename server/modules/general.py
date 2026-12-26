"""通用（PlayerGeneral）：名字、自己紹介、个人资料、教程已读表，登录后进哪个场景。

协议（手游 dump 枚举；JSON 名用 research/json_names.py 从特性生成函数读出，是 snake_case）：
  上行 Sync=256 / Tutorial=272 [教程 id] / SetContext=274 [文本] / ChangeName=275 [名字] /
       SetPersonal=276 u32 [age, sex, icon, area] + strs [team_name]（手游新增）/ CheckCustomerService=277；
  下行 512 Sync（GeneralSyncData）/ 529 改名应答 [1 成功, 0 失败] + strs ["", 新名]。
  客户端的 Name / Context / Tutorial 等只在 Sync 里更新，所以改了什么都补推一次 Sync。
客服（277 → 531）是线上客服入口，离线不做；528 弹教程、530 弹消息是服务器主动推的，用到时再加。
检查点：客户端只在登录时按它选场景，有没通关的地城时是 32（断线续玩，规则见 services/resume）；放弃时地城模块推 532 改回探索。

教程：客户端打开面板时查已读表，没读过就弹，并发 272 告诉服务器（自己不改本地表，要等 Sync）。
旧实现把全部教程标成已读（PC 版图集缺失时弹窗会卡住结算界面），这里照原版记账：
新号从空表开始；已经玩过的旧存档没有这个键，第一次同步时补成全部已读（客户端以前看到的就是全部已读）。
存档里包一层 {"ids": {...}}：存档只写有值的键，空表 {} 存不下来，下次登录会被当成旧存档补满。
登录时间来自登录模块记的 login_times（modules/login.py）；is_first_login 的含义没查清，和旧实现一样给 false。

存档键沿用旧实现的 player_name / change_name_cnt / player_context，新加 tutorials {"ids": {id: 1}}、personal {age, sex, icon, area, teamname}。
"""
import json

from ..core.context import ACCOUNT, uid_of
from ..ids import C_GENERAL, S_GENERAL
from ..services import dungeon as DG
from ..services import resume as RS

SYNC, TUTORIAL, SET_CONTEXT, CHANGE_NAME, SET_PERSONAL = 256, 272, 274, 275, 276
SYNC_REPLY, NAME_REPLY = 512, 529
EXPLORATION, DUNGEON = 16, 32                        # CheckpointId：登录后进探索场景 / 问要不要续地城
PERSONAL = ("age", "sex", "icon", "area")
SAVE_KEYS = ("tutorials", "personal")


def _dumps(v):
    return json.dumps(v, separators=(",", ":"), ensure_ascii=False)


def sync_json(s):
    p, t = s.get("personal") or {}, s.get("login_times") or {}
    return _dumps({
        "acc": "", "uid": uid_of(s), "ptype": 0, "pid": "", "acc_platform": 0,
        "authority": {"acc_enabled": True, "gm_enabled": False, "console_enabled": False},
        "checkpoint_id": DUNGEON if RS.in_dungeon(s.get(DG.RUN)) else EXPLORATION,
        "name": s.get("player_name") or "Player",
        "teamname": p.get("teamname", ""),
        "context": s.get("player_context") or "",
        "tutorial": _dumps((s.get("tutorials") or {}).get("ids", {})),     # 内容是 JSON 对象的字符串
        "login": t.get("login", 0), "first_login": t.get("first", 0), "last_login": t.get("last", 0),
        "last_lv_up_time": 0,
        "change_name_cnt": int(s.get("change_name_cnt") or 0),
        "design_timestamps": {}, "is_first_login": False,
        **{k: p.get(k, 0) for k in PERSONAL},
        "servers": {},
    })


def register(router):
    keys = (ACCOUNT, "player_name", "change_name_cnt", "player_context", "tutorials", "personal", "login_times", DG.RUN)

    def push_sync(ctx):
        ctx.send(C_GENERAL, u32=[[SYNC_REPLY], []], strs=[[sync_json({k: ctx.state(k) for k in keys})]])

    def text(rpc):
        return rpc.strs[0][0] if rpc.strs and rpc.strs[0] else ""

    @router.route(S_GENERAL, SYNC)
    def sync(ctx, rpc):
        if ctx.state("tutorials") is None:
            played = bool(ctx.state("quests"))
            ctx.put("tutorials", {"ids": {str(i): 1 for i in ctx.design.table("tutorial")} if played else {}})
        push_sync(ctx)

    @router.route(S_GENERAL, TUTORIAL)
    def tutorial(ctx, rpc):
        t = ctx.state("tutorials") or {"ids": {}}
        t["ids"][str(rpc.u32[1][0])] = 1
        ctx.put("tutorials", t)
        push_sync(ctx)

    @router.route(S_GENERAL, SET_CONTEXT)
    def set_context(ctx, rpc):
        ctx.put("player_context", text(rpc))
        push_sync(ctx)

    @router.route(S_GENERAL, CHANGE_NAME)
    def change_name(ctx, rpc):
        name = text(rpc).strip()
        if not name or len(name) > 100:                         # 客户端收到 0 弹通用失败文案
            ctx.send(C_GENERAL, u32=[[NAME_REPLY], [0]], strs=[[]])
            return
        ctx.put("player_name", name)
        ctx.put("change_name_cnt", int(ctx.state("change_name_cnt") or 0) + 1)
        ctx.send(C_GENERAL, u32=[[NAME_REPLY], [1]], strs=[["", name]])
        push_sync(ctx)

    @router.route(S_GENERAL, SET_PERSONAL)
    def set_personal(ctx, rpc):
        p = dict(zip(PERSONAL, rpc.u32[1]))
        p["teamname"] = text(rpc)
        ctx.put("personal", p)
        push_sync(ctx)
