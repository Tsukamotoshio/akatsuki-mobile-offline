# -*- coding: utf-8 -*-
"""角色被动/指挥技还原审计（wa158）。

用途：给一个（或多个）角色 id，输出「craft_learning 被动行 → 技能链 →
skill_adds → status case → battle.py 处理位置」的完整清单，并标出
已实现 / 部分 / 纯显示 / 未建模。

用法（cwd = stageA/servers）：
    uv run --offline python passive_audit.py 62112
    uv run --offline python passive_audit.py 62112 62105 --json
    uv run --offline python passive_audit.py --unmodeled
    uv run --offline python passive_audit.py 62112 --no-live

设计原则：
  * **不猜机制**：每个 add 都回到 status_meta 的 case/params；
  * **处理位置用 AST 扫 battle.py**：`case == N` / `case in (...)` /
    `A <= case <= B` / 属性映射表 / 特殊 status id（如 8244）都会命中，
    输出里保留函数名作为证据；
  * **区分「纯显示 case 1」和「未建模」**：case 1 很多是占位/纯图标，
    不是缺实现；
  * **区分玩家被动与公会设施**：`_GUILD_CASE_FIELDS` 只对公会 560xx 生效，
    不能把角色被动误判为已实现。
"""
import argparse
import ast
import io
import json
import os
import sys
from collections import Counter, OrderedDict

HERE = os.path.dirname(os.path.abspath(__file__))
BATTLE_PY = os.path.join(HERE, "battle.py")

# 状态实现状态
IMPL = "已实现"
PARTIAL = "部分"
DISPLAY = "纯显示"
UNMODELED = "未建模"

# case → (RoleAttribute, 符号)：从 battle.py 的 _ATTR_CASE_MAP 解析
_ATTR_CASE_MAP = {}
_GUILD_CASES = set()
_CASE_HANDLERS = {}          # case -> set(函数/映射表)
_CASE_RANGES = []            # [(lo, hi, where)]
_STATUS_HANDLERS = {}        # status id -> set(函数)

# 处理位置的说明（证据之外的人话）
_HANDLER_NOTES = {
    "_passive_fx_build": "玩家被动/指挥（战斗开始）",
    "_combat_status_mods": "状态数值（伤害/会心/元素）",
    "_ATTR_CASE_MAP": "属性修正（_attr_mods → 面板/攻防）",
    "_GUILD_CASE_FIELDS": "仅公会设施（对角色被动不适用）",
    "ROLE_FLAG_CASE": "角色旗标（_sync_role_flags）",
    "on_player_attack": "玩家技能附加（即死/固定伤害/状态）",
    "_enemy_attack_damage": "敌方伤害计算",
    "_enemy_magic_null_take": "敌方魔法攻撃無効",
    "_skill_instakill_add": "即死辅助",
    "_instakill_survive": "戦闘不能回避",
    "_fixed_damage_1078": "固定伤害 1078",
    "_apply_rengeki": "護るべき絆 連撃",
}

# 已知「接了但没完全建模」的 case / 属性
# ③⁸⁸（2026-10-23）：512/514 MaxHP/MaxEP 已接玩家被动/Command 全队，
# 且属性类限时状态会按持有者行动结束计时 → 从「部分」移除。
_PARTIAL_CASES = {}
_PARTIAL_ATTRS = {
    # 2026-10-22 wa179：DEX(12)/AGL(13)/HIT(15)/MISS(17) 已经进入
    # battle.hit_chance_percent（_hit_attr 会叠加 _attr_mods），不再标部分。
    # 2026-10-23 ③⁸⁸：CRIT(19) 的 case538/678 已在 _passive_fx_build 进
    # fx["crit"]、_combat_status_mods 进 crit_rate（伤害公式与观察面板都
    # 生效），不再算"部分"。
    # 2026-10-23 ③⁸⁹：MOV(11) 已实装——224 把属性推给客户端后
    # RoleData.Mov → BattleRoleProperty.Mov → 客户端 A* 移动范围/路径；
    # 服务器 _skill_move_to 按 MOV 走位、on_player_move 用切比雪夫距离
    # 兜底校验（超出 MOV 原地）。
    32: "LUCK：未建模",
}

# 按技能名识别的特殊机制（没有独立 add / add 只是占位）
_SPECIAL_SKILL_RULES = [
    {
        "match": "護るべき絆",
        "label": "連撃 6 Hit × STR×5（无视减伤，CP-10/Hit）",
        "handler": "_passive_fx_build（按技能名识别）",
    },
]

_SMILE_IDS = {12332, 11171, 13471, 12333}


def _load(name, default=None):
    p = os.path.join(HERE, name)
    try:
        with io.open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default if default is not None else {}


_ROLE_NAMES = None
_ROLE_DEFS = None
_SKILL_NAMES = None
_SKILL_PASSIVES = None
_SKILL_ADDS = None
_SKILL_CHAINS = None
_CRAFT_LEARNING = None
_STATUS_META = None
_STATUS_LABELS = None
_SAVE = None


