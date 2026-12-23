"""重写的战斗接进服务器的部分（modules/battle、services/battle 的 turn、start、ground）。技能、能力值是编的，不依赖游戏数据。"""
import copy
import json
import os
import random
import sys
from collections import Counter
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_BACKPACK, C_BATTLE, C_CURRENCY, C_STATUS, S_BATTLE              # noqa: E402
from server.modules import battle as module                        # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import resume as RS                           # noqa: E402
from server.services.battle import ai                             # noqa: E402
from server.services.battle import damage as D                     # noqa: E402
from server.services.battle import effect as E                     # noqa: E402
from server.services.battle import ground as G                     # noqa: E402
from server.services.battle import master as Q                     # noqa: E402
from server.services.battle import trigger as TR                   # noqa: E402
from server.services.battle import modifier as M                   # noqa: E402
from server.services.battle import passive as P                    # noqa: E402
from server.services.battle import bonus as BONUS              # noqa: E402
from server.services.battle import skill as K                     # noqa: E402
from server.services.battle import start as BS                     # noqa: E402
from server.services.battle import state as S                      # noqa: E402
from server.services.battle import status as ST                    # noqa: E402
from server.services.battle import timeline as T                   # noqa: E402
from server.services.battle import turn                           # noqa: E402
from server.services.battle.turn import begin                      # noqa: E402
from server.tests.battle_client import Client                      # noqa: E402

RULES = {"attack": 2.5, "defense": 1.25, "spread": 0.0667, "critical": 1.5, "critical_value": 0.5, "advantage": 1.34, "disadvantage": 0.66, "heal": 1, "hit": 1,
         "scraft_full": 1.5, "cp": 10, "cp_big": 15, "cp_big_share": 25, "retreat": 50, "ai_skill": 50, "ai_heal": 50, "ai_save": 90,
         "status_chance": 30, "status_chance_high": 60, "poison": 7, "burn": 10, "freeze": 13, "petrify_break": 20, "blind": 30}
NEAR, FAR = 1, 2                                                   # 射程 1、射程 = 角色射程


POOL = [{"id": i, "weight": 1, "case": case, "add": add} for i, (case, add) in enumerate(      # AT 奖励，每种都有
    [(case, None) for case in (0, 0, BONUS.DEATH, BONUS.CRITICAL, BONUS.GUARD, BONUS.RUSH)] + [(BONUS.HEAL, {"id": case, "case": case, "params": [kind, value, 0, 0, 0, 0]}) for case, kind in ((E.GAIN_HP, 2), (E.GAIN_EP, 2), (E.GAIN_CP, 1)) for value in (10, 50)])]
CRAFT, SCRAFT, ART, FIELD_ART, HEAL_ART, HEAL, LINE, HEAL_SCRAFT, COUNTER, POTION = 3, 4, 5, 6, 7, 8, 9, 10, 11, 12
ADDING = 2000                                                     # 2000 + StatusCase：附加这种状态的战技，能力值提高的对自己人用
PASSIVE, COMMAND = 4000, 6000                                     # 加 StatusCase：一直给自己、给全队（坏的给敌方全体）
ONE_FOE, FOES, FIELD, ALL_FOES, TEAM, ROW, REVIVAL, MYSELF, ALL_ALLIES = range(1, 10)


def skill(sid, **more):
    row = {"_id": sid, "_type": 2, "_subType": 0, "_rng": 1, "_plusRoleRng": sid == FAR, "_atkType": 0, "_defType": 1, "_power": 100, "_hit": 0, "_element": 0, "_delay": 30,
           "_spellDelay": 0, "_expend": 0, "_costType": 0, "_costBattle": 0, "_skillTarget": ONE_FOE, "_mobArt": False}
    row.update({FAR: {"_rng": 0},
                CRAFT: {"_type": 0, "_subType": 2, "_expend": 1, "_costBattle": 20, "_skillTarget": FOES, "_rng": 3},
                SCRAFT: {"_type": 0, "_subType": 1, "_expend": 1, "_costType": 1, "_costBattle": 100, "_skillTarget": ALL_FOES, "_rng": 30, "_power": 200},
                ART: {"_type": 1, "_subType": 3, "_expend": 2, "_costBattle": 20, "_rng": 30, "_spellDelay": 15, "_atkType": 1, "_defType": 2},
                FIELD_ART: {"_type": 1, "_subType": 3, "_expend": 2, "_costBattle": 30, "_rng": 30, "_spellDelay": 20, "_skillTarget": FIELD, "_atkType": 1, "_defType": 2},
                HEAL_ART: {"_type": 1, "_subType": 4, "_expend": 2, "_costBattle": 10, "_rng": 30, "_spellDelay": 5, "_skillTarget": TEAM, "_atkType": 1},
                HEAL: {"_type": 0, "_subType": 2, "_expend": 1, "_costBattle": 30, "_skillTarget": TEAM},
                HEAL_SCRAFT: {"_type": 0, "_subType": 1, "_expend": 1, "_costType": 1, "_costBattle": 100, "_skillTarget": TEAM},
                POTION: {"_type": 0, "_subType": 2, "_expend": 1, "_skillTarget": TEAM, "_rng": 3, "_power": 0, "_add1": E.GAIN_HP, "_add1_replace": False, "_add1_param": []},
                LINE: {"_type": 0, "_subType": 2, "_skillTarget": ROW, "_rng": 3}}.get(sid, {}))
    if sid == turn.AGAIN:
        row.update({"_type": 0, "_subType": 2, "_skillTarget": ALL_ALLIES, "_add1": E.REVIVE, "_add1_replace": True, "_add1_param": [2, 100, 2, 100, 3, 100]})
    elif sid > PASSIVE:
        case = sid % 2000
        row.update({"_type": 3 if sid < COMMAND else 4, "_skillTarget": MYSELF if sid < COMMAND else ALL_FOES if case in ST.HARMFUL else ALL_ALLIES, "_add1": case, "_add1_replace": True,
                    "_add1_param": [5, 0, 0, 0, 0, 0] if case in E.INSTANT else [0, *PARAMS.get(case, (2, 25)), 0, 0, 0][:6]})
    elif sid > ADDING:
        row.update({"_type": 0, "_subType": 2, "_rng": 30, "_power": 50, "_skillTarget": FOES if sid - ADDING in (*ST.HARMFUL, *E.DRAINS, E.OBSERVE, E.GAIN_DELAY) else REVIVAL if sid - ADDING == E.REVIVE else TEAM,
                    "_kbDirection": 4 + sid % 3, "_kbDistance": sid % 7 - 3,
                    "_add1": sid - ADDING, "_add1_replace": False, "_add1_param": []})
    return {**row, **more}


PARAMS = {M.BY_TYPE: (0, 0, 25), M.BY_MAX_HP: (10, 0, 5), M.BY_LOST_HP: (10, 0, 5), 1062: (0, 0, 50), 1063: (0, 0, 50), M.PIERCE: (0, 50),
          **{case: (0, 50) for case in (*M.ANY_TARRY, *M.CAST_TARRY)}, **{case: (50,) for case in (*M.ANY_CAST_TARRY, *M.HEALING, M.CRITICAL, M.OVERCOMING)}}      # 状态的参数，回合数后面的


ITEMS = {500 + i: {"_action": 3, "_param1": ADDING + case, "_delay": 25, "_note1": 0, "_note2": 0} for i, case in enumerate((E.GAIN_HP, E.GAIN_EP, E.GAIN_CP, E.REVIVE, E.OBSERVE, 516, ST.POISON))}
ITEMS[510] = {**ITEMS[500], "_param1": POTION}


class Design:
    """role_target：1 选格子、3 自己和队友、9 敌人（和真表同号）。"""
    TARGETS = {ONE_FOE: (False, 9, 9, 1), FOES: (False, 9, 9, 2), FIELD: (True, 1, 9, 3), ALL_FOES: (False, 9, 9, 0), TEAM: (False, 3, 3, 2), ROW: (True, 1, 9, 10), REVIVAL: (False, 4, 4, 2), MYSELF: (False, 5, 5, 0), ALL_ALLIES: (False, 3, 3, 0)}
    FLAGS = {1: 0, 3: 7, 4: 15, 5: 1, 9: 64}

    def row(self, table, rid):
        if table == "skill":
            return skill(rid)
        if table in ("item", "text_jp"):
            return ITEMS.get(rid) if table == "item" else None
        if table == "progressive_price":
            return {"_continue_price": {1: 35, 2: 70, 3: 140}.get(rid, 0)}
        if table == "skill_target":
            return dict(zip(("_sMaps", "_select", "_cast", "_area"), self.TARGETS[rid]))
        if table == "status":                                      # 编号就是 StatusCase；两回合，增减 25%
            if rid in E.INSTANT:
                return {"_id": rid, "_case": rid, "_caseParams": [6, 50, 0, 0, 0, 0] if rid == E.FIXED else [15] if rid in E.DELAYS else [2, 25, 1, 0, 1, 20], "_excludingGroupId": 0}
            return {"_id": rid, "_case": rid, "_caseParams": [2, *PARAMS.get(rid, (2, 25)), 0, 0, 0], "_excludingGroupId": 0, "_eventCounterCap": 1 + rid % 2}
        return {"_flags": [bool(self.FLAGS[rid] >> i & 1) for i in range(9)]}


