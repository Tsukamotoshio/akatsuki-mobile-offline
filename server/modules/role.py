"""角色（PlayerRole）：角色同步、编成的保存和选套。

编成、阵形的规则和存档键见 services/team；整套角色同步 513 见 services/role_sync。这个模块管路由和应答。

上行 PlayerRoleServerCmd(uint cmd, List<uint>, List<string>)；下行 Invoke(uint cmd, List<uint>, List<string>)：
  （客户端把 List<string> 用逗号拼成一个字符串发上来，uid 列表都要按逗号拆）
  261 训练 strs ["目标 uid,素材 uid,…"]（逗号拼成一个字符串，素材个数不限）→ 517 [1 成功 / 0 失败]。成功的话，背包变化（素材身上的装备 / 石英放回倉庫）、货币、
      517 之后是整套角色同步（素材没了，客户端按 513 重建角色表）和等级同步（每个角色实例有一条 Level 实体，训练面板按它读等级）。
      规则见 services/role_training、role_growth、craft；同成同败：校验全过才改存档
  262 觉醒 u32 [是否用成功率道具, 1 普通 / 0 究極覺醒] + strs ["目标 uid,素材 uid,…"] → 518 [1 成功 / 0 失败]。校验没过回 0 什么都不动；
      掷骰失败也回 0，但素材和费用已经没了，所以同样补发背包变化、货币、整套角色同步和等级同步。规则见 services/role_advancing
  264 扩充 [次数] → 520 [新的 max_number]（客户端 MaxNumber = additional + max_number）；失败（BC 不够、到上限）回现在的值。527 AdditionalNumber 不发
  265 解雇 "uid,uid,…" / 272 全部解雇 "uid,uid,…" → 521 [人数, 退的米拉]；失败回 [0, 0]（不回客户端的解雇界面会一直转圈）。先 513 再 521：
      客户端收到 521 就按当前角色表重画列表，被解雇的还在表里的话图标会留着、再点它客户端什么都不发
  270 换装 [装扮 id] + ["uid"] → 528 ["uid"]（先整套角色同步和等级同步，528 一到面板就按 uid 查角色）；没成功也回 528
  273 强化继承 "基础 uid,右边 uid" → 530（客户端不读参数，收到就播特效）；失败也回 530：界面只等这一条，不回会一直 Loading
  274 强化返还 "uid" → 566 [1 成功 / 0 失败]；成功后退回的角色、物品、货币和整套角色同步一起发（规则见 services/role_power）
  267 升级羁绊关系（friendship_unlock 表是空的，没有可解锁的内容，不开放）→ 523 [0]
  268 设羁绊成员 "主角色 uid,成员 uid,…" → 524 [1] + [KizunaModifyData JSON]（role_uid / old_members / new_members / score_list / group_id_list）；
      失败 524 [0]。成员战力分的能力值见 services/strength，规则见 services/kizuna
  271 图鉴 → 529 ["[角色组, …]"]。规则见 services/role_manage
  257 同步 → 513
  258 保存当前套 [单套 JSON] → 514 [套号] + [存下的那套]（没存成就回原来那套，客户端按它显示；不回保存按钮会一直转圈）
  263 选套 [套号] → 519 [套号]
  266 阵形 [x, y, …]（当前选中的那套）→ 522 [整理后的阵形]
  260 锁定 [{同步键: 真假}] → 516 [] + [同样的 JSON，只含认得的角色]；存档 role_locked 存实例 uid（同步键里複製体的序号跨登录会变）
  259 上下船 [{同步键: RoleBehavior}] → 515：编成时把飞行船船员拖进队伍，客户端先发这条让他下船（只发 0 = None）；遠征中的不撤。
      258、263 编进队伍的船员也撤下，另推飞行船 17 [{"remove_crew_list": {uid: true}}]；做的事变了的角色都推 564
  每条应答的 u32 都要有第二组（哪怕是空的）：客户端解析时固定取两组，少一组整条丢掉。

角色实例的增减（发角色、加複製体、消耗一只）在 services/role_instances。
推送 561 SyncRole：u32 [561, 来源]（RoleCreateType：1 普通、2 礼物盒、3 掉落——不是 1 的客户端会弹「获得角色」），
  strs [RoleSyncData JSON，只带变化的实例]，客户端合并进角色表并刷新面板（513 只发「同步完成」事件，面板不刷新）。
562 RemoveRole、563 LvChange、565 SyncCraft 旧实现从来不发（删角色后整表重发 513），用到时再查格式。
"""
import json
import logging
import random

