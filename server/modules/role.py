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
"""
import json

from ..core.context import utf8_chunks
from ..ids import C_ORBMENT, C_ROLE, S_ROLE
from ..services.role_data import RoleData

SYNC, EDIT_TEAM, SELECT_TEAM = 257, 258, 263
SYNC_REPLY, EDIT_TEAM_REPLY, SELECT_TEAM_REPLY = 513, 514, 519
ORBMENT_SYNC = 512
TEAM_SETS = 5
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