CASES = sorted({*ST.ATTACHED, ST.INTERRUPT, *E.INSTANT} - {E.EXTRA, E.STRIKE_CP, E.RENEW, E.DISPEL, E.SEPITH})
MASTERS = [None, *({"opening": [], "triggers": [trigger], "traits": {M.PHYSICAL: 30, M.DRAIN: 5, M.HEAL_ARTS: 10}} for trigger in (
    TR.make(TR.WHILE, [(TR.TEAM, Q._add(512, 2, 2, 20)), (TR.TEAM, Q._add(ST.BASIC, 3, 1, 20)), (TR.TEAM, Q._add(E.GAIN_CP, 1, 30))], need=[["hp", True, "以下", 50]], times=1),
    TR.make(TR.EVADE, [(TR.ME, Q._add(Q.CRITICAL_RATE, 0, 1, 40, cap=1))]),
    TR.make(TR.HIT, [(TR.FOE, Q._add(E.DEATH, chance=50)), (TR.FOE, Q._add(519, 3, 2, 20))], need=[["hp", True, "以下", 70]], times=1),
    TR.make(TR.KILL, [(TR.ME, Q._add(E.GAIN_HP, 1, 30)), (TR.ME, Q._add(E.GAIN_EP, 1, 10))]),
    TR.make(TR.USE, [(TR.TEAM, Q._add(768, cap=1)), (TR.FOES, Q._add(ST.SLEEP, 2, chance=20)), (TR.FOE, Q._add(E.LOSE_CP, 1, 20))], chance=60, times=3),
    TR.make(TR.HURT, [(TR.FOE, Q._add(ST.STUN, 1, chance=30)), (TR.MATES, Q._add(M.INVISIBLE, 2)), (TR.ME, Q._add(E.GAIN_HP, 2, 5))], guarded=True, times=3),
    TR.make(TR.COUNTER, [(TR.ME, Q._add(524, 1, 1, 30)), (TR.FOE, Q._add(512, 1, 2, 10))]),
    TR.make(TR.SAVED, [(TR.ME, Q._add(M.UNDYING, 2, cap=1)), (TR.FOES, Q._add(525, 2, 2, 30))], times=2),
    TR.make(TR.FALL, [(TR.TEAM, Q._add(E.GAIN_HP, 2, 20)), (TR.FOES, Q._add(ST.POISON, 2))]),
    TR.make(TR.END, [(TR.TEAM, Q._add(M.UNDYING, 2, cap=1)), (TR.FOES, Q._add(E.LOSE_HP, 2, 5)), (TR.TEAM, {**Q._add(516, 0, 2, 5), "stack": 3})], chance=50, times=3),
    TR.make(TR.STRIKE, [(TR.ME, {**Q._add(M.PIERCING), "cases": list(M.SHIELDS)}), (TR.ME, Q._add(M.IGNORE, 50)), (TR.ME, Q._add(M.FIRM, 1))], chance=70),
    TR.make(TR.HIT, [(TR.FOE, Q._add(E.EXTRA, 0, 60, 2, 10, 4, 2)), (TR.ME, Q._add(E.STRIKE_CP))], times=6),
    TR.make(TR.SAVED, [(TR.FOES, Q._add(E.EXTRA, S.MAX_EP, 40, 1, 5))], times=2),
    TR.make(TR.FALL, [(TR.FOES, Q._add(E.EXTRA, 0, 80, 1))]),
    TR.make(TR.USE, [(TR.TEAM, {**Q._add(E.REVIVE, 2, 0, 1, 0, 1, 0), "id": E.REVIVE}), (TR.TEAM, Q._add(E.GAIN_HP, 2, 30))], chance=50, times=3),
    TR.make(TR.WHILE, [(TR.ME, Q._add(524, 0, 2, 25)), (TR.ME, Q._add(512, 0, 2, 25))], need=[["hp", True, "以上", 60]], lapse=True),
    TR.make(TR.USE, [(TR.FOE, {**Q._add(ST.BASIC, 1), "id": 2, "harmful": True, "holds": [
        TR.make(TR.MISS, [(TR.ME, Q._add(E.LOSE_CP, 1, 20)), (TR.FOE, Q._add(516, 2, 2, 20))], times=1), TR.make(TR.SPARED, [(TR.FOE, Q._add(706, 1, 1, 40))], times=1)]})]),
    TR.make(TR.USE, [(TR.ME, {**Q._add(ST.BASIC, 1), "id": 3, "holds": [TR.make(TR.HURT, [(TR.TEAM, Q._add(516, 5, 2, 25))], times=1)]})]),
    TR.make(TR.FALL, [(TR.FOE, Q._add(E.GAIN_CP, 1, 10)), (TR.FOE, Q._add(678, 2, 1, 20))]),
    TR.make(TR.MISS, [(TR.FOE, Q._add(ST.BURN, 2))]), TR.make(TR.SPARED, [(TR.FOE, Q._add(ST.STUN, 1))]),
    TR.make(TR.USE, [(TR.TEAM, {**Q._add(ST.BASIC, 2), "id": 1, "holds": [
        TR.make(TR.END, [(TR.ME, Q._add(E.LOSE_CP, 1, 5)), (TR.FOES, Q._add(E.LOSE_HP, 1, 5))]), TR.make(TR.HIT, [(TR.FOE, Q._add(E.EXTRA, 0, 30, 1)), (TR.ME, {**Q._add(E.RENEW, 2), "of": 1})], chance=50),
        TR.make(TR.HURT, [(TR.ME, {**Q._add(E.DISPEL), "of": 1})], chance=30), TR.make(TR.COMBO, [(TR.ME, Q._add(M.FEWER, 1))])]}), (TR.TEAM, {**Q._add(516, 2, 2, 20), "bound": 1})], chance=60)))]


def out_of_line(client):
    """行动条对不上的。触发效果扶起来的人演在 strs[1]，客户端收到 226 重建行动条才把他排进去，不算；别人的先后和延迟还是要对。"""
    def rest(line, both):
        rows = sorted((i, d, o) for o, (i, d) in line.items() if o in both)
        return [(o, d - rows[0][1]) for _, d, o in rows]           # 扶起来的人可能排在最前
    return [r for r in client.resyncs if set(r[2]) <= set(r[1]) or rest(r[1], r[2]) != rest(r[2], r[1])]


LASTING = sorted(ST.ATTACHED - {*ST.AILMENTS, M.INVISIBLE}) + [E.GAIN_CP, E.LOSE_DELAY]      # 当被动和指挥给的


def fighter(side, rng, pos, order, turn, size=0):
    """turn：第几场，附加状态的招式轮着发，每种都有人会。"""
    attrs = {1: 0, 2: rng.randint(60, 400), 3: 100, 4: 100, 6: rng.randint(30, 80), 7: rng.randint(10, 60), 8: rng.randint(30, 80), 9: rng.randint(10, 60), 10: rng.randint(5, 150), 11: rng.choice((1, 3, 5) if side == S.PLAYER else (0, 1, 3, 5)),
             12: rng.randint(0, 40), 13: rng.randint(0, 40), 14: rng.choice((1, 2, 5))}
    return S.unit(side, "u%d" % order, 1, 1, attrs, pos, element=rng.randint(0, 7), atk=rng.choice((NEAR, FAR)), size=size,
                  skills=rng.sample((CRAFT, SCRAFT, ART, FIELD_ART, HEAL_ART, HEAL, LINE), rng.randint(0, 7)) + [ADDING + CASES[(turn * 41 + order * 6 + i) % len(CASES)] for i in range(6)] + [ADDING + E.REVIVE] * (order % 2 == 1),
                  passives=[kind + LASTING[(turn * 7 + order * 5 + i) % len(LASTING)] for i, kind in enumerate((PASSIVE, PASSIVE, COMMAND))],
                  counter=COUNTER, master=MASTERS[(turn + order) % len(MASTERS)])


