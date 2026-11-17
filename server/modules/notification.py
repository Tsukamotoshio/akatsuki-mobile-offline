"""通知（お知らせ / 快速栏的未读角标和横幅）。

**手游和 PC 的协议不同**（手游 dump 的枚举）：
  上行 Sync=1 / Add=2 / Remove=3 / Read=4；下行 Sync=17 / Update=18（没有 PC 的 Poll / Empty）。
旧实现照 PC 写（Poll=2、Add=3、Remove=4、Read=5），在手游上会把移除当新增、把已读当移除；
服务器新增的通知（成就发奖等）排队等 Poll，手游从不 Poll，所以发不出去。这里按手游重写：
  - 客户端的 Add / Remove / Read 请求（经 AsyncOp 发，等应答）：改状态，回 Update(18)，带回请求 id；
  - 服务器主动新增的通知直接推 Update(18)；但客户端发通知同步之前只记录不推
    （登录恢复存档时旧实现会给老存档补加成就通知，一登录就推会弹一串横幅；同步会带上完整列表）。
Update 的内容是 NotificationUpdateData 列表：[{"type": 1 新增 / 2 移除 / 3 已读, "id", "value": 时间}]。

存档键沿用旧实现：notifications {id: {"read": 0/1, "time": 秒}}。
旧实现的成就模块还在调 legacy/notifications.py 的 has / add / remove，桥把它们换成调这里（legacy_bridge.install_notification）。
上行 PlayerNotificationServerCmd(uint cmd, ulong id, List<uint>, List<string>)；下行 Invoke 同形。
"""
import json

from ..ids import C_NOTIFICATION, S_NOTIFICATION

SYNC, ADD, REMOVE, READ = 1, 2, 3, 4
SYNCED = "_notif_synced"      # 本次连接客户端已发过通知同步（不在存档键里，不落盘）
SYNC_REPLY, UPDATE = 17, 18
T_ADD, T_REMOVE, T_READ = 1, 2, 3


def sync_json(st):
    return json.dumps([{"id": int(k), "read": v.get("read", 0), "time": v.get("time", 0)} for k, v in st.items()],
                      separators=(",", ":"))


def add(st, nid, now):
    """返回这次的变更列表（已经在列表里就不算新增）。"""
    if str(nid) in st:
        return []
    st[str(nid)] = {"read": 0, "time": now}
    return [{"type": T_ADD, "id": nid, "value": now}]


def remove(st, nid):
    if st.pop(str(nid), None) is None:
        return []
    return [{"type": T_REMOVE, "id": nid, "value": 0}]


def read(st, nids, now):
    changes = []
    for nid in nids:
        rec = st.get(str(nid))
        if rec and not rec.get("read"):
            rec["read"] = 1
            changes.append({"type": T_READ, "id": nid, "value": now})
    return changes


def update_json(changes):
    return json.dumps(changes, separators=(",", ":"))


def register(router):
    def reply(ctx, rpc, cmd, payload):
        ctx.send(C_NOTIFICATION, u32=[[cmd], [0]], u64=[[rpc.u64[0][0] if rpc.u64 and rpc.u64[0] else 0]],
                 strs=[[payload]])

    def arg(rpc):
        return rpc.u32[1][0]

    @router.route(S_NOTIFICATION, SYNC)
    def sync(ctx, rpc):
        ctx.put(SYNCED, True)
        reply(ctx, rpc, SYNC_REPLY, sync_json(ctx.state("notifications", {})))

    @router.route(S_NOTIFICATION, ADD)
    def add_req(ctx, rpc):
        st = ctx.state("notifications", {})
        changes = add(st, arg(rpc), int(ctx.clock.now().timestamp()))
        ctx.put("notifications", st)
        reply(ctx, rpc, UPDATE, update_json(changes))

    @router.route(S_NOTIFICATION, REMOVE)
    def remove_req(ctx, rpc):
        st = ctx.state("notifications", {})
        changes = remove(st, arg(rpc))
        ctx.put("notifications", st)
        reply(ctx, rpc, UPDATE, update_json(changes))

    @router.route(S_NOTIFICATION, READ)
    def read_req(ctx, rpc):
        text = rpc.strs[0][0] if rpc.strs and rpc.strs[0] else ""          # 客户端拼成 "id1, id2"，不带 u32 参数
        nids = [int(x) for x in text.replace(" ", "").split(",") if x.isdecimal() and x.isascii()]
        st = ctx.state("notifications", {})
        changes = read(st, nids, int(ctx.clock.now().timestamp()))
        ctx.put("notifications", st)
        reply(ctx, rpc, UPDATE, update_json(changes))