from ..ids import C_AIRSHIP, C_BACKPACK, C_ROLE, S_ROLE
from ..proto import MODULES
from ..services import achievement_count as AN
from ..services import airship as AS
from ..services import bag as B
from ..services import currency as CUR
from ..services import team as TM
from ..services.airship_session import commit, push_behavior, ship_of
from ..services.craft import craft_data
from ..services.role_data import instances
from ..services.role_advancing import advance
from ..services.kizuna import MODIFY_REPLY, RELATION_REPLY, modify_json, set_members
from ..services.role_power import inherit, role_return
from ..services.role_manage import DISBAND_MAX, book, change_avatar, disband, expand
from ..services.strength import attrs
from ..services.role_training import Failed, train
from ..services.role_instances import capacity, full_message
from ..services.role_sync import ADDITIONAL, old_save_extra, push

SYNC, EDIT_TEAM, SELECT_TEAM = 257, 258, 263
EDIT_TEAM_REPLY, SELECT_TEAM_REPLY = 514, 519
CREW_REMOVED = MODULES["airship"].down["OnCrewRemoved"]
ON_OFF_SHIP, SET_LOCKED, DEPLOY = 259, 260, 266
ON_OFF_SHIP_REPLY, SET_LOCKED_REPLY, DEPLOY_REPLY = 515, 516, 522
TRAIN, TRAIN_REPLY = 261, 517
ADVANCE, ADVANCE_REPLY = 262, 518
EXPAND, EXPAND_REPLY = 264, 520
DISBAND, DISBAND_REPLY, ALL_DISBAND = 265, 521, 272
AVATAR, AVATAR_REPLY = 270, 528
RECORDS, RECORDS_REPLY = 271, 529
RELATION, MODIFY_KIZUNA = 267, 268
INHERIT, INHERIT_REPLY = 273, 530
NOT_ALLOWED = 7102                                                 # 文本「不符合条件。」
RETURN, RETURN_REPLY = 274, 566
SAVE_KEYS = ("teams", "role_luck", "craft_extra", "role_book", "kizuna")
# 训练动到的存档键（见 services/role_training）；没有这个键的存档不凭空建。素材不能在编成里，编成名单（deploy / team_sub 和按位置对应的
# deploy_uids / team_sub_uids）只在角色整个没了时清掉，两份一起写回
TRAIN_KEYS = ("roles_owned", "role_dupes", "role_base_gone", "role_uid_override", "role_dupe_serial", "role_lv", "role_attr_bonus",
              "role_luck", "role_locked", "orbments", "equip_items", "role_avatars", *B.STORE,
              "currencies", "craft_swap", "craft_extra", "role_book", "kizuna", "star_plates", "_orbment_dirty",
              "backpack_buys", "ship_bonus", "deploy", "team_sub", "deploy_uids", "team_sub_uids")
# 觉醒还动：装备熟练度、装扮收藏、出战 / 替补名单里的角色 id（旧实现也读写这两个键，改的只是旧 id → 新 id）
ADVANCE_KEYS = ("equip_lv", "equip_ovr", "avatar_unlock", "avatar_lv", "deploy", "team_sub")
EXPAND_KEYS = ("currencies", "role_max_extra", "ship_bonus")
POWER_KEYS = ("kizuna", "role_max_extra", "star_plates")
ALL_KEYS = (*TRAIN_KEYS, *ADVANCE_KEYS, *POWER_KEYS)
SHIP_KEYS = (*TM.KEYS, *AS.KEYS)
log = logging.getLogger(__name__)


def set_locked(state, raw):
    """锁定开关：{同步键: 真假} → (新的 role_locked, 回给客户端的 JSON)。认不出的同步键跳过。"""
    try:
        wanted = json.loads(raw) if raw else {}
    except ValueError:
        wanted = {}
    if not isinstance(wanted, dict):
        wanted = {}
    by_pid = {str(pid): uid for pid, uid, _ in instances(state)}
    locked, echo = set(state.get("role_locked") or []), {}
    for pid, on in wanted.items():
        uid = by_pid.get(str(pid))
        if uid:
            (locked.add if on else locked.discard)(uid)
            echo[str(pid)] = bool(on)
    return sorted(locked), json.dumps(echo, separators=(",", ":"))


def off_ship_uids(state, raw):
    """上下船请求里要下船（RoleBehavior 0）的实例 uid。"""
    try:
        wanted = json.loads(raw) if raw else {}
    except ValueError:
        wanted = {}
    by_pid = {str(pid): uid for pid, uid, _ in instances(state)}
    return [by_pid[str(pid)] for pid, behavior in (wanted.items() if isinstance(wanted, dict) else ())
            if str(pid) in by_pid and not behavior]