class World:
    """路由、会话和桥的替身；客户端模型把它当服务器调。"""

    def __init__(self, seed):
        rng = random.Random(seed)
        team, bench, foes = rng.randint(1, 4), rng.randint(0, 4), rng.randint(1, 5)
        cells = [(7, 10), (8, 12), (9, 10), (10, 13), (5, 15), (6, 15), (7, 15), (8, 15), (7, 4), (10, 5), (13, 8), (4, 7), (7, 7)]
        place = {str(o): {"position": {"x": 0, "y": 0}, "direction": 6} for o in range(16)}
        ours = [fighter(S.PLAYER, rng, cells[o], o, seed) for o in range(team + bench)]
        mobs = [fighter(S.ENEMY, rng, cells[8 + i], team + bench + i, seed, size=int(i == 0 and rng.random() < 0.3)) for i in range(foes)]
        spec = {"roles": list(range(foes)), "uids": [u["uid"] for u in mobs], "lv": 1, "group": 1, "scene": 1}
        group = {"_plusCpPlayer": 50, "_plusCpEnemy": 25, "_combatState": 4}
        self.session = {module.FIGHT: BS.create(ours[:team], ours[team:], mobs, group, spec, place), "items": {str(iid): {"a": 3, "slot": iid - 400, "bp": 2} for iid in ITEMS},
                        "player_lv": 50, "currencies": {"1": [500, 0]}}
        self.fight["info"]["retreat_rate"] = 20
        self.fight["pool"] = POOL
        self.fight["bonus"] = [BONUS.roll(POOL, rng) for _ in self.fight["bonus"]]
        P.opening(self.fight, lambda sid: K.load(Design(), sid), RULES, rng)
        self.router, self.rng, self.over, self.opened = Router(), rng, [], False
        self.counts, self.seen, self.pushed, self.agains, self.quit = Counter(), [], [], [], []
        module.register(self.router, rng=rng, rules=RULES)
        self.known = known = {o: {u["atk"], u["counter"], *u["skills"], *(row["_param1"] for row in ITEMS.values())} for o, u in self.fight["units"].items()}
        self.client = Client(self, [(u["raw"][S.MAX_HP], u["raw"][S.SPD]) for u in ours[:team]], bench,
                             lambda role, lv: (mobs[role]["raw"][S.MAX_HP], mobs[role]["raw"][S.SPD]), self._skill, bonus_case=lambda i: POOL[i]["case"], known=lambda o: known[o])

    @staticmethod
    def _skill(sid):
        row = K.load(Design(), sid)
        return {"delay": row["_delay"], "spell_delay": row["_spellDelay"], "affected": row["shift"], "select_map": row["on_map"], "type": row["_type"], "element": row["_element"]}

    @property
    def fight(self):
        return self.session[module.FIGHT]

    def _settle(self, battle):
        won = S.winner(battle)                                     # 撤退了是 None
        self.over.append(won)
        return ["true", "{}", "[]"] if won == S.PLAYER else ["false", "{}", "[]"]

    def __call__(self, cmd, ints, strs):
        if cmd == 117 and not self.opened:                             # 开场是服务器自己推的，模型里挂在 117 上
            self.opened, out = True, []
            begin(lambda *m: out.append(m), self.fight, BS.battle_input(self.fight))
            return out
        rpc = Rpc.make(S_BATTLE, u32=[[cmd]], s32=[ints], strs=[strs])
        if not self.router.handles(rpc, self.session):
            assert self.over and cmd in (107, 115)                 # 打完以后归旧实现
            return [(209, [], [])] if cmd == 107 else []
        before = {o: (u["pos"], u["attrs"][11]) for o, u in (self.fight or {"units": {}})["units"].items()}
        out = self.router.dispatch(Ctx(None, self.session, design=Design(), legacy={"battle_over": self._settle, "battle_count": lambda counts, seen: (self.counts.update(counts), self.seen.extend(seen)), "battle_again": self.agains.append, "battle_quit": self.quit.append}), rpc)
        self.pushed += [m for m in out if m.index == C_BACKPACK]
        self.money = [m for m in out if m.index == C_CURRENCY]
        out = [m for m in out if m.index not in (C_BACKPACK, C_CURRENCY)]
        assert all(m.index == (C_STATUS if 512 <= m.u32[0][0] <= 516 else C_BATTLE) for m in out)
        shown = [json.loads(m.strs[0][0], parse_float=lambda text: pytest.fail("225 里有小数 " + text)) for m in out if m.u32[0][0] == 225]
        self._check_cells(before, {int(o) for infos in shown for info in infos for o, a in info["attackees_info"].items() if "new_position" in a})
        return [(m.u32[0][0], m.s32[0] if m.s32 else m.u32[1], m.strs[0]) for m in out]

    def _check_cells(self, before, pushed):
        if not self.fight or self.fight.get("waiting"):
            return
        cells = [c for u in S.on_field(self.fight) for c in G.body(u["pos"], u["size"])]
        assert len(cells) == len(set(cells)) and all(0 <= x < G.SIDE and 0 <= y < G.SIDE for x, y in cells)
        for order, (pos, mov) in before.items():
            now = self.fight["units"][order]["pos"]
            assert order in pushed or (pos[0] - now[0]) ** 2 + (pos[1] - now[1]) ** 2 <= mov ** 2

    def sbreak(self, client):
        ready = [u for u in client.alive("player") if self.fight["units"][u.order]["cp"] >= 100 and SCRAFT in self.fight["units"][u.order]["skills"]]
        return self.rng.choice(ready) if ready and self.rng.random() < 0.5 else None

    def item(self, me, iid=None):
        iid = iid or self.rng.choice([int(i) for i in self.session["items"]] or [None])
        row = K.item(Design(), iid) if iid else None
        aims = [u for u in self.fight["units"].values() if row and K.allowed(me, u, row["select"]) and (u["hp"] > 0 and (u["side"] == me["side"] or not ST.has(u, M.INVISIBLE)) and u in S.on_field(self.fight))]
        if aims:
            at = self.rng.choice(aims)
            return "item", iid - 400, iid, row["_delay"], [at["order"]], tuple(at["pos"])

    def choose(self, client, unit):
        me = self.fight["units"][unit.order]
        usable = [s for s in (K.load(Design(), s) for s in me["skills"]) if K.usable(me, s)]
        kind = self.rng.choice(("attack", "attack", "skill", "skill", "skill", "item", "move", "wait") + ("retreat",) * (self.rng.random() < 0.5))
        if kind == "item" and (action := self.item(me)):
            return action
        if kind == "skill" and usable:
            row = self.rng.choice(usable)
            flags = row["cast"] if row["on_map"] else row["select"]
            aims = [u for u in S.on_field(self.fight) if K.allowed(me, u, flags) and (row["on_map"] or u["side"] == me["side"] or not ST.has(u, M.INVISIBLE))]
            if not aims:
                return ("wait",)
            at = tuple(self.rng.choice(aims)["pos"])
            if ai.is_cast(row):
                return "spell", row["_id"], at
            return "attack", [u["order"] for u in K.hits(me, S.on_field(self.fight), row, at)], row["_id"], at
        if kind == "attack":
            foes = [u.order for u in client.alive("enemy") if u.flags.get("11", 0) == 0]
            if not foes:
                return ("wait",)
            foe = self.rng.choice(foes)
            return "attack", [foe], self.fight["units"][unit.order]["atk"], self.fight["units"][foe]["pos"]
        return ("move", (self.rng.randint(0, 16), self.rng.randint(0, 16))) if kind == "move" else (kind if kind == "retreat" else "wait",)


@pytest.mark.parametrize("part", range(4))
def test_random_battles_never_hang(part):
    """手动（什么都随机点）、半自动、自动各三分之一。"""
    results, spelled, moved, broke, again = set(), 0, 0, 0, 0
    for seed in range(part * 125, part * 125 + 125):
        world = World(seed)
        results.add(world.client.fight(auto=seed % 3, choose=world.choose, sbreak=world.sbreak, again=int(seed % 4 == 3)))
        again += world.client.again
        spelled += any(m[:2] == ("S", 205) for m in world.client.log)
        moved += any(m[:2] == ("S", 215) for m in world.client.log)
        broke += any(m[:2] == ("S", 210) for m in world.client.log)
        assert out_of_line(world.client) == [] and world.over[:-1] == [S.ENEMY] * world.client.again and world.agains == [i + 1 for i in range(world.client.again)]
        assert {True: S.PLAYER, False: S.ENEMY, None: None}[world.client.win] == world.over[-1] and bool(world.fight) == (world.client.win is False)
        assert not module.fighting(world.session)
    assert results == {True, False, None} and again > 10 and spelled > 25 and moved > 0 and broke > 2       # 咏唱、换目标、抢 S 都真的走到了


