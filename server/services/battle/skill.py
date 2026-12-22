"""技能：消耗、能选谁、范围里有谁、一个角色会哪些。纯函数。

技能 = skill 表的一行，加上 load 补的 "on_map"（选格子还是选单位）、"select" / "cast"（能选谁 / 打到谁，下面的标志位）、"area"、"name"、"adds"（附加的状态和效果，见 status.adds）、"shift"（推迟几格，负数是提前）、"knock"（击退）。
范围照客户端 SkillAreaData、MapCircleArea、MapRectangleArea：单位占的格子有一格在里面就算打到。
"""
import functools
import math

from . import damage as D
from . import effect as E
from . import state as S
from . import status as ST
from . import trigger as Q
from .ground import body

SELF, SELF_FALLEN, TEAM, TEAM_FALLEN, FOE = 1, 2, 4, 8, 64         # SkillTarget
CASTER, AIM, RANDOM = "caster", "aim", "random"                    # 击退从哪个方向：施法者、瞄准点、随机
CRAFT, ART, PASSIVE, AURA = 0, 1, 3, 4                              # skill._type；AURA 是指挥（Command）
S_CRAFT = 1                                                        # skill._subType
S_CRAFT_CP = 100
BATTLE_ITEM = 3                                                    # item._action：战斗中使用的，技能是 _param1
CP, EP, HP = 1, 2, 3                                               # skill._expend
RESOURCE = {CP: "cp", EP: "ep", HP: "hp"}
FULL_MAP = 0
CIRCLES = {1: 0.5, **{a: a for a in range(2, 9)}}                  # EnArea → 半径
LINES = {**{a: a - 8 for a in range(9, 15)}, 15: 12, 16: 17}       # EnArea → 宽度，从施法者往目标方向一直到底
ELEMENTS = ("earth", "water", "fire", "wind", "time", "space", "mirage")


@functools.lru_cache(maxsize=4096)
def load(design, sid):
    """返回的是缓存本身，只读。"""
    row = design.row("skill", sid)
    target = design.row("skill_target", row["_skillTarget"])

    def flags(tid):
        return sum(1 << i for i, on in enumerate(design.row("role_target", tid)["_flags"]) if on)

    text = design.row("text_jp", row["_name"]) if row.get("_name") else None
    return {**row, "name": text["_text"].strip() if text else "", "on_map": target["_sMaps"], "select": flags(target["_select"]), "cast": flags(target["_cast"]), "area": target["_area"],
            "adds": ST.adds(design, row), "shift": _shift(design, row), "knock": _knock(design, row)}


@functools.lru_cache(maxsize=256)
def item(design, iid):
    """战斗道具当成一招：给谁都是用的人自己选的，坏的状态也照给。概率写在道具的说明里，没写的一定有。不耗 CP、EP（表里填着 CP、0 点，「CP消費+N」会算上去）。不是战斗道具的是 None。"""
    row = design.row("item", iid)
    if not row or row["_action"] != BATTLE_ITEM:
        return None
    skill = load(design, row["_param1"])
    said = "".join((design.row("text_jp", row[key]) or {"_text": ""})["_text"] for key in ("_note1", "_note2"))
    adds = [{**a, "harmful": False, "chance": "status_chance" if a["harmful"] and "確率" in said else 100} for a in skill["adds"]]
    return {**skill, "kind": Q.ITEM, "_delay": row["_delay"], "_expend": 0, "adds": adds}


def heals(skill):
    """是不是「回復アイテム」：回复、复活、解除异常的。"""
    return any(a["cures"] or a["case"] in (*E.GAINS, E.REVIVE) for a in skill["adds"])


def _shift(design, row):
    """推迟多少（客户端 DesignSkillRow.OnParsed：前 9 个附加里的加起来）。中没中由 is_delay 说。"""
    total = 0
    for n in range(1, 10):
        status = design.row("status", row["_add%d" % n]) if row.get("_add%d" % n) else None
        if status and status["_case"] in E.DELAYS:
            value = (row["_add%d_param" % n] if row["_add%d_replace" % n] else status["_caseParams"])[0]
            total += value if status["_case"] == E.GAIN_DELAY else -value
    return total


def _knock(design, row):
    """(从哪推, 几格)，负数是拉近；不推是 (None, 0)。距离 ±1 是表的默认值，几乎每招都有，不算；说明写了「吸引」「引き寄せ」的一律拉近。"""
    steps, way = row.get("_kbDistance", 0), {4: CASTER, 5: AIM, 6: RANDOM}.get(row.get("_kbDirection"))
    if abs(steps) <= 1 or not way:
        return None, 0
    said = "".join(ST.notes_of(design, row)[:2])
    return way, -abs(steps) if "吸引" in said or "引き寄せ" in said else steps


def is_scraft(skill):
    return skill["_subType"] == S_CRAFT


