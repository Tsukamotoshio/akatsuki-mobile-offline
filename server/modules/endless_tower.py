"""无限之塔。已接管：同步 Sync 2、编成 EditTeam 4（6g-1a）。开战 StartStage 1、买钥匙 BuyKey 3 还在旧实现（6g-1b）。
规则和协议见 services/endless_tower。命令号在 sint32 桶：上行 [[命令], [整数…]]，下行同样。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 6g。
"""
import json
import logging

from ..core.clock import business_day
from ..ids import C_ENDLESS_TOWER, S_ENDLESS_TOWER
from ..proto import MODULES
from ..services import endless_tower as ET
from ..services import role_data as RD

M = MODULES["endless_tower"]
SAVE_KEYS = (ET.KEY,)
SYNC_REPLY, EDIT_TEAM_REPLY = 4098, 4100
RD_KEYS = ("roles_owned", "role_base_gone", "role_dupes", "role_uid_override")      # role_data.instances 读的键
log = logging.getLogger(__name__)


def _ints(rpc):
    return [int(x) for x in rpc.s32[1]] if len(rpc.s32) > 1 else []


def _default(ctx):
    return ET.default_team(ctx.legacy["team"](), ctx.legacy["deployment"]())


def _owned(ctx):
    return [uid for _, uid, _ in RD.instances(ctx.work(RD_KEYS))]


def register(router):
    @router.route(S_ENDLESS_TOWER, M.up["Sync"])
    def sync(ctx, rpc):
        strs = ET.sync_strings(ctx.design, business_day(ctx.clock.now()), ctx.state(ET.KEY), _default(ctx), _owned(ctx))
        ctx.send(C_ENDLESS_TOWER, s32=[[SYNC_REPLY], [0, 1]], strs=[strs])

    @router.route(S_ENDLESS_TOWER, M.up["EditTeamOrUpdateEnergy"])
    def edit_team(ctx, rpc):
        args = _ints(rpc)
        members = list(rpc.strs[0]) if rpc.strs and rpc.strs[0] else []
        group = args[0] if args else -1
        try:
            saved, members, deploy = ET.save_team(ctx.state(ET.KEY), ctx.design, group, members, args[1:], _default(ctx), _owned(ctx))
        except ValueError as e:
            log.info("无限之塔编成没存：%s", e)
            return ctx.send(C_ENDLESS_TOWER, s32=[[EDIT_TEAM_REPLY], [ET.INVALID_TOWER_ID]], strs=[[]])
        ctx.put(ET.KEY, saved)
        log.info("无限之塔编成：塔组 %s → %s %s", group, members, deploy)
        ctx.send(C_ENDLESS_TOWER, s32=[[EDIT_TEAM_REPLY], [0]],
                 strs=[[json.dumps(members, separators=(",", ":")), json.dumps(deploy, separators=(",", ":"))]])