def role_names():
    global _ROLE_NAMES
    if _ROLE_NAMES is None:
        _ROLE_NAMES = _load("role_names.json", {}).get("roles") or {}
    return _ROLE_NAMES


def role_defs():
    global _ROLE_DEFS
    if _ROLE_DEFS is None:
        _ROLE_DEFS = _load("role_defs.json", {}).get("roles") or {}
    return _ROLE_DEFS


def skill_names():
    global _SKILL_NAMES
    if _SKILL_NAMES is None:
        _SKILL_NAMES = _load("skill_names.json", {})
    return _SKILL_NAMES


def skill_passives():
    global _SKILL_PASSIVES
    if _SKILL_PASSIVES is None:
        _SKILL_PASSIVES = _load("skill_passives.json", {})
    return _SKILL_PASSIVES


def skill_adds():
    global _SKILL_ADDS
    if _SKILL_ADDS is None:
        _SKILL_ADDS = _load("skill_adds.json", {})
    return _SKILL_ADDS


def skill_chains():
    global _SKILL_CHAINS
    if _SKILL_CHAINS is None:
        _SKILL_CHAINS = _load("skill_chains.json", {})
    return _SKILL_CHAINS


def craft_learning():
    global _CRAFT_LEARNING
    if _CRAFT_LEARNING is None:
        _CRAFT_LEARNING = _load("craft_learning.json", {})
    return _CRAFT_LEARNING


def status_meta():
    global _STATUS_META
    if _STATUS_META is None:
        _STATUS_META = _load("status_meta.json", {})
    return _STATUS_META


def status_labels():
    global _STATUS_LABELS
    if _STATUS_LABELS is None:
        _STATUS_LABELS = _load("status_labels.json", {})
    return _STATUS_LABELS


def save_state():
    global _SAVE
    if _SAVE is None:
        _SAVE = _load("save_state.json", {})
    return _SAVE


def _skill_name(sid):
    try:
        nm = (skill_names().get(str(int(sid))) or "").strip()
    except (TypeError, ValueError):
        nm = ""
    return nm or ("技能 %s" % sid)


def _role_name(rid):
    rec = role_names().get(str(int(rid))) or {}
    return rec.get("name") or ("role %s" % rid)


def _case_label(case):
    rec = (status_labels().get("cases") or {}).get(str(int(case))) or {}
    return rec.get("zh") or rec.get("enum") or ("case %s" % case)


def _attr_label(attr):
    return (status_labels().get("attrs") or {}).get(str(int(attr)))\
        or ("attr%s" % attr)


def _int(x, default=0):
    try:
        return int(x)
    except (TypeError, ValueError):
        return default


def _is_case_expr(node):
    """AST 节点是否在读取名为 case 的字段/变量。"""
    for n in ast.walk(node):
        if isinstance(n, ast.Name) and n.id == "case":
            return True
        if isinstance(n, ast.Attribute) and n.attr == "case":
            return True
        if isinstance(n, ast.Subscript):
            sl = n.slice
            if isinstance(sl, ast.Constant) and sl.value == "case":
                return True
        if isinstance(n, ast.Call):
            fn = n.func
            if isinstance(fn, ast.Attribute) and fn.attr == "get" \
                    and n.args and isinstance(n.args[0], ast.Constant) \
                    and n.args[0].value == "case":
                return True
    return False


def _scope_name(stack):
    return ".".join(stack) if stack else "module"


