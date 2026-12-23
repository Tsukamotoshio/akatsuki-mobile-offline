"""触发器（PlayerTrigger）：客户端发来「触发器 X 发生了」（剧情播完、按了按钮、条件满足）。条件和动作见 services/trigger，执行见 services/story。

上行 256 Trigger：u32 [[256], [触发器]] → 512：u32 [[512], [成没成功, 触发器]]。成功时客户端自己读表做表现类动作（剧情、面板、商店）；
不成功时，这一行写了 _triggerFailTriggerId 的，客户端自己接着发那一个。两种回法剧情播放器都会收尾，不回就一直停在剧情里。
上行 257 TutorialSkipTriggers：u32 [[257], [触发器…]]，新手教学的「Skip」，没有专门的应答（各教学完成的消息就是）。
"""
import logging

from ..ids import C_TRIGGER, S_TRIGGER
from ..proto import MODULES
from ..services import story as ST

M = MODULES["trigger"]
SAVE_KEYS = ()
log = logging.getLogger(__name__)


def register(router):
    @router.route(S_TRIGGER, M.up["Trigger"])
    def trigger(ctx, rpc):
        tid = rpc.u32[1][0] if len(rpc.u32) > 1 and rpc.u32[1] else 0
        try:
            ST.play(ctx, "client_trigger", tid)
        except ST.Refused as e:
            log.info("触发器 %s 不执行：%s", tid, e)
            ctx.send(C_TRIGGER, u32=[[M.down["Trigger"]], [0, tid]])

    @router.route(S_TRIGGER, M.up["TutorialSkipTriggers"])
    def skip(ctx, rpc):
        ST.play(ctx, "skip_tutorials", rpc.u32[1] if len(rpc.u32) > 1 else [])
