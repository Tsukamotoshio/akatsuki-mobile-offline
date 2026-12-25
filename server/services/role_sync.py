"""整套角色同步（PlayerRole 513）和跟着它走的：新角色自带的石英、导力器同步、等级同步。角色表变了的请求都调 push。

513 是 DataSegment：先一条片数，再每片一条 [这一片, 编成]；编成（5 套拼成的 JSON 数组）只放在最后一片，其余给空串。
RoleSyncData 的 team_select 从 1 起算（客户端 TeamSelect = team_select - 1，给 0 会越界）；
客户端 MaxNumber = max_number + additional_number，MaxCapacity = additional_number + 200，所以 additional 固定给 800（上限 1000）。
"""
import json

from ..core.context import utf8_chunks
from ..ids import C_BACKPACK, C_ORBMENT, C_ROLE
from . import airship as AS
from . import bag as B
from . import level as LV
from . import team as TM
from .craft import craft_data
from .orbment import Orbments
from .role_data import RoleData
from .role_instances import BASE_MAX, EXTRA_MAX, capacity, instances

SYNC_REPLY, ORBMENT_SYNC = 513, 512
ADDITIONAL = 800
FIT_KEYS, FIT_READ = ("orbments", *B.STORE), (*TM.ROLE_KEYS, "backpack_buys", "ship_bonus")


def _segment(index, cmd, payload, tail=None):
    """DataSegment：片数，再各片。tail 给了就附在最后一片后面（其余片给空串）。"""
    chunks = utf8_chunks(payload)
    extra = lambda i: [] if tail is None else [tail if i == len(chunks) - 1 else ""]
    return [(index, [[cmd], []], [[str(len(chunks))]])] + \
        [(index, [[cmd], []], [[c] + extra(i)]) for i, c in enumerate(chunks)]


def fit(design, s):
    """给新角色装上自带的石英（要在算属性之前）。装了就返回背包变化的包（send 的参数），没有给 None。"""
    got = Orbments(design).fit_defaults(s, B.Rules(design))
    if not got:
        return None
    equipped = B.equipped_slots(s["orbments"])
    u32, u64, strs = B.change_rpcs(s, B.slot_changes(s, got, equipped), equipped)
    return {"u32": u32, "u64": u64, "strs": strs}


def messages(design, s, orbments=False):
    """[(模块哈希, u32, strs)]。orbments：角色有增减，跟着重发导力器（否则新角色没有导力器）；旧代码发的角色看 _orbment_dirty。"""
    teams = TM.load(s)
    data = {"roles_data": RoleData(design).payload(s, AS.behaviors(s)), "craft_data": craft_data(design, s),
            "max_number": capacity(s) - ADDITIONAL, "additional_number": ADDITIONAL,
            "deployment": teams["deploy"], "team_select": teams["select"]}
    out = _segment(C_ROLE, SYNC_REPLY, json.dumps(data, ensure_ascii=False, separators=(",", ":")), tail="[" + ",".join(teams["sets"]) + "]")
    if s.pop("_orbment_dirty", False) or orbments:
        out += _segment(C_ORBMENT, ORBMENT_SYNC, Orbments(design).payload(s)[0])
    return out


def push(ctx, orbments=True, levels=True):
    """这次请求动了角色：提交之后重发整套。levels：每个实例有一条 Level 实体，面板按它读等级，缺了客户端报错。"""
    work = ctx.work(FIT_KEYS, read=FIT_READ)
    bag = fit(ctx.design, work)
    ctx.put_work(work)                                             # 没发石英也可能补记了「没装」，不存的话下次会当成新入队的再发
    if bag:
        ctx.send(C_BACKPACK, **bag)
    ctx.defer(lambda: messages(ctx.design, ctx.session, orbments or bool(bag)))
    if levels:
        ctx.defer(lambda: LV.messages(ctx.design, ctx.session))


def old_save_extra(s):
    """老存档的角色比栏位多：已扩充数要垫到多少才装得下（5 个一档）。"""
    return max(int(s.get("role_max_extra") or 0), min(EXTRA_MAX, -(-(len(instances(s)) - BASE_MAX) // 5) * 5))