class _HandlerScanner(ast.NodeVisitor):
    def __init__(self):
        self.stack = []

    def visit_FunctionDef(self, node):
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_AsyncFunctionDef(self, node):
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_Assign(self, node):
        for t in node.targets:
            if not isinstance(t, ast.Name):
                continue
            nm = t.id
            up = nm.upper()
            # 2026-10-22 wa179：以前只认 `ast.Dict`，漏掉了
            #   STATUS_DOT_PCT = {1046:5, 1047:6, 1048:7}（DoT）
            #   _DEBUFF_CASES = set([...1043/1046/1047...])（set-literal）
            # 导致毒/炎伤/黑暗被误判"未建模"。现在 dict / set/list/tuple
            # 字面量、以及 set([...]) 调用都按 case 集合收录。
            if "CASE" not in up and nm != "STATUS_DOT_PCT":
                continue
            keys = []
            if isinstance(node.value, ast.Dict):
                for k in node.value.keys:
                    if isinstance(k, ast.Constant) and isinstance(k.value, int):
                        keys.append(int(k.value))
            else:
                seq = None
                if isinstance(node.value, (ast.Set, ast.List, ast.Tuple)):
                    seq = node.value.elts
                elif isinstance(node.value, ast.Call) \
                        and isinstance(node.value.func, ast.Name) \
                        and node.value.func.id in ("set", "list", "tuple") \
                        and node.value.args \
                        and isinstance(node.value.args[0],
                                       (ast.Set, ast.List, ast.Tuple)):
                    seq = node.value.args[0].elts
                if seq is not None:
                    for e in seq:
                        if isinstance(e, ast.Constant) \
                                and isinstance(e.value, int):
                            keys.append(int(e.value))
            if not keys:
                continue
            where = "dict:" + nm if isinstance(node.value, ast.Dict) \
                else "set:" + nm
            for k in keys:
                _CASE_HANDLERS.setdefault(k, set()).add(where)
            if nm == "_ATTR_CASE_MAP" and isinstance(node.value, ast.Dict):
                for k, v in zip(node.value.keys, node.value.values):
                    if not (isinstance(k, ast.Constant)
                            and isinstance(k.value, int)
                            and isinstance(v, ast.Tuple)
                            and len(v.elts) >= 2):
                        continue
                    try:
                        attr = int(v.elts[0].value)
                        sign = 1
                        if isinstance(v.elts[1], ast.UnaryOp) \
                                and isinstance(v.elts[1].op, ast.USub):
                            sign = -1
                        elif isinstance(v.elts[1], ast.Constant):
                            sign = 1 if int(v.elts[1].value) >= 0 else -1
                        _ATTR_CASE_MAP[int(k.value)] = (attr, sign)
                    except (TypeError, ValueError):
                        continue
            if nm == "_GUILD_CASE_FIELDS":
                _GUILD_CASES.update(keys)
        self.generic_visit(node)

    def visit_Compare(self, node):
        # AT 奖励（_at_bonus_*）的 case 是「奖励类型」（1/11/12/13/21），
        # 与 status_meta 的 case 不是同一套编号，必须排除。
        if self.stack and self.stack[-1].startswith("_at_bonus"):
            self.generic_visit(node)
            return
        where = _scope_name(self.stack)
        left = node.left
        # 542 <= case <= 555
        if len(node.ops) == 2 and isinstance(left, ast.Constant) \
                and isinstance(left.value, int) \
                and _is_case_expr(node.comparators[0]) \
                and isinstance(node.comparators[1], ast.Constant) \
                and isinstance(node.comparators[1].value, int):
            lo, hi = int(left.value), int(node.comparators[1].value)
            if lo <= hi:
                _CASE_RANGES.append((lo, hi, where))
        for op, comp in zip(node.ops, node.comparators):
            if isinstance(op, ast.Eq):
                if isinstance(left, ast.Constant) \
                        and isinstance(left.value, int) \
                        and _is_case_expr(comp):
                    _CASE_HANDLERS.setdefault(left.value, set()).add(where)
                if isinstance(comp, ast.Constant) \
                        and isinstance(comp.value, int) \
                        and _is_case_expr(left):
                    _CASE_HANDLERS.setdefault(comp.value, set()).add(where)
            elif isinstance(op, (ast.In, ast.NotIn)):
                if _is_case_expr(left) and isinstance(comp, ast.Tuple):
                    for e in comp.elts:
                        if isinstance(e, ast.Constant) \
                                and isinstance(e.value, int):
                            _CASE_HANDLERS.setdefault(e.value, set()).add(
                                where + "[in]")
            elif isinstance(op, (ast.LtE, ast.GtE)):
                # case >= N / case <= N（单边；成对的范围上面已记）
                if _is_case_expr(left) and isinstance(comp, ast.Constant) \
                        and isinstance(comp.value, int):
                    _CASE_HANDLERS.setdefault(comp.value, set()).add(
                        where + "[range-edge]")
                if isinstance(left, ast.Constant) \
                        and isinstance(left.value, int) and _is_case_expr(comp):
                    _CASE_HANDLERS.setdefault(left.value, set()).add(
                        where + "[range-edge]")
        # 特殊 status id：aid == 8244 / aid in (12342, ...)
        for op, comp in zip(node.ops, node.comparators):
            if isinstance(op, ast.Eq):
                if isinstance(left, ast.Name) and left.id in ("aid", "add_id") \
                        and isinstance(comp, ast.Constant) \
                        and isinstance(comp.value, int):
                    _STATUS_HANDLERS.setdefault(comp.value, set()).add(where)
                if isinstance(comp, ast.Name) and comp.id in ("aid", "add_id") \
                        and isinstance(left, ast.Constant) \
                        and isinstance(left.value, int):
                    _STATUS_HANDLERS.setdefault(left.value, set()).add(where)
            elif isinstance(op, ast.In):
                if isinstance(left, ast.Name) and left.id in ("aid", "add_id") \
                        and isinstance(comp, ast.Tuple):
                    for e in comp.elts:
                        if isinstance(e, ast.Constant) \
                                and isinstance(e.value, int):
                            _STATUS_HANDLERS.setdefault(e.value, set()).add(
                                where + "[in]")
        self.generic_visit(node)

    def visit_Call(self, node):
        fn = getattr(node.func, "id", "")
        if fn in ("_enemy_pstatus_has", "_pstatus_has", "_status_has"):
            if node.args and isinstance(node.args[-1], ast.Constant) \
                    and isinstance(node.args[-1].value, int):
                _STATUS_HANDLERS.setdefault(
                    int(node.args[-1].value), set()).add(
                        _scope_name(self.stack))
        # 2026-10-22 wa179：这些函数的参数是 **case**（不是 status id）。
        #   _status_has_case(conn, order, *cases)
        #   _status_entry(conn, order, case)
        #   _status_param(conn, order, case, index, default)
        # 以前没扫 → 毒/炎伤/黑暗/冻结被误判未建模。
        if fn in ("_status_has_case", "_status_entry"):
            for arg in node.args[2:]:
                if isinstance(arg, ast.Constant) \
                        and isinstance(arg.value, int):
                    _CASE_HANDLERS.setdefault(int(arg.value), set()).add(
                        _scope_name(self.stack) + "[case]")
        elif fn == "_status_param":
            if len(node.args) >= 3 \
                    and isinstance(node.args[2], ast.Constant) \
                    and isinstance(node.args[2].value, int):
                _CASE_HANDLERS.setdefault(
                    int(node.args[2].value), set()).add(
                        _scope_name(self.stack) + "[case]")
        self.generic_visit(node)


