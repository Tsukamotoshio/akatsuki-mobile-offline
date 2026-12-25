"""编成：5 套队伍和各自的阵形，其中一套是「主编成」（地城、战斗用的那套）。只改传进来的存档字典，不推送。

存档键：
  teams = {"select": 当前选中第几套, "pc": 主编成是第几套, "sets": [每套的 JSON 文本 × 5], "deploy": [每套的阵形 × 5]}
    套号从 1 起算；一套的 JSON 是 [[先发 uid × 4], [替补 uid × 4]]，空位是 null。
  主编成另存一份明细，发角色、觉醒、解雇直接改它（services/role_instances），load 时再写回它那一套：
    deploy / team_sub 先发、替补的角色 id，deploy_uids / team_sub_uids 按同样顺序的实例 uid，deploy_slots 阵形。
    没有 deploy 就是初始角色；uid 缺了或对不上角色（剧情刚加入的、老存档）就用这个角色的第一只。
select 和 pc 平时相同；选了空套、或队员正在遠征时不同，主编成不动。
阵形：4 个先发各站一格 [x1, y1, x2, y2, …]（7 列 × 6 行，客户端格号 = y × 7 + x）。手游每套编成各有一份
（PlayerRole._deployment 是 List<List<int>>；522 应答整个替换当前选中那套，反汇编 HandleServerTeamDeployment）。
"""
import json

from .role_data import STARTER_ROLES, instances, owned_roles

SETS, SIZE = 5, 4
EMPTY = "[[null,null,null,null],[null,null,null,null]]"
COLUMNS, ROWS = 7, 6
DEFAULT_DEPLOY = [0, 2, 1, 2, 2, 2, 3, 2]                          # 先发第 i 个站中间一行第 i 格
KEYS = ("teams", "deploy", "team_sub", "deploy_uids", "team_sub_uids", "deploy_slots")
ROLE_KEYS = ("roles_owned", "role_dupes", "role_base_gone", "role_uid_override")       # 认实例要读的
READ = (*KEYS[1:5], *ROLE_KEYS, "conquering", "arena")              # in_teams 要读的
STARTER, SUB = 2, 3                                                # RoleBehavior


def members(s):
    """主编成 [(角色, uid)]：先发、替补各一排，没有空位。"""
    uids_of = {}
    for _, uid, rid in instances(s):
        uids_of.setdefault(rid, []).append(uid)
    main = s.get("deploy") or [rid for rid in STARTER_ROLES if rid in owned_roles(s)]
    rows, taken = [], set()
    for rids, uids in ((main, s.get("deploy_uids")), (s.get("team_sub"), s.get("team_sub_uids"))):
        rows.append([])
        for n, rid in enumerate(rids or ()):
            rid, uids = int(rid), uids or ()
            mine = [uid for uid in uids_of.get(rid, ()) if uid not in taken]
            uid = uids[n] if n < len(uids) and uids[n] in mine else next(iter(mine), None)
            if uid:
                taken.add(uid)
                rows[-1].append((rid, uid))
    return [row[:SIZE] for row in rows]


def main_uids(s):
    return [[uid for _, uid in row] for row in members(s)]


def positions(s):
    """{主编成里的 uid: RoleBehavior}。"""
    starters, subs = main_uids(s)
    return {**dict.fromkeys(subs, SUB), **dict.fromkeys(starters, STARTER)}


def in_teams(s):
    """在编成里的实例 uid：主编成、試練の道、武術大会。不能当素材、解雇、当船员。"""
    trial = [*((s.get("conquering") or {}).get("teams") or {}).values(), *(mode["team"] for mode in ((s.get("arena") or {}).get("modes") or {}).values())]
    return {*positions(s), *(uid for team in trial for uid in team)}


def _text(rows):
    return json.dumps([(list(row) + [None] * SIZE)[:SIZE] for row in rows], separators=(",", ":"))


def parse(text):
    """一套的 JSON → [[先发 uid…], [替补 uid…]]，去掉空位；读不出来的是空队。"""
    try:
        rows = json.loads(text)
        starters, subs = ([str(uid) for uid in row or () if uid] for row in (*rows, (), ())[:2])
    except (ValueError, TypeError):
        return [[], []]
    return [starters, subs]


