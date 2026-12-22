"""战斗客户端模型（只给测试用）：照手游客户端的状态机收发消息，收到会让客户端停住的东西就抛 Hang。

规则来自 docs/mobile/07 第 9 节「W0 结论」。画面、寻路、数值不管，只管：
  - 每个状态等哪种命令、命令队列和等待是否一一对应；
  - 演出数据里客户端直接解引用的字段；
  - 自己算的时间轴，和服务器给的对不上时记进 resyncs（客户端会整条重建，不会停）；
  - 咏唱的法术区域：目标离场后发动会停；
  - 胜负：202 要在这一手的 226 之前到。
服务器是一个函数 server(cmd, ints, strs) → [(cmd, ints, strs), …]。
"""
import json
import math

# 服务器 → 客户端
START_BATTLE, END_BATTLE, ATTACK, RETREAT, SPELL, MOVE, WAIT, END_REWARD, START_TURN, CONTINUE = 201, 202, 203, 204, 205, 206, 207, 209, 211, 212
SBREAK, RETREAT_RATE, ITEM_RANGE, FORCE_QUIT = 210, 221, 223, 235
RETARGET, SINGLE_RETREAT, OPENING, CHANGE, ATTR_UPDATE, POLLING, END_TURN = 215, 217, 218, 222, 224, 225, 226
FLAGS, SKILL_TARRY, SPELL_TARRY, SYNC, APPEND, REMOVE, TICK, USE = 213, 219, 220, 512, 513, 514, 515, 516      # 后五个是状态模块的
CANNOT = ("5", "9", "12")                                          # 不能行动、混乱、挑発：不给菜单，直接要 111
OPENS_ACTION = (ATTACK, RETREAT, SPELL, MOVE, WAIT)                # 这几个只开一手，等 226 才进命令队列
ACTIONS = (ATTACK, SPELL, MOVE, WAIT, SINGLE_RETREAT)              # AI 状态认的行动
SILENT = (RETREAT, SPELL, MOVE, WAIT)                              # 只演 225 的 strs[1]
EP_ATTR, SPD_ATTR = 3, 10
MAX_SPD = 130
INIT_TARRY = MOVE_TARRY = 20
FLOATING = 100000                                                  # 没有动作的跳字技能，不用预载（旧实现一直在用）
COMMON = range(100000, 100101)                                     # BattleResUtil.OrderBattleCommonSkill：总会预载的
RUSH = 21                                                          # at_bonus._case：连续行动
PLAYER, ENEMY = "player", "enemy"


class Hang(AssertionError):
    """客户端会停在这里不再发消息。"""


def delay_of(tarry, spd):
    spd = max(0, min(MAX_SPD, int(spd)))
    return math.floor(round(tarry * 100 / spd, 4)) if tarry and spd else 0


class Unit:
    def __init__(self, order, side, hp, spd):
        self.order, self.side, self.hp, self.spd = order, side, hp, spd
        self.dead = False
        self.spelling = None                                       # RoleData.spellingInfo
        self.flags, self.attrs = {}, {}                            # attrs：224 给过的能力值
        self.rates = {}                                            # {(219 / 220, 键): 延迟率}
        self.ep = self.cp = None                                   # 消息里给过才知道
        self.item_range = self.retreat = 0
        self.area = None                                           # 正在咏唱：{"skill", "point" 或 "target"}