def scan_battle_handlers():
    """扫 battle.py，填充 case/status id → 处理位置。幂等。"""
    if _CASE_HANDLERS:
        return
    try:
        src = io.open(BATTLE_PY, encoding="utf-8").read()
        tree = ast.parse(src)
    except (OSError, SyntaxError, ValueError):
        return
    _HandlerScanner().visit(tree)


def _handlers_for(case):
    out = set(_CASE_HANDLERS.get(int(case), set()))
    for lo, hi, where in _CASE_RANGES:
        if lo <= int(case) <= hi:
            out.add(where + "[range]")
    return out


def _handler_text(h):
    base = h.split(":")[-1].split("[")[0]
    note = _HANDLER_NOTES.get(base)
    return base + ("（%s）" % note if note else "")


def _handler_short(h):
    base = h.split(":")[-1].split("[")[0]
    if "GUILD_CASE_FIELDS" in h:
        return base + "(仅公会)"
    if "[range" in h:
        return base + "[范围]"
    return base


def _is_guild_handler(h):
    return "GUILD_CASE_FIELDS" in h


def classify_status(status_id, case, params):
    """返回 (状态, 处理位置列表, 说明)。"""
    scan_battle_handlers()
    handlers = _handlers_for(case)
    special = set(_STATUS_HANDLERS.get(int(status_id), set()))
    useful = [h for h in handlers if not _is_guild_handler(h)]
    if special:
        useful = list(dict.fromkeys(list(useful) + list(special)))
    note = ""
    if int(case) in _PARTIAL_CASES:
        state = PARTIAL
        note = _PARTIAL_CASES[int(case)]
    elif int(case) in _ATTR_CASE_MAP:
        attr = _ATTR_CASE_MAP[int(case)][0]
        if attr in _PARTIAL_ATTRS:
            state = PARTIAL
            note = _PARTIAL_ATTRS[attr]
        else:
            state = IMPL
    elif int(case) == 1:
        # 2026-10-25 wa249：アースグロウ(10302/10303) / メルティライズ(10301)
        # 是「每回合 HP10% / CP+10」的持续回复，已在 _status_tick 结算；
        # 其余 case 1 仍是纯图标/占位。
        if int(status_id) in (10301, 10302, 10303) or special:
            state = IMPL
            note = ("case 1 持续回复（HP10%/回合 或 CP+10/回合）"
                    if not special else "特殊 status id 已单独处理")
        else:
            state = DISPLAY
            note = "case 1 = Basic（无战斗数值；图标/占位/由技能名规则处理）"
    elif useful:
        state = IMPL
    else:
        state = UNMODELED
    if special and state != UNMODELED:
        note = (note + "；" if note else "") + "特殊 status id 已单独处理"
    return state, sorted(useful), note


