"""开战时的敌人编成：地城里碰到地图上的敌人（6c），训练活动的关卡（stage_battles.json）和剧情（story_battles.json，键是触发器）（W4c）。纯函数。

编成按数据定，不写在代码里：
  - rules/dungeon_battles.json（入库，按攻略 wiki 配）：{"groups": {mob_group: {"enemies": [[角色, 只数], …], "lv": 等级, "drops": [物品, …]}}}；
    drops（可以没有）：打倒一个敌人掉其中一件，机会一样（drops()）；写了 count [最少, 最多] 的不看打倒几个，一战掉这么多件；
  - 没配的组用 data/dungeon_floors.json 的 groups（design/dungeon_floors.py 生成：同战斗模型 HP 最低的角色 × 1，Lv1，自定的占位；从 PC 移来、原版角色查得到的是整份编成，写了 gift 的见 gifts()）。
输出是一场战斗的 spec（services/battle_flow.begin）：
  {"roles", "uids"（第一只用地图上那只怪的 uid，其余加后缀）, "group", "lv",
   "cls"（mob_group._mobClass，≥2 是头目）, "deployment"（战场布局和音乐用哪一套，客户端 GetDeploymentCheckValue：_deployment，没有的话敵先制是 1）, "scene"（和楼层信息 "4" 同一个战斗场景）}。
"""
import json
import os
import re

from .battle.damage import ADF, DEF

RULES_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "rules", "dungeon_battles.json")
STAGES = os.path.join(os.path.dirname(RULES_PATH), "stage_battles.json")
STORY = os.path.join(os.path.dirname(RULES_PATH), "story_battles.json")
_cache = {}


def rules(path=None):
    """编成文件的 groups（读一次缓存），默认是 rules/dungeon_battles.json。"""
    path = path or RULES_PATH
    if path not in _cache:
        with open(path, encoding="utf-8") as f:
            _cache[path] = json.load(f).get("groups") or {}
    return _cache[path]


def lineup(group, configured, placeholders):
    """敌人组 → ([角色 × 只数 展开], 等级)。都没有返回 ([], 0)。"""
    entry = configured.get(str(group)) or placeholders.get(str(group))
    if isinstance(entry, dict):
        return [int(role) for role, n in entry["enemies"] for _ in range(int(n))], int(entry.get("lv") or 1)
    return ([int(entry)], 1) if entry else ([], 0)


def drops(booked, configured, rng):
    """打赢这一场掉的物品 {物品: 数}。booked：开战的 spec（whole 合起来的）。"""
    entry, out = configured.get(str(booked["group"])) or {}, {}
    pool, count = entry.get("drops"), entry.get("count")
    for _ in range((rng.randint(*count) if count else len(booked["roles"])) if pool else 0):
        item = rng.choice(pool)
        out[item] = out.get(item, 0) + 1
    return out


def gifts(booked, placeholders):
    """打赢这一场掉的礼盒，一个敌人一个（礼盒和角色同号）：编成里写了 gift 的才有。"""
    entry = placeholders.get(str(booked["group"]))
    return booked["roles"] if isinstance(entry, dict) and entry.get("gift") else []


def waves(design, group, uid, configured, placeholders, scene):
    """连续战：这一组和接在后面的（mob_group._nextMobGroup）各一份 spec，没有下一战的就一份。"""
    out = []
    while group and (one := spec(design, group, "%s.%d" % (uid, len(out) + 1) if out else uid, configured, placeholders, scene)):
        out.append(one)
        group = (design.row("mob_group", group) or {}).get("_nextMobGroup")
    return out


def story(design, trigger, group, scene, configured):
    """剧情触发器开的战斗；没配的返回 None。"hp"：敌人的血量不按角色表算，是这么多；"guests"：代替玩家队伍上场的人（battle_flow.guest_side）；"cells"：{"ours", "foes"} 双方站的格子，不按玩家的阵形。"""
    entry = configured.get(str(trigger))
    one = entry and spec(design, group, "story-%d" % trigger, {str(group): entry}, {}, scene)
    return one and {**one, "trigger_id": trigger, "source": "story", "hp": entry.get("hp", 0), "guests": entry.get("guests"), "cells": entry.get("cells")}


def stage_rules(text):
    """关卡说明里写的规则，并进 spec。"continue"：能不能续战；"pierce"：敌人从第几战起无视我方的护盾，0 不无视；"odds"：无视的概率；"only"：只有这个属性（1–7）打得动，0 没有这条；"tough"：耐物理还是魔法（RoleAttribute 的防御项），0 没有这条。"""
    ignores = re.search(r"(第二試合|[2２]回目)?の?戦闘(?:中|にて).*(?:シールド状態|ダメージ無効系のバフ)を無視", text)
    odds = re.search(r"(\d+)[%％]の確率で味方の防御または反射を無視", text)
    only = re.search(r"(.)属性以外の属性に耐性", text)
    tough = re.search(r"(物理|魔法)ダメージに耐性", text)
    return {"continue": not re.search(r"BCで復活できません|BCによる復活機能は使用できません", text), "pierce": 2 if ignores and ignores[1] else int(bool(ignores or odds)),
            "odds": int(odds[1]) if odds else 100, "only": "無地水火風時空幻".index(only[1]) if only else 0, "tough": {"物理": DEF, "魔法": ADF}[tough[1]] if tough else 0}


def whole(waves):
    """几战合成一份，记账用：敌人是全部的，级别取最高的。"""
    if len(waves) == 1:
        return waves[0]
    return {**waves[0], "roles": [role for one in waves for role in one["roles"]], "cls": max(one.get("cls", 0) for one in waves)}


def spec(design, group, uid, configured, placeholders, scene):
    """开战的 spec；配不出敌人（组不认识、角色行不存在）返回 None。"""
    roles, lv = lineup(group, configured, placeholders)
    rows = [design.row("role", r) for r in roles]
    if not roles or any(r is None for r in rows):
        return None
    mob_group = design.row("mob_group", group) or {}
    return {"roles": roles, "uids": [str(uid)] + ["%s-%d" % (uid, i) for i in range(1, len(roles))], "group": int(group), "lv": lv,
            "cls": int(mob_group.get("_mobClass") or 0), "scene": int(scene),
            "deployment": int(mob_group.get("_deployment") or mob_group.get("_combatState") == 3)}