def _matches(world):
    """图标、状态池、标志、延迟率、资源和服务器一致。返回场上有哪些状态。"""
    client, seen = world.client, set()
    assert {o for o, u in world.fight["units"].items() if u["hp"] <= 0} == {o for o, u in client.units.items() if u.dead}
    for o, u in world.fight["units"].items():
        left = {s["id"]: [s["params"][0] - s["tick"], s["used"]] for s in u["status"]}
        seen |= {s["case"] for s in u["status"]}
        mine = client.units[o]
        assert client.pools.get(u["uid"], {}) == left
        assert mine.ep in (None, u["ep"]) and mine.cp in (None, u["cp"])
        assert u["hp"] <= 0 or client.icons.get(o, {}) == left
        assert (mine.flags or ST.flags(u)) == ST.flags(u) and mine.spd == u["attrs"][S.SPD]
        assert {(M.TARRY if cmd == 219 else M.CAST) + key: rate for (cmd, key), rate in mine.rates.items() if rate != 100} == u["rates"]
        assert mine.retreat == M.retreat(u)
        assert all(value == D.value(u["attrs"], attr) for attr, value in mine.attrs.items() if attr not in (1, 3))
        assert u["hp"] <= 0 or bool(mine.area) == bool(u["spelling"])
    return seen


@pytest.mark.parametrize("part", range(4))
def test_statuses_shown_to_the_client_match(part):
    """每一手之后都一致；打完状态池是空的。"""
    raised = 0
    for seed in range(part, 152, 4):
        world, down = World(seed), set()
        client = world.client
        client.open()
        while client.turns < 400:                                  # 加成凑得巧会谁也打不死谁
            if not client.turn(auto=seed % 3, choose=world.choose):
                if client.win is not False or client.again:
                    break
                client.go_on()
            _matches(world)
            now = {o for o, u in client.units.items() if u.dead}
            raised, down = raised + len(down - now), now
        assert out_of_line(client) == [] and not ((client.win or client.fled) and any(client.pools.values()))
    assert raised


@pytest.mark.parametrize("case", sorted(ST.ATTACHED))
def test_each_status_reaches_the_client(case):
    """人人只会附加这种状态的一招，附上以后一直和服务器一致。"""
    for seed in range(60):
        world, seen = World(seed), False
        for u in world.fight["units"].values():
            u["skills"].append(ADDING + case)
            world.known[u["order"]].add(ADDING + case)
        me = next(u for u in world.fight["units"].values() if u["side"] == S.PLAYER)
        world.client.open()

        def choose(client, unit):
            at = me if K.load(Design(), ADDING + case)["cast"] & K.TEAM else next(world.fight["units"][u.order] for u in client.alive("enemy"))
            return "attack", [at["order"]], ADDING + case, tuple(at["pos"])

        for _ in range(12):
            if not world.client.turn(choose=choose):
                break
            seen |= case in _matches(world)
        if seen:
            return
    raise AssertionError("一次都没附上")


def test_health_shown_to_the_client_matches():
    world = World(3)
    world.client.open()
    while world.client.turn(auto=1):
        assert {o: u["hp"] for o, u in world.fight["units"].items()} == {o: max(0, u.hp) for o, u in world.client.units.items()}


def test_battle_input_follows_the_battle():
    world = World(1)
    first = BS.battle_input(world.fight)
    assert first["at_bonus"] and set(first["roles_data_update"][0]["role_update"]) == {str(o) for o in BS.members(world.fight)}
    world.client.open()
    for _ in range(5):
        world.client.turn(auto=1)
    now, fight = BS.battle_input(world.fight), world.fight
    assert now["timeline"]["timeline_infos"].keys() == {str(o) for o, _ in fight["line"]}
    for order, u in fight["units"].items():
        assert now["roles_data_update"][0]["role_update"][str(order)]["hp"] == u["hp"]
        assert now["map_deployment"][str(order)]["position"] == {"x": u["pos"][0], "y": u["pos"][1]}


def test_battle_survives_the_save():
    world = World(4)
    world.client.open()
    world.client.turn(auto=1)
    before = json.dumps(world.fight, sort_keys=True)
    world.session.update(RS.thaw(json.loads(json.dumps(RS.freeze(world.session, ())))))
    assert json.dumps(world.fight, sort_keys=True) == before
    assert world(117, [], []) == []                                 # 客户端收到 229 都会发 117，不用回
    while world.client.turn(auto=1):
        pass
    assert world.over


def test_battle_messages_without_a_battle_are_ignored():
    """晚到的、重复的都不管；只有 115 归旧实现记账。"""
    router = Router()
    module.register(router)
    for cmd in (101, 105, 109, 110, 111):
        rpc = Rpc.make(S_BATTLE, u32=[[cmd]], s32=[[0]], strs=[[]])
        assert router.handles(rpc, {}) and not router.dispatch(Ctx(None, {}, design=Design()), rpc)
    record = Rpc.make(S_BATTLE, u32=[[115]], s32=[[]], strs=[["[]"]])
    assert not router.handles(record, {}) and router.handles(record, {module.FIGHT: {"units": {}}})


def test_a_battle_that_cannot_be_resumed_leaves_nothing(monkeypatch):
    """换成重写的战斗之前存下的续玩数据，没有 FIGHT。"""
    from server import legacy_bridge as LB
    conn, _ = bridge(monkeypatch, {"in_battle": True, "battle_mobs": {"roles": [1]}, "story_battle_trigger": 60102, "battle_won": False})
    monkeypatch.setattr(LB.LR, "drop", lambda c: None)
    assert conn._resume_battle() == [] and conn.state == {"battle_won": False}


def test_resume_leaves_fallen_enemies_out_and_fallen_allies_in(monkeypatch):
    from server import legacy_resume as LR
    world = World(1)
    fight, team = world.fight, [u for u in world.fight["units"].values() if u["side"] == S.PLAYER]
    foes = [u for u in fight["units"].values() if u["side"] == S.ENEMY]
    team[0]["hp"] = foes[0]["hp"] = 0
    foes[-1]["spelling"] = {"skill": ART, "target": 0, "ally": False, "fallen": False}
    foes[-1]["table"] = {**foes[-1]["raw"], S.MAX_HP: 5}                                    # 血量被关卡规则改过
    team[0]["rates"] = {M.TARRY + 23: 50, M.CAST + 3: 180}
    team[-1]["spelling"] = {"skill": FIELD_ART, "point": [3, 4], "ally": False, "fallen": False}
    monkeypatch.setitem(sys.modules, "player_data", SimpleNamespace(battle_role_def=lambda conn, rid, uid: {"id": rid, "uid": uid, "level": 1}))
    units = LR.units(None, fight)
    assert [u["uid"] for u in units] == [u["uid"] for _, u in sorted(BS.members(fight).items())]
    shown = {u["uid"] for u in units if u["appear"]}
    assert shown == {u["uid"] for u in fight["units"].values()} - {foes[0]["uid"]}
    assert (units[0]["skill_tarry_change"], units[0]["spelling_tarry_change"]) == ({"23": 50}, {"3": 180})
    assert units[0]["attribute"]["1"] == 0 and units[0]["attribute"]["2"] == team[0]["attrs"][S.MAX_HP]
    assert units[foes[-1]["order"]]["attribute"][str(S.MAX_HP)] == foes[-1]["raw"][S.MAX_HP]
    aims = [units[u["order"]]["spelling_info"] for u in (foes[-1], team[-1])]
    assert [(a["skill_id"], a["target_battle_order"], a["target_point"]) for a in aims] == [(ART, 1, None), (FIELD_ART, 0, {"x": 3, "y": 4})]


def test_repeated_requests_do_not_act_for_the_next_unit():
    world = World(0)
    world.client.open()
    world(109, [0], [])
    assert len(world(109, [0], [])) == 1 and world.fight["turns"] == 1
    me = S.current(world.fight)["order"]
    foe = S.foes(world.fight, world.fight["units"][me])[0]["order"]
    hit = [json.dumps([me + 1]), json.dumps([foe + 1]), "1", '{"x": 1, "y": 1}']
    other = [json.dumps([foe + 1]), *hit[1:]]
    assert world(101, [], other) == [] and world(104, [foe + 1, 1, 1], []) == []       # 没轮到它
    assert world(101, [], hit)[-1][0] == 226
    assert world(101, [], hit) == [] and world(105, [], []) == [] and world(111, [0], []) == [] and world(104, [me + 1, 1, 1], []) == []


