"""推荐人（PlayerReferee）：离线没有别人，名单是空的。命令号和整数在 sint32 桶。

  272 同步（打开手帳时发）→ 786 [解除推荐人的冷却] + 两个空名单，再 784：客户端收到 784 才关掉读取遮罩
  其余（邀请、同意、拒绝、解除、领奖）都要有对方 → 65535 [文本 id]
"""
from ..ids import C_REFEREE, S_REFEREE
from ..proto import MODULES

M = MODULES["referee"]
SAVE_KEYS = ()
NO_SUCH_USER = 139                                       # このユーザーは存在しません。


def register(router):
    def send(ctx, name, ints=()):
        ctx.send(C_REFEREE, s32=[[M.down[name]], list(ints)], strs=[[], []])

    @router.route(S_REFEREE, M.up["sync"])
    def sync(ctx, rpc):
        send(ctx, "sync_referee", [0])
        send(ctx, "sync")

    def nobody(ctx, rpc):
        send(ctx, "error", [NO_SUCH_USER])

    for name in M.up:
        if name != "sync":
            router.route(S_REFEREE, M.up[name])(nobody)