def describe_status(status_id, meta, params):
    case = _int(meta.get("case")
                or (status_labels().get("status_case") or {})
                .get(str(status_id)) or 0)
    label = _case_label(case)
    p = [int(x) for x in (params or [])]
    if case in _ATTR_CASE_MAP:
        attr, sign = _ATTR_CASE_MAP[case]
        vt = p[1] if len(p) > 1 else 0
        val = p[2] if len(p) > 2 else 0
        return "%s %s%d%s" % (_attr_label(attr),
                              "+" if sign > 0 else "-", val,
                              "%" if vt == 2 else "")
    if case == 1068:
        val = (p[3] if len(p) > 3 else 0) or (p[4] if len(p) > 4 else 0)
        return "伤害 +%d%%%s" % (val, "（微笑系）"
                                if int(status_id) in _SMILE_IDS else "")
    if case == 678:
        val = (p[2] if len(p) > 2 else 0) or (p[1] if len(p) > 1 else 0)
        return "会心率 +%d%%" % val
    if case == 676:
        val = (p[2] if len(p) > 2 else 0) or (p[1] if len(p) > 1 else 0)
        return "会心伤害 +%d%%" % val
    if case in (702, 703):
        val = (p[2] if len(p) > 2 else 0) or (p[1] if len(p) > 1 else 0)
        return "伤害 %s%d%%" % ("+" if case == 702 else "-", val)
    if case in (704, 705):
        val = (p[2] if len(p) > 2 else 0) or (p[1] if len(p) > 1 else 0)
        return "伤害 %s%d" % ("+" if case == 704 else "-", val)
    if case == 512:
        val = (p[2] if len(p) > 2 else 0) or (p[1] if len(p) > 1 else 0)
        return "最大HP +%d%%" % val if p[1:2] == [2] else "最大HP +%d" % val
    if case == 514:
        val = (p[2] if len(p) > 2 else 0) or (p[1] if len(p) > 1 else 0)
        return "最大EP +%d" % val
    if case in (710, 711):
        el = p[1] if len(p) > 1 else 0
        val = (p[2] if len(p) > 2 else 0) or 0
        return "元素%d伤害 %s%d%%" % (el, "+" if case == 710 else "-", val)
    if case == 1058:
        return "戦闘不能回避 %d 次" % _int(meta.get("eventCounterCap"), 0)
    if case == 772:
        return "魔法攻撃無効 %d 次 / %d 回合" % (
            _int(meta.get("eventCounterCap"), 0),
            p[0] if p else 0)
    if case == 1056:
        return "即死（一撃で戦闘不能）"
    if case == 1078:
        attr = p[0] if p else 0
        rate = p[1] if len(p) > 1 else 0
        return "固定伤害 %s×%s" % (_attr_label(attr), rate / 100.0)
    if case == 1057:
        return "复活"
    if case == 1049:
        return "隐身（敌方不可选）"
    if case == 1080:
        val = (p[3] if len(p) > 3 else 0) or (p[2] if len(p) > 2 else 0)
        return "会心伤害 +%d%%" % val
    if case == 263:
        return "AT 提前 %d" % (p[0] if p else 0)
    if case in (256, 258, 260):
        val = (p[1] if len(p) > 1 else 0) or (p[0] if p else 0)
        return "%s %d" % (label, val)
    if case == 1:
        return "无战斗数值（显示/占位）"
    if case:
        return "%s params=%s" % (label, p[:4])
    return "（无 case）"


def _test_hint(status_id, case, params, desc, state):
    """给这条状态生成一条最小验证建议（数据层/公式层/链路层）。"""
    case = int(case)
    p = [int(x) for x in (params or [])]
    sid = int(status_id)
    if sid == 8244:
        return ("用即死技能/爆雷符打该单位 → 期望「一撃での戦闘不能を"
                "無効化」发动、HP 保持，不挂即死状态")
    if sid in (12342, 12345, 12313, 13507, 13508):
        return "先消耗一次戦闘不能回避，再确认次数回满/增加（再獲得）"
    if state == UNMODELED:
        return ("先在 battle.py 增加 case %s 的处理，再用固定随机数写"
                "数据层 + 公式层测试" % case)
    if case in _ATTR_CASE_MAP:
        return ("挂 status %s → 读属性面板/攻防公式前后值（期望 %s）"
                % (status_id, desc))
    if case == 1068:
        return ("固定 random，比较有/无 status %s 的同一技能伤害"
                "（期望 %s）；微笑系同时看 AT+15/CP+30"
                % (status_id, desc))
    if case == 1058:
        return ("用致命伤害/即死打该单位 → 期望 HP 停 1 / 即死保持原 HP，"
                "event 次数 -1")
    if case == 772:
        return "用魔法打该单位 → 期望 0 伤害，516 次数 -1，归零后失效"
    if case == 1056:
        return "用即死技能 → 期望秒杀；先验证 8244/1058 的优先级"
    if case == 1078:
        return ("用该技能打 HP 100000 目标 → 期望立即扣 %s×%s"
                % (_attr_label(p[0] if p else 0),
                   (p[1] if len(p) > 1 else 0) / 100.0))
    if case in (512, 514):
        return "挂 status 前后读 MaxHp/MaxEp，断言差值与 params 一致"
    if case == 1:
        return "只需检查图标/日志；若有实际效果，查技能名特殊规则或 note1"
    return "固定 random，对比有/无该 status 的战斗日志数值"


def _condition_text(cond, param):
    if cond == 1:
        return "稀有度≥%d" % param
    if cond == 2:
        return "絆条件=%d" % param if param else "絆条件（无限制）"
    if cond == 3:
        return "Aura/战技列表包含该技能"
    if cond == 4:
        return "衣装=%d" % param
    if cond == 5:
        return "装备组=%d（本服无数据 → _passive_skill_ids 保守禁用）" % param
    return "条件类型 %d=%d" % (cond, param)


