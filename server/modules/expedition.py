"""遠征（PlayerExpedition）：同步、派遣、收取、召回、许可列表。规则和存档见 services/expedition。

上行 PlayerExpeditionServerCmd(cmd, List<uint>, List<string>)；下行：
  272 同步 → 528 [{舱位: 遠征}]，没有时必须是 "[]"
  273 派遣 [舱位, 遠征, 付ミラ, 付物品] → 529 [舱位] [遠征]
  275 收取 [舱位] → 531 [遠征, 戦力, 幸運値, 達成率, 经验, 大成功, 固定×2 (物品, 数), 掉落 (物品, 数)…] ["舱位"]；还没回来是 531 [剩余秒] ["舱位"]
  276 召回 [舱位] → 532 [舱位]；277 [地区] → 533 [遠征…] ["地区"]；278 → 534 [地区…] ["[遠征…]"…]
  失败一律 65535 [1] [原因]，客户端弹通用的失败文本。
收取时先发角色和等级再发 531：报告书按客户端手里的等级显示。

命令号和错误码：proto.MODULES["expedition"]（从客户端枚举生成）。
"""
import logging

from ..ids import C_EXPEDITION, C_MAIL, S_EXPEDITION
from ..proto import MODULES
from ..services import airship as AS
from ..services import expedition as EX
from ..services import mail
from ..services.airship_session import commit, dumps, push_behavior, ship_of
from ..services.role_data import RoleData, instances
from ..services.role_training import gain_xp

M = MODULES["expedition"]
SAVE_KEYS = ()
KEYS = (*AS.KEYS, *EX.KEYS, "role_lv")
READ = (*AS.READ, *EX.READ, "role_luck", "role_attr_bonus")
log = logging.getLogger(__name__)


def register(router):
    def route(name, need=0):
        """fn(ctx, work, ship, 参数) → (整数, 字符串, 动过的角色)；抛 Refused 回 65535。"""
        def wrap(fn):
            @router.route(S_EXPEDITION, M.up[name])
            def handler(ctx, rpc):
                args = [int(x) for x in rpc.u32[1]] if len(rpc.u32) > 1 else []
                work = ctx.work(KEYS, read=READ)
                try:
                    if len(args) < need:
                        raise AS.Refused("参数不够 %s" % args)
                    ship = ship_of(ctx, work)
                    ints, strs, crew = fn(ctx, work, ship, args)
                except AS.Refused as e:
                    log.info("遠征 %s %s：%s", name, args, e)
                    return ctx.send(C_EXPEDITION, u32=[[M.down["error"]], [1]], strs=[[str(e)]])
                push_behavior(ctx, ship, crew)
                ctx.send(C_EXPEDITION, u32=[[M.down[name]], ints], strs=[strs])
                if crew:
                    log.info("遠征 %s %s → %s", name, args, ints)
            handler.__qualname__ = "expedition." + name
            return fn
        return wrap

    @route("sync")
    def sync(ctx, work, ship, args):
        tasks = {slot: EX.task_json(ship, task) for slot, task in EX.tasks(ship).items()}
        return [], [dumps(tasks or [])], ()

    @route("start", 4)
    def start(ctx, work, ship, args):
        task = EX.start(ship, *args[:4])
        commit(ctx, work, ship)
        return [args[0]], [dumps(EX.task_json(ship, task))], task["members"]

    @route("get", 1)
    def get(ctx, work, ship, args):
        wait, got = EX.claim(ship, args[0])
        if not got:
            return [wait], [str(args[0])], ()
        if len(work.get("mails") or []) != len(ctx.session.get("mails") or []):       # 放不下寄了邮件：红点
            ctx.send(C_MAIL, **mail.notice(work))
        task, builder, owned = got["task"], RoleData(ctx.design), {uid: rid for _, uid, rid in instances(work)}
        levels = [(owned[uid], *gain_xp(ctx.design, builder, work, uid, owned[uid], got["exp"])) for uid in task["members"] if uid in owned]
        commit(ctx, work, ship)
        ctx.defer(lambda: ctx.legacy["roles_sync"](None))
        ctx.defer(ctx.legacy["level_messages"])
        ctx.emit("count", what={"expedition_clear": 1, "level_up": sum(new - old for _, old, new in levels)})
        items = [x for pair in got["fixed"] + got["drops"] for x in pair]
        return [task["eid"], task["level"], task["luck"], task["rate"], got["exp"], int(got["great"]), *items], [str(args[0])], task["members"]

    @route("cancel", 1)
    def cancel(ctx, work, ship, args):
        members = EX.cancel(ship, args[0])
        commit(ctx, work, ship)
        return [args[0]], [], members

    @route("list", 1)
    def permit_list(ctx, work, ship, args):
        return EX.permitted(ctx.design, work).get(args[0], []), [str(args[0])], ()

    @route("allList")
    def all_list(ctx, work, ship, args):
        places = sorted(EX.permitted(ctx.design, work).items())
        return [world for world, _ in places], [dumps(eids) for _, eids in places], ()
