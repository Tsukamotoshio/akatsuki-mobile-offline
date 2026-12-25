"""角色（PlayerRole）：角色同步、编成的保存和选套。

手游有 TEAM_SETS 套编成（客户端 RoleDefine.MAX_TEAM_NUMBER = 5；SelectTeam 只接受下标 0–4），
旧实现照 PC 版只存一套（deploy / team_sub / deploy_uids，战斗按它开）。这里存全部 5 套，
并让旧实现那一套始终等于"最后一次成功交给它的那套"（pc）：
  存档键 teams = {"select": 当前选中第几套, "pc": 旧实现存着第几套, "sets": [每套的 JSON 文本 × 5],
                 "deploy": [每套的阵形 × 5]}
  套号从 1 起算；一套的 JSON 是 [[先发 uid × 4], [替补 uid × 4]]，空位是 null。
select 和 pc 平时相同；选了空套、或旧实现拒绝保存（队员正在遠征）时不同——这时旧实现那套只写回 pc 的位置。
阵形：4 个先发各站一格，存成 [x1, y1, x2, y2, …]（7 列 × 6 行，客户端格号 = y × 7 + x）。手游每套编成各有一份
（PlayerRole._deployment 是 List<List<int>>；522 应答整个替换当前选中那套，反汇编 HandleServerTeamDeployment）。
旧实现只存一份（deploy_slots，战斗按它站位），跟着 pc 走：pc 那套的阵形改了、或 pc 换到别的套，就交给旧实现。

每个角色的 RoleData 由 services/role_data 从手游表和存档拼（behavior 由旧实现补，飞行船模块没迁）；
战技数据、栏位数、阵形暂时由旧实现提供（ctx.legacy 里的函数，legacy_bridge.LegacyConn.providers），以后逐个换掉。
这个模块管同步的信封和编成。

上行 PlayerRoleServerCmd(uint cmd, List<uint>, List<string>)；下行 Invoke(uint cmd, List<uint>, List<string>)：
  （客户端把 List<string> 用逗号拼成一个字符串发上来，uid 列表都要按逗号拆）
  261 训练 strs ["目标 uid,素材 uid,…"]（逗号拼成一个字符串，素材 1 – 5 个）→ 517 [1 成功 / 0 失败]。成功的话，背包变化（素材身上的装备 / 石英放回倉庫）、货币、
      517 之后是整套角色同步（素材没了，客户端按 513 重建角色表）和等级同步（每个角色实例有一条 Level 实体，训练面板按它读等级）。
      规则见 services/role_training、role_growth、craft；同成同败：校验全过才改存档
  262 觉醒 u32 [是否用成功率道具, 1 普通 / 0 究極覺醒] + strs ["目标 uid,素材 uid,…"] → 518 [1 成功 / 0 失败]。校验没过回 0 什么都不动；
      掷骰失败也回 0，但素材和费用已经没了，所以同样补发背包变化、货币、整套角色同步和等级同步。规则见 services/role_advancing
  264 扩充 [次数] → 520 [新的 max_number]（客户端 MaxNumber = additional + max_number）；失败（BC 不够、到上限）回现在的值。527 AdditionalNumber 不发
  265 解雇 "uid,uid,…" / 272 全部解雇 "uid,uid,…" → 521 [人数, 退的米拉]；失败回 [0, 0]（不回客户端的解雇界面会一直转圈）。先 513 再 521：
      客户端收到 521 就按当前角色表重画列表，被解雇的还在表里的话图标会留着、再点它客户端什么都不发
  270 换装 [装扮 id] + ["uid"] → 528 ["uid"]（先整套角色同步和等级同步，528 一到面板就按 uid 查角色）；没成功也回 528
  273 强化继承 "基础 uid,右边 uid" → 530（客户端不读参数，收到就播特效）；失败回 65535 [1]
  274 强化返还 "uid" → 566 [1 成功 / 0 失败]；成功后退回的角色、物品、货币和整套角色同步一起发（规则见 services/role_power）
  267 升级羁绊关系（friendship_unlock 表是空的，没有可解锁的内容，不开放）→ 523 [0]
  268 设羁绊成员 "主角色 uid,成员 uid,…" → 524 [1] + [KizunaModifyData JSON]（role_uid / old_members / new_members / score_list / group_id_list）；
      失败 524 [0]。成员战力分的能力值由桥 member_attrs 算，规则见 services/kizuna
  271 图鉴 → 529 ["[角色组, …]"]。规则见 services/role_manage
  257 同步 → 513：先一条片数，再每片一条 [这一片, 编成]；编成（5 套拼成的 JSON 数组）只放在最后一片，其余给空串
  258 保存当前套 [单套 JSON] → 514 [套号] + [存下的那套]（没存成就回原来那套，客户端按它显示）
  263 选套 [套号] → 519 [套号]
  266 阵形 [x, y, …]（当前选中的那套）→ 522 [整理后的阵形]。整理照旧实现：格子越界、重复的去掉，不足 4 格按默认位置
      补齐（少于 4 人的队伍只发人数那么多对；两人同格时客户端找不到图标，保存会一直转圈）
  260 锁定 [{同步键: 真假}] → 516 [] + [同样的 JSON，只含认得的角色]；存档 role_locked 存实例 uid（同步键里複製体的序号跨登录会变）
  259 上下船 [{同步键: RoleBehavior}] → 515：编成时把飞行船船员拖进队伍，客户端先发这条让他下船（只发 0 = None）。
      撤下船员是飞行船的事，还在旧实现（遠征中的不撤）
  每条应答的 u32 都要有第二组（哪怕是空的）：客户端解析时固定取两组，少一组整条丢掉（旧实现的 516 就是这样）。
RoleSyncData 的 team_select 从 1 起算（客户端 TeamSelect = team_select - 1，给 0 会越界）。

角色实例的增减（发角色、加複製体、消耗一只）在 services/role_instances（规则写在那里），这里重新导出。
推送 561 SyncRole：u32 [561, 来源]（RoleCreateType：1 普通、2 礼物盒、3 掉落——不是 1 的客户端会弹「获得角色」），
  strs [RoleSyncData JSON，只带变化的实例]，客户端合并进角色表并刷新面板（513 只发「同步完成」事件，面板不刷新）。
562 RemoveRole、563 LvChange、565 SyncCraft 旧实现从来不发（删角色后整表重发 513），用到时再查格式。
"""
import json
import logging
import random