def _row_conditions(row):
    out = []
    for i in (1, 2, 3):
        try:
            c = int(row[i * 2 - 1])
            p = int(row[i * 2])
        except (IndexError, TypeError, ValueError):
            continue
        if c:
            out.append({"type": c, "param": p,
                        "label": _condition_text(c, p)})
    return out


def _chain(sid):
    out = []
    seen = set()
    cur = int(sid)
    for _ in range(12):
        if not cur or cur in seen:
            break
        seen.add(cur)
        out.append(cur)
        nxt = _int((skill_chains().get(str(cur)) or {}).get("next"), 0)
        if not nxt:
            break
        cur = nxt
    return out


def _type_label(typ):
    return (status_labels().get("entypes") or {}).get(str(int(typ)))\
        or ("type %s" % typ)


def _craft_swap(group):
    return ((save_state().get("craft_swap") or {}).get(str(group)) or {})


def _role_passive_rows(rid):
    """craft_learning 中该角色 craftGroup 的被动/指挥行。"""
    rd = role_defs().get(str(int(rid))) or {}
    rn = role_names().get(str(int(rid))) or {}
    group = _int(rd.get("craftGroup") or rn.get("group"), 0)
    rows = craft_learning().get(str(group)) or []
    out = []
    seen = set()
    for row in rows:
        if not isinstance(row, list) or not row:
            continue
        sid = _int(row[0], 0)
        if not sid or sid in seen:
            continue
        typ = _int((skill_passives().get(str(sid)) or {}).get("type"), 0)
        if typ not in (3, 4):
            continue
        seen.add(sid)
        out.append((sid, row))
    return group, out


def _live_active_skills(rid):
    """当前存档下 _passive_skill_ids 的结果；失败返回 (set, error)。"""
    try:
        import battle as B

        class FC:
            def __init__(self, state):
                self.state = state
                self.addr = "audit"

        roots = B._passive_skill_ids(FC(save_state()), int(rid))
        return set(int(x) for x in roots), ""
    except Exception as e:  # 数据/存档缺失时不阻断审计
        return set(), "%s: %s" % (type(e).__name__, e)


def audit_role(rid, live=True, active_only=False):
    scan_battle_handlers()
    rid = int(rid)
    rn = role_names().get(str(rid)) or {}
    rd = role_defs().get(str(rid)) or {}
    group, rows = _role_passive_rows(rid)
    live_set, live_err = (_live_active_skills(rid) if live else (set(), ""))
    owned = rid in [int(x) for x in (save_state().get("roles_owned") or [])
                    if str(x).isdigit() or isinstance(x, int)]
    swap = _craft_swap(group)

    skills = []
    for root, row in rows:
        chain = _chain(root)
        max_sid = chain[-1] if chain else root
        current = _int(swap.get(str(root), root), root)
        typ = _int((skill_passives().get(str(max_sid)) or {}).get("type"),
                   _int((skill_passives().get(str(root)) or {}).get("type"), 0))
        special = []
        root_name = _skill_name(root)
        for rule in _SPECIAL_SKILL_RULES:
            if rule["match"] in root_name:
                special.append({"label": rule["label"],
                                "handler": rule["handler"]})
        adds = skill_adds().get(str(max_sid)) or []
        if not adds and current != max_sid:
            adds = skill_adds().get(str(current)) or []
        if not adds and root != max_sid and root != current:
            adds = skill_adds().get(str(root)) or []
        status_map = OrderedDict()
        for ent in adds:
            try:
                sid, params = int(ent[0]), list(ent[1] or [])
            except (IndexError, TypeError, ValueError):
                continue
            key = (sid, tuple(params))
            if key in status_map:
                status_map[key]["count"] += 1
                continue
            meta = status_meta().get(str(sid)) or {}
            case = _int(meta.get("case")
                        or (status_labels().get("status_case") or {})
                        .get(str(sid)) or 0)
            state, handlers, note = classify_status(sid, case, params)
            status_map[key] = {
                "id": sid,
                "case": case,
                "case_label": _case_label(case),
                "params": params,
                "description": describe_status(sid, meta, params),
                "rate": ent[2] if len(ent) > 2 else 1,
                "state": state,
                "handlers": handlers,
                "handler_text": [_handler_short(h) for h in handlers],
                "note": note,
                "event": _int(meta.get("event"), 0),
                "event_cap": _int(meta.get("eventCounterCap"), 0),
                "icon": _int(meta.get("iconId"), 0),
                "count": 1,
            }
            status_map[key]["test_hint"] = _test_hint(
                sid, case, params, status_map[key]["description"], state)
        statuses = list(status_map.values())
        skills.append({
            "root": root,
            "root_name": root_name,
            "type": typ,
            "type_label": _type_label(typ),
            "chain": [{"id": s, "name": _skill_name(s),
                       "level": _int((skill_chains().get(str(s))
                                      or {}).get("lv"), 1)}
                      for s in chain],
            "current": current,
            "current_name": _skill_name(current),
            "max": max_sid,
            "max_name": _skill_name(max_sid),
            "conditions": _row_conditions(row),
            "active_now": (current in live_set) if live else None,
            "special": special,
            "statuses": statuses,
        })

    def _unique_statuses(skill_list):
        out = OrderedDict()
        for sk in skill_list:
            for st in sk["statuses"]:
                out[(st["id"], tuple(st["params"]))] = st
        return out

    active_skills = sum(1 for sk in skills if sk["active_now"])
    active_statuses = len(_unique_statuses(
        [sk for sk in skills if sk["active_now"]]))
    if active_only:
        skills = [sk for sk in skills if sk["active_now"]]
    unique_statuses = _unique_statuses(skills)
    counts = Counter(st["state"] for st in unique_statuses.values())
    unmodeled = []
    _seen_unmodeled = set()
    for sk in skills:
        for st in sk["statuses"]:
            key = (sk["root"], st["id"], st["case"])
            if st["state"] == UNMODELED and key not in _seen_unmodeled:
                _seen_unmodeled.add(key)
                unmodeled.append({
                    "skill": sk["root"], "skill_name": sk["root_name"],
                    "status": st["id"], "case": st["case"],
                    "description": st["description"],
                })
    return {
        "role": {
            "id": rid,
            "name": rn.get("name") or _role_name(rid),
            "rarity": _int(rn.get("rarity"), 0),
            "avatar": _int(rn.get("avatar"), 0),
            "craft_group": group,
            "owned": owned,
        },
        "live": {"enabled": bool(live), "error": live_err,
                 "active_skills": sorted(live_set)},
        "skills": skills,
        "summary": {
            "skills": len(skills),
            "active_skills": active_skills,
            "statuses": len(unique_statuses),
            "active_statuses": active_statuses,
            "implemented": counts[IMPL],
            "partial": counts[PARTIAL],
            "display": counts[DISPLAY],
            "unmodeled": counts[UNMODELED],
            "special_skills": sum(1 for sk in skills if sk["special"]),
            "unmodeled_items": unmodeled,
        },
    }


