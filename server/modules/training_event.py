"""训练活动：主线 / 素材探索地、活动关卡、大乱闘、战斗训练的关卡（表 training_event，4273 关）。规则和存档见 services/training_event。

上行 PlayerTrainingEventServerCmd(uint cmd, ulong id, List<uint>)：1 Sync、2 Execute [关卡]、3 Purchase [购买组]、4 Rush [关卡, 次数]（手游版的 Execute 只带关卡号，PC 版多一个）。
下行 17 Sync、18 Execute、19 Purchase、20 Rush、21 BattleEnd、22 Activate、23 Inactivate；第一个整数是错误码（0 成功）。

已接管：Sync 1（T1）。Execute / Purchase / Rush 还在旧实现（T2–T4）：开战、扣 AP、发奖励、结算任务都在旧代码里。
Sync：进面板要先做旧实现一直在这里做的几件事：结算上一场战斗挂起的奖励、每日次数复位（provider training_enter，应答要看到它们改完的状态），
应答之后点火战斗训练教学（provider training_tutorial，用 ctx.defer：它出错只记日志，不能让同步没有应答、面板转圈）。
training_cleared 只有这里读，写入的是桥（legacy_bridge.install_training，胜利收尾时记）；路由里不要写它。
"""
import json

from ..ids import C_TRAINING_EVENT, S_TRAINING_EVENT
from ..proto import MODULES
from ..services import training_event as TE

M = MODULES["training_event"]
SAVE_KEYS = TE.SAVE_KEYS


def register(router):
    @router.route(S_TRAINING_EVENT, M.up["Sync"])
    def sync(ctx, rpc):
        rid = rpc.u64[0][0] if rpc.u64 and rpc.u64[0] else 0
        ctx.legacy["training_enter"]()                                      # 旧代码直接改会话状态，先做完再取副本
        work = ctx.work(SAVE_KEYS, read=TE.READ)
        ctx.send(C_TRAINING_EVENT, u32=[[M.down["Sync"]], [0, 0]], u64=[[rid]],
                 strs=[[json.dumps(TE.sync_data(work), separators=(",", ":"))]])

        def tutorial():
            ctx.legacy["training_tutorial"]()
            return []
        ctx.defer(tutorial)