def ready_world(**traits):
    """轮到我方第一个人，没有 AT 奖励、触发，敌人不碍事。"""
    world = World(0)
    world.client.open()
    me = next(u for u in world.fight["units"].values() if u["side"] == S.PLAYER and u["hp"] > 0)
    for u in world.fight["units"].values():
        u.update(triggers=[], status=[], spelling=None, traits={})
        ST.refresh(u)
    me.update(traits=traits, hp=1, cp=0, ep=0)
    world.fight["pool"], world.fight["ready"] = [], True
    world.fight["bonus"] = [BONUS.EMPTY for _ in world.fight["bonus"]]
    T.interrupt(world.fight["line"], me["order"])
    return world, me


def use(world, me, iid=500, slot=None, target=None):
    target = target or me
    out = world(106, [slot or iid - 400, iid], [json.dumps([me["order"] + 1]), json.dumps([target["order"] + 1]), json.dumps(dict(zip("xy", target["pos"])))])
    return out, world.fight["units"][me["order"]]                  # 存档是整份换掉的，用新的那个人


def test_an_item_heals_and_one_is_taken():
    world, me = ready_world()
    out, me = use(world, me)
    assert out[0][0] == 203 and out[-1][0] == 226 and me["hp"] > 1
    assert world.session["items"]["500"]["a"] == 2 and len(world.pushed) == 1 and not world.counts
    assert json.loads(out[0][2][0]) == dict(zip("xy", me["pos"]))      # 够得着就不走


@pytest.mark.parametrize("longer", (0, 3))
def test_the_user_walks_until_the_item_reaches(longer):
    world, me = ready_world(**{M.ITEM_RANGE: longer})
    mate = next(u for u in world.fight["units"].values() if u["side"] == S.PLAYER and u is not me and u["hp"] > 0)
    me["pos"], mate["pos"] = [16, 16], [16, 11]
    out, now = use(world, me, iid=510, target=mate)
    assert (now["pos"] == [16, 16]) == bool(longer) and json.loads(out[0][2][0]) == dict(zip("xy", now["pos"]))


@pytest.mark.parametrize("spoil", ("slot", "store", "empty", "banned"))
def test_an_item_that_does_nothing_is_answered_but_not_taken(spoil):
    world, me = ready_world()
    bag = world.session["items"]
    if spoil == "store":
        bag["500"]["bp"] = 3
    elif spoil == "empty":
        del bag["500"]
    elif spoil == "banned":
        ST.attach(me, Q._add(ST.NO_ITEM, 2), 0)
    before = json.dumps(bag)
    out, me = use(world, me, slot=101 if spoil == "slot" else None)
    assert [m[0] for m in out if m[0] in (203, 225, 226)] == [203, 225, 226] and me["hp"] == 1
    assert json.dumps(bag) == before and not world.pushed and not world.counts


def test_a_winning_item_does_not_undo_the_rewards():
    world, me = ready_world()
    for u in S.foes(world.fight, me):
        u["hp"] = 0
    settle = world._settle

    def reward(battle):
        world.session["items"]["900"] = {"a": 1, "slot": 900, "bp": 3}
        return settle(battle)

    world._settle = reward
    world(106, [100, 500], [json.dumps([me["order"] + 1])] * 2 + ['{"x": 1, "y": 1}'])
    assert world.over and world.session["items"]["900"]["a"] == 1 and world.session["items"]["500"]["a"] == 2


def test_items_cost_nothing_even_when_crafts_cost_more():
    world, me = ready_world()
    me["cp"] = 50
    ST.attach(me, Q._add(696, 30, 2), 0)
    _, me = use(world, me, iid=510)
    assert me["cp"] == 50 and me["hp"] > 1


def test_raised_healing_stays_whole():
    _, me = ready_world()
    assert [type(E.amount(me, "hp", kind, 115.5)) for kind in (1, 2)] == [int, int]


def lose(world):
    """我方全倒。"""
    for u in world.fight["units"].values():
        u["hp"] = 0 if u["side"] == S.PLAYER else u["hp"]
    return world(105, [], [])


def test_continuing_costs_more_each_time_and_runs_out():
    world, _ = ready_world()
    for left, times in ((465, 1), (395, 2), (255, 3)):
        out = lose(world)
        assert [m[0] for m in out[-2:]] == [202, 226] and world.fight["lost"]
        out = world(110, [1, 1], [])
        assert out[-1][0] == 212 and list(out[-1][1]) == [times] and world.session["currencies"]["1"][0] == left and len(world.money) == 1
        team = [u for u in world.fight["units"].values() if u["side"] == S.PLAYER]
        assert [(u["hp"], u["ep"], u["cp"]) for u in team] == [(u["attrs"][S.MAX_HP], u["attrs"][S.MAX_EP], 100) for u in team]
        assert module.fighting(world.session)
        assert world(110, [1, 1], []) == [] and world.session["currencies"]["1"][0] == left      # 重复的
        world(109, [0], [])
    lose(world)
    assert world(110, [1, 1], [])[0][0] == 9999 and world.fight["lost"] and world.session["currencies"]["1"][0] == 255 and world.agains == [1, 2, 3]


def test_the_last_hand_of_a_lost_battle_is_still_a_whole_hand():
    """毒照样扣血、状态过一回合；看条件给的，全灭以后续战还能再给。"""
    world, me = ready_world()
    foe = S.foes(world.fight, me)[0]
    T.interrupt(world.fight["line"], foe["order"])
    ST.attach(foe, Q._add(ST.POISON, 3), 0)
    me["triggers"] = [TR.make(TR.WHILE, [(TR.ME, Q._add(516, 0, 2, 25))], need=[["ep", True, "以上", 100]], times=2)]
    me["triggers"][0]["on"] = True
    hp = foe["hp"]
    lose(world)
    foe, me = world.fight["units"][foe["order"]], world.fight["units"][me["order"]]
    assert world.fight["lost"] and foe["hp"] < hp and foe["status"][0]["tick"] == 1 and not me["triggers"][0]["on"]
    world(110, [1, 1], [])
    world(109, [0], [])
    world(105, [], [])
    assert 516 in [s["case"] for s in world.fight["units"][me["order"]]["status"]]


@pytest.mark.parametrize("lv, money, back", [(5, 0, True), (6, 34, False), (6, 35, True)])
def test_continuing_is_free_for_beginners_only(lv, money, back):
    world, _ = ready_world()
    lose(world)
    world.session.update(player_lv=lv, currencies={"1": [money, 0]})
    world(110, [1, 1], [])
    assert module.fighting(world.session) is back and world.session["currencies"]["1"][0] == (money if lv == 5 or not back else 0)


@pytest.mark.parametrize("base, own, away", [(0, 100, False), (40, 60, True), (100, 0, True), (1, -1, False)])
def test_retreating(base, own, away):
    world, me = ready_world()
    world.fight["info"]["retreat_rate"] = base
    ST.attach(me, Q._add(1283, own), 0)
    me["status"][-1]["params"] = [0, own, 0, 0, 0, 0]
    before = me["hp"]
    out = [m for m in world(102, [], []) if m[0] in (202, 204, 226)]
    assert [m[0] for m in out] == [204, 226] and list(out[0][1]) == [int(away), base]
    assert world.over == ([None] if away else []) and bool(world.fight) is not away
    assert away or not world.fight["ready"] and world.fight["units"][me["order"]]["hp"] == before


def test_force_quit_answers_and_drops_the_battle():
    world, _ = ready_world()
    assert [m[0] for m in world(121, [], [])] == [235] and not world.fight and len(world.quit) == 1
    # 已经分出胜负、停在结算的也应答
    assert [m[0] for m in world(121, [], [])] == [235] and world.quit[1] is None


def test_silenced_people_can_still_use_items():
    world, me = ready_world()
    ST.attach(me, Q._add(ST.NO_CRAFT, 2), 0)
    ST.attach(me, Q._add(ST.NO_ART, 2), 0)
    _, me = use(world, me)
    assert me["hp"] > 1 and world.pushed


def test_the_item_quartz_heals_more_and_may_keep_the_item():
    plain, me = ready_world()
    _, me = use(plain, me)
    world, us = ready_world(**{M.ITEM_HEAL: 50, M.ITEM_KEPT: 100})
    _, us = use(world, us)
    assert us["hp"] > me["hp"] and not world.pushed and world.session["items"]["500"]["a"] == 3
    world, us = ready_world(**{M.ITEM_KEPT: 100})                   # 只管回復アイテム
    use(world, us, iid=505)
    assert world.pushed