def format_text(report, hints=False):
    r = report["role"]
    lines = []
    lines.append("=" * 72)
    lines.append("角色 %s %s（★%s，衣装 %s，craftGroup %s，%s）"
                 % (r["id"], r["name"], r["rarity"] or "?",
                    r["avatar"] or "?", r["craft_group"],
                    "已拥有" if r["owned"] else "未拥有"))
    if report["live"]["enabled"]:
        if report["live"]["error"]:
            lines.append("当前存档检查：失败（%s）" % report["live"]["error"])
        else:
            lines.append("当前存档生效被动：%s"
                         % (report["live"]["active_skills"] or "无"))
    lines.append("处理位置：_passive_fx_build=玩家被动启动；"
                 "_ATTR_CASE_MAP=属性面板/攻防；"
                 "_combat_status_mods=伤害/会心/元素；"
                 "on_player_attack=技能附加")
    lines.append("")
    for sk in report["skills"]:
        cur = sk["current"]
        mx = sk["max"]
        cur_tag = "当前=%s %s" % (cur, sk["current_name"])
        if cur != mx:
            cur_tag += " / 最终=%s %s" % (mx, sk["max_name"])
        lines.append("[%s] %s（%s）" % (sk["root"], sk["root_name"],
                                       sk["type_label"]))
        lines.append("  %s" % cur_tag)
        conds = "；".join(c["label"] for c in sk["conditions"]) or "无条件"
        live = ""
        if sk["active_now"] is not None:
            live = "　当前生效：%s" % ("是" if sk["active_now"] else "否")
        lines.append("  条件：%s%s" % (conds, live))
        for sp in sk["special"]:
            lines.append("  特殊：%s → %s" % (sp["label"], sp["handler"]))
        if not sk["statuses"]:
            lines.append("  状态：无 add（需人工核对技能说明/note1）")
        for st in sk["statuses"]:
            handlers = " / ".join(st["handler_text"]) or "—"
            cnt = "×%d" % st["count"] if st.get("count", 1) > 1 else ""
            lines.append("    %-6s%s case%-5s %-26s → %s（%s）"
                         % (st["id"], cnt, st["case"], st["description"],
                            st["state"], handlers))
            if st["note"]:
                lines.append("         %s" % st["note"])
            if hints:
                lines.append("         测试：%s" % st.get("test_hint", ""))
        lines.append("")
    s = report["summary"]
    if report["live"]["enabled"] and not report["live"]["error"]:
        live_txt = "当前生效 %d" % s.get("active_skills", 0)
        live_st_txt = "当前生效 %d" % s.get("active_statuses", 0)
    else:
        live_txt = live_st_txt = "当前存档未检查"
    lines.append("汇总：%d 个被动/指挥技能（%s），"
                 "%d 条状态（%s）；"
                 "已实现 %d / 部分 %d / 纯显示 %d / 未建模 %d；"
                 "特殊机制技能 %d"
                 % (s["skills"], live_txt, s["statuses"], live_st_txt,
                    s["implemented"], s["partial"], s["display"],
                    s["unmodeled"], s.get("special_skills", 0)))
    if s["unmodeled_items"]:
        lines.append("未建模：")
        for it in s["unmodeled_items"]:
            lines.append("  - skill %s %s / status %s / case %s：%s"
                         % (it["skill"], it["skill_name"], it["status"],
                            it["case"], it["description"]))
    return "\n".join(lines)


