"""无限之塔（6g-1）：塔组、今天开哪几座、每座塔的编成。纯函数。

塔组（endless_tower._group）：0 主塔（250 层）、1 限时塔「青空と太陽の行進曲」（20 层，2020-05-14 – 06-04）、
2 / 3 / 4 三座属性塔（各 180 层，按星期轮换）。每组的开放行在 cron（action 4）：_intargs = [塔组, 背景, 钥匙的体力类型, …]，
关闭行是 action 5；钥匙体力 4096（主塔，按间隔回复）、5001–5004（每日补满，services/energy）。

客户端（反汇编手游 PlayerEndlessTower、PanelEndlessTowerList）：
  - 同步 Sync 2 → 4098：整数客户端不读（照旧发 [0, 1]）；字符串三个——
    [0] {塔组: [队员 uid…]}（各塔的编成：扁平列表，前 4 个先发、之后替补，GetTeamRolesSeparate）、
    [1] [cron 号…]（RemainCronIDs：限次的开放行 _repeattimes ≥ 1 要在这里才算开）、
    [2] {塔组: [站位…]}（8 个数，和主编成的阵形同一种）。
  - 选塔面板 CheckTowerOpen：编成字典里有这个塔组（IsGroupOpend）就直接算开着；否则客户端自己按 cron 的年月日、星期、时间判断。
    所以编成只给今天开着的塔组（服务器照同一张 cron 判断，schedule.open_towers），关着的不给，免得被强行打开。
  - 编成 EditTeam 4：整数 [塔组, 站位…]、字符串 = 队员 uid 列表 → 4100 [错误码] + 字符串 [队员 JSON 数组, 站位 JSON 数组]
    （EditTeamRply：错误码不为 0 交给 TowerErrorHandler；否则写进当前打开的塔组）。只有 [塔组] 的同一条命令是「刷新体力」
    （SendUpdateEnergyReq，客户端里没有调用者），按编成处理：不带队员就回错误码。
存档键 tower_teams {塔组: {"members": [uid…], "deploy": [8 个数]}}；没存过的塔组用玩家当前那套编成（旧实现开战用的那套）。
存过的队员下发时去掉已经不在的角色（当素材吃掉、解雇），一个都不剩就用当前那套编成。
"""
import json

from . import schedule

KEY = "tower_teams"
MAX_MEMBERS = 8                                    # 4 先发 + 4 替补
DEPLOY_LEN = 8
INVALID_TOWER_ID = 1                               # EndlessTowerErrorNo


def groups(design):
    """{塔组: {"cron": 开放行号, "energy": 钥匙的体力类型, "repeat": _repeattimes}}（cron 的 action 4）。"""
    return {r["_intargs"][0]: {"cron": cid, "energy": r["_intargs"][2], "repeat": r["_repeattimes"]}
            for cid, r in sorted(design.table("cron").items()) if r["_action"] == schedule.ACT_TOWER_OPEN}


def default_team(team_json, deploy):
    """玩家当前那套编成（[[先发×4], [替补×4]] 的 JSON，空位 null）→ (队员列表, 站位)。
    塔的编成是扁平的：先发不满 4 人时没法把替补放在第 5 位以后，就只带先发。"""
    try:
        rows = json.loads(team_json)
    except (TypeError, ValueError):
        rows = []
    starters = [u for u in (rows[0] if rows else []) if u]
    bench = [u for u in (rows[1] if len(rows) > 1 else []) if u] if len(starters) == 4 else []
    return starters + bench, list(deploy or [])


def team_of(saved, group, default, owned=None):
    """(队员, 站位)。owned 给了就去掉不在里面的队员。"""
    entry = (saved or {}).get(str(group))
    members = list(entry.get("members") or []) if isinstance(entry, dict) else []
    if owned is not None:
        have = set(owned)
        members = [u for u in members if u in have]
    if members:
        return members, list(entry.get("deploy") or default[1])
    return default


def sync_strings(design, day, saved, default, owned):
    """4098 的三个字符串。只给今天开着的塔组。owned：玩家拥有的角色实例 uid。"""
    open_groups = schedule.open_towers(design, day)
    teams = {str(g): team_of(saved, g, default, owned) for g in open_groups}
    remain = [g["cron"] for no, g in groups(design).items() if no in open_groups and g["repeat"] >= 1]
    return [json.dumps({g: t[0] for g, t in teams.items()}, separators=(",", ":")),
            json.dumps(remain, separators=(",", ":")),
            json.dumps({g: t[1] for g, t in teams.items()}, separators=(",", ":"))]


def save_team(saved, design, group, members, deploy, default, owned):
    """存一座塔的编成，返回 (新的 tower_teams, 队员, 站位)。塔组不存在、队员不对（空、超过 8 人、重复、不是自己的角色）
    抛 ValueError（什么都不改）。owned：玩家拥有的角色实例 uid。站位不是 8 个数（刷新体力那种只带塔组的）就沿用存过的。"""
    if group not in groups(design):
        raise ValueError("塔组 %s 不存在" % group)
    if not members or len(members) > MAX_MEMBERS or len(set(members)) != len(members) or not set(members) <= set(owned):
        raise ValueError("队员不对：%s" % members)
    if len(deploy) != DEPLOY_LEN:
        deploy = team_of(saved, group, default)[1]
    out = dict(saved or {})
    out[str(group)] = {"members": list(members), "deploy": [int(v) for v in deploy]}
    return out, list(members), [int(v) for v in deploy]