def test_the_client_is_told_the_item_range():
    world = World(0)
    me = next(u for u in world.fight["units"].values() if u["side"] == S.PLAYER)
    me["traits"] = {M.ITEM_RANGE: 3}
    world.client.open()
    world.client.turn()
    assert world.client.units[me["order"]].item_range == 3


def test_bad_states_on_items_land_unless_the_note_says_chance():
    assert [a["chance"] for a in K.item(Design(), 506)["adds"]] == [100] and not K.item(Design(), 506)["adds"][0]["harmful"]
    assert K.item(Design(), 1) is None


def test_using_an_item_fires_only_what_names_items():
    world, me = ready_world()
    me["triggers"] = [TR.make(TR.USE, [(TR.ME, Q._add(E.GAIN_CP, 1, n))], kinds=kinds) for kinds, n in (([TR.ITEM], 7), ([K.CRAFT], 50))]
    _, me = use(world, me)
    assert me["cp"] == 7


def test_what_happened_is_counted():
    """赢了的场次敌人都倒下过；解析过的敌人单独报。"""
    total, won = Counter(), 0
    for seed in range(20):
        world = World(seed)
        foes = sum(u["side"] == S.ENEMY for u in world.fight["units"].values())
        if world.client.fight(auto=1 + seed % 2, sbreak=world.sbreak):
            won += 1
            assert world.counts["kill"] >= foes
        total.update(world.counts)
    assert won and all(total[key] for key in ("arts", "ko", "counter"))
    world, me = ready_world()
    foe = next(u for u in world.fight["units"].values() if u["side"] == S.ENEMY)
    use(world, me, 504, target=foe)
    assert world.seen == [foe["role"]] and not world.counts
    world, me = ready_world()
    me["cp"] = 100
    assert world(108, [me["order"] + 1], [])[0][0] == 210 and world.counts == {"sbreak": 1}
    world(108, [me["order"] + 1], [])
    assert world.counts == {"sbreak": 1}                           # 重发的不再算


def test_breaking_an_enemy_cast_and_curing_are_counted():
    fight = World(3).fight
    act = turn.Turn(fight, lambda sid: K.load(Design(), sid), RULES, random.Random(1), lambda *m: None, None)
    us, foe = (next(u for u in fight["units"].values() if u["side"] == side) for side in (S.PLAYER, S.ENEMY))
    for me, unit in ((foe, us), (us, foe), (foe, foe)):
        out = {}
        act._broken(me, unit, out)
        assert out == {"cancel_spell": True}
    assert act.tally["dispel"] == 1                                # 自己人被打断的、敌人自己打断的不算
    for me, unit in ((foe, us), (us, foe)):
        act._inflict(me, unit, act.skill(ADDING + E.OBSERVE), {"status": []})
    assert act.seen == [foe["role"]]                               # 敌人解析我方的不登记
    for unit in (us, foe):
        unit.update(cp=200, hp=unit["attrs"][S.MAX_HP])
        act._strike(unit, [], act.skill(SCRAFT), unit["pos"], unit["pos"])
    assert act.tally["scraft"] == 1                                # 敌人放的不算


def test_counts_reach_the_achievements_and_the_combat_record(monkeypatch):
    from server.legacy_bridge import LegacyConn
    conn, week, book, synced = LegacyConn.__new__(LegacyConn), {"w_kill": 5}, [], []
    conn.state = {"achv_cum": {"cum_arts": 2}}
    monkeypatch.setitem(sys.modules, "achv", SimpleNamespace(_period=lambda c, kind: {"counts": week}, sync_progress=synced.append))
    monkeypatch.setitem(sys.modules, "battlestats", SimpleNamespace(bump=lambda c, key, n: book.append((key, n)), watch_role=lambda c, role: book.append(role)))
    conn._battle_count({"scraft": 1, "sbreak": 1, "arts": 1, "kill": 3, "ko": 2, "dispel": 1, "cure": 1, "counter": 2}, [100113])
    assert conn.state["achv_cum"] == {"cum_arts": 3, "cum_scraft": 1, "cum_dispel": 1, "cum_ko": 2, "cum_medic": 1, "cum_kill": 3}
    assert week == {"w_kill": 8, "w_scraft": 1} and book == [("sbreak", 1), ("evade", 2), ("disarm", 1), 100113] and len(synced) == 1


# ---- 和旧实现的交接 ----
def bridge(monkeypatch, state, end_battle=None):
    from server.legacy_bridge import LegacyConn
    conn, sent = LegacyConn.__new__(LegacyConn), []
    conn.state = state
    monkeypatch.setattr(LegacyConn, "push", lambda self, index, **kw: sent.append((index, kw)))
    monkeypatch.setitem(sys.modules, "battle", SimpleNamespace(
        battle_order_roles=lambda c: [11, 12, 13], player_starter_roles=lambda c: [11, 12],
        _unit_uid=lambda c, order: "u%d" % order, enemy_first_order=lambda c: 3, deployment_map=lambda c: {"0": {}}, push_end_battle=end_battle))
    monkeypatch.setattr(LegacyConn, "book_battle", staticmethod(lambda c, spec: c.state.update(role_hp=None, battle_mobs=spec)))
    return conn, sent


def test_opening_keeps_the_last_condition(monkeypatch):
    state = {"dungeon_instance": 1, "role_hp": [30, 0, 9], "role_ep": {0: 5}, "cp": {0: 70}}
    conn, _ = bridge(monkeypatch, state)
    side = conn._new_battle({})
    assert side["starters"] == [(11, "u0"), (12, "u1")] and side["bench"] == [(13, "u2")]
    assert side["places"] == [{"0": {}}] and state["battle_mobs"] == {}
    assert side["condition"] == {"u0": {"1": 30, "3": 5, "5": 70}, "u1": {"1": 1}, "u2": {"1": 9}}


def test_settlement_writes_the_ledgers_back_and_holds_only_the_end_message(monkeypatch):
    def end_battle(conn, win):
        conn.push(C_BATTLE, uint32=[[202], []], sint32=[[]], strings=[["true" if win else "false"]])
        conn.push(5, uint32=[[1]], strings=[[]])
        conn.story("refresh")
    fight, told = World(1).fight, []
    for u in fight["units"].values():
        u["hp"] = 0 if u["side"] == S.ENEMY else u["hp"]
    fight["turns"] = 6
    conn, sent = bridge(monkeypatch, {}, end_battle)
    conn.teller = lambda ask, *args, tell: told.append(tell)
    assert conn._battle_over(fight) == ["true"] and [index for index, _ in sent] == [5] and "push" not in vars(conn)
    assert told == [True]                                                                          # 结算时剧情引擎的消息照发
    everyone = [u for _, u in sorted(BS.members(fight).items())]
    assert conn.state["role_hp"] == [u["hp"] for u in everyone] and conn.state["cp"] == {i: u["cp"] for i, u in enumerate(everyone)}
    assert conn.state["mob_hp"] == [u["hp"] for u in fight["units"].values() if u["side"] == S.ENEMY]
    assert conn.state["battle_boss_acts"] == 6 and "battle_lost" not in conn.state

    def broken(conn, win):
        raise RuntimeError
    conn, _ = bridge(monkeypatch, {}, broken)
    with pytest.raises(RuntimeError):
        conn._battle_over(fight)
    assert "push" not in vars(conn)


def test_retreat_continue_and_quit_keep_the_ledgers(monkeypatch):
    from server import legacy_bridge as LB
    fight = World(1).fight
    fight["ko"] = True
    ends, state = [], {"dungeon_instance": 1, "in_battle": True, "battle_mobs": {}}

    def end_battle(conn, win):
        ends.append(win)
        conn.state.pop("in_battle", None)
        conn.push(C_BATTLE, uint32=[[202], []], sint32=[[]], strings=[["false"]])
    conn, sent = bridge(monkeypatch, state, end_battle)
    conn._battle_over(fight)                                       # 双方都站着：撤退
    assert state["battle_lost"] and state["dungeon_ko"] == 1 and ends == [False] and max(state["role_hp"]) > 0
    B, healed = sys.modules["battle"], []
    B.push_end_reward = lambda c: ends.append("reward")
    B._restore_after_loss = lambda c: healed.append(c)
    LB.install_retreat()
    B._restore_after_loss(conn)
    assert not healed and state["role_hp"] and not {"battle_lost", "battle_mobs"} & set(state)
    B._restore_after_loss(conn)
    assert healed == [conn]
    state["in_battle"] = True                                      # 已经又开了一场
    B._restore_after_loss(conn)
    assert healed == [conn]
    state.update(battle_lost=True, in_battle=None)
    conn._battle_again(2)
    assert state["in_battle"] and "battle_lost" not in state and (state["battle_continue_times"], state["dungeon_continue"]) == (2, 1)
    assert conn.snapshot                                           # 付过钱了，马上存一份
    monkeypatch.setattr(LB.LR, "persist", lambda c, frozen: ends.append(frozen["battle"] and frozen["state"]["fight"]))
    monkeypatch.setattr(LB.LR, "saved_keys", lambda: ())
    state["fight"], conn.resuming = {"again": 2, "units": {}}, False
    LB.LR.after(conn)
    LB.LR.after(conn)
    assert ends[1:] == [repr(state["fight"])] and not conn.snapshot
    state["fight"]["lost"] = True
    B.push_end_reward(conn)                                        # 107：放弃了
    assert "fight" not in state and ends[2:] == ["reward"]