from ..core.context import utf8_chunks
from ..ids import C_BACKPACK, C_GENERAL, C_ORBMENT, C_ROLE, S_ROLE
from ..services import achievement_count as AN
from ..services import bag as B
from ..services import currency as CUR
from ..services.role_data import GIFT_BOX, ITEM_DROP, NORMAL, SYNC_ROLE, RoleData, instances, sync_role_message
from ..services.role_advancing import advance
from ..services.kizuna import MODIFY_REPLY, RELATION_REPLY, modify_json, set_members
from ..services.role_power import inherit, role_return
from ..services.role_manage import DISBAND_MAX, book, change_avatar, disband, expand
from ..services.role_training import Failed, train
from ..services.role_instances import (full_message, BASE_MAX, EXTRA_MAX, FULL, NEW, OWNED, TEAM_SIZE, add_dupes, capacity, consume,  # noqa: F401
                                       grant, slots_left)

SYNC, EDIT_TEAM, SELECT_TEAM = 257, 258, 263
SYNC_REPLY, EDIT_TEAM_REPLY, SELECT_TEAM_REPLY = 513, 514, 519
ORBMENT_SYNC = 512
TEAM_SETS = 5
SHOW_MSG, ROLE_FULL_TEXT = 530, 83
EMPTY_TEAM = "[[null,null,null,null],[null,null,null,null]]"
ON_OFF_SHIP, SET_LOCKED, DEPLOY = 259, 260, 266
ON_OFF_SHIP_REPLY, SET_LOCKED_REPLY, DEPLOY_REPLY = 515, 516, 522
COLUMNS, ROWS = 7, 6
DEFAULT_DEPLOY = [0, 2, 1, 2, 2, 2, 3, 2]             # 先发第 i 个站中间一行第 i 格（旧实现的默认）
TRAIN, TRAIN_REPLY = 261, 517
ADVANCE, ADVANCE_REPLY = 262, 518
EXPAND, EXPAND_REPLY = 264, 520
DISBAND, DISBAND_REPLY, ALL_DISBAND = 265, 521, 272
AVATAR, AVATAR_REPLY = 270, 528
RECORDS, RECORDS_REPLY = 271, 529
RELATION, MODIFY_KIZUNA = 267, 268
INHERIT, INHERIT_REPLY = 273, 530
RETURN, RETURN_REPLY = 274, 566
ERROR = 65535
SAVE_KEYS = ("teams", "role_luck", "craft_extra", "role_book", "kizuna")
# 训练动到的存档键（见 services/role_training）；没有这个键的存档不凭空建。素材不能在编成里，编成名单（deploy / team_sub 和按位置对应的
# deploy_uids / team_sub_uids）只在角色整个没了时清掉，两份一起写回
TRAIN_KEYS = ("roles_owned", "role_dupes", "role_base_gone", "role_uid_override", "role_dupe_serial", "role_lv", "role_attr_bonus",
              "role_luck", "role_locked", "orbments", "equip_items", *B.STORE,
              "currencies", "craft_swap", "craft_extra", "role_book", "kizuna", "star_plates", "_orbment_dirty",
              "backpack_buys", "ship_bonus", "deploy", "team_sub", "deploy_uids", "team_sub_uids")
