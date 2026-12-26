"""好友（PlayerFriend）：离线只有自己，好友、黑名单都是空的。

上下行都是 [[命令], [整数]] + [字符串, 字符串]。
  273 好友 → 529，274 黑名单 → 530：空的（两个字符串桶都要有）
  342 按名字找人 → 593 "NIL" = 没有这个人（客户端自己提示；回空串它会抛空引用）
  356 看玩家资料 [uid] → 594 [Friend JSON]、[武術大会的资料]。看自己（公会成员、聊天里点名字）给自己的，第二条给 "NIL" = 没有
  其余（申请、同意、拒绝、删除、黑名单、公会邀请）都要有对方：65535 ["文本 id"]
  272 / 337 支援角色手游客户端不发，不接。
"""
import json

from ..core.context import uid_of
from ..ids import C_FRIEND, S_FRIEND
from ..proto import MODULES
from ..services import profile as P
from ..services import strength as ST

M = MODULES["friend"]
SAVE_KEYS = ()
NIL = "NIL"
NO_SUCH_USER = 139                                       # このユーザーは存在しません。
NEED_OTHER = ("invite", "accept", "reject", "remove", "b_remove", "set_block", "remove_block", "cancel", "invite_gask")


def register(router):
    def send(ctx, name, first=(), second=()):
        ctx.send(C_FRIEND, u32=[[M.down[name]], []], strs=[list(first), list(second)])

    @router.route(S_FRIEND, M.up["friends"])
    def friends(ctx, rpc):
        send(ctx, "friends")

    @router.route(S_FRIEND, M.up["block_list"])
    def block_list(ctx, rpc):
        send(ctx, "sync_block_list")

    @router.route(S_FRIEND, M.up["queryfriend"])
    def by_name(ctx, rpc):
        send(ctx, "queryfriend_reply", [NIL])

    @router.route(S_FRIEND, M.up["query_player"])
    def query_player(ctx, rpc):
        if not (rpc.strs and rpc.strs[0] and rpc.strs[0][0] == uid_of(ctx.session)):
            return nobody(ctx, rpc)
        me = P.friend(ctx.design, ctx.session, ST.total(ctx.design, ctx.session), ctx.clock.now())
        send(ctx, "queryplayer_reply", [json.dumps(me, ensure_ascii=False, separators=(",", ":"))], [NIL])

    def nobody(ctx, rpc):
        send(ctx, "error", [str(NO_SUCH_USER)])

    for name in NEED_OTHER:
        router.route(S_FRIEND, M.up[name])(nobody)