@pytest.mark.parametrize("now, expected", [({"in_battle": True, "battle_mobs": {1: 1}}, [False, "reward", "healed"]), ({"battle_mobs": {1: 1}}, ["reward"]),
                                           ({"battle_lost": True, "battle_mobs": {1: 1}}, ["reward", "healed"]), ({}, [])])
def test_force_quit_finishes_whatever_was_left(monkeypatch, now, expected):
    """还在打的、赢了停在结算的、输了停在菜单的、已经收完尾的。"""
    done = []
    conn, _ = bridge(monkeypatch, dict(now), lambda c, win: (done.append(win), c.push(C_BATTLE, uint32=[[202], []], strings=[["false"]])))
    B = sys.modules["battle"]
    B.push_end_reward, B._restore_after_loss = lambda c: done.append("reward"), lambda c: done.append("healed")
    conn._battle_quit(World(1).fight if now.get("in_battle") else None)
    assert done == expected and conn.quitting


# ---- 格子 ----
def at(order, pos, mov=5, size=0):
    return {"order": order, "pos": list(pos), "size": size, "attrs": {11: mov}}


def test_walk_is_limited_by_straight_distance_and_borders():
    steps = G.walkable(at(0, (0, 0), 2), [])
    assert set(steps) == {(0, 0), (1, 0), (0, 1), (2, 0), (0, 2), (1, 1)} and steps[1, 1] == 1
    assert set(G.walkable(at(0, (8, 8), 1), [])) == {(8, 8), (7, 8), (9, 8), (8, 7), (8, 9)}
    assert set(G.walkable(at(0, (1, 1), 1, size=1), [])) == {(1, 1), (2, 1), (1, 2)}


def test_diagonal_needs_one_open_side():
    one = [at(1, (1, 0))]
    assert (1, 1) in G.walkable(at(0, (0, 0), 1.5), one)
    assert set(G.walkable(at(0, (0, 0), 1.5), one + [at(2, (0, 1))])) == {(0, 0)}


@pytest.mark.parametrize("target, size, reach, expected", [
    ((3, 3), 0, 1, ((3, 3), True)),                                # 射程 1 含斜角：原地就能打 (4, 4)
    ((8, 3), 0, 1, ((7, 3), True)), ((8, 3), 1, 1, ((6, 3), True)), ((8, 3), 0, 3, ((5, 3), True)), ((16, 3), 0, 1, ((8, 3), False))])
def test_stand(target, size, reach, expected):
    me = at(0, (3, 3))
    if target == (3, 3):
        target = (4, 4)
    foe = at(1, target, size=size)
    assert G.stand(me, G.body(foe["pos"], size), reach, G.walkable(me, [foe])) == expected


def test_every_battle_with_a_source_is_opened_and_booked(monkeypatch):
    from server import legacy_bridge as LB
    conn, _ = bridge(monkeypatch, {"role_hp": [30, 9, 9]})
    booked, opened, B = [], [], sys.modules["battle"]
    monkeypatch.setattr(LB.LegacyConn, "book_battle", None)
    B.run_auto_battle = lambda c, spec: booked.append(spec)
    LB.install_open_battle()
    conn.opener = lambda spec, side: opened.append((spec, side["condition"])) or True
    start, ours = B.run_auto_battle, {"source": "training"}
    conn.state["battle_mobs"] = ours
    start(conn, {"roles": [1]}), start(conn)                                # 没有编成的不开
    assert not booked and not opened
    start(conn, ours)
    assert booked == [ours]                                                # 旧实现照旧记账
    assert opened == [(ours, {})]                                          # 不在地城里：上一场剩的血不带过来
    conn.opener = lambda spec, side: False
    conn.state.update(in_battle=True, battle_mobs=ours, quickbattle={"te": 1}, story_battle_trigger=60102)
    start(conn, ours)
    assert not {"in_battle", "battle_mobs", "quickbattle", "story_battle_trigger"} & set(conn.state)


@pytest.mark.parametrize("chance", [None, 0, 100])
def test_a_battle_can_set_how_often_enemies_use_skills(monkeypatch, chance):
    seen, choose = set(), turn.ai.choose
    monkeypatch.setattr(turn.ai, "choose", lambda me, units, skills, normal, steps, rules, rng: seen.add((me["side"], rules["ai_skill"])) or choose(me, units, skills, normal, steps, rules, rng))
    world = World(3)
    if chance is not None:
        world.fight["ai_skill"] = chance
    world.client.fight(auto=2)
    assert seen == {(S.PLAYER, RULES["ai_skill"]), (S.ENEMY, RULES["ai_skill"] if chance is None else chance)}


def test_the_client_is_told_what_the_stage_changed_on_the_first_turn():
    world = World(3)
    order, foe = next((o, u) for o, u in world.fight["units"].items() if u["side"] == S.ENEMY)
    foe["table"] = {**foe["raw"], S.MAX_HP: foe["raw"][S.MAX_HP] + 500}
    world.client.fight(auto=2)
    told = [m[2] for m in world.client.log if m[:2] == ("S", 224) and m[2][0] == order][:2]
    assert [ints[1:] for ints in told] == [[S.MAX_HP, foe["raw"][S.MAX_HP]], [S.MAX_HP - 1, foe["raw"][S.MAX_HP]]]


def test_a_story_battle_needs_a_lineup(monkeypatch):
    from server import legacy_bridge as LB
    run = []
    monkeypatch.setitem(sys.modules, "battle", SimpleNamespace(run_auto_battle=lambda c, spec: run.append(spec), BATTLE_SCENE_ID=1))
    monkeypatch.setitem(sys.modules, "event_dungeon", SimpleNamespace(sepith_battle_scene=lambda instance: 20 if instance == 103 else None))
    monkeypatch.setattr(LB.DB, "rules", lambda path: dict.fromkeys(("60007", "60151"), {"enemies": [[5, 2]], "lv": 9, "hp": 30}))
    quests = SimpleNamespace(Q151_BATTLE=60151, _qstate=lambda c: c.quests)
    monkeypatch.setitem(sys.modules, "quests", quests)
    role = {"_spd": 1, "_hp": 2, "_commonAtk": 6}
    conn = SimpleNamespace(state={"story_battle_trigger": 200001}, quests={}, design=SimpleNamespace(row=lambda table, rid: role if table == "role" else {"_deployment": 2, "_aBattleMobGroup": 1619, "_aBattleScene": 202}))
    LB.install_story()
    start = sys.modules["battle"].start_trigger_battle
    start(conn, 129, 221, 60007), start(conn, 23571, 208, 200001)
    [spec] = run
    assert (spec["roles"], spec["lv"], spec["group"], spec["scene"], spec["trigger_id"], spec["source"], spec["hp"]) == ([5, 5], 9, 1619, 202, 60007, "story", 30)      # 敌人组和场景按手游表，不用传来的
    assert not conn.state                                                  # 没开成的不留重复触发的标记
    conn.state.update(dungeon_instance=103, dungeon_floor_idx=0)
    start(conn, 129, 221, 60007)
    assert run[1]["scene"] == 20 and conn.state["story_battle_in_dungeon"]
    conn.state.clear()
    assert quests._q151_start_battle(conn) and (run[2]["trigger_id"], run[2]["group"], run[2]["scene"]) == (60151, 1619, 202)
    for busy in ("in_battle", "story_battle_clearing"):
        conn.state[busy] = True
        assert quests._q151_start_battle(conn)
        conn.state.clear()
    conn.quests["151"] = {"check_fired": 2}
    assert quests._q151_start_battle(conn) and len(run) == 3