# 觉醒还动：装备熟练度、装扮收藏、出战 / 替补名单里的角色 id（旧实现也读写这两个键，改的只是旧 id → 新 id）
ADVANCE_KEYS = ("equip_lv", "equip_ovr", "avatar_unlock", "avatar_lv", "deploy", "team_sub")
EXPAND_KEYS = ("currencies", "role_max_extra", "ship_bonus")
POWER_KEYS = ("avatar_lv", "kizuna", "role_max_extra", "star_plates")
KIZUNA_KEYS = ("kizuna",)
ROLE_KEYS = ("roles_owned", "role_dupes", "role_base_gone", "role_uid_override")        # 只读：认实例                  # 返还 / 继承还动：装扮等级、羁绊成员（3d 的存档键）
log = logging.getLogger(__name__)


def is_empty(team):
    """一套编成（JSON 文本）里一个人都没有。读不出来的也算空。"""
    try:
        rows = json.loads(team)
    except ValueError:
        return True
    return not any(uid for row in rows if isinstance(row, list) for uid in row)


def _same(a, b):
    """两套编成（JSON 文本）内容相同，不看空白和写法。"""
    try:
        return json.loads(a) == json.loads(b)
    except ValueError:
        return a == b


def normalize_deploy(slots):
    """阵形整理成 4 个不重复、在格子里的位置（照旧实现）。"""
    try:
        vals = [int(v) for v in slots or []]
    except (TypeError, ValueError):
        vals = []
    pairs = []
    candidates = [(vals[i], vals[i + 1]) for i in range(0, len(vals) - 1, 2)]
    fill = [(DEFAULT_DEPLOY[i], DEFAULT_DEPLOY[i + 1]) for i in range(0, len(DEFAULT_DEPLOY), 2)]
    fill += [(x, y) for y in range(ROWS) for x in range(COLUMNS)]
    for x, y in candidates:
        if len(pairs) < TEAM_SIZE and 0 <= x < COLUMNS and 0 <= y < ROWS and (x, y) not in pairs:
            pairs.append((x, y))
    for cell in fill:
        if len(pairs) >= TEAM_SIZE:
            break
        if cell not in pairs:
            pairs.append(cell)
    return [v for cell in pairs for v in cell]