def cost(unit, skill):
    """(资源, 数量)，不花东西是 (None, 0)。_costType：0 固定值，1 现有的百分比，2 上限的百分比。
    消耗的增减照客户端 SkillInfo.ComputeCost：EP 按アーツ的属性，CP 不管 S クラフト。"""
    key = RESOURCE.get(skill["_expend"])
    if not key:
        return None, 0
    base = {0: 100, 1: unit[key], 2: {"cp": S.MAX_CP, "ep": unit["attrs"][S.MAX_EP], "hp": unit["attrs"][S.MAX_HP]}[key]}[skill["_costType"]]
    price, attrs = skill["_costBattle"], unit["attrs"]
    if key == "ep" and skill["_element"]:
        price = price * D.value(attrs, D.EP_COST + skill["_element"]) // 100
    elif key == "cp" and not is_scraft(skill):
        price = max(0, math.floor(price * D.value(attrs, D.CP_COST) / 100 + D.value(attrs, D.CP_COST_POINT)))
    return key, base * price // 100


def usable(unit, skill):
    """没被封、付得起。S クラフト要 CP 100（文本 4020）；花 HP 的不能把自己花倒。"""
    key, amount = cost(unit, skill)
    return not ST.banned(unit, Q.kind(skill)) and (not is_scraft(skill) or unit["cp"] >= S_CRAFT_CP) and (not key or unit[key] >= amount + (key == "hp"))


def allowed(me, unit, flags):
    """按标志位，unit 是不是 me 的技能对象。"""
    up = unit["hp"] > 0
    if unit["order"] == me["order"]:
        return bool(flags & (SELF if up else SELF_FALLEN))
    if unit["side"] == me["side"]:
        return bool(flags & (TEAM if up else TEAM_FALLEN))
    return up and bool(flags & FOE)


def inside(area, origin, at, cell):
    """格子 cell 在不在范围里。origin：施法者的格子；at：范围的中心（直线类是方向）。"""
    if area == FULL_MAP:
        return True
    if area in CIRCLES:
        return (cell[0] - at[0]) ** 2 + (cell[1] - at[1]) ** 2 < (CIRCLES[area] + 0.5) ** 2
    dx, dy, x, y = at[0] - origin[0], at[1] - origin[1], cell[0] - origin[0], cell[1] - origin[1]
    length = (dx * dx + dy * dy) ** 0.5
    if area not in LINES or not length or x * dx + y * dy <= 0:
        return False
    return abs(x * dy - y * dx) / length < LINES[area] / 2 + 0.5


def hits(me, units, skill, at):
    """从 me 站的地方对 at 放，打到的单位。"""
    return [u for u in units if allowed(me, u, skill["cast"]) and any(inside(skill["area"], me["pos"], at, c) for c in body(u["pos"], u["size"]))]


def arts(design, role, quartz):
    """装着的石英组出来的アーツ（客户端 RoleData.FetchOrbalArts）：一条连线上石英的属性值合计够了就能用。quartz：[物品]，0 号是核心回路。"""
    orbment = design.row("orbment", role["_orbment"])
    values = []
    for iid in quartz:
        item = design.row("item", iid) if iid else None
        row = design.row("quartz", item["_param1"]) if item else None
        values.append([row["_" + e] for e in ELEMENTS] if row else [0] * len(ELEMENTS))
    lines = [[sum(col) for col in zip(*(values[int(slot)] for slot in line.split(",")))] for line in (orbment["_links"] if orbment else ()) if line]
    out = []
    for sid, row in sorted(design.table("skill").items()):
        if row["_type"] == ART and not row["_mobArt"]:
            need = [row["_%sNeed" % e] for e in ELEMENTS]
            if any(all(have >= n for have, n in zip(line, need)) for line in lines):
                out.append(sid)
    return out


def visible(design, role, data, crafts, book):
    """这个角色的战技、被动、指挥：[(学习行的技能, 现在的)]，和客户端菜单一样。data：RoleData.build 的结果；crafts：services/craft.Crafts；book：craft_data。"""
    server = (book.get(str(role["_craftGroup"])) or {}).get("crafts") or []
    worn = [design.row("item", item["iid"]) for item in (data.get("equipment_item") or {}).values()]
    return crafts.visible(role["_craftGroup"], server, role["_rarity"], role["_avatarId"], {row["_param2"] for row in worn if row})


def known(design, role, data, crafts, book):
    """我方会的战技和アーツ。客户端开战只预载这些，自动战斗选了别的会卡住。"""
    learned = [sid for _, sid in visible(design, role, data, crafts, book) if sid]
    return [s for s in learned if design.row("skill", s)["_type"] == CRAFT] + arts(design, role, data["quartz"])


def of_mob(design, role):
    """敌人会的（客户端按 _skill1–6 预载），不带被动和指挥。"""
    ids = [role["_skill%d" % i] for i in range(1, 7)]
    return [s for s in ids if s and design.row("skill", s)["_type"] in (CRAFT, ART)]
