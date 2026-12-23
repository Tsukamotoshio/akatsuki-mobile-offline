"""分队等级（PlayerLevel）：只有同步 256 → 512（分片）。内容见 services/level。"""
from ..ids import S_LEVEL
from ..proto import MODULES
from ..services import level as LV

M = MODULES["level"]
SAVE_KEYS = ()


def register(router):
    @router.route(S_LEVEL, M.up["Sync"])
    def sync(ctx, rpc):
        for index, u32, strs in LV.messages(ctx.design, ctx.session):
            ctx.send(index, u32=u32, strs=strs)
