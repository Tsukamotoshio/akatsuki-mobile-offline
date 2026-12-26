"""聊天（PlayerChatRoom）：离线只有自己。

上下行都是 [[命令], [整数]] + [[字符串]]。
  338 公屏发言 [上次的时间] + [内容]、339 取新消息 [上次的时间] → 769，每条消息一个 ChatMsgInfo JSON。339 每隔一两秒来一次，没有新的回空的。
    消息只留在会话状态里、不存档，重新登录就没了；时间严格递增，客户端按最后一条的时间来要下一批。
  325 公会发言：单机不做
  336 / 337 私聊（自己那一行客户端先显示了）、房间：没有别人。建房间回 65535 [不满足设立条件]，按编号找房间回 "NIL"（客户端固定读第一条，读不出房间就显示空列表），按标签找回 0 间，别的回 65535 [没有这个人 / 房间]
"""
import json

from ..core.context import uid_of
from ..ids import C_CHATROOM, S_CHATROOM
from ..proto import MODULES
from ..services import profile as P

M = MODULES["chatroom"]
SAVE_KEYS = ()
LENGTH, KEEP = 200, 50                                   # 一条最多多少字、留多少条
NO_SUCH_USER, CANNOT_CREATE, NO_SUCH_ROOM = 139, 7018, 7108       # text_jp
REFUSED = {"create": CANNOT_CREATE, "private_msg_by_name": NO_SUCH_USER, "private_msg_by_uid": NO_SUCH_USER,
           **dict.fromkeys(("apply_private", "join_public", "check", "kick", "quit", "disband", "members", "applys", "edit", "chat"), NO_SUCH_ROOM)}


SAID = "chat_said"


def register(router):
    def send(ctx, name, ints=(), strs=()):
        ctx.send(C_CHATROOM, u32=[[M.down[name]], list(ints)], strs=[list(strs)])

    def text(rpc):
        return rpc.strs[0][0].strip()[:LENGTH] if rpc.strs and rpc.strs[0] else ""

    def since(ctx, rpc):
        last = rpc.u32[1][0] if len(rpc.u32) > 1 and rpc.u32[1] else 0
        send(ctx, "public_msg_list", strs=[json.dumps(m, ensure_ascii=False, separators=(",", ":")) for m in ctx.session.get(SAID, ()) if m["time"] > last])

    router.route(S_CHATROOM, M.up["get_pmsg_list"])(since)

    @router.route(S_CHATROOM, M.up["public_msg"])
    def public(ctx, rpc):
        if text(rpc):
            said = ctx.session.setdefault(SAID, [])
            now = max(int(ctx.clock.now().timestamp()), said[-1]["time"] + 1 if said else 0)
            said.append({"uid": uid_of(ctx.session), "ptype": 0, "pid": "", "msg": text(rpc), "name": P.name(ctx.session), "time": now, "bbcode": "[FFFFFF]", "pname": "", "area": 0})
            del said[:-KEEP]
        since(ctx, rpc)

    @router.route(S_CHATROOM, M.up["search"])
    def search(ctx, rpc):
        send(ctx, "search", strs=["NIL"])

    @router.route(S_CHATROOM, M.up["tag_search"])
    def tag_search(ctx, rpc):
        send(ctx, "tag_search", [0])

    def refuse(errno):
        return lambda ctx, rpc: send(ctx, "error", [errno])

    for name, errno in REFUSED.items():
        router.route(S_CHATROOM, M.up[name])(refuse(errno))
