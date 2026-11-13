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

角色实例的增减（发角色、加複製体、消耗一只）在这里，只改传进来的存档字典 s（键见 services/role_data），
推送和旧实现的连带动作（成就、等级同步、默认石英）由调用方做。原版规则：
  - 角色栏：本体和複製体每只占一格，上限 = 50 + 已扩充数（role_max_extra）。满了不发，提示文本 83
    （General 530 ShowMsg：u32 [530, 文本 id]，客户端 ShowConfirmMsg；PC 版没有这条，旧实现用的触发器 59990 是 PC 补丁，手游没有）。
    剧情固定加入的角色（story）不查栏位，免得卡主线（2026-11-01 用户定）。
  - 新获得的本体从干净状态开始：清掉同 uid 残留的等级、潜在力、导力器、穿着的装备、锁定，和按角色记的装备强化。
    战技的换装按角色组共享（客户端 GetCraft(CraftGroup)），不清。
  - 已有的角色再获得 → 加複製体（uid role-local-<id>#<序号>，序号 role_dupe_serial 单调递增、不重用）。
  - 消耗只删指定的那只；本体没了但複製体还在 → 记 role_base_gone，不把複製体升成本体；最后一只没了 → 角色整个移除。
  - 实例有增减就记 _orbment_dirty：下一次 513 后补发导力器同步（新实例没有导力器条目时客户端面板不切换）。
推送 561 SyncRole：u32 [561, 来源]（RoleCreateType：1 普通、2 礼物盒、3 掉落——不是 1 的客户端会弹「获得角色」），
  strs [RoleSyncData JSON，只带变化的实例]，客户端合并进角色表并刷新面板（513 只发「同步完成」事件，面板不刷新）。