def normalize(slots):
    """阵形整理成 4 个不重复、在格子里的位置：越界、重复的去掉，不足的先用默认位置、再从左上角起补
    （少于 4 人的队伍客户端只发人数那么多对；两人同格时客户端找不到图标，保存会一直转圈）。"""
    try:
        vals = [int(v) for v in slots or ()]
    except (TypeError, ValueError):
        vals = []
    cells = [*zip(vals[::2], vals[1::2]), *zip(DEFAULT_DEPLOY[::2], DEFAULT_DEPLOY[1::2]), *((x, y) for y in range(ROWS) for x in range(COLUMNS))]
    good = dict.fromkeys((x, y) for x, y in cells if 0 <= x < COLUMNS and 0 <= y < ROWS)
    return [v for cell in list(good)[:SIZE] for v in cell]


def slots(s):
    return normalize(s.get("deploy_slots"))


def load(s):
    """能用的 teams，主编成的明细写回了它那一套。形状不对的当没有；早期存档存了 8 套，只取前 5 套；
    没有 pc 的存档主编成就是选中那套，没有阵形的各套都用主编成那份。"""
    saved = s.get("teams")
    saved = saved if isinstance(saved, dict) else {}
    sets, deploys = saved.get("sets"), saved.get("deploy")
    if not (isinstance(sets, list) and len(sets) >= SETS and all(isinstance(t, str) for t in sets)):
        saved, sets, deploys = {}, [EMPTY] * SETS, None
    if not (isinstance(deploys, list) and len(deploys) >= SETS):
        deploys = [slots(s)] * SETS

    def number(key, default):
        return saved[key] if type(saved.get(key)) is int and 1 <= saved[key] <= SETS else default
    select = number("select", 1)
    teams = {"select": select, "pc": number("pc", select), "sets": sets[:SETS], "deploy": [normalize(d) for d in deploys[:SETS]]}
    teams["sets"][teams["pc"] - 1], teams["deploy"][teams["pc"] - 1] = _text(main_uids(s)), slots(s)
    return teams


def _become_main(s, teams, no, rows, away):
    """rows 成为主编成（第 no 套）。先发是空的、有人在遠征（away）就不收。不认识的、重复的 uid 去掉。"""
    owned = {uid: rid for _, uid, rid in instances(s)}
    seen = set()
    rows = [[uid for uid in row if uid in owned and not (uid in seen or seen.add(uid))] for row in rows]
    if not rows[0] or away & {uid for row in rows for uid in row}:
        return False
    for row, ids_key, uids_key in zip(rows, ("deploy", "team_sub"), ("deploy_uids", "team_sub_uids")):
        s[ids_key], s[uids_key] = [owned[uid] for uid in row], row
    if no != teams["pc"]:                                          # 没设过阵形的存档没有 deploy_slots，战斗按场景的默认站位
        s["deploy_slots"] = teams["deploy"][no - 1]
    teams["pc"], teams["sets"][no - 1] = no, _text(main_uids(s))
    return True


def edit(s, text, away=frozenset()):
    """保存当前选中的那套。返回这套现在的样子（没收下就是原来的）。"""
    teams = s["teams"] = load(s)
    _become_main(s, teams, teams["select"], parse(text), away)
    return teams["sets"][teams["select"] - 1]


def select(s, no, away=frozenset()):
    """选第 no 套；这套有人就成为主编成。"""
    teams = s["teams"] = load(s)
    teams["select"] = no
    if no != teams["pc"]:
        _become_main(s, teams, no, parse(teams["sets"][no - 1]), away)


def deploy(s, cells):
    """当前选中那套的阵形。返回整理后的；空的、个数是单数的不收，回原来的。"""
    teams = s["teams"] = load(s)
    no = teams["select"]
    if cells and len(cells) % 2 == 0:
        teams["deploy"][no - 1] = normalize(cells)
        if no == teams["pc"]:
            s["deploy_slots"] = teams["deploy"][no - 1]
    return teams["deploy"][no - 1]