def load_teams(saved, legacy_team, legacy_deploy=DEFAULT_DEPLOY):
    """存档里的 teams → 可用的 teams，并把旧实现存着的那套（和它的阵形）写回它所在的位置。

    形状不对的当没有（第 1 套 = 旧实现那套，其余为空）。早期存档存了 8 套，只取前 5 套；
    没有 pc 的更早的存档，旧实现存的就是选中那套。没有阵形的存档（3b 以前）各套都用旧实现那份。
    """
    sets = saved.get("sets") if isinstance(saved, dict) else None
    if isinstance(sets, list) and len(sets) >= TEAM_SETS and all(isinstance(t, str) for t in sets):
        no = lambda key, default: saved[key] if type(saved.get(key)) is int and 1 <= saved[key] <= TEAM_SETS else default
        select = no("select", 1)
        teams = {"select": select, "pc": no("pc", select), "sets": list(sets[:TEAM_SETS])}
    else:
        teams = {"select": 1, "pc": 1, "sets": [EMPTY_TEAM] * TEAM_SETS}
    if not _same(teams["sets"][teams["pc"] - 1], legacy_team):
        # 旧实现那套和记着的位置对不上。多半是"交给旧实现"和"记下 pc"两次落盘之间停了服：
        # 它其实是另一套（先看选中的那套），那就只改 pc，不拿它去盖别的套
        order = [teams["select"]] + list(range(1, TEAM_SETS + 1))
        match = next((no for no in order if _same(teams["sets"][no - 1], legacy_team)), None)
        if match and not is_empty(legacy_team):
            teams["pc"] = match
    teams["sets"][teams["pc"] - 1] = legacy_team
    deploy = saved.get("deploy") if isinstance(saved, dict) else None
    if not (isinstance(deploy, list) and len(deploy) >= TEAM_SETS and all(isinstance(d, list) for d in deploy)):
        deploy = [legacy_deploy] * TEAM_SETS
    teams["deploy"] = [normalize_deploy(d) for d in deploy[:TEAM_SETS]]
    teams["deploy"][teams["pc"] - 1] = normalize_deploy(legacy_deploy)
    return teams


def save_team(teams, raw, legacy):
    """保存当前选中的那套，返回应答里要发的那套。旧实现没收下（坏数据、空队、队员在遠征）就什么都不改。"""
    no = teams["select"]
    stored = legacy["save_team"](raw)
    if stored is not None:
        if teams["pc"] != no:                        # 旧实现换成了这一套：阵形也跟过去，否则下次读回会被旧的那份盖掉
            legacy["save_deployment"](teams["deploy"][no - 1])
        teams["sets"][no - 1], teams["pc"] = stored, no
    return teams["sets"][no - 1]


def select_team(teams, no, legacy):
    """选第 no 套。这套有人、旧实现存的又不是它，就交给旧实现（战斗按旧实现那套开）；收下了才改 pc。"""
    teams["select"] = no
    team = teams["sets"][no - 1]
    if teams["pc"] == no or is_empty(team):
        return
    stored = legacy["save_team"](team)
    if stored is not None:                           # 旧实现会滤掉已经不在的角色，以它存下的为准
        teams["sets"][no - 1], teams["pc"] = stored, no
        legacy["save_deployment"](teams["deploy"][no - 1])


def deploy(teams, slots, legacy):
    """当前选中那套的阵形；那套正是旧实现存着的就一起交给它。返回这套现在的阵形。
    空的、个数是单数的、不是整数的不收（照旧实现），回原来的。"""
    no = teams["select"]
    try:
        ok = len(slots) >= 2 and len(slots) % 2 == 0 and all(int(v) == v for v in slots)
    except (TypeError, ValueError):
        ok = False
    if not ok:
        return teams["deploy"][no - 1]
    slots = normalize_deploy(slots)
    teams["deploy"][no - 1] = slots
    if teams["pc"] == no:
        legacy["save_deployment"](slots)
    return slots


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


