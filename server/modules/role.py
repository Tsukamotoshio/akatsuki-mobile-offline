"""角色（PlayerRole）：角色同步、编成的保存和选套。

手游有 TEAM_SETS 套编成（客户端 RoleDefine.MAX_TEAM_NUMBER = 5；SelectTeam 只接受下标 0–4），
旧实现照 PC 版只存一套（deploy / team_sub / deploy_uids，战斗按它开）。这里存全部 5 套，
并让旧实现那一套始终等于"最后一次成功交给它的那套"（pc）：
  存档键 teams = {"select": 当前选中第几套, "pc": 旧实现存着第几套, "sets": [每套的 JSON 文本 × 5]}
  套号从 1 起算；一套的 JSON 是 [[先发 uid × 4], [替补 uid × 4]]，空位是 null。
select 和 pc 平时相同；选了空套、或旧实现拒绝保存（队员正在遠征）时不同——这时旧实现那套只写回 pc 的位置。

每个角色的 RoleData 由 services/role_data 从手游表和存档拼（behavior 由旧实现补，飞行船模块没迁）；
战技数据、栏位数、阵形暂时由旧实现提供（ctx.legacy 里的函数，legacy_bridge.LegacyConn.providers），以后逐个换掉。
这个模块管同步的信封和编成。

上行 PlayerRoleServerCmd(uint cmd, List<uint>, List<string>)；下行 Invoke(uint cmd, List<uint>, List<string>)：
  257 同步 → 513：先一条片数，再每片一条 [这一片, 编成]；编成（5 套拼成的 JSON 数组）只放在最后一片，其余给空串
  258 保存当前套 [单套 JSON] → 514 [套号] + [存下的那套]（没存成就回原来那套，客户端按它显示）
  263 选套 [套号] → 519 [套号]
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


def load_teams(saved, legacy_team):
    """存档里的 teams → 可用的 teams，并把旧实现存着的那套写回它所在的位置。

    形状不对的当没有（第 1 套 = 旧实现那套，其余为空）。早期存档存了 8 套，只取前 5 套；
    没有 pc 的更早的存档，旧实现存的就是选中那套。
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
    return teams


def save_team(teams, raw, legacy):
    """保存当前选中的那套，返回应答里要发的那套。旧实现没收下（坏数据、空队、队员在遠征）就什么都不改。"""
    no = teams["select"]
    stored = legacy["save_team"](raw)
    if stored is not None:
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


def _segment(index, cmd, payload, tail=None):
    """DataSegment：片数，再各片。tail 给了就附在最后一片后面（其余片给空串）。"""
    chunks = utf8_chunks(payload)
    extra = lambda i: [] if tail is None else [tail if i == len(chunks) - 1 else ""]
    return [(index, [[cmd], []], [[str(len(chunks))]])] + \
        [(index, [[cmd], []], [[c] + extra(i)]) for i, c in enumerate(chunks)]


def sync_messages(design, state, legacy):
    """整套角色同步 → (teams, [(模块哈希, u32, strs)])。state 是会话状态（只读）。
    会话中途重推（发角色、觉醒之后）也用它。"""
    teams = load_teams(state.get("teams"), legacy["team"]())
    max_number, additional = legacy["capacity"]()     # 旧实现会在这里做一次性的栏位迁移，所以先调它再读存档
    roles = RoleData(design).payload(state, legacy["role_extra"])
    data = {"roles_data": roles, "craft_data": legacy["craft_data"](),
            "max_number": max_number, "additional_number": additional,
            # 阵形（4 个先发各一对格子坐标）每套一份；现在各套共用旧实现的那一份（3b 分开存）
            "deployment": [list(legacy["deployment"]()) for _ in range(TEAM_SETS)],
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
        return load_teams(ctx.state("teams"), ctx.legacy["team"]())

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