class Client:
    """team：[(hp, spd)]，先发在前；bench：替补人数（占 Order，不进场）。
    mob(role, lv) → (hp, spd)；skill(id) → {"delay", "spell_delay", "affected", "select_map", "type", "element"}，没有返回 None；bonus_case(id) → at_bonus._case；
    known(Order) → 开战时预载了的技能，None 就不查。"""

    def __init__(self, server, team, bench, mob, skill, bonus_case=lambda i: 0, known=None, case=lambda i: i, uid="u{}".format):
        self.known, self.case, self.uid = known, case, uid         # case(状态) → StatusCase；uid(Order)
        self.server, self.team, self.bench, self.mob, self.skill, self.bonus_case = server, team, bench, mob, skill, bonus_case
        self.units, self.line = {}, []                             # line：[[单位, 延迟]]，按行动先后
        self.cmds, self.pending = [], None                         # 命令队列；正在拼的一手
        self.finished, self.win, self.fled, self.again = False, None, False, 0
        self.item_delay = None                                     # 正在用的道具的延迟，不看技能的
        self.previous_bonus, self.bonuses, self.sync = None, [], {}
        self.sbreak = None                                         # 210 的回答
        self.segments, self.left = [], 0
        self.resyncs, self.turns, self.log = [], 0, []
        self.pools, self.icons = {}, {}                            # 状态池 {uid: {状态: [剩下的回合, 用了几次]}}；演出过的图标 {Order: 同样}

    # ---- 收发 ----
    def send(self, cmd, ints=(), strs=()):
        self.log.append(("C", cmd, list(ints)))
        for got in self.server(cmd, list(ints), list(strs)):
            self.receive(*got)

    def receive(self, cmd, ints, strs):
        self.log.append(("S", cmd, list(ints)))
        if cmd == START_BATTLE:
            self._segment(strs[0])
        elif cmd == END_BATTLE:
            self.win = bool(strs[0]) and json.loads(strs[0])
            self.finished = True
            if self.win:                                           # 赢了才读奖励和收尾演出
                json.loads(strs[1]), json.loads(strs[2])
        elif cmd in OPENS_ACTION:
            self.pending = {"cmd": cmd, "attacks": [], "ticks": [], "ints": ints}
            if cmd == SPELL:
                self.pending["spelling"] = self._unit(ints[0]).spelling = self._spelling(strs[0])
        elif cmd == POLLING:
            if self.pending is not None:
                self.pending["attacks"] += json.loads(strs[0])
                self.pending["ticks"] += json.loads(strs[1])
        elif cmd == END_TURN:
            if self.pending is None:
                raise Hang("226 前面没有 203–207，客户端丢弃这条")
            self.sync = json.loads(strs[0])["timeline_infos"]
            self._next_bonus(json.loads(strs[1]))
            self.cmds.append({**self.pending, "finished": self.finished})
            self.pending = None
        elif cmd == START_TURN:
            self.previous_bonus = None
            self.cmds.append({"cmd": cmd, "attacks": json.loads(strs[0]), "ticks": []})
        elif cmd == OPENING:
            self.sync = json.loads(strs[0])["timeline_infos"]
            self.cmds.append({**(self.pending or {"attacks": [], "ticks": []}), "cmd": cmd})
            self.pending = None
        elif cmd == SINGLE_RETREAT:
            self.sync = json.loads(strs[0])["timeline_infos"]
            self._next_bonus(json.loads(strs[1]))
            self.cmds.append({"cmd": cmd, "attacks": [], "ticks": [], "finished": self.finished})
        elif cmd == SBREAK:
            self.sbreak = ints[0] == 1
        elif cmd == RETARGET:
            self._unit(ints[0]).spelling = self._spelling(strs[0])
        elif cmd == ATTR_UPDATE:
            unit = self._unit(ints[0])
            if ints[1] == SPD_ATTR:
                unit.spd = int(ints[2])
            elif ints[1] == EP_ATTR:
                unit.ep = int(ints[2])
            unit.attrs[ints[1]] = ints[2]
        elif cmd == FLAGS:
            flags = json.loads(strs[0])
            if set(flags) != {str(i) for i in range(1, 14)}:
                raise Hang("RoleStatusFlag 缺键")
            self._unit(ints[0]).flags = flags
        elif cmd == SYNC:
            if strs[0] != "1":                                     # 片数，只会有一片
                self.pools = {uid: {s["id"]: self._left(s) for s in statuses} for uid, statuses in json.loads(strs[0])["pools"].items()}
        elif cmd == APPEND:
            data = json.loads(strs[0])
            self.pools.setdefault(data["uid"], {}).setdefault(data["status"]["id"], self._left(data["status"]))      # 已经有的不会替换
        elif cmd == REMOVE:
            self.pools.get(strs[0], {}).pop(ints[0], None)
        elif cmd == TICK and ints[0] in self.pools.get(strs[0], {}):
            self.pools[strs[0]][ints[0]][0] -= 1
        elif cmd == USE and ints[0] in self.pools.get(strs[0], {}):
            self.pools[strs[0]][ints[0]][1] += 1
        elif cmd in (SKILL_TARRY, SPELL_TARRY):
            self._unit(ints[0]).rates[cmd, ints[1]] = ints[2]
        elif cmd == ITEM_RANGE:
            self._unit(ints[0]).item_range = ints[1]
        elif cmd == RETREAT_RATE:
            self._unit(ints[0]).retreat = ints[1]
        elif cmd == CONTINUE:                                      # 没有 226，直接进命令队列
            json.loads(strs[0])
            self.again = ints[0]
            self.sync = json.loads(strs[2])["timeline_infos"]
            self.cmds.append({"cmd": cmd, "attacks": json.loads(strs[1]), "ticks": []})
        elif cmd == FORCE_QUIT:
            self.finished = True
        elif cmd == CHANGE:
            raise NotImplementedError("客户端模型还没有 %d" % cmd)

    @staticmethod
    def _left(status):
        return [status["case_params"][0] - status["tick_counter"], status["event_counter"]]

    def _icons(self, order, changes):
        icons = self.icons.setdefault(int(order), {})
        for change in changes:
            icons.pop(change["status"]["id"], None)
            if change["status_change"] != 2:
                icons[change["status"]["id"]] = self._left(change["status"])

    def _segment(self, text):
        if not self.left:
            self.segments, self.left = [], int(text)
            return
        self.segments.append(text)
        self.left -= 1
        if not self.left:
            self._start(json.loads("".join(self.segments)))

    @staticmethod
    def _spelling(text):
        info = json.loads(text)
        if info and info.get("target_battle_order"):               # OnDeserialized：非 0 才减 1，0 就当 Order 0
            info["target_battle_order"] -= 1
        return info

    def _next_bonus(self, bonus):
        self.previous_bonus = self.bonuses.pop(0)
        self.bonuses.append(bonus)

    def _unit(self, order):
        if int(order) not in self.units:
            raise Hang("没有 Order %s 的单位" % order)
        return self.units[int(order)]

    # ---- 开战 ----
    def _start(self, battle):
        first = len(self.team) + self.bench
        for order, (hp, spd) in enumerate(self.team):
            self.units[order] = Unit(order, PLAYER, hp, spd)
        foes = [(role, battle["mob_lv"]) for role in battle["mob_ids"] or ()] + [(data["id"], data["level"]) for data in battle.get("enemy_roles") or ()]
        for i, (role, lv) in enumerate(foes):
            self.units[first + i] = Unit(first + i, ENEMY, *self.mob(role, lv))
        self.bonuses = list(battle["at_bonus"])
        if not self.bonuses:
            raise Hang("at_bonus 是空的，战斗界面建不起来")
        places = [battle["map_deployment"].get(str(o)) for o in self.units]
        if None in places:
            raise Hang("map_deployment 缺单位")
        self.icons = {o: {k: list(v) for k, v in self.pools.get(self.uid(o), {}).items()} for o in self.units}      # 战斗界面建起来时读状态池
        self.sync = battle["timeline"]["timeline_infos"]
        self._rebuild()
        if len(self.line) != len(self.units):
            raise Hang("开场时间轴缺单位")

    def open(self):
        """117 → 201，114 → 开场演出。"""
        self.send(117)
        if not self.units:
            raise Hang("117 之后没有收到 201")
        self.send(114)
        self._perform(self._wait(OPENING, START_TURN))

    # ---- 一回合 ----
    def interrupt(self, unit):
        """S ブレイク：108 → 210。放行后客户端收掉它的法术区域，插到队首。"""
        self.sbreak = None
        self.send(108, [unit.order + 1])
        if self.sbreak is None:
            raise Hang("108 之后没有收到 210")
        if self.sbreak:
            unit.area = None
            next(x for x in self.line if x[0] is unit)[1] = -1
            self.line.sort(key=lambda x: x[1])
            self._rebase()
        return self.sbreak

    def turn(self, auto=0, choose=None, sbreak=None):
        """走一回合；sbreak：在这一手的操作菜单里抢 S 的单位（只有手动时）；choose(client, unit) 给手动操作：("attack", [目标 Order], 技能, (x, y)) / ("spell", 技能, (x, y)) / ("item", 格子, 道具, 延迟, [目标 Order], (x, y)) / ("move", (x, y)) / ("wait",) / ("retreat",)。"""
        self.turns += 1
        self.send(109, [auto])
        self._perform(self._wait(START_TURN))
        unit = self.first
        if sbreak and unit.area is None and unit.side == PLAYER and not auto and self.interrupt(sbreak):
            unit = sbreak
        if unit.area is not None:
            cmd = self._cast(unit)
        elif unit.side == ENEMY or auto or choose is None or any(unit.flags.get(f) for f in CANNOT):
            self.send(111, [auto])
            cmd = self._wait(*ACTIONS)
        else:
            cmd = self._manual(unit, choose(self, unit))
        if cmd["cmd"] == RETREAT and cmd["ints"][0] > 0:           # 撤退成功：点掉提示就离开战斗，不看 202
            if self.finished:
                raise Hang("撤退时收到了 202，IsRetreat 会被它清掉")
            self.fled = True
            return False
        self._perform(cmd)
        self._settle(unit, cmd)
        self.send(115, [], [json.dumps([[self.units[o].hp if o in self.units else 0 for o in range(max(self.units) + 1)]])])
        if self.cmds:
            raise Hang("多发了一条 %d，会错位到下一次演出" % self.cmds[0]["cmd"])
        if not cmd.get("finished"):
            for side in (PLAYER, ENEMY):
                if not self.alive(side):
                    raise Hang("%s 全倒了，226 之前没有收到 202" % side)
        return not cmd.get("finished")

    def go_on(self):
        """输了以后选「コンティニュー」：110 → 212，演完行动条按服务器的重建，直接轮到下一手。"""
        if self.win is not False:
            raise Hang("没有输，不会出现「コンティニュー」")
        self.finished, self.win = False, None                      # 发请求时就先清掉
        self.send(110, [1, 1])
        self._perform(self._wait(CONTINUE))
        self._rebuild()
        if not self.alive(PLAYER):
            raise Hang("续战以后我方还是全倒")
        if len(self.line) != len(self.alive(PLAYER)) + len(self.alive(ENEMY)):
            raise Hang("续战以后行动条缺单位")

    def fight(self, auto=0, choose=None, limit=2000, sbreak=lambda client: None, again=0, watch=lambda client: None):
        """打到结束，返回胜负（撤退了是 None）。sbreak(client) 每一手前问一次谁要抢 S；again：输了最多续战几次；watch(client)：每一手、每次续战之后。"""
        self.open()
        while True:
            more = self.turn(auto, choose, sbreak(self))
            if not more:
                if self.win is not False or self.again >= again:
                    break
                self.go_on()
            watch(self)
            if self.turns >= limit:
                raise Hang("%d 回合还没打完" % limit)
        self.send(107)
        if ("S", END_REWARD) != next(m[:2] for m in self.log[self.log.index(("C", 107, [])) + 1:]):      # 连续战的下一战跟在后面
            raise Hang("107 之后没有收到 209")
        return self.win

    @property
    def first(self):
        if not self.line:
            raise Hang("时间轴是空的")
        return self.line[0][0]

    def alive(self, side):
        return [u for u in self.units.values() if u.side == side and not u.dead]

    def _wait(self, *kinds):
        if not self.cmds:
            raise Hang("在等 %s，什么都没收到" % (kinds,))
        cmd = self.cmds.pop(0)
        if cmd["cmd"] not in kinds:
            raise Hang("在等 %s，收到 %d" % (kinds, cmd["cmd"]))
        return cmd

    def _manual(self, unit, action):
        kind, *args = action
        if kind == "attack":
            targets, skill, point = args
            self._send_attack(unit, targets, skill, point)
            return self._wait(ATTACK)
        if kind == "spell":
            skill, point = args
            self.send(103, [unit.order + 1, skill], [self._point(point)])
            return self._wait(SPELL)
        if kind == "item":
            slot, item, self.item_delay, targets, point = args
            self.send(106, [slot, item], [json.dumps([unit.order + 1]), json.dumps([t + 1 for t in targets]), self._point(point)])
            return self._wait(ATTACK)
        if kind == "move":
            self.send(104, [unit.order + 1, *args[0]])
            return self._wait(MOVE)
        if kind == "retreat":
            self.send(102)
            return self._wait(RETREAT)
        self.send(105)
        return self._wait(WAIT)

    @staticmethod
    def _point(point):
        return json.dumps({"x": point[0], "y": point[1]})

    def _send_attack(self, unit, targets, skill, point):
        self.send(101, [], [json.dumps([unit.order + 1]), json.dumps([t + 1 for t in targets]), json.dumps(skill), self._point(point)])

    def _cast(self, unit):
        """咏唱发动：目标从法术区域取。区域只认锚点单位，圈里其他单位不算。"""
        area = unit.area
        target = area.get("target")
        if target is not None and self._unit(target).dead and self._unit(target).side != unit.side:
            raise Hang("Order %d 咏唱的目标 Order %d 已经离场" % (unit.order, target))
        self._send_attack(unit, [] if target is None else [target], area["skill"], area.get("point") or (0, 0))
        unit.area = None
        return self._wait(ATTACK)

    # ---- 演出 ----
    def _tarry(self, tarry):
        bonus = self.previous_bonus or self.bonuses[0]
        return 0 if self.bonus_case(bonus["id"]) == RUSH else tarry

    @staticmethod
    def _rated(unit, cmd, key, tarry):
        """技能的延迟率、咏唱的延迟率。"""
        return tarry * unit.rates.get((cmd, key), 100) // 100

    def _perform(self, cmd):
        """命令里的演出逐条执行（时间轴先于伤害）。"""
        kind = cmd["cmd"]
        if cmd["attacks"] and kind in SILENT:
            raise Hang("%d 不演 225 的 strs[0]，里面的伤害客户端看不到" % kind)
        if kind == SPELL:
            self._begin_spell(self.first, cmd["spelling"])
        elif kind in (MOVE, WAIT, RETREAT):
            self._advance(self._tarry(MOVE_TARRY))
        for info in cmd["attacks"]:
            skill = self._check(info)
            back = [self._unit(o) for o, a in info["attackees_info"].items() if self._revives(o, a)]
            for unit in back:                                      # TimeLineManager.Resurrect：先扶起来，再推进
                self.line = sorted([*self.line, [unit, delay_of(INIT_TARRY, unit.spd)]], key=lambda x: x[1])
            if kind == ATTACK:
                hit = [int(o) for o, a in info["attackees_info"].items() if a.get("is_delay")] if skill["affected"] else []
                if info.get("is_main_skill"):
                    delay = self._rated(self.first, SKILL_TARRY, skill.get("type", 0) * 10 + skill.get("element", 0), skill["delay"]) if self.item_delay is None else self.item_delay
                    self.item_delay = None
                    self._advance(self._tarry(delay), hit, skill["affected"])
                elif hit:
                    self._shift(hit, skill["affected"])
            self._apply(info)
        for info in cmd["ticks"]:
            self._check(info)
            self._apply(info)

    def _revives(self, order, attackee):
        return self._unit(order).dead and any(c["status_change"] == 1 and c["status"]["case"] == 1057 for c in self._cases(attackee))

    def _cases(self, attackee):
        return [{**c, "status": {**c["status"], "case": self.case(c["status"]["id"])}} for c in attackee.get("status") or ()]

    def _check(self, info):
        if not info.get("caster"):
            raise Hang("演出没有 caster")
        self._unit(info["caster"][0])
        for order in list(info["attackees_info"]) + list(info["extra_status"]):
            self._unit(order)
        for key in ("cost_update", "roles_data_update"):
            if any((info.get(key) or {}).get(part) is None for part in ("role_update", "role_update_by_status")):
                raise Hang("演出的 %s 是空的" % key)
        skill = self.skill(info["skill"])
        if skill is None:
            raise Hang("技能 %s 不存在" % info["skill"])
        self._loaded(info["caster"][0], info["skill"])
        return skill

    def _loaded(self, order, sid):
        if self.known and sid not in COMMON and sid not in self.known(int(order)):
            raise Hang("Order %s 没有预载技能 %s" % (order, sid))

    def _apply(self, info):
        for key in ("cost_update", "roles_data_update"):
            for order, change in info[key]["role_update"].items():
                for name, value in change.items():
                    setattr(self._unit(order), name, value)
        for order, attackee in info["attackees_info"].items():
            unit = self._unit(order)
            self._icons(order, attackee.get("status") or ())
            if attackee.get("cancel_spell"):
                unit.area = None
            if self._revives(order, attackee):
                unit.dead = False
                self.icons[int(order)] = {}                        # 这一手结束按状态池整个刷新：倒下前的、复活本身都不在池里
            if unit.dead and unit.hp > 0:
                raise Hang("Order %s 倒下了又有血，没有复活的状态，客户端不会扶起来" % order)
            if unit.hp <= 0:
                unit.dead = True
        for order, changes in info["extra_status"].items():
            self._icons(order, changes)

    def _begin_spell(self, unit, info):
        skill = self.skill(info["skill_id"])
        if skill is None:
            raise Hang("技能 %s 不存在" % info["skill_id"])
        self._loaded(unit.order, info["skill_id"])
        point, target = info.get("target_point"), info.get("target_battle_order")
        if skill["select_map"] and not point:
            raise Hang("技能 %s 选格子，SpellingInfo 没给 target_point" % info["skill_id"])
        if not skill["select_map"] and point:
            raise Hang("技能 %s 选单位，SpellingInfo 给了 target_point" % info["skill_id"])
        unit.area = {"skill": info["skill_id"], "point": (point["x"], point["y"])} if point else {"skill": info["skill_id"], "target": self._unit(target).order}
        self._advance(self._tarry(self._rated(unit, SPELL_TARRY, skill.get("element", 0), skill["spell_delay"])))

    def _settle(self, unit, cmd):
        """DeathPerform + DeathCheck：换法术区域的目标、移除倒下的单位、和服务器的时间轴对账。"""
        if cmd["cmd"] == SINGLE_RETREAT:
            unit.dead = True
        for u in self.units.values():
            if u.area is not None:
                if u.spelling is None:
                    u.area = None
                elif not u.spelling.get("target_point"):
                    u.area["target"] = self._unit(u.spelling["target_battle_order"]).order
        self.line = [x for x in self.line if not x[0].dead]
        if not self.line:
            return
        self._rebase()
        mine = {str(u.order): (i + 1, d) for i, (u, d) in enumerate(self.line)}
        theirs = {o: (t["id"], t["delay"]) for o, t in self.sync.items() if int(o) in self.units}
        if mine != theirs:
            self.resyncs.append((self.turns, mine, theirs))
            self._rebuild()

    # ---- 时间轴 ----
    def _rebuild(self):
        rows = sorted((t["delay"], t["id"], int(o)) for o, t in self.sync.items() if int(o) in self.units)
        self.line = [[self.units[o], d] for d, _, o in rows if not self.units[o].dead]

    def _rebase(self):
        base = self.line[0][1]
        for x in self.line:
            x[1] -= base

    def _advance(self, tarry, affected=(), shift=0):
        """队首行动完：加上这一手的延迟，被推迟 / 提前的单位和它一起排到同延迟的最后。"""
        head = self.line[0]
        self._requeue({**{o: shift for o in affected}, head[0].order: delay_of(tarry, head[0].spd) + (shift if head[0].order in affected else 0)}, last=head[0].order)
        self._rebase()

    def _shift(self, orders, shift):
        for o in orders:
            if all(u.order != o for u, _ in self.line):
                raise Hang("推迟 Order %d，它不在时间轴里" % o)
        self._requeue({o: shift for o in orders})

    def _requeue(self, changes, last=None):
        stay = [x for x in self.line if x[0].order not in changes]
        moved = [[u, max(0, d + int(changes[u.order]))] for u, d in self.line if u.order in changes]
        moved.sort(key=lambda x: x[0].order == last)
        self.line = sorted(stay + moved, key=lambda x: x[1])       # 稳定排序：同延迟时动过的在后