def _segment(index, cmd, payload, tail=None):
    """DataSegment：片数，再各片。tail 给了就附在最后一片后面（其余片给空串）。"""
    chunks = utf8_chunks(payload)
    extra = lambda i: [] if tail is None else [tail if i == len(chunks) - 1 else ""]
    return [(index, [[cmd], []], [[str(len(chunks))]])] + \
        [(index, [[cmd], []], [[c] + extra(i)]) for i, c in enumerate(chunks)]


def sync_messages(design, state, legacy, teams=None):
    """整套角色同步 → (teams, [(模块哈希, u32, strs)])。state 是会话状态（除了给新角色装自带石英，只读）。
    会话中途重推（发角色、觉醒之后）也用它。teams 给了就用它（调用方已经读过、要在同一个事务里存）。"""
    teams = teams or load_teams(state.get("teams"), legacy["team"](), legacy["deployment"]())
    legacy["fit_quartz"]()                           # 新角色自带的石英，要在算属性之前装好
    max_number, additional = legacy["capacity"]()     # 旧实现会在这里做一次性的栏位迁移，所以先调它再读存档
    roles = RoleData(design).payload(state, legacy["role_extra"])
    data = {"roles_data": roles, "craft_data": legacy["craft_data"](),
            "max_number": max_number, "additional_number": additional,
            "deployment": teams["deploy"],
            "team_select": teams["select"]}
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    msgs = _segment(C_ROLE, SYNC_REPLY, payload, tail="[" + ",".join(teams["sets"]) + "]")
    orbments = legacy["orbment_resync"]()            # 角色有增减时旧实现要求紧跟着重发导力器（否则新角色没有导力器）
    if orbments is not None:
        msgs += _segment(C_ORBMENT, ORBMENT_SYNC, orbments)
    return teams, msgs


def update_message(design, s, uids, source=NORMAL, extra=None):
    """561（拼法在 services/role_data.sync_role_message，背包模块穿脱装备也用）。"""
    return sync_role_message(design, s, uids, source, extra)


def _work_copy(ctx, keys):
    """这次请求要改的存档键的副本（会话里有的才拷）。不走 ctx.state：它的工作副本出错时也会被提交，这里要成功了才 ctx.put。"""
    return ctx.work(keys, read=("conquering", "arena"))