def test_winning_a_wave_opens_the_next_one_with_what_is_left(monkeypatch):
    """赢了第一战：202 没有奖励，107 → 209 和下一战的开场，血量接着上一战，旧实现不收尾；打完第二战才收尾。"""
    done = 0
    for seed in range(0, 90, 3):
        world, second, asked = World(seed), World(seed), []
        world.fight["info"].update(now_wave=1, max_wave=2, has_next=True)
        world.fight.update(waves=["甲", "乙"], places=["前", "后"])
        second.fight["info"].update(now_wave=2, max_wave=2)
        monkeypatch.setattr(module, "prepare", lambda ctx, *args: asked.append(args) or second.fight)
        first = world.fight
        if not world.client.fight(auto=2):
            assert not asked and len(world.over) == 1
            continue
        done += 1
        [(waves, places, n, side)] = asked
        assert (waves, places, n) == (["甲", "乙"], ["前", "后"], 1) and not world.over
        assert [uid for _, uid in side["starters"]] == [u["uid"] for u in first["units"].values() if u["side"] == S.PLAYER]
        assert all(now[BS.HP] >= 1 for now in side["condition"].values()) and set(side["condition"]) == {u["uid"] for u in BS.members(first).values() if u["side"] == S.PLAYER}
        assert [m[1] for m in world.client.log[-6:]] == [209, 512, 512, 229, 201, 201]
        assert module.fighting(world.session) and not module.waiting(world.session) and world.fight["info"]["now_wave"] == 2
    assert done > 5


def test_quitting_between_waves_counts_as_a_battle_still_going(monkeypatch):
    world = World(3)
    fight = world.fight
    fight["waiting"] = True
    assert module.waiting(world.session) and BS.running(world.session) is fight
    world.router.dispatch(Ctx(None, world.session, design=Design(), legacy={"battle_quit": world.quit.append}), Rpc.make(S_BATTLE, u32=[[121]], s32=[[]], strs=[[]]))
    assert world.quit and not world.session[module.FIGHT]


@pytest.mark.parametrize("waiting, index", [(True, 109), (False, 107)])
def test_messages_that_do_not_fit_between_waves_are_ignored(waiting, index):
    world = World(3)
    if waiting:
        world.fight["waiting"] = True
    ctx = Ctx(None, world.session, design=Design(), legacy={})
    before = copy.deepcopy(world.fight)
    assert world.router.dispatch(ctx, Rpc.make(S_BATTLE, u32=[[index]], s32=[[]], strs=[[]])) == [] and world.session[module.FIGHT] == before


def test_stage_rules_change_the_enemies(monkeypatch):
    row = {"_elementEffect": 0, "_element": 1, "_size": 0, "_commonAtk": 6, "_counter": 0}

    class Table:
        def row(self, table, rid):
            return row if table == "role" else None
    monkeypatch.setattr(BS.mob, "attrs", lambda *args: {S.MAX_HP: 10, S.MAX_EP: 0, 7: 30, 9: 40, **{50 + i: 150 if i == 4 else 100 for i in range(1, 8)}})
    monkeypatch.setattr(BS.K, "of_mob", lambda *args: [])
    monkeypatch.setattr(BS.passive, "of_mob", lambda *args: [])
    monkeypatch.setattr(BS.ST, "resistance", lambda *args: {})
    place = {"0": {"position": {"x": 1, "y": 1}}}
    [plain], [hard] = BS.mobs(Table(), [5], ["a"], 1, place, 0), BS.mobs(Table(), [5], ["a"], 1, place, 0, 50, 4, 9, 30)
    assert not plain["triggers"] and [plain["attrs"][50 + i] for i in range(1, 8)] == [100, 100, 100, 150, 100, 100, 100]
    assert [hard["attrs"][50 + i] for i in range(1, 8)] == [50, 50, 50, 150, 50, 50, 50]
    assert (hard["attrs"][7], hard["attrs"][9], plain["attrs"][9]) == (30, 80, 40) and hard["triggers"][0]["chance"] == 50
    assert hard["hp"] == hard["attrs"][S.MAX_HP] == 30 and hard["table"] == plain["attrs"]
    [(_, add)] = hard["triggers"][0]["gives"]
    assert hard["triggers"][0]["when"] == TR.STRIKE and set(add["cases"]) == set(M.SHIELDS)


def test_the_session_opens_the_battle_with_what_the_source_and_the_enemy_group_say(monkeypatch):
    from server.core.events import Events
    from server.net.session import Session
    world, given, hard = World(5), [], []
    units = world.fight["units"]
    ours, foes = [u for u in units.values() if u["side"] == S.PLAYER], [u for u in units.values() if u["side"] == S.ENEMY]

    class Table(Design):
        def row(self, table, rid):
            return {"_plusCpPlayer": 0, "_plusCpEnemy": 0, "_combatState": rid} if table == "mob_group" else super().row(table, rid)
    monkeypatch.setattr(BS, "kits", lambda *args: [])
    monkeypatch.setattr(BS, "heroes", lambda *args: given.append(args[4]) or ours)
    monkeypatch.setattr(BS, "mobs", lambda *args: hard.append((args[6], args[9])) or foes)
    monkeypatch.setattr(BS, "settle", lambda design, place, roles, first: place)
    monkeypatch.setattr(module.bonus, "pool", lambda *args: POOL)
    monkeypatch.setattr(module.guild, "skills", lambda design, g: [g])
    monkeypatch.setattr(BS, "support", lambda design, units, skills: aided.append((units, skills)))
    for name in ("RoleData", "Heroes", "Crafts"):
        monkeypatch.setattr(module, name, lambda design: None)
    monkeypatch.setattr(module.note, "read", lambda design, sid: ())
    events, sent, state, aided = Events(), [], {"guild": 501}, []
    module.subscribe(events)
    s = Session.__new__(Session)
    s._clock, s._store, s._design, s._events, s.send = None, None, Table(), events, sent.append
    s.legacy = SimpleNamespace(state=state, providers=lambda: {"craft_data": dict})
    spec = {"roles": [u["role"] for u in foes], "uids": [u["uid"] for u in foes], "lv": 1, "group": 3, "scene": 9, "cp": 40, "deployment": 2, "trigger_id": 77}
    side = {"starters": [(1, u["uid"]) for u in ours], "bench": [], "condition": {}, "places": [world.fight["place"]]}
    assert s.open_battle(spec, side) is True and given == [40] and len(sent) == 1 and aided == [(ours, [501])]
    fight = state[module.FIGHT]
    assert fight["units"][fight["line"][0][0]]["side"] == S.ENEMY and (fight["info"]["deployment"], fight["info"]["trigger_id"]) == (2, 77)
    later = {**spec, "group": 2, "trigger_id": 0}
    given.clear(), hard.clear(), state.clear()
    assert s.open_battle({**spec, "next": [later], "pierce": 2, "odds": 50, "hp": 30, "ai_skill": 100, "notes": [(S.PLAYER, "行動終了時、CP+5", [])], "continue": False}, {**side, "places": side["places"] * 2})
    fight = state[module.FIGHT]
    assert (fight["info"]["now_wave"], fight["info"]["max_wave"], fight["info"]["has_next"], fight["info"]["continue"]) == (1, 2, True, False)
    assert {u["side"] for u in fight["units"].values() if any(t.get("key") == "rule-0-0" for t in u["triggers"])} == {S.PLAYER}
    fight["again"], fight["sepith"] = 2, 4
    ctx = Ctx(None, state, design=Table(), legacy={"craft_data": dict})
    module.follow(ctx, fight)
    fight = ctx.state(module.FIGHT)
    assert (fight["info"]["now_wave"], fight["info"]["has_next"], fight["info"]["continue"], fight["info"]["mob_group_id"]) == (2, False, False, 2)
    assert hard == [(0, 30), (50, 30)] and fight["waiting"] and fight["ai_skill"] == 100 and fight["sepith"] == 4 and "again" not in fight                    # 第二战起无视护盾；续战次数重新数
    monkeypatch.setattr(BS, "heroes", None)
    state.clear()
    sent[1:] = []
    assert s.open_battle(spec, side) is False and module.FIGHT not in state and len(sent) == 1


@pytest.mark.parametrize("state, first", [(3, S.ENEMY), (2, S.PLAYER)])
def test_a_preemptive_side_acts_with_everyone_before_the_other(state, first):
    fight = World(5).fight
    P.opening(fight, lambda sid: K.load(Design(), sid), RULES, random.Random(1), first=P.FIRST[state])
    sides = [fight["units"][o]["side"] for o, _ in fight["line"]]
    n = sides.count(first)
    assert 0 < n < len(sides) and sides[:n] == [first] * n and fight["line"][n - 1][1] < fight["line"][n][1]