def register(router):
    def work_copy(ctx, keys):
        return ctx.work(keys, read=(AS.KEY, *TM.READ))

    def finish(ctx, work, result):
        """写回会话，推背包和货币。"""
        ctx.put_work(work)
        if result.get("changes"):
            u32, u64, strs = B.change_rpcs(work, result["changes"], B.equipped_slots(work.get("orbments")))
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        for update in result.get("updates", ()):
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)

    def board(ctx, change):
        """改编成（change(存档, 遠征中的 uid)），编进主编成的船员下船。返回 change 的结果。"""
        work = ctx.work(SHIP_KEYS, read=AS.READ)
        ship, before = ship_of(ctx, work), TM.positions(work)
        result = change(work, AS.away(work))
        now = TM.positions(work)
        off_ship(ctx, work, ship, now, {**before, **now} if now != before else ())
        return result

    def off_ship(ctx, work, ship, uids, moved=()):
        """uids 下船。moved：编成也变了的。"""
        gone, touched = ship.leave(uids)
        ctx.put_work(work)
        commit(ctx, work, ship)
        if gone:
            ctx.send(C_AIRSHIP, u32=[[CREW_REMOVED], []], strs=[[json.dumps({"remove_crew_list": dict.fromkeys(gone, True)}, separators=(",", ":"))]])
        push_behavior(ctx, ship, sorted({*moved, *touched}))

    @router.route(S_ROLE, SYNC)
    def sync(ctx, rpc):
        if not ctx.session.get("role_fit_migrated"):               # 老存档一次性：栏位垫到装得下现有的角色
            ctx.put("role_fit_migrated", 1)
            ctx.put("role_max_extra", old_save_extra(ctx.session))
        push(ctx, orbments=False, levels=False)

    @router.route(S_ROLE, EDIT_TEAM)
    def edit_team(ctx, rpc):
        raw = rpc.strs[0][0] if rpc.strs and rpc.strs[0] else ""
        team = board(ctx, lambda s, away: TM.edit(s, raw, away))
        ctx.send(C_ROLE, u32=[[EDIT_TEAM_REPLY], [ctx.state("teams")["select"]]], strs=[[team]])

    @router.route(S_ROLE, SELECT_TEAM)
    def select(ctx, rpc):
        no = min(max(rpc.u32[1][0] if len(rpc.u32) > 1 and rpc.u32[1] else 1, 1), TM.SETS)
        board(ctx, lambda s, away: TM.select(s, no, away))
        ctx.send(C_ROLE, u32=[[SELECT_TEAM_REPLY], [no]], strs=[[""]])

    @router.route(S_ROLE, TRAIN)
    def train_req(ctx, rpc):
        uids = [u for text in (rpc.strs[0] if rpc.strs and rpc.strs[0] else ()) for u in text.split(",") if u]   # 客户端把 uid 列表用逗号拼成一个字符串
        work = work_copy(ctx, TRAIN_KEYS)
        try:
            result = train(ctx.design, work, uids[0] if uids else "", uids[1:], craft_data(ctx.design, ctx.session), random)
        except Failed as e:
            log.info("训练失败：%s（请求 %r）", e, rpc.strs)
            return ctx.send(C_ROLE, u32=[[TRAIN_REPLY], [0]], strs=[[""]])
        except Exception:                                # 工作副本丢掉就行；不回 517 客户端的训练按钮会一直转圈
            log.exception("训练出错（请求 %r）", rpc.strs)
            return ctx.send(C_ROLE, u32=[[TRAIN_REPLY], [0]], strs=[[""]])
        finish(ctx, work, result)
        ctx.send(C_ROLE, u32=[[TRAIN_REPLY], [1]], strs=[[""]])
        push(ctx)
        ctx.emit("count", what={"train": 1, "level_up": result["level"] - result["old_level"],
                                "train_mishi": int(any(rid in AN.mishi(ctx.design) for _, rid in result["consumed"]))})

    @router.route(S_ROLE, ADVANCE)
    def advance_req(ctx, rpc):
        flags = list(rpc.u32[1]) if len(rpc.u32) > 1 else []
        if len(flags) < 2:                                  # 参数不全：不猜是普通还是特殊
            log.info("觉醒失败：参数不全 %r", rpc.u32)
            return ctx.send(C_ROLE, u32=[[ADVANCE_REPLY], [0]], strs=[[""]])
        uids = [u for text in (rpc.strs[0] if rpc.strs and rpc.strs[0] else ()) for u in text.split(",") if u]
        work = work_copy(ctx, TRAIN_KEYS + ADVANCE_KEYS)
        try:
            result = advance(ctx.design, work, uids[0] if uids else "", uids[1:], not flags[1], craft_data(ctx.design, ctx.session))
        except Failed as e:
            log.info("觉醒失败：%s（请求 %r）", e, rpc.strs)
            return ctx.send(C_ROLE, u32=[[ADVANCE_REPLY], [0]], strs=[[""]])
        except Exception:
            log.exception("觉醒出错（请求 %r）", rpc.strs)
            return ctx.send(C_ROLE, u32=[[ADVANCE_REPLY], [0]], strs=[[""]])
        finish(ctx, work, result)
        ctx.send(C_ROLE, u32=[[ADVANCE_REPLY], [1 if result["ok"] else 0]], strs=[[""]])
        push(ctx)
        ctx.emit("count", what=AN.awakened(ctx.design, result))

    @router.route(S_ROLE, EXPAND)
    def expand_req(ctx, rpc):
        times = rpc.u32[1][0] if len(rpc.u32) > 1 and rpc.u32[1] else 1
        max_number = capacity(ctx.session) - ADDITIONAL
        work = work_copy(ctx, EXPAND_KEYS)
        try:
            result = expand(work, times)
        except Failed as e:
            log.info("扩充角色栏失败：%s", e)
            return ctx.send(C_ROLE, u32=[[EXPAND_REPLY], [max_number]], strs=[[""]])
        except Exception:
            log.exception("扩充角色栏出错")
            return ctx.send(C_ROLE, u32=[[EXPAND_REPLY], [max_number]], strs=[[""]])
        finish(ctx, work, result)
        ctx.send(C_ROLE, u32=[[EXPAND_REPLY], [result["capacity"] - ADDITIONAL]], strs=[[""]])

    def disband_req(ctx, rpc, limit):
        uids = [u for text in (rpc.strs[0] if rpc.strs and rpc.strs[0] else ()) for u in text.split(",") if u]
        work = work_copy(ctx, TRAIN_KEYS)
        try:
            result = disband(ctx.design, work, uids, limit)
        except Failed as e:
            log.info("解雇失败：%s（请求 %r）", e, rpc.strs)
            return ctx.send(C_ROLE, u32=[[DISBAND_REPLY], [0, 0]], strs=[[""]])
        except Exception:
            log.exception("解雇出错（请求 %r）", rpc.strs)
            return ctx.send(C_ROLE, u32=[[DISBAND_REPLY], [0, 0]], strs=[[""]])
        finish(ctx, work, result)
        push(ctx)
        ctx.send(C_ROLE, u32=[[DISBAND_REPLY], [result["count"], result["mira"]]], strs=[[""]])

    router.route(S_ROLE, DISBAND)(lambda ctx, rpc: disband_req(ctx, rpc, DISBAND_MAX))
    router.route(S_ROLE, ALL_DISBAND)(lambda ctx, rpc: disband_req(ctx, rpc, None))

    @router.route(S_ROLE, AVATAR)
    def avatar_req(ctx, rpc):
        avatar = rpc.u32[1][0] if len(rpc.u32) > 1 and rpc.u32[1] else 0
        uid = rpc.strs[0][0].split(",")[0] if rpc.strs and rpc.strs[0] else ""
        work = work_copy(ctx, TRAIN_KEYS + ADVANCE_KEYS)
        try:
            change_avatar(ctx.design, work, uid, avatar)
        except Failed as e:
            log.info("换装失败：%s（请求 %r %r）", e, rpc.u32, rpc.strs)
            return ctx.send(C_ROLE, u32=[[AVATAR_REPLY], []], strs=[[uid]])
        except Exception:
            log.exception("换装出错")
            return ctx.send(C_ROLE, u32=[[AVATAR_REPLY], []], strs=[[uid]])
        ctx.put_work(work)
        push(ctx)
        ctx.send(C_ROLE, u32=[[AVATAR_REPLY], []], strs=[[uid]])

    @router.route(S_ROLE, RETURN)
    def return_req(ctx, rpc):
        uid = (rpc.strs[0][0] if rpc.strs and rpc.strs[0] else "").split(",")[0]
        work = work_copy(ctx, ALL_KEYS)
        try:
            result = role_return(ctx.design, work, uid, craft_data(ctx.design, ctx.session))
        except Failed as e:
            log.info("强化返还失败：%s（请求 %r）", e, rpc.strs)
            return ctx.send(C_ROLE, u32=[[RETURN_REPLY], [0]], strs=[[""]])
        except Exception:
            log.exception("强化返还出错（请求 %r）", rpc.strs)
            return ctx.send(C_ROLE, u32=[[RETURN_REPLY], [0]], strs=[[""]])
        finish(ctx, work, result)
        push(ctx)
        ctx.send(C_ROLE, u32=[[RETURN_REPLY], [1]], strs=[[""]])

    @router.route(S_ROLE, INHERIT)
    def inherit_req(ctx, rpc):
        uids = [u for text in (rpc.strs[0] if rpc.strs and rpc.strs[0] else ()) for u in text.split(",") if u]
        work = work_copy(ctx, ALL_KEYS)
        try:
            result = inherit(ctx.design, work, uids[0] if uids else "", uids[1] if len(uids) > 1 else "")
        except Failed as e:
            log.info("强化继承失败：%s（请求 %r）", e, rpc.strs)
            index, u32, strs = full_message(NOT_ALLOWED)
            ctx.send(index, u32=u32, strs=strs)
            return ctx.send(C_ROLE, u32=[[INHERIT_REPLY], []], strs=[[""]])     # 界面只等这条应答，不回会一直 Loading
        except Exception:
            log.exception("强化继承出错（请求 %r）", rpc.strs)
            return ctx.send(C_ROLE, u32=[[INHERIT_REPLY], []], strs=[[""]])
        finish(ctx, work, result)
        push(ctx)
        ctx.send(C_ROLE, u32=[[INHERIT_REPLY], []], strs=[[""]])

    @router.route(S_ROLE, RELATION)
    def relation_req(ctx, rpc):
        ctx.send(C_ROLE, u32=[[RELATION_REPLY], [0]], strs=[[""]])

    @router.route(S_ROLE, MODIFY_KIZUNA)
    def kizuna_req(ctx, rpc):
        uids = [u for text in (rpc.strs[0] if rpc.strs and rpc.strs[0] else ()) for u in text.split(",") if u]
        work = work_copy(ctx, ("kizuna",))
        try:
            result = set_members(ctx.design, work, uids[0] if uids else "", uids[1:], lambda uid, rid: attrs(ctx.design, ctx.session, uid, rid))
        except Failed as e:
            log.info("设羁绊成员失败：%s（请求 %r）", e, rpc.strs)
            return ctx.send(C_ROLE, u32=[[MODIFY_REPLY], [0]], strs=[[""]])
        except Exception:
            log.exception("设羁绊成员出错（请求 %r）", rpc.strs)
            return ctx.send(C_ROLE, u32=[[MODIFY_REPLY], [0]], strs=[[""]])
        ctx.put("kizuna", work.get("kizuna", {}))
        ctx.send(C_ROLE, u32=[[MODIFY_REPLY], [1]], strs=[[modify_json(result)]])

    @router.route(S_ROLE, RECORDS)
    def records_req(ctx, rpc):
        view = dict(ctx.session)
        groups = book(ctx.design, view)
        ctx.put("role_book", view["role_book"])
        ctx.send(C_ROLE, u32=[[RECORDS_REPLY], []], strs=[[json.dumps(groups, separators=(",", ":"))]])

    @router.route(S_ROLE, DEPLOY)
    def deploy_req(ctx, rpc):
        work = ctx.work(TM.KEYS, read=TM.ROLE_KEYS)
        slots = TM.deploy(work, rpc.u32[1] if len(rpc.u32) > 1 else ())
        ctx.put_work(work)
        ctx.send(C_ROLE, u32=[[DEPLOY_REPLY], slots], strs=[[""]])

    @router.route(S_ROLE, SET_LOCKED)
    def lock(ctx, rpc):
        raw = rpc.strs[0][0] if rpc.strs and rpc.strs[0] else ""
        locked, echo = set_locked(ctx.session, raw)
        ctx.put("role_locked", locked)
        ctx.send(C_ROLE, u32=[[SET_LOCKED_REPLY], []], strs=[[echo]])

    @router.route(S_ROLE, ON_OFF_SHIP)
    def on_off_ship(ctx, rpc):
        raw = rpc.strs[0][0] if rpc.strs and rpc.strs[0] else ""
        uids = off_ship_uids(ctx.session, raw)
        if uids:
            work = ctx.work(AS.KEYS, read=AS.READ)
            off_ship(ctx, work, ship_of(ctx, work), uids)
        ctx.send(C_ROLE, u32=[[ON_OFF_SHIP_REPLY], []], strs=[[""]])