def register(router):
    def teams_of(ctx):
        return load_teams(ctx.state("teams"), ctx.legacy["team"](), ctx.legacy["deployment"]())

    @router.route(S_ROLE, SYNC)
    def sync(ctx, rpc):
        teams, msgs = sync_messages(ctx.design, ctx.session, ctx.legacy)
        ctx.put("teams", teams)
        for index, u32, strs in msgs:
            ctx.send(index, u32=u32, strs=strs)

    @router.route(S_ROLE, EDIT_TEAM)
    def edit_team(ctx, rpc):
        teams = teams_of(ctx)
        raw = rpc.strs[0][0] if rpc.strs and rpc.strs[0] else ""
        team = save_team(teams, raw, ctx.legacy)
        ctx.put("teams", teams)
        ctx.send(C_ROLE, u32=[[EDIT_TEAM_REPLY], [teams["select"]]], strs=[[team]])

    @router.route(S_ROLE, SELECT_TEAM)
    def select(ctx, rpc):
        teams = teams_of(ctx)
        no = rpc.u32[1][0] if len(rpc.u32) > 1 and rpc.u32[1] else 1
        no = min(max(no, 1), TEAM_SETS)
        select_team(teams, no, ctx.legacy)
        ctx.put("teams", teams)
        ctx.send(C_ROLE, u32=[[SELECT_TEAM_REPLY], [no]], strs=[[""]])

    @router.route(S_ROLE, TRAIN)
    def train_req(ctx, rpc):
        uids = [u for text in (rpc.strs[0] if rpc.strs and rpc.strs[0] else ()) for u in text.split(",") if u]   # 客户端把 uid 列表用逗号拼成一个字符串
        work = _work_copy(ctx, TRAIN_KEYS)
        try:
            result = train(ctx.design, work, uids[0] if uids else "", uids[1:], ctx.legacy["behavior"], ctx.legacy["craft_data"](), random)
        except Failed as e:
            log.info("训练失败：%s（请求 %r）", e, rpc.strs)
            return ctx.send(C_ROLE, u32=[[TRAIN_REPLY], [0]], strs=[[""]])
        except Exception:                                # 工作副本丢掉就行；不回 517 客户端的训练按钮会一直转圈
            log.exception("训练出错（请求 %r）", rpc.strs)
            return ctx.send(C_ROLE, u32=[[TRAIN_REPLY], [0]], strs=[[""]])
        for key in TRAIN_KEYS:
            if key in work:
                ctx.put(key, work[key])
        ctx.put("_orbment_dirty", True)
        teams = teams_of(ctx)
        ctx.put("teams", teams)
        if result["changes"]:
            u32, u64, strs = B.change_rpcs(work, result["changes"], B.equipped_slots(work.get("orbments")))
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        for update in result["updates"]:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)
        ctx.send(C_ROLE, u32=[[TRAIN_REPLY], [1]], strs=[[""]])
        ctx.defer(lambda: sync_messages(ctx.design, ctx.session, ctx.legacy, teams)[1])
        ctx.defer(ctx.legacy["level_messages"])
        ctx.emit("count", what={"train": 1, "level_up": result["level"] - result["old_level"],
                                "train_mishi": int(any(rid in AN.mishi(ctx.design) for _, rid in result["consumed"]))})

    @router.route(S_ROLE, ADVANCE)
    def advance_req(ctx, rpc):
        flags = list(rpc.u32[1]) if len(rpc.u32) > 1 else []
        if len(flags) < 2:                                  # 参数不全：不猜是普通还是特殊
            log.info("觉醒失败：参数不全 %r", rpc.u32)
            return ctx.send(C_ROLE, u32=[[ADVANCE_REPLY], [0]], strs=[[""]])
        uids = [u for text in (rpc.strs[0] if rpc.strs and rpc.strs[0] else ()) for u in text.split(",") if u]
        work = _work_copy(ctx, TRAIN_KEYS + ADVANCE_KEYS)
        try:
            result = advance(ctx.design, work, uids[0] if uids else "", uids[1:], not flags[1], ctx.legacy["behavior"], ctx.legacy["craft_data"]())
        except Failed as e:
            log.info("觉醒失败：%s（请求 %r）", e, rpc.strs)
            return ctx.send(C_ROLE, u32=[[ADVANCE_REPLY], [0]], strs=[[""]])
        except Exception:
            log.exception("觉醒出错（请求 %r）", rpc.strs)
            return ctx.send(C_ROLE, u32=[[ADVANCE_REPLY], [0]], strs=[[""]])
        for key in TRAIN_KEYS + ADVANCE_KEYS:
            if key in work:
                ctx.put(key, work[key])
        ctx.put("_orbment_dirty", True)
        teams = teams_of(ctx)
        ctx.put("teams", teams)
        if result["changes"]:
            u32, u64, strs = B.change_rpcs(work, result["changes"], B.equipped_slots(work.get("orbments")))
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        for update in result["updates"]:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)
        ctx.send(C_ROLE, u32=[[ADVANCE_REPLY], [1 if result["ok"] else 0]], strs=[[""]])
        ctx.defer(lambda: sync_messages(ctx.design, ctx.session, ctx.legacy, teams)[1])
        ctx.defer(ctx.legacy["level_messages"])
        ctx.emit("count", what=AN.awakened(ctx.design, result))

    @router.route(S_ROLE, EXPAND)
    def expand_req(ctx, rpc):
        times = rpc.u32[1][0] if len(rpc.u32) > 1 and rpc.u32[1] else 1
        max_number, _ = ctx.legacy["capacity"]()
        work = _work_copy(ctx, EXPAND_KEYS)
        try:
            result = expand(work, times)
        except Failed as e:
            log.info("扩充角色栏失败：%s", e)
            return ctx.send(C_ROLE, u32=[[EXPAND_REPLY], [max_number]], strs=[[""]])
        except Exception:
            log.exception("扩充角色栏出错")
            return ctx.send(C_ROLE, u32=[[EXPAND_REPLY], [max_number]], strs=[[""]])
        for key in EXPAND_KEYS:
            if key in work:
                ctx.put(key, work[key])
        for update in result["updates"]:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)
        ctx.send(C_ROLE, u32=[[EXPAND_REPLY], [max_number + result["capacity"] - capacity(ctx.session)]], strs=[[""]])

    def disband_req(ctx, rpc, limit):
        uids = [u for text in (rpc.strs[0] if rpc.strs and rpc.strs[0] else ()) for u in text.split(",") if u]
        work = _work_copy(ctx, TRAIN_KEYS)
        try:
            result = disband(ctx.design, work, uids, ctx.legacy["behavior"], limit)
        except Failed as e:
            log.info("解雇失败：%s（请求 %r）", e, rpc.strs)
            return ctx.send(C_ROLE, u32=[[DISBAND_REPLY], [0, 0]], strs=[[""]])
        except Exception:
            log.exception("解雇出错（请求 %r）", rpc.strs)
            return ctx.send(C_ROLE, u32=[[DISBAND_REPLY], [0, 0]], strs=[[""]])
        for key in TRAIN_KEYS:
            if key in work:
                ctx.put(key, work[key])
        ctx.put("_orbment_dirty", True)
        teams = teams_of(ctx)
        ctx.put("teams", teams)
        if result["changes"]:
            u32, u64, strs = B.change_rpcs(work, result["changes"], B.equipped_slots(work.get("orbments")))
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        for update in result["updates"]:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)
        ctx.defer(lambda: sync_messages(ctx.design, ctx.session, ctx.legacy, teams)[1])
        ctx.send(C_ROLE, u32=[[DISBAND_REPLY], [result["count"], result["mira"]]], strs=[[""]])
        ctx.defer(ctx.legacy["level_messages"])

    router.route(S_ROLE, DISBAND)(lambda ctx, rpc: disband_req(ctx, rpc, DISBAND_MAX))
    router.route(S_ROLE, ALL_DISBAND)(lambda ctx, rpc: disband_req(ctx, rpc, None))

    @router.route(S_ROLE, AVATAR)
    def avatar_req(ctx, rpc):
        avatar = rpc.u32[1][0] if len(rpc.u32) > 1 and rpc.u32[1] else 0
        uid = rpc.strs[0][0].split(",")[0] if rpc.strs and rpc.strs[0] else ""
        work = _work_copy(ctx, TRAIN_KEYS + ADVANCE_KEYS)
        try:
            change_avatar(ctx.design, work, uid, avatar)
        except Failed as e:
            log.info("换装失败：%s（请求 %r %r）", e, rpc.u32, rpc.strs)
            return ctx.send(C_ROLE, u32=[[AVATAR_REPLY], []], strs=[[uid]])
        except Exception:
            log.exception("换装出错")
            return ctx.send(C_ROLE, u32=[[AVATAR_REPLY], []], strs=[[uid]])
        for key in TRAIN_KEYS + ADVANCE_KEYS:
            if key in work:
                ctx.put(key, work[key])
        ctx.put("_orbment_dirty", True)
        teams = teams_of(ctx)
        ctx.put("teams", teams)
        ctx.defer(lambda: sync_messages(ctx.design, ctx.session, ctx.legacy, teams)[1])
        ctx.defer(ctx.legacy["level_messages"])
        ctx.send(C_ROLE, u32=[[AVATAR_REPLY], []], strs=[[uid]])

    def power_work(ctx):
        return _work_copy(ctx, TRAIN_KEYS + ADVANCE_KEYS + POWER_KEYS)

    def power_done(ctx, work, result, uids):
        for key in TRAIN_KEYS + ADVANCE_KEYS + POWER_KEYS:
            if key in work:
                ctx.put(key, work[key])
        ctx.put("_orbment_dirty", True)
        teams = teams_of(ctx)
        ctx.put("teams", teams)
        if result.get("changes"):
            u32, u64, strs = B.change_rpcs(work, result["changes"], B.equipped_slots(work.get("orbments")))
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        for update in result["updates"]:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)
        ctx.defer(lambda: sync_messages(ctx.design, ctx.session, ctx.legacy, teams)[1])
        ctx.defer(ctx.legacy["level_messages"])

    @router.route(S_ROLE, RETURN)
    def return_req(ctx, rpc):
        uid = (rpc.strs[0][0] if rpc.strs and rpc.strs[0] else "").split(",")[0]
        work = power_work(ctx)
        try:
            result = role_return(ctx.design, work, uid, ctx.legacy["behavior"], ctx.legacy["craft_data"]())
        except Failed as e:
            log.info("强化返还失败：%s（请求 %r）", e, rpc.strs)
            return ctx.send(C_ROLE, u32=[[RETURN_REPLY], [0]], strs=[[""]])
        except Exception:
            log.exception("强化返还出错（请求 %r）", rpc.strs)
            return ctx.send(C_ROLE, u32=[[RETURN_REPLY], [0]], strs=[[""]])
        power_done(ctx, work, result, [uid])
        ctx.send(C_ROLE, u32=[[RETURN_REPLY], [1]], strs=[[""]])

    @router.route(S_ROLE, INHERIT)
    def inherit_req(ctx, rpc):
        uids = [u for text in (rpc.strs[0] if rpc.strs and rpc.strs[0] else ()) for u in text.split(",") if u]
        work = power_work(ctx)
        try:
            result = inherit(ctx.design, work, uids[0] if uids else "", uids[1] if len(uids) > 1 else "", ctx.legacy["behavior"])
        except Failed as e:
            log.info("强化继承失败：%s（请求 %r）", e, rpc.strs)
            return ctx.send(C_ROLE, u32=[[ERROR], [1]], strs=[[""]])
        except Exception:
            log.exception("强化继承出错（请求 %r）", rpc.strs)
            return ctx.send(C_ROLE, u32=[[ERROR], [1]], strs=[[""]])
        power_done(ctx, work, result, result["uids"])
        ctx.send(C_ROLE, u32=[[INHERIT_REPLY], []], strs=[[""]])

    @router.route(S_ROLE, RELATION)
    def relation_req(ctx, rpc):
        ctx.send(C_ROLE, u32=[[RELATION_REPLY], [0]], strs=[[""]])

    @router.route(S_ROLE, MODIFY_KIZUNA)
    def kizuna_req(ctx, rpc):
        uids = [u for text in (rpc.strs[0] if rpc.strs and rpc.strs[0] else ()) for u in text.split(",") if u]
        work = ctx.work(ROLE_KEYS + KIZUNA_KEYS, read=("deploy_uids", "team_sub_uids"))   # 编成名单只读来判断成员在不在队里
        try:
            result = set_members(ctx.design, work, uids[0] if uids else "", uids[1:], ctx.legacy["behavior"], ctx.legacy["member_attrs"])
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
        teams = teams_of(ctx)
        slots = deploy(teams, rpc.u32[1] if len(rpc.u32) > 1 else [], ctx.legacy)
        ctx.put("teams", teams)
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
            ctx.legacy["off_ship"](uids)
        ctx.send(C_ROLE, u32=[[ON_OFF_SHIP_REPLY], []], strs=[[""]])