def scan_unmodeled(limit=40):
    """全量扫描：每个被动技能的最终阶 add 里未建模的 case。"""
    scan_battle_handlers()
    by_case = {}
    skills_per_case = {}
    role_by_group = {}
    for rid, rec in role_defs().items():
        g = _int(rec.get("craftGroup"), 0)
        if g and g not in role_by_group:
            role_by_group[g] = _role_name(rid)
    for group, rows in craft_learning().items():
        for row in rows:
            if not isinstance(row, list) or not row:
                continue
            root = _int(row[0], 0)
            typ = _int((skill_passives().get(str(root)) or {}).get("type"), 0)
            if typ not in (3, 4):
                continue
            chain = _chain(root)
            max_sid = chain[-1] if chain else root
            for ent in (skill_adds().get(str(max_sid)) or []):
                try:
                    sid, params = int(ent[0]), list(ent[1] or [])
                except (IndexError, TypeError, ValueError):
                    continue
                meta = status_meta().get(str(sid)) or {}
                case = _int(meta.get("case")
                            or (status_labels().get("status_case") or {})
                            .get(str(sid)) or 0)
                state, _h, _n = classify_status(sid, case, params)
                if state != UNMODELED:
                    continue
                rec = by_case.setdefault(case, {
                    "case": case, "label": _case_label(case),
                    "statuses": set(), "skills": set(), "groups": set()})
                rec["statuses"].add(sid)
                rec["skills"].add(root)
                rec["groups"].add(int(group))
                skills_per_case.setdefault(case, set()).add(
                    _skill_name(root))
    out = []
    for case, rec in by_case.items():
        roles = [role_by_group.get(g, "group %s" % g)
                 for g in sorted(rec["groups"])[:3]]
        out.append({
            "case": case,
            "label": rec["label"],
            "statuses": sorted(rec["statuses"]),
            "skills": sorted(rec["skills"]),
            "skill_names": sorted(skills_per_case.get(case, set()))[:3],
            "roles": roles,
            "count": len(rec["skills"]),
        })
    out.sort(key=lambda x: (-x["count"], x["case"]))
    return out[:limit]


def main(argv=None):
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                                      errors="replace")
    ap = argparse.ArgumentParser(
        description="角色被动/指挥技还原审计（数据链 + battle.py 处理位置）")
    ap.add_argument("roles", nargs="*", type=int, help="角色 id（可多个）")
    ap.add_argument("--json", action="store_true", help="输出 JSON 到 stdout")
    ap.add_argument("--out", help="JSON 写入指定文件（UTF-8）")
    ap.add_argument("--no-live", action="store_true",
                    help="不读取当前存档的生效被动")
    ap.add_argument("--active-only", action="store_true",
                    help="只显示当前存档生效的被动/指挥技能")
    ap.add_argument("--hints", action="store_true",
                    help="每条状态额外输出最小验证建议")
    ap.add_argument("--unmodeled", action="store_true",
                    help="全量扫描被动里未建模的 case（可只做规划）")
    args = ap.parse_args(argv)

    if args.unmodeled:
        rows = scan_unmodeled()
        if args.json or args.out:
            data = {"unmodeled_cases": rows}
            text = json.dumps(data, ensure_ascii=False, indent=1)
        else:
            lines = ["未建模 case（按使用技能数排序，最多 40 条）："]
            for r in rows:
                lines.append(
                    "  case%-5s %-18s %2d 个技能 / status %s / 例：%s"
                    % (r["case"], r["label"], r["count"],
                       ",".join(str(x) for x in r["statuses"][:6]),
                       "、".join(r["skill_names"])))
            text = "\n".join(lines)
        if args.out:
            with io.open(args.out, "w", encoding="utf-8") as f:
                f.write(text + "\n")
            print("wrote %s" % args.out)
        else:
            print(text)
        return 0

    if not args.roles:
        ap.error("至少给一个角色 id（或使用 --unmodeled）")

    reports = [audit_role(r, live=not args.no_live,
                          active_only=args.active_only)
               for r in args.roles]
    if args.out:
        with io.open(args.out, "w", encoding="utf-8") as f:
            json.dump(reports if len(reports) > 1 else reports[0], f,
                      ensure_ascii=False, indent=1)
        print("wrote %s" % args.out)
        return 0
    if args.json:
        print(json.dumps(reports if len(reports) > 1 else reports[0],
                         ensure_ascii=False, indent=1))
    else:
        print("\n".join(format_text(rep, hints=args.hints)
                        for rep in reports))
    return 0


if __name__ == "__main__":
    sys.exit(main())