562 RemoveRole、563 LvChange、565 SyncCraft 旧实现从来不发（删角色后整表重发 513），用到时再查格式。
"""
import json

from ..core.context import utf8_chunks
from ..ids import C_GENERAL, C_ORBMENT, C_ROLE, S_ROLE
from ..services.role_data import STARTER_ROLES, RoleData, base_uid, instances, owned_roles

SYNC, EDIT_TEAM, SELECT_TEAM = 257, 258, 263
SYNC_REPLY, EDIT_TEAM_REPLY, SELECT_TEAM_REPLY = 513, 514, 519
ORBMENT_SYNC = 512
TEAM_SETS = 5
SYNC_ROLE, SHOW_MSG, ROLE_FULL_TEXT = 561, 530, 83
NORMAL, GIFT_BOX, ITEM_DROP = 1, 2, 3                  # RoleCreateType
BASE_MAX, EXTRA_MAX = 50, 950
TEAM_SIZE = 4
NEW, OWNED, FULL = "new", "owned", "full"
EMPTY_TEAM = "[[null,null,null,null],[null,null,null,null]]"
ON_OFF_SHIP, SET_LOCKED, DEPLOY = 259, 260, 266
ON_OFF_SHIP_REPLY, SET_LOCKED_REPLY, DEPLOY_REPLY = 515, 516, 522
COLUMNS, ROWS = 7, 6
DEFAULT_DEPLOY = [0, 2, 1, 2, 2, 2, 3, 2]             # 先发第 i 个站中间一行第 i 格（旧实现的默认）
SAVE_KEYS = ("teams",)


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


def sync_messages(design, state, legacy):
    """整套角色同步 → (teams, [(模块哈希, u32, strs)])。state 是会话状态（只读）。
    会话中途重推（发角色、觉醒之后）也用它。"""
    teams = load_teams(state.get("teams"), legacy["team"](), legacy["deployment"]())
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


def capacity(s):
    return BASE_MAX + int(s.get("role_max_extra") or 0)


def slots_left(s):
    return max(0, capacity(s) - len(instances(s)))


def _dirty(s):
    s["_orbment_dirty"] = True


def _drop(s, keys, *ids):
    for key in keys:
        d = s.get(key)
        if isinstance(d, dict):
            for i in ids:
                d.pop(i, None)


def _remove_all(lst, value):
    while isinstance(lst, list) and value in lst:
        lst.remove(value)


def grant(s, rid, story=False):
    """发一个新角色的本体。已经有了给 OWNED（调用方改加複製体），栏位满给 FULL（什么都不改）。
    story：剧情固定加入，不查栏位，并编进出战队伍（还有空位的话）。"""
    owned = s.setdefault("roles_owned", list(STARTER_ROLES))
    if rid in owned:
        return OWNED
    if not story and slots_left(s) <= 0:
        return FULL
    mine, overrides = "role-local-%d" % rid, s.setdefault("role_uid_override", {})
    previous = base_uid(s, rid)
    for other in [k for k, v in overrides.items() if v == mine]:
        overrides.pop(other)                             # 觉醒后的旧形态还占着这个 uid：还给它自己的默认 uid
    overrides.pop(str(rid), None)
    _drop(s, ("role_lv", "role_attr_bonus", "orbments", "equip_items"), mine, previous)
    _drop(s, ("equip_lv", "equip_ovr", "role_dupes"), str(rid))
    _remove_all(s.get("role_base_gone"), str(rid))
    _remove_all(s.get("role_locked"), mine)
    for key in ("deploy", "team_sub"):                   # 旧队伍里残留的这个角色先拿掉
        _remove_all(s.get(key), rid)
    owned.append(rid)
    if story:
        team = s.get("deploy")
        if team is None:
            team = s["deploy"] = [r for r in STARTER_ROLES if r in owned]
        if len(team) < TEAM_SIZE and rid not in team:
            team.append(rid)
    _dirty(s)
    return NEW


def add_dupes(s, rid, count=1, uid=None):
    """给已有的角色加 count 个複製体，栏位不够的部分不加。返回新 uid。
    uid 给了就都用它（觉醒时旧形态并进已有的新形态，沿用旧形态的 uid）。"""
    count = min(max(0, int(count)), slots_left(s))
    added = []
    for _ in range(count):
        if uid:
            new = str(uid)
        else:
            s["role_dupe_serial"] = int(s.get("role_dupe_serial") or 0) + 1
            new = "role-local-%d#%d" % (rid, s["role_dupe_serial"])
        s.setdefault("role_dupes", {}).setdefault(str(rid), []).append(new)
        added.append(new)
    if added:
        _dirty(s)
    return added


def _forget_instance(s, uid):
    """实例没了：等级、潜在力、锁定、编成里的 uid。导力器记录留给调用方（解雇要先把石英还回背包）。"""
    _drop(s, ("role_lv", "role_attr_bonus"), uid)
    for key in ("role_locked", "deploy_uids", "team_sub_uids"):
        _remove_all(s.get(key), uid)


def _remove_role(s, rid):
    gone = {base_uid(s, rid)} | set((s.get("role_dupes") or {}).get(str(rid)) or [])
    for key in ("roles_owned", "deploy", "team_sub"):
        _remove_all(s.get(key), rid)
    for key in ("deploy_uids", "team_sub_uids"):
        if isinstance(s.get(key), list):
            s[key] = [u for u in s[key] if u not in gone]
    _drop(s, ("role_dupes", "role_uid_override"), str(rid))
    _remove_all(s.get("role_base_gone"), str(rid))


def consume(s, rid, uid):
    """消耗一只（训练 / 觉醒素材、解雇），只删 uid 那只。成功给 True。"""
    dupes = (s.get("role_dupes") or {}).get(str(rid)) or []
    gone = str(rid) in [str(x) for x in s.get("role_base_gone") or []]
    if uid and uid in dupes:
        dupes.remove(uid)
        _forget_instance(s, uid)
        if not dupes and gone:
            _remove_role(s, rid)
        _dirty(s)
        return True
    if not uid or uid != base_uid(s, rid) or gone or rid not in {int(x) for x in owned_roles(s)}:
        return False
    _forget_instance(s, uid)
    if dupes:
        s.setdefault("role_base_gone", []).append(str(rid))
    else:
        s.setdefault("roles_owned", list(STARTER_ROLES))
        _remove_role(s, rid)
    _dirty(s)
    return True


def update_message(design, s, uids, source=NORMAL, extra=None):
    """561：只带 uids 这些实例（键和 513 一样：本体 = 角色 id、複製体 = 1e9 + 序号）。都不在了给 None。"""
    want, builder, roles = set(uids), RoleData(design), {}
    for pid, uid, rid in instances(s):
        if uid in want:
            data = builder.build(s, rid, uid)
            if data:
                if extra:
                    extra(rid, uid, data)
                roles[str(pid)] = data
    if not roles:
        return None
    return C_ROLE, [[SYNC_ROLE], [source]], [[json.dumps({"roles_data": roles}, ensure_ascii=False, separators=(",", ":"))]]


def full_message():
    """角色栏满的提示（文本 83「キャラクターの所持数が上限に達しています」）。"""
    return C_GENERAL, [[SHOW_MSG], [ROLE_FULL_TEXT]], [[]]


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
