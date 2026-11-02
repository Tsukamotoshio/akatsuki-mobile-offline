"""
副本（dungeon）的服务端实现。

为什么这事卡住主线：
    城镇那五张菜单卡（协会/队列/所持物/飞行船）是**主线进度**解锁的。
    "下一个主线进不去"的直接原因是：进地点走的是

        PlayerDungeon.EnterGame(instance_id, section_id)
            -> SendRpcRequest(0, [instance_id, section_id])
            -> 等服务器回 REPLY_ENTER_DUNGEON(256)

    而 instance_id / section_id 来自 InstanceListHolder：
        EnterGame() 用的是 SelectInstance / SelectSection
        SelectInstance 由玩家在「场所选择」里点选，SelectSection 由列表填充

    我们的 h_dungeon 以前对 cmd 6 (GetInstanceList) 回的是空列表 "[]"，
    于是 SelectSection 一直是 0 -> EnterGame(0,0) 里
        if (instance_id == 0 || sectionId == 0) Log.Warn("Enter dungeon not valid :{0}-{1}")
    直接返回，什么都不发生。cmd 0 (EnterGame) 更是压根没处理。

协议（逆向自 Game.Player.Dungeon）：
    客户端 -> 服务端（PlayerDungeonServerCmd，全部走 sint32 桶）
        0  EnterGame   [instance_id, section_id]
        5  ExitGame    []
        6  GetInstanceList [instance_id]
        18 ReplyGameStart [isReconnect]
        22 BeginTrigger
    服务端 -> 客户端（DungeonRpcReplyCmd）
        256 REPLY_ENTER_DUNGEON  intargs=[instance,isReconnect,tickRound] strargs=[SectionFloorInfo,...]
        261 REPLY_EXIT_DUNGEON
        262 REPLY_LIST           intargs=[instance] strargs=[List<InstanceListData> json]
        276 REPLY_GAME_START

InstanceListData 的键（Game.Dungeon.Data.InstanceListData）：
    "1"=sectionId  "8"=enable  "9"=clear("已完成")  "10"=isNew  "11"=score  "42"=enabledTime

SectionFloorInfo 的键（SectionFloorInfoConverter）：
    "1"=sectionId  "2"=floorId  "3"=floorName  "4"=battleGroup
    "5"=helper(JSON 字符串，"[]"=无)  "6"=动态物件 []  "7"=preLoadRoleId []
    "12"=isFinalFloor("1"/"0")  "38"=宝箱怪 []  "99"=bornPlaceUid
    "70"=任务信息（可选）

⚠️ floorName 是**楼层 JSON 的资源名**：客户端 FloorResLoader.Load 里是
   `AddJsonResCmd(folder, floorName, ...)`，直接拿 floorName 当资源名去补丁服拉
   `data/dungeon/floor/json_<floorName>`。所以 floorName 必须是 webroot 里真实存在的，
   见下面 FLOOR_NAMES。
"""

import os
import sys
import time

import server_config as SC

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rpc_ids as R

# ---- 客户端 -> 服务端 ----
S_ENTER = 0
S_EXIT = 5
S_GET_LIST = 6
S_RETREAT = 7               # 副本菜单"撤退"（PlayerDungeon.Retreat 发 cmd7）
S_LEAVE_PRESSURE = 9        # 玩家离开压力板（PlayerDungeon.LeavePressure）
S_USE_SKILL = 16            # 副本里放"回复魔法"（DungeonSkillMenu -> UseSkill）
S_REPLY_GAME_START = 18
S_TEAM_ORDER_MODIFY = 23    # 副本内编成保存（EditDeployment -> PlayerDungeon.TeamOrderModify，
                            # intargs = 新编成下标；等 REPLY_TEAM_ORDER_MODIFY(532)）
S_ENTRANCE_DONE = 23        # 兼容旧客户端/空参数：关底球动画结束（旧注释）
S_WIPE_OUT = 25             # 扫讨（扫荡）：PlayerDungeon.SendWipeOut

# ---- 服务端 -> 客户端 ----
C_ENTER = 256
C_GO_TO_NEXT = 257          # REPLY_GO_TO_NEXT   下一层（关底交互球走过去）

C_REWARD = 259              # REPLY_REWARD       副本结算 / 完成
C_EXIT = 261
C_LIST = 262
C_GAME_START = 276
C_INTERACT = 258            # REPLY_INTERACT
C_LEAVE_PRESSURE = 273      # REPLY_LEAVE_PRESSURE  离开压力板 -> 复位
C_BREAK_BOX = 278           # REPLY_BREAK_BOX    破坏箱结果 [success,type,sid]
C_TEAM_ORDER_MODIFY = 532   # REPLY_TEAM_ORDER_MODIFY 副本内编成保存回包
C_REMOVE_INTERACT = 514     # REMOVE_INTERACT    把怪从地图上抹掉
C_SALVAGE = 515             # REPLY_SALVAGE      （说明见 _on_salvage）采掘结果
C_USE_SKILL = 272           # REPLY_SKILL        （说明见 _on_use_skill）副本回复魔法
C_WIPE_OUT = 281            # REPLY_WIPE_OUT     扫讨结果（strargs[0]=GiftBoxResultInfo）

# GamePlayType（Game.Dungeon.Data）

GAME_NONE = 0
GAME_SUCCESS = 1
GAME_FAIL = 2
GAME_RETREAT = 3
GAME_COMPLETE = 4


def _json(obj) -> str:
    import json
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


# 地图上 uid -> 战斗角色（role）的映射表，离线由 build_floor_mobs.py 生成。
# 结构：{floorName: {"<uid>": {"group":..,"skin":..,"role":..,"lv":..,"spd":..,"hp":..}}}
# 没有它也能跑，只是副本战斗会用默认的 nm001 测试怪。

def _load_floor_mobs():
    import json
    import os
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "floor_mobs.json")
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


FLOOR_MOBS = _load_floor_mobs()


# 楼层交互物表（uid -> kind/launch/trigger/model），由 build_floor_interacts.py 生成。
# 压力板（kind=4）：quest102 第 4 步"救援"的板——踩上去 -> S_INTERACT(kind=4)
# -> server 推 quest102 的下一段剧情（新考试层 20051 的板 launch=0/trigger=50801，
# 按 uid 命中即可，不再需要 launch 值）。

def _load_floor_interacts():
    import json
    import os
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "floor_interacts.json")
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


FLOOR_INTERACTS = _load_floor_interacts()


def _load_floor_warps():
    """传送地板成对映射 {floor: {uid: 目标uid}}，由 build_floor_warps.py 生成。

    2026-11-01：七曜回廊等地图的 kind=4 传送板（LaunchId 5002/5003/5004/5005、
    TriggerId 51502-51505）原来是空动作；原版服务器踩板后回
    S_DUNGEON 534（REPLY_PLAYER_TRANSPORT）[目标uid, 来源uid]，
    客户端把玩家移到目标板所在格。没有这张表 = 传送地板完全无效。
    """
    import json
    import os
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "floor_warps.json")
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


FLOOR_WARPS = _load_floor_warps()


def _load_dungeon_arts():
    """副本回复魔法表（_incoming/_build_dungeon_arts.py 生成）：
    design skill 表 cost_dungeon>0 的 8 条回复アーツ -> {id: {name,power,cost,...}}。"""
    import json
    import os
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dungeon_arts.json")
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


DUNGEON_ARTS = _load_dungeon_arts()


def _cur_floor(conn):
    fl = floors_of(conn)
    idx = conn.state.get("dungeon_floor_idx", 0)
    if idx < 0 or idx >= len(fl):
        idx = 0
    return fl[idx]


def _dyn_chest_sid(conn):
    """当前宝物庫副本的宝箱 salvage id。

    设计 floor_generating._salGroupStr：池 32001（初/中級 用）=22001 /
    池 32003（上/究極 用）=22003（salvage_group 640001「宝箱」、skin obj005_01；
    22002/22004=ex 变体）。
    """
    return DYN_CHEST_SID.get(int(conn.state.get("dungeon_section") or 0), 22001)


def interact_info(conn, uid):
    """地图上这个 uid 的交互物信息（当前层；含服务器动态刷的宝箱）。

    ⚠️ 动态宝箱要**先查**：它是刷在 kind13 锚点上的，静态表里同一个 uid
    是锚点记录（kind 13、无 salvage）——不先查的话采掘会当"没有 SalvageId"。
    """
    mira = _dyn_chests(conn, _cur_floor(conn)).get(str(uid))
    if mira:
        # 动态米拉宝箱：伪装成普通采掘点，但内容走 mira 分支（_on_salvage）
        return {"kind": KIND_SALVAGE, "salvage": _dyn_chest_sid(conn),
                "mira": int(mira)}
    return (FLOOR_INTERACTS.get(_cur_floor(conn)) or {}).get(str(uid))


def _dyn_chests(conn, floor):
    """宝物庫系地图的"服务器刷宝箱"账（floor -> {uid: ミラ额}）。

    背景：ミラの宝物庫（section 3201-3204）的**池图**（32001/32003 五张随机图）
    里静态没有箱体——只有 20~25 个 DynamicAnchor（kind13）。原版由服务器往
    锚点刷宝箱（见 floor_payload 的 "6" 动态物件）；玩家点开得 ミラ。
    BOSS 层（32002/32004_00000）无锚点 → 无箱（自然为空）。

    每个副本会话随机挑 15 个锚点；金额按难度分档（初/中 3500~8500 浮动 /
    上級 {32000,48000,64000,80000} / 究極 {48000,72000,96000,120000}，
    wiki 实锤）。账在 conn.state["dyn_chest"] 按层缓存（进层/重进不重刷），
    离开副本随 used_interacts 一起清。
    """
    if int(conn.state.get("dungeon_section") or 0) not in MIRA_SECTIONS:
        return {}
    store = conn.state.setdefault("dyn_chest", {})
    got = store.get(floor)
    if got is not None:
        return got
    anchors = [int(u) for u, it in (FLOOR_INTERACTS.get(floor) or {}).items()
               if int(it.get("kind") or 0) == KIND_ANCHOR]
    if not anchors:
        store[floor] = {}
        return store[floor]
    import random
    _n_boxes = DYN_CHEST_N.get(int(conn.state.get("dungeon_section") or 0),
                               DYN_CHEST_N_DEF)
    picks = random.sample(anchors, min(_n_boxes, len(anchors)))
    tiers = DYN_CHEST_MIRA.get(int(conn.state.get("dungeon_section") or 0))
    if not tiers:
        tiers = (3500, 8500)
    if len(tiers) == 2:
        # 初/中級：无四档数据 → 区间浮动
        store[floor] = {str(u): random.randint(tiers[0], tiers[1])
                        for u in picks}
    else:
        # 上/究極：wiki 四档（各箱等概率取一档）
        store[floor] = {str(u): random.choice(tiers) for u in picks}
    try:
        import game_server as _GS
        _GS.log("> [dungeon] 宝物庫刷宝箱 x%d（floor=%s，共 %d ミラ）"
                % (len(picks), floor, sum(store[floor].values())))
    except Exception:
        pass
    return store[floor]


def _dyn_chest_objs(conn, floor):
    """floor_payload "6"（DynamicObjs）：把未开过的米拉宝箱摆到锚点上。

    客户端 ParseInteractObjs 读 {21:uid, 22:sid, 23:kind, 24:skin} ——
    kind=3 时 CreateInteractiveObject 用 DesignSalvageGroupForm(sid).Skin
    渲染（sid=22001/22003「宝箱」obj005_01）。开过的（used）不再摆。
    """
    sid = _dyn_chest_sid(conn)
    out = []
    for uid, mira in _dyn_chests(conn, floor).items():
        if interact_used(conn, uid):
            continue
        out.append({"21": int(uid), "22": sid,
                    "23": KIND_SALVAGE, "24": ""})
    return out


def _quest_407_step3(conn):
    """quest 407（麻薬密売調査2）第 3 步：スードルードミラージュ ×5。

    这个目标 role 105033 不在任何普通楼层刷怪表里；原版是
    レミフェリアロッジ「第二層-2」的固定战斗（wiki 实锤）。这里在
    第二层/BOSS 层把地图怪改成 5 只目标，击杀计数由 quests.on_enemy_killed
    按 140708（105033 ×5）落账。
    """
    try:
        q = (conn.state.get("quests") or {}).get("407") or {}
        return (int(q.get("status") or 0) == 3
                and int(q.get("pending_step") or 0) == 3)
    except (TypeError, ValueError):
        return False


def _apply_mob_override(spec, ov):
    """把 mob_overrides.json 的一条覆盖应用到 spec（2026-10-20）。

    覆盖字段：role（替换怪物）/ lv / hp / spd / def / adf / atk。
      * 替换 role 时，没显式覆盖的 hp/spd/atk 用新 role 的
        role_battle_info 默认值（模型/名称/普攻一起换）；
      * def/adf 写进 spec["defs"]/["adfs"]（battle.player_damage 优先取）；
      * lv 作用于整场（spec 只有单等级，探索地一场只有同一只怪的复制）。
    """
    role = int(ov.get("role") or 0)
    base_role = int(spec["roles"][0]) if spec.get("roles") else 0
    rb = {}
    if role and role != base_role:
        try:
            import battle as _Bmo
            rb = _Bmo.role_battle_info().get(str(role)) or {}
        except Exception:
            rb = {}
        spec["roles"] = [role]
    if ov.get("hp") is not None:
        spec["hps"] = [float(ov["hp"])]
    elif rb:
        spec["hps"] = [float(rb.get("hp") or spec["hps"][0])]
    if ov.get("spd") is not None:
        spec["spds"] = [float(ov["spd"])]
    elif rb:
        spec["spds"] = [float(rb.get("spd") or spec["spds"][0])]
    if ov.get("atk"):
        spec["atk"] = int(ov["atk"])
    elif rb:
        spec["atk"] = int(rb.get("atk") or spec["atk"])
    if ov.get("lv") is not None:
        spec["lv"] = max(1, int(ov["lv"]))
    if ov.get("def") is not None:
        spec["defs"] = [float(ov["def"])]
    if ov.get("adf") is not None:
        spec["adfs"] = [float(ov["adf"])]
    return spec


def mob_spec_for(conn, uid):
    """把地图上那只怪转成 battle.run_auto_battle 要的 mobs 参数。

战斗里出现的怪 = 地图上所见的那只（同一个 mob_group.skin 对应的 role，
比如 試験会場 的杂怪全是 oc000_01；等级按地图上的 MaxLevel）。
"""
    idx = conn.state.get("dungeon_floor_idx", 0)
    fl = floors_of(conn)
    if idx >= len(fl):
        idx = 0
    floor = fl[idx]
    info = (FLOOR_MOBS.get(floor) or {}).get(str(uid))
    if not info:
        # 动态任务魔獣（quest 102 第 1 步刷的 nm006，不在本地图数据里）
        import quests as Q2
        if Q2.is_quest_mob(uid):
            return Q2.nm006_spec(uid)
        return None
    _sec0 = int(conn.state.get("dungeon_section") or 0)
    # quest 407 步3：レミフェリアロッジ 的 BOSS/第二层固定战 =
    # スードルードミラージュ（role 105033）×5（wiki「第二層-2」实锤）。
    # 这个 role 没进普通楼层刷怪表，所以在地图怪上做一次目标替换。
    if (_quest_407_step3(conn) and 5196 <= _sec0 <= 5216
            and idx == len(fl) - 1):
        try:
            import battle as _B407
            st = (_B407.role_battle_info().get("105033") or {})
        except Exception:
            st = {}
        _u0 = str(uid)
        try:
            import game_server as _GS407
            _GS407.log("> [任务 407] レミフェリアロッジ 第%d层 -> "
                       "スードルードミラージュ ×5（role 105033）"
                       % (int(idx) + 1))
        except Exception:
            pass
        return {
            "roles": [105033] * 5,
            "uids": [_u0] + ["%s-q407b%d" % (_u0, i) for i in range(1, 5)],
            "group": int(info.get("group", MOB_GROUP_ID)),
            "lv": 1,
            "spds": [float(st.get("spd") or 15.0)] * 5,
            "hps": [float(st.get("hp") or 150.0)] * 5,
            "atk": int(st.get("atk") or 9025),
            "cls": 0,
            "scene": battle_scene_for(_sec0, conn),
        }

    spec = {
        "roles": [int(info["role"])],
        "uids": [str(uid)],
        "group": int(info.get("group", MOB_GROUP_ID)),
        "lv": int(info.get("lv", 1)),
        "spds": [float(info.get("spd", 10.0))],
        "hps": [float(info.get("hp", 100.0))],
        "atk": int(info.get("atk", 0)),
        # mob_group._mobClass（>=2 = Boss 级）—— 给"剧情里的猟兵"判定用
        "cls": int(info.get("cls", 0)),
        # 战斗场景 id（→ battle_input 的 battle_scene_id）：宝物庫=29/scene_b19
        # （下午⑯ 定案）、探索地等走 bscene_override.json 热切换（⑮⁴）；
        # 其余 None → battle.py 回落默认 1（scene_b01）。
        "scene": battle_scene_for(conn.state.get("dungeon_section"), conn),
    }
    # ★ 2026-10-20 战斗设置工具（tools/battle_cfg/battle_tool.py）：
    # servers/mob_overrides.json 按 (floor, uid) 覆盖怪物/数值。工具保存后
    # 按 mtime 热载入，下一场战斗生效（本模块需重启一次才带上本段代码）。
    try:
        import mob_overrides as _MO
        _ov = _MO.get(floor, uid)
        if _ov:
            spec = _apply_mob_override(spec, _ov)
            try:
                import game_server as _GSov
                _GSov.log("> [战斗设置] %s uid=%s 覆盖 %s"
                          % (floor, uid, _ov))
            except Exception:
                pass
        # 2026-10-21 战斗工具扩展：站位 / 全场状态 / 敌方被动
        _pos = _MO.enemy_positions(floor, uid)
        if _pos:
            spec["positions"] = [list(p) for p in _pos]
        _st = _MO.enemy_statuses(floor, uid)
        if _st:
            spec["enemy_statuses"] = _st
        _ps = _MO.enemy_passives(floor, uid)
        if _ps:
            spec["enemy_passives"] = [int(x) for x in _ps]
    except Exception:
        pass
    # ★ 2026-10-18 用户最终口径（先在太阳之岩试，随后推广）：
    #   "把ミストヴァルト第一层的小怪，不包括手配魔兽，全部变成进战斗后 6 只，
    #    刚才的太阳之岩也不能包括手配魔兽指定的那一只，把这个更改同步到全部
    #    的探索地里（包括活动探索地第一层）"。
    #   → 所有探索地（普通 5001-5342 / 活动 event_sections / 宝物庫 / みっしぃ /
    #     七曜セピス）第 0 层的地图怪，战斗里复制成 6 只同种（同 role/HP/SPD；
    #     uid 唯一，前 5 只加 -bN）。排除：
    #       * 手配魔獣/讨伐任务的指定目标 role（_quest_mob_targets）；
    #       * Boss 级（cls>=2，第一层若有 BOSS 单间）。
    _sec = int(conn.state.get("dungeon_section") or 0)
    if (int(idx or 0) == 0 and _is_explore_section(_sec)
            and int(info.get("cls") or 0) < 2
            and not _is_quest_mob_role(conn, info.get("role"))):
        _u0 = str(uid)
        spec["roles"] = spec["roles"] * 6
        spec["uids"] = [_u0] + ["%s-b%d" % (_u0, i) for i in range(1, 6)]
        spec["spds"] = spec["spds"] * 6
        spec["hps"] = spec["hps"] * 6
        for _k6 in ("defs", "adfs"):
            if spec.get(_k6):
                spec[_k6] = spec[_k6] * 6
        try:
            import game_server as _GSs
            _GSs.log("> [探索] section %s 第1层：%s(role %s) -> 6只"
                     % (_sec, _u0, info.get("role")))
        except Exception:
            pass
    return spec


# webroot/data 里真实存在的楼层 JSON（`ls webroot/data/data_dungeon_floor_json_*`）。
# 命名是 json_<floorName>，所以 floorName 就是 "36505_00001" 这种。

FLOOR_NAMES = [
    "36505_00001", "36505_00002", "36505_00003", "36505_00004", "36505_00005",
    "36506_00000",
    "37005_00001", "37005_00002", "37005_00003", "37005_00004", "37005_00005",
    "37006_00000",
    "37505_00001", "37505_00002", "37505_00003", "37505_00004", "37505_00005",
    "37506_00000",
]

# 本关（section 51 = 遊撃士の認定試験 考试场）的楼层顺序。
#
# 真实结构（2026-10-10 对照国服首测视频 + 全楼层↔任务扫描重新考证）：
#   60001_00000 —— 考试专用楼层（cros_901/902/905 三个大房间 + 连接小间），
#                  cros 钢系美术 = 视频里的"地下空间A区域"；
#                  floor 里的触发器条件直指 quest 102（50015->AVG20003、
#                  50017->AVG20004 = 第 1/2 步剧情）；
#                  静态怪 3 只 = mob_group 101/102/103（nm003/nm008/nm002）
#                  = 视频「魔物讨伐数 0/3」；采掘点 1 个（SalvageId 5004）
#                  = 视频「发现宝箱 0/1」。
# 旧的 36505/36506 是みっしぃ训练层（风系），当年误锚，已废弃。
# 关底交互球（Kind=7）摸完 -> 259 Complete 回城。
# 剧情步骤（quests.py）：緑ヒツジン（nm006_03）与猟兵 boss 都是服务器写进
# SectionFloorInfo "6" 的动态物，客户端摆到 DynamicAnchor（Kind=13）上。

SECTION_FLOORS = [
    "60001_00000",
]

# 楼层族：现在每一个 section 都有它自己的楼层（section_floors.json，
# build_section_floors.py 扫描 webroot 按 "{P}{section:04d}" 家族名生成）。
# 只有 section 51（考试）例外——锚定 20051/20052/20053（cros 钢系固定链，
# 2026-10-10 对照视频重考证），quests/dungeon 的剧情步骤都按这三个名字索引。
FLOORS_BY_SECTION = {
    80: ["37005_00001", "37006_00000"],          # （旧兜底，正常走 section_floors）
    57: ["37505_00001", "37506_00000"],
    58: ["37505_00001", "37506_00000"],
}

_SEC_FLOORS = None


def _section_floors():
    global _SEC_FLOORS
    if _SEC_FLOORS is None:
        import json
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "section_floors.json")
        try:
            with open(p, encoding="utf-8") as f:
                _SEC_FLOORS = json.load(f)
        except (OSError, ValueError):
            _SEC_FLOORS = {}
    return _SEC_FLOORS


def _quest_mob_targets(conn):
    """进行中的讨伐计数任务需要击破的 mob role 集合（手配魔獣等）。

    数据来源 = quest 行 `_stepTriggersOnCheck[pending-1]` 触发器的
    `_cQuestMob1Id/2Id`（如 353 步1 = 100227 グランドファング ×1）。
    """
    out = set()
    try:
        import quests as _Q
        import design as _D
        qs = conn.state.get("quests") or {}
        for qk, q in qs.items():
            try:
                if int(q.get("status") or 0) != 3:      # 3 = Pending
                    continue
                # ★ 2026-10-18 用户纠正："我只说手配魔兽的不要去变更，每日任务
                #   要求的怪数量的不能不变呀" —— 只排除**手配魔獣**的目标；
                #   毎日討伐（type16）的目标怪仍要复制 6 只（6 只都计数）。
                if "手配魔獣" not in (_D.quest_name(int(qk)) or ""):
                    continue
                n = int(q.get("pending_step") or 0)
                if not n:
                    continue
                tid = _Q._step_check_trigger(int(qk), n)
                for mid, _cnt in _Q._mob_check_conditions(tid):
                    out.add(int(mid))
            except Exception:
                continue
    except Exception:
        return out
    return out


_DAILY_SITES = None


def _daily_sites():
    """servers/daily_sites.json：{questId: {site,tier,sections[]}}。"""
    global _DAILY_SITES
    if _DAILY_SITES is None:
        import json as _j
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "daily_sites.json")
        try:
            with open(p, encoding="utf-8") as f:
                _DAILY_SITES = _j.load(f) or {}
        except (OSError, ValueError):
            _DAILY_SITES = {}
    return _DAILY_SITES


def _kill_quest_targets(conn, sec):
    """所有进行中、带 mob 计数条件的任务目标（通用，③⁹¹）。

    返回 [{qid, role, need, got, rem, hand}]：
      * hand=True  = 手配魔獣（稀有、优先级最高；6 只复制规则也只看它）
      * hand=False = 每日讨伐 / 探索委托 / 活动等其它计数任务
    站点过滤：daily_sites.json 里有 sections 的任务（每日讨伐）只在本
    section 生效；没有站点数据的（手配魔獣等）总是参与。

    2026-10-20 用户要求："把这种改动同步到所有类似任务里去"——所以这里
    不再硬编码 type16，只要 pending 步骤的 check 触发器带 _cQuestMob 就收。
    """
    out = []
    try:
        import quests as _Q
        import design as _D
        sites = _daily_sites()
        qs = conn.state.get("quests") or {}
        for qk, q in qs.items():
            try:
                if int(q.get("status") or 0) != 3:      # Pending
                    continue
                qid = int(qk)
                n = int(q.get("pending_step") or 0)
                if not n:
                    continue
                tid = _Q._step_check_trigger(qid, n)
                conds = _Q._mob_check_conditions(tid)
                if not conds:
                    continue
                rec = sites.get(str(qid)) or {}
                dsecs = {int(x) for x in (rec.get("sections") or [])}
                if sec and dsecs and int(sec) not in dsecs:
                    continue
                name = _D.quest_name(qid) or ""
                hand = "手配魔獣" in name
                km = (q.get("pending_step_data") or {}).get("killed_mobs") or {}
                for mid, cnt in conds:
                    mid, cnt = int(mid), int(cnt)
                    got = int(km.get(str(mid)) or 0)
                    out.append({"qid": qid, "role": mid, "need": cnt,
                                "got": got, "rem": max(0, cnt - got),
                                "hand": hand})
            except Exception:
                continue
    except Exception:
        return []
    return out


def _daily_mob_targets(conn, sec):
    """兼容旧测试：只返回非手配（每日/一般）任务的 role 集合。"""
    return {e["role"] for e in _kill_quest_targets(conn, sec)
            if not e["hand"]}


def _is_quest_mob_role(conn, role):
    """该 role 是否是进行中的手配魔獣目标（精确或同 modelInfo 变体）。

    ③⁸⁹d：楼层里刷的是目标怪的同模型低等级变体（459 目标 100328 ↔
    楼层 100269），只比对 role id 会让「手配魔獣指定那一只不要复制 6 只」
    的规则失效（rare ゴーディ・ホイアー 被复制成 6 只）。"""
    targets = _quest_mob_targets(conn)
    if not targets:
        return False
    try:
        rid = int(role or 0)
    except (TypeError, ValueError):
        return False
    if rid in targets:
        return True
    sp = _role_species()
    mi = sp.get(str(rid))
    return bool(mi) and any(sp.get(str(int(t))) == mi for t in targets)


_EXPLORE_SEC_CACHE = None


def _is_explore_section(sec):
    """该 section 是否属于"探索地"（普通/活动/宝物庫/みっしぃ/七曜セピス）。

    2026-10-18 用户要求"第一层小怪 6 只同步到全部探索地（含活动探索地）"。
    不在这个集合里的（考试场、剧情战、训练场…）保持原数量。
    """
    global _EXPLORE_SEC_CACHE
    if _EXPLORE_SEC_CACHE is None:
        s = set()
        try:
            for spans in EXPLORE_INSTANCE_SITES.values():
                for a, b in spans:
                    s.update(range(int(a), int(b) + 1))
        except Exception:
            pass
        try:
            s.update(int(k) for k in TWO_FLOOR_RUNS)
            s.update(int(k) for k in SEPITH_RUNS)
        except Exception:
            pass
        try:
            import json as _j
            p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "event_sections.json")
            with open(p, encoding="utf-8") as f:
                for vals in (_j.load(f) or {}).values():
                    s.update(int(x) for x in (vals or []))
        except Exception:
            pass
        _EXPLORE_SEC_CACHE = s
    try:
        return int(sec or 0) in _EXPLORE_SEC_CACHE
    except (TypeError, ValueError):
        return False


def _floor_has_any_role(name, roles):
    for m in (FLOOR_MOBS.get(name) or {}).values():
        try:
            if int(m.get("role") or 0) in roles:
                return True
        except Exception:
            continue
    return False


_ROLE_SPECIES = None


def _role_species():
    """servers/role_species.json：role → modelInfo（同名怪的不同等级变体）。"""
    global _ROLE_SPECIES
    if _ROLE_SPECIES is None:
        import json as _j
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "role_species.json"), encoding="utf-8") as f:
                _ROLE_SPECIES = _j.load(f)
        except (OSError, ValueError):
            _ROLE_SPECIES = {}
    return _ROLE_SPECIES


def _floor_has_any_species(name, species):
    """该楼层是否有任一 role 属于目标 modelInfo 集合（同名变体）。"""
    if not species:
        return False
    sp = _role_species()
    for m in (FLOOR_MOBS.get(name) or {}).values():
        try:
            if sp.get(str(int(m.get("role") or 0))) in species:
                return True
        except (TypeError, ValueError):
            continue
    return False


def _bias_floor_picks(conn, pools, picks):
    """③⁷⁹p（2026-10-18）：手配魔獣的讨伐目标只在池里某张变体图出现
    （353 = mob 100227 グランドファング；floor_mobs 实读 5 个中級变体里
    只有 50601_00001 有它，1/5 随机命中）。新一局抽签时若目标层在本池，
    优先抽中它——只改"抽哪张图"，不跳过战斗/不直接完成任务。

    数据依据：quest 353 `_stepTriggersOnCheck=[135306]`，135306 的
    `_cQuestMob1Id=100227`；用户 2026-10-18 实机通关矿山时抽到
    50601_00003（无 100227）→ 任务原地不动。"""
    # ③⁸⁹d（2026-10-19 用户实报"459 巨石の砦西区画 手配魔獣 没有优先分配
    # 有目标的地图"）：目标 100328 在楼层数据里是**同模型低等级变体**
    # 100269（同名ゴーディ・ホイアー，modelInfo 42139）——只按 role id
    # 匹配永远找不到。改为 role 精确命中 **或** 同 modelInfo 命中。
    # ③⁹¹（2026-10-20 用户要求）：所有"带 mob 计数条件"的任务都纳入，
    # 并按优先级打分，防同时接取时互相抢图：
    #   1) 手配魔獣覆盖的种类数（最多优先）
    #   2) 手配魔獣剩余击杀数（多的先补）
    #   3) 每日/一般任务剩余击杀数
    #   4) 每日/一般任务覆盖种类数（含已满足种类，做同分时的稳定优选）
    # 于是：手配与每日同在→优先手配；两只怪分居两图→先补剩余多的，
    # 做完一只后下一局自动转向另一只；某目标池里根本没有→尽量覆盖其余，
    # 绝不报错。
    sec = int(conn.state.get("dungeon_section") or 0)
    entries = _kill_quest_targets(conn, sec)
    sp = _role_species()
    hand_need = {}         # species -> max(remaining)
    daily_need = {}
    daily_all = set()
    for e in entries:
        mi = sp.get(str(e["role"]))
        if not mi:
            continue
        if e["hand"]:
            if e["rem"] > 0:
                hand_need[mi] = max(hand_need.get(mi, 0), e["rem"])
        else:
            daily_all.add(mi)
            if e["rem"] > 0:
                daily_need[mi] = max(daily_need.get(mi, 0), e["rem"])
    if not hand_need and not daily_need:
        return picks

    def _cover(name):
        present = set()
        for m in (FLOOR_MOBS.get(name) or {}).values():
            try:
                rid = int(m.get("role") or 0)
            except (TypeError, ValueError):
                continue
            mi = sp.get(str(rid))
            if mi:
                present.add(mi)
        h_cov = sum(1 for mi in hand_need if mi in present)
        h_w = sum(hand_need[mi] for mi in hand_need if mi in present)
        d_w = sum(daily_need[mi] for mi in daily_need if mi in present)
        d_cov = sum(1 for mi in daily_all if mi in present)
        return (h_cov, h_w, d_w, d_cov)

    for i, pl in enumerate(pools):
        if i >= len(picks):
            break
        cur = _cover(picks[i])
        best = picks[i]
        best_score = cur
        for cand in pl:
            sc = _cover(cand)
            if sc > best_score:
                best_score = sc
                best = cand
        if best != picks[i]:
            try:
                import game_server as _GSq
                _GSq.log("> [探索] 讨伐目标偏置：%s -> %s（手配 %s / 每日 %s；"
                         "覆盖 手配%d/%d 每日%d/%d）"
                         % (picks[i], best,
                            sorted(hand_need), sorted(daily_need),
                            best_score[0], len(hand_need),
                            best_score[2],
                            sum(daily_need.values())))
            except Exception:
                pass
            picks[i] = best
    return picks


def floors_of(conn):
    """本场副本（按 section）用的楼层名列表。

    优先 section_floors.json 的**真实楼层**；查不到再回旧兜底表。

    ⚠️ 宝物庫/みっしぃ 系（TWO_FLOOR_RUNS）= **二层链**（2026-10-14 晚⑪ 定案，
    详见常量区 ④ 注释）：
      第一层 = 从"池"的 5 张随机图抽 1 张（同一次访问沿用抽到的图——断线
      重连/场景重载不重抽；抽中就写 dungeon_floor_name，撤退/通关/退本作废）；
      第二层 = 固定的 BOSS 单文件（32002_00000 等）。
    没有"单层"模型——晚⑧ 的单层结论已被用户实机证伪（"宝物库有第二层"）。
    七曜セピス回廊（SEPITH_RUNS，2001-2028）同构：[5 图池抽 1 → BOSS 单间]。
    """
    if conn is None:
        return SECTION_FLOORS
    sec = int(conn.state.get("dungeon_section") or LIST_SECTION)
    # 剧情 section（1010 公都地下水道 → 单层 65068_00000，quest 857）。
    _story_fl = STORY_SECTION_FLOORS.get(sec)
    if _story_fl:
        return list(_story_fl)
    ex = _explore_runs().get(str(sec))
    if ex:
        # 普通探索地（下午⑲；③⁶⁰ 多层化）：[池层×N（每层一个家族、5 变体抽 1）
        # → BOSS 单间层]。层数按档 = 中1 / 上2 / 究3（sWIKI フロア数 2/3/4 =
        # 普通层+boss；③⁶⁰ 修正——旧实现全档只跑 1 池，上/究缺层）。
        pools = [list(pl) for pl in (ex.get("pools") or [])]
        if not pools and ex.get("pool"):        # 旧格式兼容
            pools = [list(ex["pool"])]
        if not pools:
            return [ex["boss"]]
        picks = conn.state.get("dungeon_floor_names")
        ok = (isinstance(picks, list) and len(picks) == len(pools)
              and all(p in pl for p, pl in zip(picks, pools)))
        if not ok:
            # 新一局（或旧抽签不属于当前池）：每层抽一张并落账（重连/重载沿用）
            import random as _rndX
            picks = [_rndX.choice(pl) for pl in pools]
            picks = _bias_floor_picks(conn, pools, picks)
            conn.state["dungeon_floor_names"] = picks
        return list(picks) + [ex["boss"]]
    if sec in TWO_FLOOR_RUNS:
        pool_sec, boss = TWO_FLOOR_RUNS[sec]
        pool = list(_section_floors().get(str(pool_sec)) or [])
        if not pool:
            return [boss]
        name = str(conn.state.get("dungeon_floor_name") or "")
        if name not in pool:
            # 新一局（或存档里的旧抽签不属于此池）：抽一张并落账
            import random as _rnd
            name = _rnd.choice(pool)
            conn.state["dungeon_floor_name"] = name
        return [name, boss]
    if sec in SEPITH_RUNS:
        # 七曜セピス回廊（2001-2028）：[5 图池抽 1 → BOSS 单间]（表见常量区 ⑤）。
        fam, boss = SEPITH_RUNS[sec]
        pool = ["%d_%05d" % (fam, i) for i in range(1, 6)]
        name = str(conn.state.get("dungeon_floor_name") or "")
        if name not in pool:
            # 新一局（或旧抽签属于别的池/别的副本）：抽一张并落账
            import random as _rndS
            name = _rndS.choice(pool)
            conn.state["dungeon_floor_name"] = name
        return [name, boss]
    ev = EVENT_FLOOR_RUNS.get(sec)
    if ev:
        fam, boss_fam = ev
        chain = []
        if fam:
            # 普通层池 = 本 section 的家族变体（80001 有 5 张，80002 只有 1 张）。
            pool = [x for x in (_section_floors().get(str(sec)) or [])
                    if str(x).startswith(fam + "_")]
            if not pool:
                pool = ["%s_00001" % fam]
            picks = conn.state.get("dungeon_floor_names")
            if not (isinstance(picks, list) and len(picks) == 1
                    and picks[0] in pool):
                # 固定取最小变体（与 _build_event_sections.pick_variant 一致），
                # 避免每次进本随机换图导致地图/缓存状态不稳定。
                picks = [sorted(pool)[0]]
                conn.state["dungeon_floor_names"] = picks
            chain.append(str(picks[0]))
        chain.append("%s_00000" % boss_fam)
        return chain
    fl = _section_floors().get(str(sec))
    if fl:
        return list(fl)
    return FLOORS_BY_SECTION.get(sec, SECTION_FLOORS)

# 用的这一层。换成别的 FLOOR_NAMES 里的值就能换地图。

DEFAULT_FLOOR = {
    "section": 51,          # 有对应的 dgn_section_info 行（士气/CP/名字都从这行读）
    # ⚠️ floor 是 **0 起**（SectionFloorInfo "2" = FloorId）：
    #   客户端 OrbmentClockCtrl.SetDungeonName 显示 SecFmt「{0}－{1}」的 {1}
    #   是 **(FloorId+1)** —— 第一层必须发 0，标题才是「−1」；
    #   而且 SubSceneFloor.CreateAllFiled 里 FloorId==0 才会"清全部探索缓存"
    #   （1 起的话第一层会走错分支）。2026-10-09 实测：发 1 时第一层显示"−2"。
    "floor": 0,
    "name": "20051_00000",
    # ⚠️ 这是**战斗场景 id**，不能是 0（默认"无"）。
    # SectionFloorInfoConverter 会做
    #     PlayerBattle.BattleSceneID = sectionFloorInfo.BattleGroup;
    # 为 0 的话，进副本后 SceneDungeon -> BattleResManager.Init -> InitOrderAll
    # -> OrderBGM(0) 会当空 NRE（日志里先看
    # "DesignBattleSceneForm GetSceneSetTable: The Row ID: 0 is not in form"）。
    # 1 = battle_scene 表的 scene_b01，和我们打普通战斗用的同一个。
    "battle_group": 1,
}

# 列表里给客户端看的 section id。得是 dgn_section_info 里真实存在的行，
# 否则 UI 里 SafeGetRow 会得到 null 行、名字是空的。

LIST_SECTION = 51

# 服务端直接进副本（dungeon_now.txt 触发）时用的实例 id。
# 随便挑一个 dgn_instance_info 里有的；客户端拿到列表后会把 InstanceId 覆盖掉。

DEFAULT_INSTANCE = 12

# 简易战斗里报给客户端的 mob_group id。
# 真正该用哪一组由地图上那只怪决定，但那是客户端的东西（在楼层 JSON 里），
# 服务器这边看不到 —— 而且简易战斗只把它当显示用的"敌人编号"。
# 所以用一个我们资源齐全的组（battle.MOB_GROUP_ID = 1）就行。

MOB_GROUP_ID = 1


def floor_at(conn, idx):
    """第 idx 层（0 起）的参数（按当前 section 的楼层族）。超出返回 None。"""
    fl = floors_of(conn)
    if idx < 0 or idx >= len(fl):
        return None
    f = dict(DEFAULT_FLOOR)
    f["floor"] = idx            # 0 起（第一层 = 0，客户端标题显示 −(floor+1)）
    f["name"] = fl[idx]
    f["section"] = int(conn.state.get("dungeon_section") or f["section"])
    return f


def floor_payload(floor=None, conn=None):
    """SectionFloorInfo 的 JSON。

    conn 给了就带上动态物件（"6"）：quest 102 第 1 步的考试魔獣
    （mob_group 100101 = nm006_03）由服务器在这里刷，客户端按
    DynamicAnchor（Kind=13）自己找位置摆。
    """
    f = floor or DEFAULT_FLOOR
    dynamic = []
    if conn is not None:
        try:
            import quests as Q2
            dynamic = list(Q2.exam_dynamic_mobs(conn, f["name"]) or [])
        except Exception:
            dynamic = []
        try:
            dynamic += _dyn_chest_objs(conn, f["name"])   # 米拉宝箱（晚⑧）
        except Exception:
            pass
    # "4" = BattleGroup → 客户端 PlayerBattle.BattleSceneID（战斗场景 id）。
    # 副本按 battle_scene_for 覆盖（宝物庫→29=scene_b19；探索地=热切换表）；
    # 未登记保留原值。
    _bg = battle_scene_for(f.get("section"), conn)
    if _bg is None:
        _bg = f.get("battle_group", 1)
    return _json({
        "1": str(f["section"]),
        "2": str(f["floor"]),
        "3": f["name"],
        "4": str(_bg),
        "5": _helper_json(conn),        # 支援角色（进本前选的；无="[]"）
        "6": dynamic,           # 动态物件（任务魔獣等）
        "7": [],                # preLoadRoleId
        # isFinalFloor：最后一层标 1，客户端会在刚进场景时弹一个"Boss"提示
        "12": "1" if f["name"] == floors_of(conn)[-1] else "0",
        "38": [],               # 宝箱 []
        "99": "0",              # bornPlaceUid
    })


def instance_list_payload(section=None, enable=True, clear=False, is_new=True,
                          score=None):
    """List&lt;InstanceListData&gt; 的 JSON。

enable=True 很关键：InstanceListHolder.HasEnableSection() 直接决定
PanelMenuBtn.CheckDungeonButtonEnable() 里 btnDungeon.isEnabled。
"""
    sid = section if section is not None else LIST_SECTION
    if score is None:
        score = "S" if clear else ""
    return _json([{
        "1": sid,
        "8": enable,
        "9": clear,
        "10": is_new,
        # "11" = Score：列表行的**评价文字**（ui_dungeon_select_text_* sprite）
        # + 扫讨按钮门槛（PanelDungeonSelect.OnSelectSection：
        # `_wipeOutBtn.isEnabled = section.Score == "S"`）。值 = 历史最佳评价
        # （rank_of：⑮⁸ 评价系统；旧档已通关无档 → "S" grandfather）。
        "11": score,
        "42": 0,
    }])


def instance_list_payload_many(secs, cleared=(), scores=None, enabled=None):
    """List&lt;InstanceListData&gt; 多条目 JSON（事件副本/普通探索地）。
    "8"=enable：③⁵⁹ 起按解锁门报（调用方传 enabled={sec: bool}；未传 = 全
    True，事件副本等保持老行为）。**客户端对 enable=false 的行直接隐藏**
    （InstanceList.Select.CheckEnable -> SetActive(false)；原版没有"灰显"
    状态）——所以锁定的 section 表现为"解锁后才会出现"。
    "9"=clear 按 dgn_cleared（SAVE_KEYS，通关评价标记）报；"11"=Score 按
    scores（rank_of 的历史最佳评价；缺省回落"已通关=S"）。"""
    cl = set(int(x) for x in (cleared or []))
    sc = scores or {}
    en = enabled or {}
    return _json([{
        "1": int(s),
        "8": bool(en.get(int(s), True)),
        "9": int(s) in cl,
        "10": True,
        "11": sc.get(str(int(s)), "S" if int(s) in cl else ""),
        "42": 0,
    } for s in secs])


def push_instance_list(conn, instance_id):
    """回 InstanceList：**当前探索地对应的 section**（conn.state 里存的），
    面板上的名字/必要AP/推奨戦力全从这个 section 的 dgn_section_info 行读。
    之前永远回 51（考试场），用户看到的每个探索地都是"新手考验地图"。

    2026-10-11：带通关标记 —— "9"(clear) 按 dgn_cleared（achv 维护、在
    SAVE_KEYS 里）报；用户报"通完关再看列表没有通关评价"就是这里恒 False。
    ⑮⁸ 起 "11"(Score) = rank_of 的历史最佳评价（评价系统 + 旧档 grandfather）。
    """
    sec = int(conn.state.get("dungeon_section") or LIST_SECTION)
    cleared = [int(s) for s in (conn.state.get("dgn_cleared") or [])]
    conn.push(R.C_DUNGEON, sint32=[[C_LIST], [instance_id]],
              strings=[[instance_list_payload(sec,
                                              clear=(sec in cleared),
                                              score=rank_of(conn, sec))]])


def push_instance_list_all(conn, instance_id):
    """**主动**推该 instance 的全量 section 列表（带 8=enable 解锁标记）。

    ★ 2026-10-26 用户实报「A 区画列表还是空的」：客户端
      PanelDungeonSelect 只在 `InstanceListHolder.HasList(instance)` 为假时
      才发 GetList；14:18:39 在 quest 106 完成前打开过一次，空列表被缓存，
      之后 106 完成再打开也不会重新请求（日志零 GetList）。这里在玩家点
      探索任务光点/接取 105xx 时主动推一份最新列表——ReplyInstanceListHandler
      会 AccessList 覆盖缓存并派发事件 8，下次面板直接用新数据。
    事件副本/未登记 instance 不发（由原 GetList 路径处理）。
    """
    secs = explore_sections(instance_id)
    if not secs:
        return False
    import explore_unlock as _EU
    cleared = [int(s) for s in (conn.state.get("dgn_cleared") or [])]
    en = {s: _EU.section_enabled(conn, s) for s in secs}
    try:
        story = _story_sections_for_list(conn, instance_id)
    except Exception:
        story = []
    for _s in story:
        en[int(_s)] = True
    secs_all = list(story) + list(secs)
    scores = {str(int(s)): rank_of(conn, s) for s in secs_all}
    conn.push(R.C_DUNGEON, sint32=[[C_LIST], [int(instance_id)]],
              strings=[[instance_list_payload_many(
                  secs_all, cleared, scores, enabled=en)]])
    return True


def push_enter(conn, instance_id, is_reconnect=0, tick_round=0, floor=None,
               raw_strings=None):
    """REPLY_ENTER_DUNGEON：告诉客户端"你进来了"，并给它楼层信息。

客户端 EnterDungeonHandler.Handle 只做三件事：
  1. 从 strargs[0] 解出 SectionFloorInfo
  2. 从它的 SectionId 读 dgn_section_info 拿士气值
  3. IsInGame = true 并派发事件 2（EnterGame 等的就是这个）
它**不从 RPC 里拿地图**；地图是拿到 floorName 之后自己按名字去补丁服拉的。

⚠️ 只有客户端**自己调过 EnterGame()**（它会先 AddListener(2, OnEnterDungeonGame)）
的情况下，这里派发的事件 2 才会有人接、才会切到 floor 子场景。
凭空推这一包只会让 PlayerDungeon.IsInGame 变 true，画面不动 ——
game_server.py 里的 dungeon_now.txt 触发就是这样，只能用来对报文。
"""
    strings = raw_strings if raw_strings is not None \
        else [floor_payload(floor, conn)]
    conn.push(R.C_DUNGEON,
              sint32=[[C_ENTER], [instance_id, is_reconnect, tick_round]],
              strings=[strings])
    conn.state["dungeon_instance"] = instance_id
    conn.state["in_dungeon"] = True
    conn.state["dungeon_is_reconnect"] = 1 if is_reconnect else 0
    if not is_reconnect:
        # 本次副本的战利品账（通关报告"获得物"用；探险中 items/currency 入账
        # 时累加，见 items._acc_loot）
        conn.state["dungeon_loot"] = {"item": {}, "currency": {}, "role": {}}
    # 楼层索引由调用方决定（S_ENTER 读存档续层值；GM 直进默认 0）。
    # ⚠️ 这里不能无条件清零：否则 S_ENTER 刚写好的续层值会被冲掉。
    conn.state.setdefault("dungeon_floor_idx", 0)


def charge_entry_ap(conn):
    """S_REPLY_GAME_START(18)：客户端确实建好楼层后才扣进本 AP。

    2026-11-02 用户第 2 条（在线版实锤）：
      * S_ENTER 只登记 dungeon_ap_pending，**不扣**；
      * 客户端一直不回 18（加载失败/断线）→ 一分不扣，重点出击无损失；
      * 同一 floor_key 只扣一次：S_ENTER 重复重试复用 pending；重连后
        客户端再发 18 时 dungeon_ap_paid_key 已达 → 不再扣；
      * 离本/通关/撤退（clear_entry_ap）清空，下一局重新扣。
    """
    try:
        fkey = str(conn.state.get("dungeon_floor_key") or "")
        pend = conn.state.get("dungeon_ap_pending") or {}
        if not fkey:
            return False
        if str(pend.get("key") or "") != fkey:
            # 没有对应的待扣记录（旧版本存档/重连快照）：不补扣，避免误扣。
            return False
        if str(conn.state.get("dungeon_ap_paid_key") or "") == fkey:
            conn.state.pop("dungeon_ap_pending", None)
            return False
        ap = int(pend.get("ap") or 0)
        if ap > 0:
            # 先记账再扣：energy.spend 内部会 persist，把 paid_key 一并落盘，
            # 断线重连（resume_state）加载后不会再扣。
            conn.state["dungeon_ap_paid_key"] = fkey
            import energy as E
            E.spend(conn, 1, ap)
            import game_server as GS
            GS.log("> [探索] 楼层已建好（18），进本扣 AP %s（%s）"
                   % (ap, fkey))
        conn.state.pop("dungeon_ap_pending", None)
        return ap > 0
    except Exception:
        return False


def clear_entry_ap(conn):
    """离本/通关/撤退：作废本局的待扣/已扣标记（下一局重新扣）。

    只清内存；若这次确实扣过（paid_key 存在），顺手落盘一次，
    防止进程重启后旧 paid_key 把下一局的扣费吞掉。
    """
    had = bool(conn.state.pop("dungeon_ap_paid_key", None))
    conn.state.pop("dungeon_ap_pending", None)
    if had:
        try:
            import quests as _Q
            _Q.persist(conn)
        except Exception:
            pass


def strip_chest_keys(conn):
    """离开探索地时回收「古ぼけた鍵」（item 112 注释实锤：探索地から離れる
    時、回収される）。所有退本路径（退本/通关/撤退）都调；没键时 no-op。"""
    try:
        import items as _ITX
        n = _ITX.remove(conn, CHEST_KEY_IID, None)
        if n:
            import game_server as _GSX
            _GSX.log("> [探索] 回收古ぼけた鍵 x%d（离本）" % n)
    except Exception:
        pass


def push_exit(conn):
    conn.push(R.C_DUNGEON, sint32=[[C_EXIT], []], strings=[[]])
    conn.state.pop("dungeon_instance", None)
    conn.state.pop("dungeon_floor_idx", None)
    conn.state.pop("dungeon_floor_key", None)
    conn.state.pop("dungeon_floor_name", None)
    conn.state.pop("dungeon_floor_names", None)   # 探索地多层抽签（③⁶⁰）
    conn.state.pop("dungeon_mob_uid", None)
    conn.state.pop("dungeon_mob_floor", None)  # 开战时所在层（done 分桶用）
    conn.state.pop("dungeon_mob_done", None)   # ③⁷⁹j 防重复战斗账
    conn.state.pop("dungeon_cp", None)         # 探索地 CP 继承账（离本作废）
    conn.state.pop("simple_battle", None)      # 简易战斗资格旗标随离本作废
    # 一次性交互记账（采掘/破坏箱）随本次访问结束清空——重进 = 节点重刷
    conn.state.pop(USED_INTERACTS, None)
    # 已击破怪账同理（2026-11-01 用户第 8 条）：now persisted for评分恢复，
    # 离本必须清掉，否则下次同 section 抽到同名楼层会出现"少怪"。
    conn.state.pop("dead_mobs", None)
    conn.state.pop("dyn_chest", None)        # 米拉宝箱账（晚⑨：离本重进重刷）
    # 断线续玩快照随离本作废
    conn.state.pop("in_dungeon", None)
    conn.state.pop("resume_state", None)
    clear_entry_ap(conn)                    # 本局 AP 记账作废（下一局重扣）
    strip_chest_keys(conn)


def push_gm_next(conn):
    """GM 命令 `dgn next` -> PlayerDungeon.CheckGoToNextFloor()。

配合 push_next_floor(257)（先把 NewSectionFloorInfo 填上）就能
不摸关底球直接切下一层——调试/试玩用。
"""
    conn.push(R.C_GM,
              uint32=[[1]],
              strings=[["dgn"], ["next"], []])


def push_gm_enter(conn, instance_id=None, section_id=None):
    """用**服务器 GM 命令**让客户端自己调 EnterGame。

这是无人值守进副本的唯一干净办法。原因：

    PlayerDungeon.EnterGame() 里第一件事就是
        AddListener(2, OnEnterDungeonGame)
    然后才 SendRpcRequest(0, ...)。服务端凭空推 REPLY_ENTER_DUNGEON 时
    这个监听根本没注册，事件 2 派发出去没人接，画面不动。
    所以必须先让客户端自己走到 EnterGame。

而 Game.Dungeon.DungeonGlobalComponent.OnRecvGmCmd 正好留了口子：

    cmd == "dgn" && Inputs[0] == "enter"
        -> EnterGame(int.Parse(Inputs[1]), int.Parse(Inputs[2]))

报文形状（TitanStack/PlayerGmClientCmdRT，注意是**三个** string 桶）：
    pop_string(r, 0)        -> cmd
    pop_uint32(r, 0)        -> ret（非 0 = 成功）
    pop_string_array(r, 1)  -> inputs
    pop_string_array(r, 2)  -> outputs
"""
    inst = instance_id if instance_id is not None else DEFAULT_INSTANCE
    sec = section_id if section_id is not None else DEFAULT_FLOOR["section"]
    conn.push(R.C_GM,
              uint32=[[1]],                              # ret != 0 -> Success
              strings=[["dgn"], ["enter", str(inst), str(sec)], []])
    conn.state["dungeon_instance"] = inst
    # ★ 2026-10-30：GM 直进要绕过 S_ENTER 的解锁/AP 校验（服务器自己发起，
    #   不是客户端请求；只对紧接着的那一次 S_ENTER 生效）。
    conn.state["gm_enter_bypass"] = 1


# ---- 副本内部：交互 ----
S_INTERACT = 2
S_SIMPLE_BATTLE = 19
S_TICK = 17

C_SIMPLE_BATTLE = 275       # REPLY_SIMPLE_BATTLE
C_PLAYER_TRANSPORT = 534    # REPLY_PLAYER_TRANSPORT: [目标uid, 来源uid]

# 客户端发来的简易战斗子指令（DungeonSimpleBattleCmd）

SB_PLAYER_ATTACK = 1
SB_ENEMY_ATTACK = 2
SB_CONTINUE = 3
SB_RETREAT = 4
SB_LEAVE = 5
SB_TURN = 6

# 服务端回的简易战斗子指令（DungeonSimpleBattleReplyCmd）

SBR_INIT = 257
SBR_UPDATE_PLAYER = 258
SBR_UPDATE_MOB = 259
SBR_CONTINUE = 260
SBR_BATTLE_END = 261
SBR_PLAYER_CTRL = 262
SBR_RETREAT_FAIL = 263
SBR_PLAYER_DEAD = 264

# SimpleBattleResultType
SB_RESULT_NONE = 0
SB_RESULT_WIN = 1
SB_RESULT_LOSE = 2
SB_RESULT_RETREAT = 3

# 交互类型（Game.Dungeon.Common.InteractiveKind）

KIND_MOB = 1
KIND_QUEST = 2
KIND_SALVAGE = 3         # 岩石/宝箱：采掘（515 回结果）
KIND_PRESSURE = 4
KIND_GATE = 5
KIND_SWITCH = 6
KIND_ENTRANCE = 7        # 关底那个交互球：通往下一层 / 结束副本
KIND_TRIGGER = 10        # 触发区（走进就触发 TriggerId，原版由服务器执行）
KIND_BREAKBOX = 12       # 破坏箱（278 回结果）
KIND_ANCHOR = 13         # DynamicAnchor：动态物件落点（服务器 "6" 字段刷东西用）

# ---------------------------------------------------------------------------
# 宝箱/箱子掉落体系（2026-10-13 晚⑧，用户"打开宝箱什么都没有/箱子里只产出
# 对应副本的耀晶片/应该要有米拉"）
# ---------------------------------------------------------------------------
# ① 七曜回廊（family 32009-32022）地图里**静态放置**的采掘点 = 可破坏水晶
#    （③⁷⁷e 2026-10-16：用户"修复成可破坏物水晶"——原 skin obj005_01 是宝箱
#    模型，经 tools/shopfix/build_sepith_crystal.py 换皮为各元素主题的
#    `<elem>_01_deco` 水晶（客户端渲染 = SalvageSpawner 取
#    salvage_group._skin，优先于楼层 ModelName，反编译 L173684）。salvage_group
#    22009-22022：_stringId 640001、只被七曜家族引用）。
#    design 表里没有它们的 giftbox/itemdrop 行 —— 原版按地段发**单一元素耀晶片**
#    （用户口径 + 家族/序号同构：22009/10→地、22011/12→水 … 22021/22→幻）。
#    元素编号 = CurrencyType（反编译 322568）：32=地 33=水 34=火 35=風
#    36=時 37=空 38=幻。数量 = **100~200 随机**（用户 2026-10-16 口径）。
SEPITH_OF_SALVAGE = {22009: 32, 22010: 32, 22011: 33, 22012: 33,
                     22013: 34, 22014: 34, 22015: 35, 22016: 35,
                     22017: 36, 22018: 36, 22019: 37, 22020: 37,
                     22021: 38, 22022: 38}
# ③⁷⁷j：七曜水晶改「可破坏」（用户："水晶的逻辑不是采集，而是可破坏"）——
# 客户端 floor 已改 kind12 破坏箱（BreakBoxId=5087，dgn_break_box 5087-5092
# = obj030_01 蓝水晶；渲染 BreakBoxSpawner 取该行 Skin）。走 278 协议。
# 掉落 = 单元素耀晶片档位行（giftbox：元素基 10000+100*元素序；档位号
# 100→+2 150→+3 200→+4 250→+5 300→+6 350→+7 400→+8）——**发放量=档位行
# 的值**（客户端飘字读同表 → 显示与到账一致）。平日 {100,150,200}；
# 日版本进本（instance 124-130）=2× {200,300,400}。
SEPITH_CRYSTAL_BOX = 5087
SEPITH_GIFT_BASE = {32: 10000, 33: 10100, 34: 10200, 35: 10300,
                    36: 10400, 37: 10500, 38: 10600}
SEPITH_GIFT_SUFFIX = {100: 2, 150: 3, 200: 4, 250: 5, 300: 6, 350: 7, 400: 8}
SEPITH_AMTS_NORMAL = (100, 150, 200)
SEPITH_AMTS_DAY = (200, 300, 400)
# ② 计略の森里两枚查无掉落行的采掘点：就近映射到同族 id
#    （60004「伐採（植物）」→ 60001；70004「キューブ（地）」→ 70001）。
SALVAGE_FALLBACK = {60004: 60001, 70004: 70001}
# ③ 破坏箱兜底：b5018/b5024/…/b7097（街道/剧情层）在 giftbox/itemdrop 里没有行，
#    原版内容在服务端。用标准耀晶片包 5005 当兜底（有日志，别静默发错）。
BREAKBOX_FALLBACK_GID = 5005
# ④ ミラの宝物庫（section 3201-3204）+ みっしぃ☆パラダイス（3601-3604）= 二层跑法。
#    2026-10-14 晚⑪ 用户实锤（"宝物库有第二层，[ケツアルコアトル]是第一层出现，
#    [ドン・スードルード]是BOSS领主层出现，看清楚表格写的"）+ wiki 逐条核对：
#      * dgn_section_info：3201=宝物庫・中級(pow3900)/3202=上級(12870)/
#        3203=究極(25870)/3204=初級(1300)（_secNameId 文本实读）。
#      * wiki 怪表（用户截图）：初級・中級 = セピスデーモン(道中)+キングスカイバット(BOSS)；
#        上級 = ケツアルコアトル(道中)+ドン・スードルード(BOSS)。
#      * 家族文件内容实读：32001=池(含セピスデーモン role 100126 em009_01)、
#        32002=单文件 BOSS(キングスカイバット系 role 107504 nm001_08)；
#        32003=池(含ケツアルコアトル em008_03 role 100409)、
#        32004=单文件 BOSS(スードルード系 role 100252 nm025_05 = ドン・スードルード)。
#      → 初/中 = [pick(32001 五图池) → 32002_00000]；上/究 = [pick(32003 池) →
#        32004_00000]。みっしぃ 镜像（{3604,3601}→[36001池→36002_00000]、
#        {3602,3603}→[36003池→36004_00000]，BOSS=oc000_50 Lv98 みっしぃ）。
#      * 宝箱：_salGroupStr 池 32001→22001 / 32003→22003（salvage_group 640001
#        「宝箱」，skin obj005_01）→ 服务器刷进 DynamicAnchor（kind13，静态无箱体）。
#      * 钥匙 = item 112「古ぼけた鍵」（"探索地用鍵アイテム——离本回收"）：进本发
#        3 把 + 道中怪掉落（itemdrop 112×1~5）；**无键不能开箱**（用户 2026-10-14：
#        "宝箱没有钥匙也能开启，这不对"——原「有则扣、没键放行」的折中已废）。
#      * 箱额（wiki 表）：上級 32,000/48,000/64,000/80,000；究極 48,000/72,000/
#        96,000/120,000 四档；初/中 无数据 → 3,500~8,500 浮动（沿用旧口径）。
MIRA_SECTIONS = {3201, 3202, 3203, 3204}
TWO_FLOOR_RUNS = {           # section -> (池 section, BOSS 层文件)
    3204: (3201, "32002_00000"),      # 宝物庫・初級
    3201: (3201, "32002_00000"),      # 宝物庫・中級
    3202: (3203, "32004_00000"),      # 宝物庫・上級
    3203: (3203, "32004_00000"),      # 宝物庫・究極
    3604: (3601, "36002_00000"),      # みっしぃ・初級
    3601: (3601, "36002_00000"),      # みっしぃ・中級
    3602: (3603, "36004_00000"),      # みっしぃ・上級
    3603: (3603, "36004_00000"),      # みっしぃ・究極
}
# ⑤ 七曜セピス回廊（section 2001-2028）= **与ミラ同构的二层跑法**：[5 图池随机
#    抽 1 → BOSS 单间层]（用户 2026-10-16 口径："这个副本只有1层普通层+1层
#    BOSS层"——原实现按家族扫描拆成两普通层对，与此不符，故新增本表取代）。
#    家族实读：池 = 32009/32011/…/32021（各 5 张布局图：每图 20 个水晶采掘点
#    salvage 22009/22010(地)…22021/22022(幻) + 1 道中怪(3801) + 关底交互球）；
#    BOSS = 32010/32012/…/32022_00000（单间：mob_group 3802 + 退场门 launch
#    99999）。初級=2022+k（同ミラ：初/中 共用池），中/上/究=2001+3k/+1/+2。
#    ⚠️ section_floors.json 里 2001-2028 的旧两普通层对不再参与跑法（仅作
#    兜底；floors_of 优先走本表），生成链重跑不受影响。
SEPITH_RUNS = {}
for _k in range(7):
    _pf = 32009 + 2 * _k                  # 池家族：32009=地 … 32021=幻
    _boss = "%d_00000" % (_pf + 1)        # BOSS 单间：32010 … 32022
    for _off in (0, 1, 2):                # 中級 / 上級 / 究極
        SEPITH_RUNS[2001 + 3 * _k + _off] = (_pf, _boss)
    SEPITH_RUNS[2022 + _k] = (_pf, _boss)  # 初級

# ⑦ 計略の森（instance 110，section 8001-8008）——2026-10-31 用户实机：
#    "第二层不是BOSS层，还是普通层"。设计表 floor_generating 里这些 section
#    是**三行一组**：[普通层A(_length=5), 普通层B(_length=5), BOSS 单层
#    (_specific=1)]；quest_floor_map.json 里 BOSS 单层的 mobs 第二列是
#    `true`（80003/80006/80009_00000）。旧实现把 80001_00001..00005 当成
#    5 个连续普通层 → 第 2 层还是普通层、永远进不到 BOSS 层。
#    这里按组还原：[本 section 普通层池抽 1 变体 → 组内 BOSS 单层]；
#    8003/8006 自己是 BOSS 单层 section（只有 1 层）。
EVENT_FLOOR_RUNS = {
    # section: (普通层家族, BOSS 层家族)
    8001: ("80001", "80003"),
    8002: ("80002", "80003"),
    8003: (None, "80003"),
    8004: ("80004", "80006"),
    8005: ("80005", "80006"),
    8006: (None, "80006"),
    8007: ("80007", "80009"),
    8008: ("80008", "80009"),
}
# 每图刷箱数（用户 2026-10-15 口径："米拉究极难度副本宝箱数量应该要是20个"）：
# 究極（3203）= 20；其余难度沿用 15（暂无新数据）。样本=池图 kind13 锚点
# （32001 各图 23 个 / 32003 各图 25 个 → 20 可选满）。
DYN_CHEST_N = {3203: 20}
DYN_CHEST_N_DEF = 15
DYN_CHEST_SID = {3201: 22001, 3204: 22001,      # 池 32001 的 _salGroupStr
                 3202: 22003, 3203: 22003}      # 池 32003 的 _salGroupStr
DYN_CHEST_MIRA = {
    3204: (3500, 8500),                          # 初級（无数据，同中級）
    3201: (3500, 8500),                          # 中級「最低値3500」（旧口径）
    3202: (32000, 48000, 64000, 80000),          # 上級（wiki 四档）
    3203: (48000, 72000, 96000, 120000),         # 究極（wiki 四档）
}
CHEST_KEY_IID = 112          # 古ぼけた鍵（探索地专用；离本回收）
CHEST_KEY_ON_ENTER = 3       # ダンジョン開始時に3個

# ⑥ 普通探索地（一般探索）——2026-10-14 下午⑲（用户："主界面点探索地只会
#    出现上一次进过的探索地……应该是显示现在所在的地图（如克洛斯贝尔）可
#    进入的所有普通探索地"）。
#    机制（反编译 L359697）：进城镇场景时客户端主动发 GetList(城市行 dungeon_id)
#    （クロスベル市 = 12），选择面板展示**该 instance 的全部 section**；mock 以前
#    对这个请求只回"当前 section"一条 → 面板上只有上次进过的那个本。
#    原版数据：普通探索地 = dgn_section_info _dgnType=1 的 5001-5342（342 条 =
#    21 站点 × 中/上/究 × N stage）。站点→instance 按名字对应（11/12 =
#    クロスベル市ジオフロント A/B 区画、13 王都地下水路、14 リッター街道、
#    15 巨石の砦・南区画、20 マインツ鉱山、25 東ボース街道）。
#    ⚠️ 2026-10-15（③⁵⁹）**全 21 站点收录**——修正此前"只有 5001-5069 有
#    楼层数据"的误判（重扫 webroot：f07-f20 的池 50<f>0<m>/BOSS 50<f>5<k>
#    家族全部实存，517xx/520xx 俱在；只有 65xxx 单层导出一族止于 65069）。
#    站点→instance 用**原版 prepare 触发器 200x 的 instance 实锤**（见
#    explore_sections.json + dgn_instance_info 名称对照）：
#    25 東ボース / 11·12 クロスベル市ジオフロント(A+B) / 15 巨石(南+西) /
#    13 王都東 / 14 リベール郊外(リッター) / 20 マインツ / 19 太陽 / 16 ミスト /
#    17 碧苔 / 24 溶岩 / 23 シギュン / 22 公都 / 18 レミフェリア /
#    21 クロスベル郊外(廃棄アパート) / 26 忘却 / 27 星見の塔 / 28 月 / 29 翡翠 /
#    30 紺碧。
#    跑法 = [程序生成池图（5 变体随机抽 1）→ BOSS 单间层]（wiki+haru33 实证，
#    同宝物庫的二层链模型；见 build_explore_runs.py 头部考证）。
EXPLORE_INSTANCE_SITES = {
    25: [(5001, 5006)],                 # 東ボース街道（f0）
    11: [(5007, 5012), (5031, 5042)],   # クロスベル市ジオフロント A/B（f1,f4）
    12: [(5007, 5012), (5031, 5042)],   # 同上（クロスベル自治州/市 両方）
    15: [(5013, 5021), (5136, 5153)],   # 巨石の砦 南+西（f2,f11）
    13: [(5022, 5030)],                 # 王都地下水路・東区画（f3）
    14: [(5043, 5054)],                 # リベール郊外＝リッター街道（f5）
    20: [(5055, 5069)],                 # マインツ鉱山（f6）
    19: [(5070, 5084)],                 # 太陽の砦（f7）
    16: [(5085, 5099)],                 # ミストヴァルト（f8）
    17: [(5100, 5117)],                 # 碧苔遺跡（f9）
    24: [(5118, 5135)],                 # 溶岩遺跡（f10）
    23: [(5154, 5174)],                 # シギュンの森（f12）
    22: [(5175, 5195)],                 # 公都地下水道（f13）
    18: [(5196, 5216)],                 # レミフェリアロッジ（f14）
    21: [(5217, 5237)],                 # 廃棄アパート（f15；21=クロスベル郊外）
    26: [(5238, 5258)],                 # 忘却の地下遺跡（f16）
    27: [(5259, 5279)],                 # 星見の塔（f17；③⁵⁹ 解禁可玩）
    28: [(5280, 5300)],                 # 月の僧院（f18）
    29: [(5301, 5321)],                 # 翡翠の塔（f19）
    30: [(5322, 5342)],                 # 紺碧の塔（f20）
}

# 剧情任务专用 section（2026-10-20 ③⁹⁴）：
#   section 1010 = dgn_section_info「公都地下水道」（_secNameId 600012，与
#   instance 22 同名；无难度后缀的故事入口行）。quest 857「公都地下水道の
#   ネズミ退治」的步3-5 在故事层 65068_00000（quest_floor_map / 层内压力板
#   185728/185730 实锤），原版从公都的探索地列表进入这个 section。服务器在
#   GetList(22) 里按任务进度追加它（_story_sections_for_list），进入后由
#   floors_of 映射到 65068_00000；S_REPLY_GAME_START 时
#   quests.on_floor_ready_857 驱动 12724/12725 剧情链。
STORY_SECTION_FLOORS = {1010: ["65068_00000"]}


def _story_sections_for_list(conn, inst):
    """探索地列表里要额外显示的剧情 section（按任务进度）。

    857 步3/4（或步3完后的 between）→ 公都（instance 22）列表顶部出现
    section 1010「公都地下水道」。其它城市/阶段返回 []，列表保持原样。"""
    if int(inst or 0) != 22:
        return []
    q = (conn.state.get("quests") or {}).get("857") or {}
    if int(q.get("status") or 0) != 3:
        return []
    pend = int(q.get("pending_step") or 0)
    comp = int(q.get("completed_step") or 0)
    # between 的 comp=4 也要显示：12725 若被"已播"残留跳过（实机 20:42），
    # 玩家需要重进副本补看这一段（on_floor_ready_857 的 between-4 分支）。
    if pend in (3, 4) or (pend == 0 and comp in (3, 4)):
        return [1010]
    return []


_EXPLORE_RUNS = None


def _explore_runs():
    """explore_runs.json：{section: {pool: [5 变体], boss: 单文件, name, site}}。"""
    global _EXPLORE_RUNS
    if _EXPLORE_RUNS is None:
        import json as _json6
        p6 = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "explore_runs.json")
        try:
            with open(p6, encoding="utf-8") as f6:
                _EXPLORE_RUNS = _json6.load(f6)
        except (OSError, ValueError):
            _EXPLORE_RUNS = {}
    return _EXPLORE_RUNS


def explore_sections(instance_id):
    """该 instance（城市行 dungeon_id）的普通探索地 section 列表（升序）。
    无登记返回 []。"""
    spans = EXPLORE_INSTANCE_SITES.get(int(instance_id or 0))
    if not spans:
        return []
    secs = []
    for a, b in spans:
        secs.extend(range(a, b + 1))
    return secs
# ⑤ 副本战斗场景（SectionFloorInfo "4" = BattleGroup → PlayerBattle.BattleSceneID）：
#    原版由服务器按副本给（客户端数据里没有映射表）。
#    2026-10-14 下午⑯：晚⑮ 试过的 b28（id45）/b29（id44）用户均否（"29也不对，
#    战斗背景搜不到和非战斗时副本背景一致的吗"）——改用**全战场调色板直方图
#    对用户实机截图（探検結果背景=副本实景）**量化比对：b19 以 0.286 显著居首
#    （次名 0.330，b28=0.607/b29=0.485 垫底），且 b19=橄榄棕古石砖+暗橄榄平地，
#    与宝物庫 anci 族实景（橄榄棕+青玻璃+苔）同调。表 id 29 = ground
#    scene_b19/scene_b19（bb_scene_b19）。换号入口=这个表（证据链见 README §③⁴⁶）。
DUNGEON_BATTLE_SCENE = {3201: 29, 3202: 29, 3203: 29, 3204: 29}

# ⑮⁴（2026-10-15）战斗场景"热切换"覆盖表：servers\bscene_override.json
#    格式 {"<section>": <battle_sceneId>} —— 按 section 覆盖上面那张常量表。
#    * 每次取值按文件 mtime 重读 → **改文件即时生效，不用重启服务器**；
#    * 用途：原版值已失、只能实机比对的副本（普通探索地战斗背景）。
#      我先放候选值，用户进本打一场看背景；不对就改这个 json 再打一场。
#    * 東ボース街道（5001-5006）= 41 = bb_scene_b21 ——**用户实机确认✓**
#      （2026-10-15："背景对了"；先试 17=b07 被换，用户指定 b21 后用成）。
#      原版 section→场景值随原服数据消失，只能这样实机比对。
_BSCENE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "bscene_override.json")
_BSCENE_CACHE = {"mtime": None, "map": {}}


def battle_scene_for(section, conn=None):
    """该 section 的副本战斗场景 id；覆盖表 > 常量表；都没有 → None。

    2026-10-27 用户第 6 条：**七曜セピス探索地**的战斗背景改为元素固定
    （不再是按日期每天变化）：風=b11 / 地=b08 / 水=b09 / 火=b10 /
    時=b12 / 空=b13 / 幻=b14（见 event_dungeon.SEPITH_BATTLE_SCENES，
    值为 battle_scene 表行 id）。
    **只改セピス七个副本**（instance 101-107 常時 + 124-130 日版本），
    其他活动副本（宝物庫/みっしぃ/計略の森/期间限定…）与普通探索地保持
    原背景（bscene_override / 常量表）。
    conn 不给时保持旧行为（离线自测方便）。
    """
    try:
        sec = int(section or 0)
    except (TypeError, ValueError):
        sec = 0
    if conn is not None:
        try:
            import event_dungeon as _ED
            if _ED.is_sepith_section(
                    conn.state.get("dungeon_instance"), sec):
                _scene = _ED.sepith_battle_scene(
                    conn.state.get("dungeon_instance"))
                if _scene is not None:
                    return int(_scene)
        except Exception:
            pass
    try:
        # ③⁷⁷l：缓存 key= (mtime_ns, size)——单用 float mtime 在粗粒度
        # 文件系统（CI 容器）里"同一 tick 内两次写入"检测不到（PR #12 的
        # _test_bscene 在 GH Actions 上挂、本机过的根因）。size 兜底。
        _st = os.stat(_BSCENE_FILE)
        mtime = (_st.st_mtime_ns, _st.st_size)
    except OSError:
        mtime = None
    if mtime != _BSCENE_CACHE["mtime"]:
        m = {}
        if mtime is not None:
            try:
                import json
                with open(_BSCENE_FILE, encoding="utf-8") as f:
                    for k, v in json.load(f).items():
                        try:
                            m[int(k)] = int(v)
                        except (TypeError, ValueError):
                            pass          # "_note" 之类的注释键直接跳过
            except Exception:
                m = {}
        _BSCENE_CACHE["mtime"] = mtime
        _BSCENE_CACHE["map"] = m
    if sec in _BSCENE_CACHE["map"]:
        return _BSCENE_CACHE["map"][sec]
    return DUNGEON_BATTLE_SCENE.get(sec)

# ⑤b 限定みっしぃグッズ（用户 10-14 报"BOSS掉落没有掉可以卖钱的咪西"）：
#   出处 = **关底 BOSS 的直接掉落**（用户实锤"咪西是关底BOSS直接掉落的"）——
#   设计表并行编号 scheme：mob_group X ↔ itemdrop X（同名行）。宝物庫 BOSS
#   组 3207（初/中）/3214（上/究）→ itemdrop 3207/3214 = ブローチ108/
#   フォトフレーム109/マグカップ110 各×2【全槽发放】。实装在 rewards.
#   battle_reward（boss 组掉落）；**不走 259 抽卡/クリア報酬直发**（下午⑯ 的
#   翻牌方案已被用户否决："这个翻牌不是设计在这个副本的"——已还原）。

# 简易战斗里怪的默认血量 / 等级。客户端只用它们显示血条。

MOB_LIFE = 100
MOB_LV = 1

# 打完一场自动判胜的延迟（秒）。试玩时没人点攻击键，所以服务器自己收尾。

AUTO_WIN_DELAY = 4.0


def push_interact(conn, uid, kind, is_lock=0, enable=1):
    """REPLY_INTERACT：把这次交互的结果回给客户端。

四个数就是 InteractiveArgument 的构造参数 [uid, kind, isLock, enable]
（Game.Dungeon.Interactive.InteractiveArgument）。

对 Mob 来说 isLock=0 会走到
    DungeonComposition.HandleInteractiveArgument -> RoleCtrl.AddBattle(unit)
也就是把这怪排进战斗队列，之后的回合机（RMAttack）就会开打。

服务器**不需要知道地图上有哪些怪** —— uid/kind 都是客户端报上来的，
原样回显即可。
"""
    conn.push(R.C_DUNGEON, sint32=[[C_INTERACT], [uid, kind, is_lock, enable]],
              strings=[[]])


def warp_target(floor, uid):
    """该楼层这块交互物的传送目的地 uid（不是传送板 -> 0）。"""
    try:
        return int((FLOOR_WARPS.get(floor) or {}).get(str(uid)) or 0)
    except (TypeError, ValueError):
        return 0


def push_player_transport(conn, source_uid, target_uid):
    """REPLY_PLAYER_TRANSPORT(534)：把玩家传送到目标交互物所在格。

    客户端 ReplyPlayerTransport：intargs[0]=targetUid / intargs[1]=sourceUid，
    随后 PCSetUnitPosition 播传送门特效；RMPostInteractiveTrigger 再把来源板
    复位（PressureSwitchTurnOff）。来源/目标都是地图上的 kind=4 板。
    """
    conn.push(R.C_DUNGEON,
              sint32=[[C_PLAYER_TRANSPORT],
                      [int(target_uid), int(source_uid)]],
              strings=[[]])


def push_next_floor(conn, floor, instance_id=None, by_interact=1):
    """REPLY_GO_TO_NEXT(257)：把"下一层"的 SectionFloorInfo 塞给客户端。

客户端 GoToNextFloorHandler 只做一件事 —— 把它存进 NewSectionFloorInfo。
真正切场景的是关底交互球那套：EntranceSpawner 的 PCInteractiveUpdate 在
演出结束后调 PlayerDungeon.CheckGoToNextFloor()：

    if (NewSectionFloorInfo != Empty)
        SwitchScene("dungeon_between")   -> ChangeStageInfo() -> 重载 dungeon 场景

所以顺序必须是：**玩家先摸球（客户端发 interact），服务器再回 257**。
凭空推 257 只会让 CheckGoToNextFloor 在没有交互发生时不被调用。

intargs = [byInteract, instanceId]
    byInteract -> NewSectionFloorInfo.InvokeByInteract（1 = 玩家摸球触发）
strargs[0]   = SectionFloorInfo JSON
"""
    inst = instance_id
    if inst is None:
        inst = conn.state.get("dungeon_instance", DEFAULT_INSTANCE)
    conn.push(R.C_DUNGEON, sint32=[[C_GO_TO_NEXT], [by_interact, inst]],
              strings=[[floor_payload(floor, conn)]])


# ---------------------------------------------------------------------------
# ⑮⁸（2026-10-15）探索地评价（S/A/B/C/D）——原版服务器侧算法考证
# ---------------------------------------------------------------------------
# 玩家实机考据（雛鳥ブログ 2019-01-17「一般探索地」+ 反编译 DungeonRank）：
#   * 条件三条：①敵・宝箱・素材はなるべく撃破・取る（達成率8割前後がSとA的阈值）
#               ②戦闘不能者を出さない（一度でも出すと S 不可）
#               ③ボス戦を数ターンで終わらせる
#   * 客户端 DungeonRank：S=Prio100 / A=30 / B=20 / C=10 / D=1（D=撤退）。
#   * 初回 S 評価 → BC（30～130BC 程度）；S 取得済みが遠征/扫讨的门槛。
# 本 mock 的度量：
#   达成率 = (击破怪数 + 采掘/宝箱使用数) / (可达总量)，同源于
#            dead_mobs / used_interacts 记账。总量为 0 → 视作 1.0。
#            **可破坏物（KIND_BREAKBOX）不计**（2026-11-01 用户第 10 条）。
#   戦闘不能 = h_battle cmd115（血量上报）在副本内先发（下标 0-3）任意一人
#            hp ≤0 记的 dungeon_ko 标记（battle 开战清零、S_ENTER 新一局清）。
#   ボス早期 = Boss 战（最后一层的战斗）的 109 回合数 ≤ BOSS_TURN_LIMIT；
#            没有打过 Boss 战（0）也不满足。
#   KO / Boss 不合格 → 封顶 A（S 条件失败，其余按达成率）。
RANK_PRIO = {"S": 100, "A": 30, "B": 20, "C": 10, "D": 1}
BOSS_TURN_LIMIT = 15


def compute_rank(conn):
    """按达成率 / 战斗不能 / Boss 回合 算本次通关评价。返回 (rank, info)。"""
    try:
        idx = int(conn.state.get("dungeon_floor_idx") or 0)
        floors = floors_of(conn)
        dm = conn.state.get("dead_mobs") or {}
        used = conn.state.get(USED_INTERACTS) or {}
        mob_total = mob_got = 0
        node_total = node_used = 0
        for fl in floors[:idx + 1]:
            done_mobs = [str(x) for x in (dm.get(fl) or [])]
            done_nodes = [str(x) for x in (used.get(fl) or [])]
            for u, it in (FLOOR_INTERACTS.get(fl) or {}).items():
                k = int(it.get("kind") or 0)
                if k == KIND_MOB:
                    mob_total += 1
                    if u in done_mobs:
                        mob_got += 1
                elif k == KIND_SALVAGE:
                    # 2026-11-01（用户第 10 条）：**可破坏物不计入评价**——
                    # 破坏箱（水晶等）打不打不影响达成率，只有采掘/宝箱
                    # （KIND_SALVAGE）算节点。
                    node_total += 1
                    if u in done_nodes:
                        node_used += 1
        total = mob_total + node_total
        rate = (mob_got + node_used) / float(total) if total else 1.0
        ko = bool(conn.state.get("dungeon_ko"))
        turns = int(conn.state.get("dungeon_boss_turns") or 0)
        boss_ok = 0 < turns <= BOSS_TURN_LIMIT
        if rate >= 0.8:
            rank = "S"
        elif rate >= 0.6:
            rank = "A"
        elif rate >= 0.4:
            rank = "B"
        else:
            rank = "C"
        if rank == "S" and (ko or not boss_ok):
            rank = "A"
        info = {"rate": rate, "mob": [mob_got, mob_total],
                "node": [node_used, node_total], "ko": ko,
                "boss_turns": turns, "boss_ok": boss_ok}
    except Exception:
        rank, info = "A", {}
    conn.state["last_rank_info"] = info
    return rank, info


def rank_of(conn, sec):
    """section 的"历史最佳评价"（列表/扫讨用）。

    旧档已通关但无评价记录 → "S"（grandfather：这些 section 的首次通关发生在
    评价系统实装前，当时的列表已按旧行为显示过 S）。未通关 → ""。
    """
    try:
        sec = int(sec)
    except (TypeError, ValueError):
        return ""
    r = (conn.state.get("dgn_ranks") or {}).get(str(sec))
    if r:
        return str(r)
    try:
        cl = [int(s) for s in (conn.state.get("dgn_cleared") or [])]
    except (TypeError, ValueError):
        cl = []
    return "S" if sec in cl else ""


def _rank_prio(r):
    return RANK_PRIO.get(str(r or ""), 0)


def record_rank(conn, sec, rank):
    """把本次评价记进 dgn_ranks（只升不降）+ 初回 S 評価 BC。

    与 rank_of 的 grandfather 协同：已通关无档的 section（cur="S"）不再补发
    BC；本次更差（A/B/C < cur）也不落档（保持历史最佳）。
    初回 S BC 语义（③⁵⁹ 2026-10-15 修正）：**每个（站点, 难度档）只发一次**
    （sWIKI 一覧表 = 中級/上級/究極 三列），数额按站点时代：早期 30/60/90、
    中期 37/75/112、后期 45/90/135（explore_unlock.json first_s_bc 实锤；
    旧实现按 _secType 拍 30/80/130 且每 section 发一次——皆错，已换）。
    非探索地 section（米拉宝物庫等）沿用旧估价 {2:80, 3:130}.get(_, 30)。
    """
    try:
        sec = int(sec)
    except (TypeError, ValueError):
        return
    cur = rank_of(conn, sec)
    if _rank_prio(rank) < _rank_prio(cur):
        return
    ranks = conn.state.setdefault("dgn_ranks", {})
    first_s = (str(rank) == "S" and cur != "S")
    ranks[str(sec)] = rank
    if first_s:
        import explore_unlock as _EU
        site = _EU.site_of(sec)
        tier = 1
        if site is not None:
            try:
                import design as _D
                tier = int((_D.section(sec) or {}).get("_secType") or 1)
            except Exception:
                tier = 1
            key = "site%s:tier%s" % (site, tier)
        else:
            key = "sec:%s" % sec
        got = conn.state.setdefault("dgn_first_s", [])
        if key in got:
            return                       # 本（站点,难度档）的初回 S BC 已发过
        got.append(key)
        bc = _EU.first_s_bc(sec) if site is not None else None
        if bc is None:
            bc = 30
            try:
                import design as _D2
                st = int((_D2.section(sec) or {}).get("_secType") or 1)
                bc = {2: 80, 3: 130}.get(st, 30)
            except Exception:
                pass
        try:
            import currency as _C
            _C.grant(conn, 1, bc)
            import game_server as _GS
            _GS.log("> [评价] 初回 S 評価 section %s（site%s/tier%s）-> BC +%d"
                    % (sec, site, tier, bc))
        except Exception:
            pass


def result_payload(conn):
    """结算面板（panel_dungeon_complete）的数据三件套：rank / ResultData / gift。

    2026-10-11 用户报"BOSS 层摸球没有评价界面"——此前一律用 Complete(4)
    直回城（客户端 BeginResult 对 Complete 直接 ExitGame，从不弹面板）。
    Success(1) 才会播胜利动作 + 开面板。面板 UIDungeonCompleteContents.
    InitRecord 硬解引用 _rewardHolder.Data（result_json 空串 → null → NRE
    面板卡死），且 CreateCurrencyList 对 ResultData.Currencies 直接
    new SortedDictionary(...) —— **"91"/"92"/"93" 必须给空 dict**；
    "50"/"51" 等记录行允许缺键（null → 该行隐藏），有值更完整。
    评价（rank）：⑮⁸ 起按 compute_rank 的真实规则算（达成率/战斗不能/Boss
    回合；此前恒 "S"）。客户端只认 "S A B C D" 五个字母，其它值会 Log.Error。
    """
    import json as _j
    idx = int(conn.state.get("dungeon_floor_idx") or 0)
    floors = floors_of(conn)
    dm = conn.state.get("dead_mobs") or {}
    mob_total = mob_got = 0
    for fl in floors[:idx + 1]:
        mobs = [u for u, it in (FLOOR_INTERACTS.get(fl) or {}).items()
                if int(it.get("kind") or 0) == KIND_MOB]
        mob_total += len(mobs)
        mob_got += len(dm.get(fl) or [])
    used = conn.state.get(USED_INTERACTS) or {}
    salv = 0
    for _fl, lst in used.items():
        for u in (lst or []):
            it = (FLOOR_INTERACTS.get(_fl) or {}).get(str(u)) or {}
            if int(it.get("kind") or 0) == KIND_SALVAGE:
                salv += 1
    # お宝発見的总数：截至当前层（结果行必须显示 已发现/总数——旧实现
    # 发 [已发现, 已发现] → 永远 1/1，用户实机"明明只找到 1 个却显示 1/1"）。
    salv_total = 0
    for fl in floors[:idx + 1]:
        for _u, it in (FLOOR_INTERACTS.get(fl) or {}).items():
            if int(it.get("kind") or 0) == KIND_SALVAGE:
                salv_total += 1
    rank, _info = compute_rank(conn)
    _ko = bool((_info or {}).get("ko"))
    _boss_ok = bool((_info or {}).get("boss_ok"))
    _cont = bool(conn.state.get("dungeon_continue"))
    data = {
        "50": [mob_total, mob_got],
        "51": [salv_total, salv],
        # 53=Boss（制限時間）/54=Continue/55=Perfect（无伤）：
        # SetRecordPartInt/Text 渲染（[need, actual]；Perfect/Continue
        # 达成 → "クリア！"，否则失败）。2026-10-17：不再恒达成——
        # 战斗不能/续关/未速杀 Boss 如实显示，和评价一致。
        "53": [1, 1 if _boss_ok else 0],
        "54": [1, 0 if _cont else 1],
        "55": [1, 0 if _ko else 1],
        # "60" = ItemLost（撤退惩罚面板 UICompletePenalty.InitPenalty 直接
        # 读 ResultHolder.Data.ItemLost.Count —— 缺键 null 会 NRE，必须给）。
        "60": [],
        "91": {}, "92": {}, "93": {},
    }
    # 91/92/93 = 获得物列表（Currencies/Items/Roles）——本次副本里入账的
    # 战利品（items._acc_loot 记账；用户报"报告上没有获得战利品"）。
    loot = conn.state.get("dungeon_loot") or {}
    for key, slot in (("currency", "91"), ("item", "92"), ("role", "93")):
        m = loot.get(key) or {}
        data[slot] = {str(i): int(a) for i, a in m.items() if int(a)}
    return rank, _j.dumps(data, ensure_ascii=False, separators=(",", ":")), ""


_DGN_RESULT_BONUS = None


def _dgn_result_bonus():
    """dgn_result_bonus.json（build_dgn_result_bonus.py 从客户端 design_2 导出）。

    {resultId: {"gift": "10901,10701,11001,11001", "giftCard": "BonusCard_Wind",
                "explore": "...", "rare": "...", "evt": "...", ...}}
    = 副本结算「クリアボーナス→翻牌」的原始数据（_giftString 条目 = giftbox id
    列表；卡面 = BonusCard_xxx）。米拉宝物庫（3201-3204）行为空 = 该副本没有
    翻牌奖励（用户此前"翻牌不是设计在这个副本的"实锤吻合）。
    """
    global _DGN_RESULT_BONUS
    if _DGN_RESULT_BONUS is None:
        import json as _j1
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "dgn_result_bonus.json")
        try:
            with open(p, encoding="utf-8") as f:
                _DGN_RESULT_BONUS = _j1.load(f)
        except (OSError, ValueError):
            _DGN_RESULT_BONUS = {}
    return _DGN_RESULT_BONUS


def explore_clear_bonus(section_id, day=False):
    """该 section 的「クリアボーナス」翻牌礼包（按 _resultId 查 dgn_result）。

    2026-10-15（用户："查下这类探索地在通关评价结束后是否有翻牌"）——数据实锤
    有：普通探索地 5001 类 gift="10901,10701,11001,11001"（裂晶片束）+ 卡面
    BonusCard_Wind 等；3201-3204（米拉）为空。259 resultPrizeType=1 时客户端
    UIDungeonComplete.InitLottery 走 _giftString/GiftCardName → 翻牌演出。

    返回 (prize_type, gift_json, res, result_id)：
      gift 非空且解析出内容 → (1, GiftBoxResultInfo json, {currency/items/roles},
                               result_id)；
      无 gift / 无行 → (0, "", None, result_id)。
    """
    import design as _D
    rid = 0
    try:
        srow = _D.section(int(section_id or 0)) or {}
        rid = int(srow.get("_resultId") or 0)
    except Exception:
        rid = 0
    if not rid:
        return 0, "", None, 0
    row = _dgn_result_bonus().get(str(rid)) or {}
    gift = (row.get("gift") or "").strip()
    if not gift:
        return 0, "", None, rid
    import rewards as _RW
    tot = {"currency": {}, "items": {}, "roles": {}}
    for part in gift.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            r = _RW.resolve_group(int(part))
        except Exception:
            r = None
        if r:
            _RW.merge_into(tot, r)
    # 2026-10-27 用户第 7 条：日版本（○セピスの日ドロップUP）的**资源获取
    # 必须是原来的 2 倍**。クリアボーナス礼包里的七曜耀晶片（32-38）同样
    # 翻倍（活动说明：常时 500～2,000 / 日版本 1,000～4,000）。
    if day:
        for _k in list(tot["currency"].keys()):
            try:
                if 32 <= int(_k) <= 38:
                    tot["currency"][_k] = int(tot["currency"][_k]) * 2
            except (TypeError, ValueError):
                continue
    if not (tot["currency"] or tot["items"] or tot["roles"]):
        return 0, "", None, rid
    # giftJson = strargs[2]（259）/ strargs[0]（281）的 GiftBoxResultInfo 形态：
    # 三键（"currency"/"item"/"role"）一个都不能少——客户端 InitGift 直接
    # GetEnumerator() 三个字典（缺键 null → NRE），同 salvage 515 的载荷。
    gift_json = _json({
        "currency": {str(k): v for k, v in tot["currency"].items()},
        "item": {str(k): v for k, v in tot["items"].items()},
        "role": {str(k): v for k, v in tot["roles"].items()},
    })
    return 1, gift_json, tot, rid


def cur_section(conn):
    """当前所在 section id（没进过本就回 LIST_SECTION）。

    ⚠️ 259 的 sectionId 必须能在 dgn_section_info 查到行：撤退惩罚面板
    UICompletePenalty.InitPenalty 直接读 `row.WithdrawRate`（反编译实锤），
    行缺失 = NRE。所以要报**玩家实际所在**的 section，而不是列表占位。
    """
    try:
        return int(conn.state.get("dungeon_section") or LIST_SECTION)
    except Exception:
        return LIST_SECTION


def _gem_summary(conn):
    """本局获得耀晶片汇总 → (cashGetStatus, cashCount)。

    ③⁷⁷k（2026-10-16 用户："撤退时没有显示已获得的耀晶片数量"）：
    259 的 intargs[3]（cashGetStatus）→ 结算奖励卡 UICompleteReward.GemGetStatus
    （反编译 241495：0=灰石「未達成」/1=灰石「+N」/2=红石「獲得」/3=隐藏），
    intargs[8]（cashCount）→ labelGemReached 文本 "+N"。我们此前恒发 0/0 →
    奖励卡永远「未達成」（用户实报）。现在按本次副本战利品账
    （dungeon_loot.currency，currency.grant 记账）汇总 32-38（七曜耀晶片）：
    有 >0 → status=1（顯示 "+N"），否则 0。
    """
    try:
        loot = conn.state.get("dungeon_loot") or {}
        cur = loot.get("currency") or {}
        total = sum(int(v) for k, v in cur.items()
                    if 32 <= int(k) <= 38 and int(v) > 0)
    except Exception:
        total = 0
    return (1 if total > 0 else 0), total


def _bc_summary(conn):
    """本局获得 BC（CurrencyType 1）→ (cashGetStatus, cashCount)。

    2026-10-17（用户："这个加1311是什么，是不是我说耀晶片的你还没改掉"）：
    结算面板「クリアボーナス」右下角的小字是 **BC（CashCount）**，此前一直
    把 `_gem_summary` 的耀晶片总数塞进这个槽 → 显示成"+1311耀晶片"。
    通关（Success）用本局 BC 收入（战利品里的 BC + 初回 S 評価 BC）。
    撤退不再显示耀晶片（③⁷⁹j：用户看到 "+685" 宝石后要求去掉，直接 0/0）。
    """
    try:
        loot = conn.state.get("dungeon_loot") or {}
        cur = loot.get("currency") or {}
        total = sum(int(v) for k, v in cur.items()
                    if int(k) == 1 and int(v) > 0)
    except Exception:
        total = 0
    return (1 if total > 0 else 0), total


def push_reward(conn, game_type, result_id=20, section_id=None, rank="",
                result_json="", gift_json="", rank_gift_json="",
                airship_xp=0, bracer_xp=0, prize_type=0, prize_sid=0,
                cash_status=None, cash_count=None):
    """REPLY_REWARD(259) —— 副本的结算/收尾。

RewardHolder.SetData 无条件读 9 个 int + 4 个 string，**一个都不能少**：
    intargs  = [resultId, sectionId, gameType, cashGetStatus, resultPrizeType,
                resultPrizeSid, airshipXp, bracerXp, cashCount]
    strargs  = [rank, resultDataJson, giftBoxJson, rankGiftJson]
然后 Dispatch(4) -> DungeonComposition.ResultFlow -> BeginResult()：

resultPrizeType（客户端 UIDungeonComplete.InitLottery）：0=无翻牌；
1=gift 翻牌（_giftString/GiftCardName，礼包内容 = strargs[2] 的
GiftBoxResultInfo）；2/3=探索スキル；4=EvtLvBuffer。explore_clear_bonus
给 1（普通探索地的クリアボーナス），entry 里 giftBoxJson 与之一并传。

    GamePlayType.Complete(4)  -> 直接 ExitGame()（客户端自己发 5），回城
    Success(1)/Fail(2)/Retreat(3) -> 播演出 + 开 panel_dungeon_complete 结算界面

我们先用 Complete 走"打完就回城"这条最稳的路；结算界面要 ResultData
（"50"~"93" 一堆统计），以后要补再说。

⚠️ airshipXp = 结算面板「クリアボーナス → 分隊経験値」的**唯一数据源**
（UICompleteReward.Exp = RewardHolder.AirshipXp，反编译实锤）——不发就恒显示
0/未達成（2026-10-14 晚⑮ 用户"结算界面没有获得分队经验值"）。
"""
    sec = section_id if section_id is not None else LIST_SECTION
    if cash_status is None or cash_count is None:
        # 2026-10-17：通关 = BC 收入（结算面板「クリアボーナス」的小字是
        # BC，不是耀晶片）。
        # ③⁷⁹j（2026-10-17 用户截图："撤退的时候耀晶片还是显示在这里"）：
        # 撤退**不再**显示耀晶片总数（撤销 ③⁷⁷k 的做法）。0/0 →
        # GemGetStatus=0（灰石「未達成」）、CashCount=0（不出现 "+685"）。
        if int(game_type) == GAME_RETREAT:
            _cs, _cc = 0, 0
        else:
            _cs, _cc = _bc_summary(conn)
        if cash_status is None:
            cash_status = _cs
        if cash_count is None:
            cash_count = _cc
    conn.push(R.C_DUNGEON,
              sint32=[[C_REWARD], [result_id, sec, game_type,
                                   int(cash_status),
                                   int(prize_type), int(prize_sid),
                                   int(airship_xp), int(bracer_xp),
                                   int(cash_count)]],
              strings=[[rank, result_json, gift_json, rank_gift_json]])


def push_leave_pressure(conn, uid, kind, is_lock=0, enable=0):
    """REPLY_LEAVE_PRESSURE(273)：玩家离开压力板，让板子复位。

客户端 InteractCtrl.PressureSwitchTurnOff：走开的瞬间如果
`interact.Status`（= 服务器 258 里给的 enable）为真就发 cmd 9，
然后在事件 37 里等服务器回 273 -> UpdateInteractiveState ->
`Status = enable(0)` + 复位动画。**不回的话板子会永远保持压下状态**。
"""
    conn.push(R.C_DUNGEON, sint32=[[C_LEAVE_PRESSURE], [uid, kind, is_lock, enable]],
              strings=[[]])


def push_remove_interact(conn, uid, kind=KIND_MOB, is_lock=1):
    """REMOVE_INTERACT(514)：把一个交互物从地图上抹掉 —— 打死怪就靠它。

客户端 RemoveInteractHandler（BaseInteractHandler 子类）只读 strargs[0]：
    "[[uid, kind, isLock, enable], ...]"
-> Dispatch(17) -> InteractiveHandler.OnGetInteractiveRemove
-> kind == Mob 时 RoleCtrl.FindUnit(uid) -> RemoveRoleFromMap() —— 怪消失。

isLock 给 1（怪已死）。它写在 DungeonUnit.IsLock 上：
  * RMPlayerIdle/DungeonComposition 攻击怪之前都判 !IsLock —— 灰掉不让再打；
  * FloorReconnectBuilder 重铺地图时也是 !IsLock 才会把怪放回去。
给 0 的话，重进楼层场景有把死怪刷回来的风险。

⚠️ 怪**不会**自己没：RemoveMobFromMapCmd 在整个客户端里没有任何地方 new 过，
是死代码。打完不推 514 的话，同一只怪可以站在原地被反复打死、反复计数
（实测就是 101000297 被刷了 3 次）。
"""
    conn.push(R.C_DUNGEON, sint32=[[C_REMOVE_INTERACT], []],
              strings=[[_json([[uid, kind, is_lock, 0]])]])


# ---- 一次性交互（采掘/破坏箱）：用完即抹 + 防重复 --------------------------
# 2026-10-11 修复（用户实机：東ボース街道同一采掘点连点两次 -> 客户端崩协程
# 整机卡死，卡了 1.5 小时没恢复）：
#   客户端"交互动画播完"时会从 SalvageHolder 队列 Dequeue 一条结果；第二次
#   交互时队列是空的（客户端不会把重复的 515 再收进队列）-> Peek/Dequeue 抛
#   InvalidOperationException（output_log 实锤栈：SalvageHolder.Display ->
#   SalvageSpawner.OnSalvageComplete -> PCInteractiveUpdate.OnAnimeFinish ->
#   PerformCommandExecuter.ExecuteCmd）-> 副本指令协程链断掉 -> 静默卡死
#   （网络线程照常心跳，看着像 UI 死锁）。原版靠"服务器把一次性交互物从
#   地图上抹掉（REMOVE_INTERACT 514）"杜绝第二次交互 —— 我们的 _on_salvage/
#   _on_break_box 从没推过 514。
# 现在：采掘/破坏箱**成功或失败都算用掉**（推 514 + 记账，一个点只挖一次）。
#   客户端收到 514（非 Mob 分支）会 RemoveInteractiveFromMap +
#   InteractPanelCtrl.UpdateInteractivePanel() —— 地图物件和交互按钮一起消失。
# 楼层重建（进层/战斗回来/cmd18）时按记账**重推 514**（否则客户端重建 floor
#   会把交互物+按钮刷回来，又能点第二次）。
# 记账是**每层 dict、不进 SAVE_KEYS**（与 dead_mobs 同款）：push_exit（离开
#   副本）/ 摸球通关清空 —— 重进 = 节点重新长出来（可反复刷），与怪一致。
USED_INTERACTS = "used_interacts"


def _used_map(conn):
    return conn.state.setdefault(USED_INTERACTS, {})


def interact_used(conn, uid):
    """当前层这个 uid 是否已被用掉。"""
    return str(uid) in (_used_map(conn).get(_cur_floor(conn)) or [])


def _mark_used(conn, uid):
    lst = _used_map(conn).setdefault(_cur_floor(conn), [])
    if str(uid) not in lst:
        lst.append(str(uid))


def push_used_removals(conn):
    """把当前层已用掉的一次性交互（采掘/破坏箱/动态宝箱）再抹一遍。返回补推条数。"""
    fl = _cur_floor(conn)
    n = 0
    for u in list(_used_map(conn).get(fl) or []):
        # ⚠️ 动态米拉宝箱要**先查**：它刷在锚点 uid 上，静态表里同一 uid 是
        # kind13 锚点记录——先查静态表会把它当锚点跳过、永远不重抹。
        # （2026-10-14 晚⑩ 实机：打完怪回层、场景重建后，已开的箱子又冒出来
        #  且可再点 → 连点第二次 → 客户端空队列 Display 崩协程 → 卡住。）
        if _dyn_chests(conn, fl).get(str(u)):
            kind = KIND_SALVAGE
        else:
            it = (FLOOR_INTERACTS.get(fl) or {}).get(str(u))
            kind = int(it.get("kind") or 0) if it else 0
        if kind in (KIND_SALVAGE, KIND_BREAKBOX):
            push_remove_interact(conn, int(u), kind)
            n += 1
    return n


def clear_used_interacts(conn):
    """离开副本 / 摸球通关时清账（下次再进 = 节点重新长出来）。"""
    conn.state.pop(USED_INTERACTS, None)
    conn.state.pop("dyn_chest", None)     # 米拉宝箱账（晚⑧）同生命周期


def push_remove_later(conn, uid, kind, delay=4.0):
    """**延迟**推 REMOVE_INTERACT(514)：让破坏/采掘的动画+音效播完再抹。

    ⚠️ 2026-10-11 用户报"探索地破坏可破坏物的音效不见了"的根因：
      箱子预制体（obj041_01，bundle artitem_item_54 —— UnityPy 实拆）上有两枚
      TweenAudio（tweenGroup 0/1，共用包内音频片），**都带 _stopOnDisable=1**，
      且 group1（Status=true 即"打破"方向）是 **delay 0.5s** 才开播。
      _on_break_box 此前 278 回包后**立刻**推 514 把箱子从地图抹掉 →
      GameObject 失活 → TweenAudio.OnDisable 先 KillCoroutines 再 StopAudio，
      0.5 秒还没到音频协程就被杀掉 —— 音效（和破坏动画后半段）全被砍。
      原版是"动画播完才抹"。固定延迟覆盖 0.5s 延迟 + 1.78s 补间 + 音频片长度。
    换层防护：定时器回调先核对楼层没变（否则把老 uid 的 514 打进新场景）。
    窗口期内重复点击有 consumed guard 安全兜底（见 _on_break_box/_on_salvage）。
    """
    import threading
    fl = _cur_floor(conn)

    def _go():
        try:
            if _cur_floor(conn) != fl:
                return
            push_remove_interact(conn, uid, kind)
        except Exception:
            pass

    threading.Timer(float(delay), _go).start()


def open_story_gates(conn):
    """把本层所有"剧情门"打开（2026-10-10 加）。

    60001_00000（考试层）这类故事层的门在 floor JSON 里是
    NonInteractive=true + DefaultOn=false 的封门（launch=4000X = 原版由
    服务器剧情事件逐个开）——不主动开的话玩家会被关在门后（门格不可走）。
    本 mock 进本后延迟几秒（等客户端把楼层建好）统一 enable；重复推幂等。
    """
    fl = _cur_floor(conn)
    # 一次性交互（采掘/破坏箱）重抹：**必须独立于剧情门**——探索层往往一扇
    # 门都没有，不能放在下面的 `if not gates: return` 之后。楼层刚重建过时
    # 客户端的交互物+按钮会刷回来，靠这里重推 514（见 push_used_removals）。
    try:
        n_used = push_used_removals(conn)
        if n_used:
            import game_server as _GS1
            _GS1.log("> [dungeon] 重抹已用交互 %d 个（floor=%s）" % (n_used, fl))
    except Exception:
        pass
    gates = [(int(u), it) for u, it in (FLOOR_INTERACTS.get(fl) or {}).items()
             if int(it.get("kind") or 0) == KIND_GATE]
    if not gates:
        return
    import game_server as GS
    n = 0
    for uid, it in gates:
        if int(it.get("launch") or 0) == 99999:
            continue                # 关底封门：保持"清怪后开"的原逻辑
        if uid == BOSS_STORY_GATE_UID:
            # 考试会场－2 的故事门：**不自动开**——留给玩家自己开门
            # （视频序列：开门 → 踩门后指定格子 → 终局剧情；2026-10-10）。
            continue
        push_interact(conn, uid, KIND_GATE, is_lock=0, enable=1)
        n += 1
    GS.log("> [dungeon] 打开剧情门 %d/%d 扇（floor=%s）" % (n, len(gates), fl))
    # 考试会场－2 地图无怪（用户对照视频点名"地图内没有怪物"）：场景每次重建
    # 把 9_11 的怪抹掉。只在 quest102 进行期间做——该层也被探索任务 1050x 复用。
    if fl == "20051_00000":
        try:
            import quests as Q4
            if Q4.started(conn, 102) and not Q4.done(conn, 102):
                push_remove_interact(conn, 101000121)
                GS.log("> [dungeon] 考试会场－2：移除地图怪 101000121（本图无怪）")
        except Exception:
            pass


def schedule_gate_push(conn, delay):
    """延迟重推剧情门（幂等）。

    ⚠️ 时机是这功能的关键（2026-10-10 用户实机考证"打完怪门过不去"）：
      * 进本 S_ENTER 后的 5s/15s 定时器在**冷加载**（场景+战斗资源一起拉，
        实测 ~24s）时全部落空 —— 推送先于客户端把门建出来，直接丢。
      * 战斗结束回楼层时客户端会**重建 floor 场景**，门全部重刷回
        DefaultOn=false（= 关闭），服务器此前推的"开"全没了。
    所以推送要挂在"客户端确实在楼层上"的时刻：楼层就绪的 ReplyGameStart
    (cmd18)、战斗结束回地板后、以及玩家摸任意门时的自愈重推。
    """
    import threading as _th
    def _go():
        try:
            open_story_gates(conn)
        except Exception:
            pass
    _th.Timer(float(delay), _go).start()


def _trigger_quest_cond_ok(conn, t):
    """触发器行里的任务条件（_cQuest*）在服务器侧复检。

    Ctype 2 = 进行中第 n 步（CheckPendingStep）、3 = 已完成第 n 步
    （CheckCompletedStep）；_cQuestStatus=3 = 受注中。条件不满足就不该播
    ——客户端的 TriggerUtil 只是"能不能踩"的门，执行时机还得服务器把关。
    其余条件类型（体力/道具…）不拦。
    """
    if not t.get("_cQuestEnabled"):
        return True
    try:
        import quests as Q2
        qid = int(t.get("_cQuestId") or 0)
        if not qid:
            return True
        status = int(t.get("_cQuestStatus") or 0)
        if status == 3 and not Q2.started(conn, qid):
            return False
        ctype = int(t.get("_cQuestCtype") or 0)
        n = int(t.get("_cQuestStep") or 0)
        if ctype == 2:
            return Q2.pending_of(conn, qid) == n
        if ctype == 3:
            # ★ 2026-10-26（用户清档重测：考试区域光点不播剧情）：客户端
            #   CheckCompletedStep 是**精确相等**（!HasPendingStep 且
            #   CompletedStep==n）。服务器旧用 >= 会放行"已经走到后面窗口"
            #   的触发器，客户端自查不过 → 不播，而且被 fired 记账吞掉。
            #   这里改成与客户端同口径。
            return (Q2.pending_of(conn, qid) == 0
                    and Q2.completed_of(conn, qid) == n)
        return True
    except Exception:
        return False


def _fire_interact_trigger(conn, uid, info=None):
    """踩板/走入触发区时，按交互物的 TriggerId 执行触发器（原版语义）。

    考证（2026-10-10 对照国服视频"走到怪前要出ナハト的对话"）：
      * 60001_00000 的板/触发物带 TriggerId：
          104000219 -> 50015（AVG 20003「早速お出ましか…」= 视频里那句）
          104000114 -> 50013（AVG 29010 宝箱提示）
          104001079 -> 50030（AVG 29011 回复点提示）
          104001185 -> 50029（AVG 29014 回复完成消息）
          104001231 -> 50019（AVG 20005）、104001393 -> 50017（AVG 20004）
          110000195 -> 50021（蓝光点，见下）
      * 这些 trigger 行 _clientTriggerable=1：客户端只拿它当"可达条件"
        （InteractiveObject.Triggerable -> TriggerUtil.CheckAllConditions），
        **执行在原版服务器**——收到 kind=4/10/6 的 interact 后按 TriggerId
        执行，AVG 由服务器推 [1,tid] 让客户端播。
      * 我们的 S_INTERACT 此前只处理 launch=4000X 的剧情板，TriggerId 这
        一整条链路漏了（用户报"走到这里应该要出对话，没出"）。
    每次进本每 tid 只播一次（提示类 AVG 反复播很烦；S_ENTER 会清）。
    """
    if info is None:
        info = interact_info(conn, uid) or {}
    # 终局点（考试会场－2 的"指定格子" 104000108 等）：窗口 5 且没播过 →
    # 先走猟兵终局剧情（50027/AVG 10125）。窗口不对/已播过才回落到通用路径
    # （50801 只是探索任务 10501 的空壳标记，本来也没有演出）。
    if maybe_fire_boss_point(conn, uid):
        return True
    tid = int(info.get("trigger") or 0)
    if not tid:
        return False
    import design as D
    if tid == BLUE_SPOT_TRIGGER:
        # ── 蓝光点（uid 110000195, grid 6_4）────────────────────────────
        # 首测视频里交互蓝色光点会播剧情；但该点在旧设计+终版全集里的
        # trigger 50021 都是空壳（两版数据一致，见 README/记忆的考证）。
        # 用户要求"按首测视频来"：把它当成"下一段待播剧情"的载体，链式播
        # 20004（アーツ教学）→ 20005（クラフト教学）→ 10124（救出），
        # 与两块教学板/补播共用同一个 fired 列表，谁先播都不会重复。
        tid = _blue_spot_effective_trigger(conn)
        if not tid:
            import game_server as GS
            GS.log("> [dungeon] 蓝光点：剧情链已全部播过（或未接任务）")
            return False
    # ★ 2026-10-19（用户实报：《リジョンフード》の依頼(1) 应该去碧苔遺跡
    #   BOSS 层**最后的问号**才触发完成，之前能直接点掉）：
    #   故事点 110000109（trigger 25020，grid 8_11）就摆在 BOSS（7_10）旁边，
    #   客户端默认可点。原版要先击破本层 BOSS，再去点最后的问号。
    #   这里要求本层 kind=1 的怪全部击破后才允许触发（BOSS 层只有 1 只）。
    if tid == 25020:
        fl = _cur_floor(conn)
        mobs = [u for u, it in (FLOOR_INTERACTS.get(fl) or {}).items()
                if int(it.get("kind") or 0) == KIND_MOB]
        dead = set(conn.state.get("dead_mobs", {}).get(fl, []))
        alive = [u for u in mobs if u not in dead]
        if alive:
            import game_server as _GSb
            _GSb.log("> [dungeon] 剧情点 %s（25020）：本层 BOSS 未击破"
                     "（剩 %d 只），忽略点击" % (uid, len(alive)))
            return False
    fired = conn.state.setdefault("fired_interact_triggers", [])
    if tid in fired:
        return False
    t = D.trigger(tid)
    if not t or not _trigger_quest_cond_ok(conn, t):
        return False
    fired.append(tid)
    # fire_scene = 带"场景闸门"的推送（防两段 AVG 叠播卡死输入；见 design.py）
    D.fire_scene(conn, tid)
    import game_server as GS
    GS.log("> [dungeon] 交互物 %s 触发 %s（AVG %s）"
           % (uid, tid, t.get("_aAvgId")))
    return True


# 蓝光点（50021）按首测视频要承载的剧情链：取第一个"窗口到了且没播过"的。
#   50017 = AVG 20004（アーツ教学）        min_win 0 = 接取后即可播
#   50019 = AVG 20005（クラフト教学）      min_win 0
#   50026 = AVG 10124（救出：人が倒れています）min_win 2 = 至少过了第 1 场
# （50021 本体在旧版+终版 design 里都是空壳——两版一致；按用户"照首测视频
#   来"的要求由服务器把这链挂上去。与两块教学板/补播共用 fired 去重。）
BLUE_SPOT_TRIGGER = 50021
# ★ 2026-10-26：min_win 改成与客户端条件一致——50017/50019/50026 的
#   _cQuestCtype=3 且 _cQuestStep=2/3/4，客户端要求
#   "无 pending 且 CompletedStep==n"。旧值 0/0/2 会在窗口 0/1 就返回
#   50017：客户端自查不过，服务器却把它记进 fired → 到窗口 2 时
#   アーツ教学永久丢失（清档重测实机）。现在窗口没到就返回 0（不播/不记账）。
BLUE_SPOT_CHAIN = ((50017, 2), (50019, 3), (50026, 4))

# quest 102 第 5 窗口（猟兵）的终局触发点（2026-10-10 深夜，
# 三轮实机反馈最终定稿）：**考试会场－2 = 20051_00000 的门格 9_6（105000225）
# 摸门这一刻**——开门 + 拉剧情（AVG 10125），剧情完接 60101 战斗。
#   * 用户最终要求："剧情应该要玩家先开门、到达门[口]再触发"+"剧情格=战斗格
#     （战斗报文坐标实锤 {x:9,y:6} = 门格）+ 先剧情后战斗"。
#   * ⚠️ 门后格子 104000108 曾是兜底触发点——实机教训：那只门**能直接穿过**
#     （CanMove），玩家不碰门从门后格子走就会被"兜底"提前拉剧情（用户报
#     "剧情在进图就触发"）。**已彻底摘掉**：剧情只在摸门那一刻触发。
#   * 20053 封门 105000156 保留为深层兜底。
BOSS_STORY_GATE_UID = 105000225
BOSS_GATE_UID_20053 = 105000156
BOSS_TRIGGER_UIDS = (BOSS_STORY_GATE_UID, BOSS_GATE_UID_20053)
BOSS_TRIGGER_FLOORS = ("20051_00000", "20053_00000")


def maybe_fire_boss_point(conn, uid):
    """终局触发点判定：考试会场－2 摸门格 9_6（105000225）/
    20053 封门（深层兜底）时拉起 AVG 10125（剧情格=战斗格，先剧情后战斗）。

    条件（quests.fire_boss_scene 里）：quest102 窗口 5 且没播过 50027。
    返回 True = 触发了终局剧情（调用方不用再走其它分派）。"""
    if int(uid) not in BOSS_TRIGGER_UIDS:
        return False
    if _cur_floor(conn) not in BOSS_TRIGGER_FLOORS:
        return False
    try:
        import quests as Q3
        if Q3.fire_boss_scene(conn):
            import game_server as GS3
            GS3.log("> [dungeon] 终局点 %s（%s）触发 50027（AVG 10125）"
                    % (uid, _cur_floor(conn)))
            return True
    except Exception:
        pass
    return False


def _blue_spot_effective_trigger(conn):
    fired = conn.state.setdefault("fired_interact_triggers", [])
    try:
        import design as _D
        import quests as Q2
        if not Q2.started(conn, 102):
            return 0
        comp = Q2.completed_of(conn, 102)
        for cand, min_win in BLUE_SPOT_CHAIN:
            if cand in fired or comp < min_win:
                continue
            # 服务器精确复核客户端条件（无 pending 且 completed==n）；
            # 不满足就不返回——否则又被 fired 记账吞掉一段教学。
            if not _trigger_quest_cond_ok(conn, _D.trigger(cand) or {}):
                continue
            return cand
    except Exception:
        pass
    return 0


def maybe_open_sealed_gates(conn, dead_uid=None):
    """本层怪全清后，把"封门"打开（服务器事件门）。

    Boss 层那扇挡在回城球前的大门在 floor JSON 里是
    `Kind=5 + NonInteractive=true + LaunchId=99999` —— 玩家**没有交互按钮**，
    原版靠服务器的事件（击破守着它的怪）来开：客户端
    InteractiveCtrl.UpdateInteractiveState([uid,5,0,1]) 会把 Status 置真，
    GateSpawner 挂的 IBChangeTileMovableWithStatus / IBChangeAnimeState
    随即"开门 + 放行格子"。不打这个事件 = 用户实测的"大门没有交互按钮打不开"。
    """
    fl = _cur_floor(conn)
    mobs = [u for u, it in (FLOOR_INTERACTS.get(fl) or {}).items()
            if int(it.get("kind") or 0) == KIND_MOB]
    if not mobs:
        return
    dead = conn.state.setdefault("dead_mobs", {}).setdefault(fl, [])
    if dead_uid is not None and str(dead_uid) not in dead:
        dead.append(str(dead_uid))
    if [u for u in mobs if u not in dead]:
        return                                  # 还有活怪，门先不开
    import game_server as GS
    for uid, it in (FLOOR_INTERACTS.get(fl) or {}).items():
        if (int(it.get("kind") or 0) == KIND_GATE
                and int(it.get("launch") or 0) == 99999):
            push_interact(conn, int(uid), KIND_GATE, is_lock=0, enable=1)
            GS.log("> [dungeon] 本层怪全清 -> 打开封门 uid=%s (floor=%s)"
                   % (uid, fl))


def _helper_json(conn):
    """SectionFloorInfo "5"：支援 RoleData JSON（无支援="[]"）。"""
    try:
        import player_data as PD
        return PD.helper_payload(conn)
    except Exception:
        return "[]"


def _player_hp_json(conn):
    """REPLY_INIT 的 playerInfo：{角色 uid: 当前血量}。

客户端 SimpleBattleCtrl.SetPlayerInfo 反序列化成 Dictionary<string,int>，
GetPlayerLife(uid) 用它显示血量。给空字典的话血条是 0，很难看。
这里用队伍里的 uid + 满血值（和普通战斗同一套数据）。
"""
    hp = conn.state.get("role_hp") or []
    out = {}
    try:
        import player_data as PD
        for i, rid in enumerate(PD.deploy_ids(conn)):
            rd = PD.ROLE_DEFS.get(int(rid))
            if rd:
                out[rd["uid"]] = int(hp[i]) if i < len(hp) else 100
    except Exception:
        pass
    if not out:
        out["role-local-1"] = 100
    return out


def push_simple_battle_init(conn, mob_group, lv=MOB_LV, mob_life=MOB_LIFE):
    """REPLY_SIMPLE_BATTLE[257] —— 开打。

strargs 的顺序（ReplySimpleBattleHandler.InitBattleInfo）：
    [0] mobGroup  [1] lv  [2] isContinue("1"/"0")
    [3] playerInfo 的 JSON  [4] mobLife  [5] playerCtrl("1"/"0")
"""
    conn.push(R.C_DUNGEON, sint32=[[C_SIMPLE_BATTLE], [SBR_INIT]],
              strings=[[str(mob_group), str(lv), "1",
                        _json(_player_hp_json(conn)), str(mob_life), "1"]])


def push_simple_battle_end(conn, result=SB_RESULT_WIN, reward=None):
    """REPLY_SIMPLE_BATTLE[261] —— 收尾。

strargs = [result, rewardJson]。result 是 SimpleBattleResultType
（1=Win 2=Lose 3=Retreat）；reward 给空串表示没有奖励。
"""
    # 简易战斗结束：撤销 cmd19 的资格旗标（结算过就不能再发）
    conn.state.pop("simple_battle", None)
    conn.push(R.C_DUNGEON, sint32=[[C_SIMPLE_BATTLE], [SBR_BATTLE_END]],
              strings=[[str(result), _json(reward) if reward else ""]])


def _auto_win(conn, uid=None):
    """试玩用：没人点攻击键，服务器过几秒自己判胜收尾，顺手把怪抹掉。"""
    import threading

    def later():
        try:
            # 奖励：和完整战斗同一套引擎（简易战斗也要给经验/耀晶片，
            # 用户报过"战斗后没有经验与耀晶片"就包括这个模式）。
            reward = None
            if conn.state.get("battle_mobs"):
                try:
                    import battle as _B
                    reward = _B.reward_json(conn, True)
                except Exception:
                    reward = None
            push_simple_battle_end(
                conn, SB_RESULT_WIN,
                reward or {"items": {}, "sepiths": {}, "exps": {}, "death": 0})
        except Exception:
            pass
        # 简易战斗（突进模式）打完后也要消失，等客户端的收尾演出走完
        # （LeaveBattle -> 关面板）再抹，太早会跟演出抢状态。
        if uid is not None:
            def remove():
                try:
                    push_remove_interact(conn, uid, KIND_MOB)
                except Exception:
                    pass
            threading.Timer(2.5, remove).start()

    threading.Timer(AUTO_WIN_DELAY, later).start()


def _finish_explore_quest(conn, qid):
    """探索地摸球通关：105xx 的收尾（2026-10-17）。

    105xx 设计上都有 2 步：①去探索地 → ②ギルドに戻って報告しよう。
    旧实现直接 complete → 任务当场消失、奖励提前发。现在只把步骤推完
    （completed=stepCount / pending=0 / status 仍 Pending），任务留在列表里
    等玩家去公会点「報告」（h_quest 258 → complete + _triggerOnReward）。
    """
    import quests as Q3
    import design as _Dq
    import game_server as _GS
    _sc = int((_Dq.quest(qid) or {}).get("_stepCount") or 1)
    if _sc >= 2:
        Q3.advance_window(conn, qid, _sc)
        _GS.log("> [探索] 摸球通关 -> quest %s 全步骤完成，等待公会报告" % qid)
        return True
    if Q3.complete(conn, qid):
        _GS.log("> [探索] 摸球通关 -> 完成 quest %s" % qid)
        return True
    return False


def _entrance_reply_enable(conn):
    """关底球的 258 应答 enable 值：**恒 1（所有楼层都播放大动画）**。

    2026-10-19 用户实报「探索地摸最后关底球，球不变大了」。
    旧逻辑（2026-10-18 wa94）让最终层回 0，依据是"最终层不需要 open，
    直接等 259 结算"——但实机观感是最后一层的球完全不放大，违背玩家
    预期。客户端 InteractiveTrigger 进入回合时按 enable 播放 open/放大；
    最终层回 1 后照常放大，随后服务器立刻发 259 结算，两者不冲突
    （259 分支与 enable 值无关）。"""
    return 1


def _on_entrance_done(conn):
    """客户端关底球动画播完（旧客户端/空参数 cmd23）。

    2026-10-20：结算不再固定等 2 秒——客户端 CheckGoToNextFloor（入口球的
    OnAfterAnime）在**最终层**发 cmd23，这里立刻把准备好的 259 推出去；
    加速 2x/3x 时球动画更快结束，结算也跟着更快，不会出现"动画放完好久了
    才弹结算"。旧客户端/丢包由 _on_entrance 里的 5 秒兜底定时器收尾。
    """
    cb = conn.state.pop("_pending_clear_reward", None)
    if cb is None:
        return
    import game_server as _GSED
    _GSED.log("> [探索] 关底球动画结束（cmd23）-> 立即推送 259 结算")
    try:
        cb()
    except Exception as _e:
        _GSED.log("! [探索] 259 立即结算失败：%s %s"
                  % (type(_e).__name__, _e))


def _dungeon_team_base(conn):
    """客户端 `PlayerBattle.TeamRoles` 的当前扁平顺序（先发+替补+助っ人）。

    返回 `(rids, uids, helper_pos)`；`helper_pos` 是该列表里助っ人的下标
    （没有助っ人 / 旧账本时为 None）。

    客户端的 TeamRoles 在副本里 = `GetTeamRolesClone()` + `AddSupporter`
    （**先发不足 4 人 → 助っ人插在先发末尾；否则追加到替补末尾**）。
    因此下标空间是「先发 + 替补 + 助っ人」，服务器不能只按
    deploy + team_sub 建表——否则玩家把助っ人换上场时下标 8 越界，
    保存被丢（2026-11-01 用户实报：探索地内把雇佣支援换上场后卡 loading）。

    第一次保存：deploy + team_sub，再按 AddSupporter 规则追加助っ人。
    之后的保存：直接用上次的 `dungeon_team_order`（已含助っ人位置）。
    """
    import player_data as PD
    in_dgn = conn.state.get("dungeon_instance") is not None
    dt = conn.state.get("dungeon_team_order") or {}
    if in_dgn and dt.get("starters"):
        rids = [int(x) for x in dt["starters"]]
        rids += [int(x) for x in (dt.get("subs") or [])]
        uids = [str(x) for x in (dt.get("starters_uids") or [])]
        uids += [str(x) for x in (dt.get("subs_uids") or [])]
        hp = dt.get("helper_pos")
        try:
            hp = int(hp)
        except (TypeError, ValueError):
            hp = None
        if hp is None or hp < 0 or hp >= len(rids):
            hp = None
        return rids, uids, hp
    starters = [int(r) for r in PD.deploy_ids(conn)]
    subs = [int(r) for r in (conn.state.get("team_sub") or [])]
    rids = starters + subs
    uids = []
    for r in rids:
        try:
            uids.append(PD.base_uid_of(conn, r))
        except Exception:
            uids.append("")
    helper_pos = None
    rid_h = int(conn.state.get("helper_rid") or 0)
    if in_dgn and rid_h:
        try:
            _hu = PD.base_uid_of(conn, rid_h)
        except Exception:
            _hu = ""
        if len(starters) < 4:
            helper_pos = len(starters)
        else:
            helper_pos = len(rids)
        rids.insert(helper_pos, rid_h)
        uids.insert(helper_pos, _hu)
    return rids, uids, helper_pos


def _on_team_order_modify(conn, arg):
    """副本内编成保存（S_DUNGEON cmd23，intargs = 新编成下标）。

    客户端 EditDeployment 在副本里不発 258，而是
    `PlayerDungeon.TeamOrderModify(newOrder)`（cmd23），然后等
    `REPLY_TEAM_ORDER_MODIFY(532)` 才清 `_sendingTeamOrderRpc` 并关 loading。
    旧服务器把 cmd23 当成"关底球动画结束"，非最终层时什么都不回 →
    保存编成永远转圈（2026-11-01 用户实报"探索地中改变阵容站位会 loading
    卡住"）。

    `newOrder` 的下标指向客户端 `PlayerBattle.TeamRoles`（先发+替补+
    助っ人的合并列表），前 4 个下标 = 先发、其余 = 替补。这里同步一份
    **副本内**队伍顺序（不写 town 的 deploy/team_sub），并原样回 532
    让客户端重排。
    """
    import game_server as _GS
    try:
        idx = [int(x) for x in arg]
    except (TypeError, ValueError):
        idx = []
    if not idx:
        return
    rids, uids, helper_pos = _dungeon_team_base(conn)
    ok = (len(idx) <= len(rids)
          and all(0 <= i < len(rids) for i in idx)
          and len(set(idx)) == len(idx))
    if ok and rids:
        starters = [rids[i] for i in idx[:4]]
        subs = [rids[i] for i in idx[4:]]
        s_uids = [uids[i] if i < len(uids) else "" for i in idx[:4]]
        b_uids = [uids[i] if i < len(uids) else "" for i in idx[4:]]
        helper_in_team = helper_pos is not None and helper_pos in idx
        new_hp = idx.index(helper_pos) if helper_in_team else None
        conn.state["dungeon_team_order"] = {
            "starters": starters, "subs": subs,
            "starters_uids": s_uids, "subs_uids": b_uids,
            # 助っ人位置：战斗侧据此判断要不要再补助っ人，避免与
            # player_starter_roles/bench_roles 的旧启发式重复追加。
            "helper_pos": new_hp,
            "helper_in_team": bool(helper_in_team),
            "helper_in_starters": bool(helper_in_team and new_hp < 4),
        }
        _GS.log("> [探索] 副本内编成保存：先发 %s / 替补 %s（下标 %s；"
                "助っ人位置 %s）"
                % (starters, subs, idx, new_hp))
    else:
        _GS.log("! [探索] 副本内编成下标无效：idx=%s team=%s（仅回 532）"
                % (idx, rids))
    # 客户端 TeamOrderModifyHandler 直接按下标重排 TeamRoles；原样回即可。
    conn.push(R.C_DUNGEON, sint32=[[C_TEAM_ORDER_MODIFY], idx],
              strings=[[]])


def _mob_done_for(conn, floor=None):
    """本层「已击破待抹除」的怪 uid（防重复战斗账，按楼层分桶）。

    2026-11-02 修（线上玩家 noah1391762 实报「BOSS 消失不触发战斗」）：
    怪的 uid 只在**单层内**唯一，跨层会复用——section 5009 第 2 层
    `50103_00003` 的普通怪与 BOSS 层 `50153_00000` 的 BOSS 都是
    `101000173`。旧实现把 uid 记成整局平铺的 list，第 2 层打掉普通怪后
    BOSS 层同 uid 的 BOSS 会被当成「已击破」→ 不开战、还补推 514 把
    BOSS 从地图上抹掉。改为 {floor: [uid]}，各层互不影响。
    """
    floor = _cur_floor(conn) if floor is None else floor
    dm = conn.state.get("dungeon_mob_done")
    if not isinstance(dm, dict):
        return []                # 旧格式（list）无楼层信息，直接视为空
    return [str(u) for u in (dm.get(floor) or [])]


def _explore_mobs_left(conn):
    """普通探索地当前层还没击破的怪 uid 列表。

    2026-11-01 用户实报（long021，3x 跑图）：当前层「魔獣討伐数 0/1」时
    先撞到关底球，服务器直接回 258 enable=1 并推进/结算，客户端状态错乱
    卡住；撤退重进后正常。
    只在普通探索地（_is_explore_section）生效；剧情/考试场/训练场保持原
    流程（它们有些层本来就没有 FLOOR_MOBS 或靠球推进剧情）。
    """
    try:
        sec = int(conn.state.get("dungeon_section") or 0)
        if not _is_explore_section(sec):
            return []
        floor = _cur_floor(conn)
        mobs = FLOOR_MOBS.get(floor) or {}
        if not mobs:
            return []
        done = set(_mob_done_for(conn, floor))
        return [u for u in mobs if str(u) not in done]
    except Exception:
        return []


def _should_block_entrance(conn):
    """关底球是否要拦下。

    2026-11-01 用户实报（本次）：一层已打掉 3/4 只怪，想直接去下一层，
    被 long021 的「未清怪拦截」挡死（日志 `关底球未清怪` 连刷）。
    拦截的初衷只是修「**一只都没打**（0/1）就摸球 → 客户端状态错乱」；
    只要玩家已经在本层击破过至少 1 只，就不该再拦（否则无法跳怪进下层）。
    返回 True = 拦下（空交互）；False = 正常放行。
    """
    left = _explore_mobs_left(conn)
    if not left:
        return False
    done = _mob_done_for(conn)
    return not done


def _on_entrance(conn, uid=0):
    """玩家摸了关底交互球（Entrance，kind=7）。

客户端流程（EntranceSpawner -> DefaultMsgBoxHandler 655001 确认框 ->
确认后发 interact RPC）：

    我们会回 258（状态更新），然后二选一：
      * 还有下一层 -> 回 257 GO_TO_NEXT（NewSectionFloorInfo 落地）
        -> 客户端演出结束 CheckGoToNextFloor -> dungeon_between -> 下一层
      * 已经是最后一层 -> 回 259 REWARD(Complete)
        -> ResultFlow -> BeginResult -> ExitGame -> 回城

不发 257 也不发 259 的话，玩家确认完只会原地愣住（实测：
11:19 摸了三次球，客户端弹了三次确认框，什么都没发生）。
"""
    idx = conn.state.get("dungeon_floor_idx", 0)
    nxt = floor_at(conn, idx + 1)
    if nxt is not None:
        conn.state["dungeon_floor_idx"] = idx + 1
        push_next_floor(conn, nxt)
        # 下一层的封门同样等楼层建好后打开。
        import threading as _th2
        def _open_gates2():
            try:
                open_story_gates(conn)
            except Exception:
                pass
        _th2.Timer(8.0, _open_gates2).start()
    else:
        # quest 102：猟兵还没打倒就不放行；并且**在这里把猟兵剧情+剧情战
        # 拉起来**（等价"踩到指定格子"——封门万一不可交互，玩家走到关底球
        # 就是最后一个可触发的点）。打完 60101 由 after_story_battle 推 110231
        # -> 窗口 6，再来摸球才通关。
        try:
            import quests as Q3
            if (Q3.started(conn, 102)
                    and Q3.completed_of(conn, 102) == Q3.WIN_BOSS
                    and not (conn.state.get("q102") or {}).get("boss")):
                import game_server as GS
                if Q3.fire_boss_scene(conn):
                    GS.log("> [dungeon] 关底球触发猟兵剧情 50027（AVG 10125）")
                else:
                    GS.log("> [dungeon] 猟兵未击破，关底球暂不放行"
                           "（剧情已播过/等战斗结算）")
                return
        except Exception:
            pass
        # 【探索】任务结算：从探索地进来且打通全程 -> 完成对应 105xx
        # （complete 会执行 _triggerOnReward，例 10505 -> 1010505 = 经验+礼物盒）
        qid = conn.state.pop("explore_qid", 0)
        if qid:
            _finish_explore_quest(conn, qid)
        else:
            # ★ 2026-10-19 用户实报（quest 10512 巨石の砦・西区画・中級－１）：
            #   "按要求通关了却没完成"——玩家没点任务目的地光点、直接从探索地
            #   列表进本，explore_qid 没设置。按**已通关 section** 反查进行中的
            #   105xx 兜底落账（quests.finish_explore_for_section）。
            try:
                import quests as _Qx
                for _qx in _Qx.finish_explore_for_section(conn, cur_section(conn)):
                    import game_server as _GSx
                    _GSx.log("> [探索] 通关 section %s -> quest %s 兜底落账"
                             "（未点任务光点进本）" % (cur_section(conn), _qx))
            except Exception:
                pass
        # ③⁶⁸ 毎日討伐：清掉对应难度区段 → 完成进行中的每日任务（20005 等）
        try:
            import quests as _Qd
            _sec_now = cur_section(conn)
            for _dq in _Qd.finish_daily_for_section(conn, _sec_now):
                import game_server as _GSd
                _GSd.log("> [探索] 通关 section %s -> 毎日討伐 %s 全步骤完成"
                         "（等待公会報告）" % (_sec_now, _dq))
        except Exception:
            pass
        # 2026-10-11（用户报"BOSS 层摸球没有评价界面/列表无通关评价"）：
        # 探索地通关发 **Success(1)** —— 客户端 BeginResult 会播胜利动作 +
        # 开 panel_dungeon_complete（评价/战果/获得物，三段播完客户端自己
        # ExitGame 回城）。此前发 Complete(4)=直接回城、从不弹面板。
        # ⚠️ 考试（quest 102 进行中）保持旧的 Complete 直回城：那条链的
        # 收尾（110231/110234）挂在剧情里，不能换成结算面板流程。
        in_exam = False
        try:
            import quests as _Qe
            in_exam = _Qe.started(conn, 102) and not _Qe.done(conn, 102)
        except Exception:
            pass
        if in_exam:
            push_reward(conn, GAME_COMPLETE)
        else:
            try:
                rank, rjson, gjson = result_payload(conn)
            except Exception:
                rank, rjson, gjson = "S", "", ""
            # クリアボーナス（分隊経験値，wiki 实锤 中/上/究=500）= section 行的
            # _expValue。**真入账**（leveling：加经验/升级/AP上限/成就）+
            # 随 259 的 airshipXp 槽发给结算面板（面板「クリアボーナス」直接
            # 显示 AirshipXp——不发就恒 0/未達成，晚⑮ 用户实报）。
            _bonus = 0
            try:
                import design as _D15
                _srow15 = _D15.section(
                    int(conn.state.get("dungeon_section") or 0)) or {}
                _bonus = int(_srow15.get("_expValue") or 0)
            except Exception:
                _bonus = 0
            if _bonus > 0:
                try:
                    import leveling as _LV15
                    _LV15.grant(conn, _bonus)
                    import game_server as _GS15b
                    _GS15b.log("> [探索] クリアボーナス：分隊経験 +%d"
                               % _bonus)
                except Exception:
                    pass
            # クリアボーナス②翻牌礼包（⑮⁵ 2026-10-15 用户："这类探索地通关
            # 评价结束后是否有翻牌"）——dgn_result 表实锤有：普通探索地 5001 类
            # gift=裂晶片束×4 + 卡面 BonusCard_*；米拉 3201-3204 行为空=没有。
            # 礼包**真入账**（grant_result → 探索中入リュック，定时器里搬回）
            # + 随 259 发 resultPrizeType=1/giftJson → 客户端播翻牌演出。
            # 2026-10-27 用户第 7 条：日版本副本的クリアボーナス耀晶片 2×
            try:
                import event_dungeon as _EDC
                _dayc = (int(conn.state.get("dungeon_instance") or 0)
                         in _EDC.DAY_INSTANCES)
            except Exception:
                _dayc = False
            _ptype, _gj, _bres, _rid = explore_clear_bonus(
                cur_section(conn), day=_dayc)
            if _bres:
                try:
                    import rewards as _RW15
                    _RW15.grant_result(conn, _bres,
                                       tag="クリアボーナス %s" % cur_section(conn))
                except Exception:
                    pass
                # ③⁶⁷续5（2026-10-16 实机：用户"950耀晶片 应该体现在左边的
                # 掉落栏"）：クリアボーナス・翻牌礼包（如裂晶片束）的内容**并入
                # 战果列表**（91=货币/92=道具/93=角色）——左列「アイテムリスト」
                # 与クリアボーナス同账，不再只显示在 bonus 区。
                try:
                    import json as _j15
                    _rd = _j15.loads(rjson) if rjson else {}
                    for _k, _slot in (("currency", "91"), ("items", "92"),
                                      ("roles", "93")):
                        for _i, _a in (_bres.get(_k) or {}).items():
                            _sv = _rd.setdefault(_slot, {})
                            _sv[str(_i)] = (int(_sv.get(str(_i)) or 0)
                                            + int(_a))
                    rjson = _j15.dumps(_rd, ensure_ascii=False,
                                       separators=(",", ":"))
                except Exception:
                    pass
            # 2026-10-12 深夜10（用户："通关报告应该在球动画结束后才弹出"）：
            # 259 延迟 ~2s 再发——客户端摸球动画播完才播胜利动作/开报告面板。
            # 回调先核对实例没变（否则把报告打进下一个本）。发报告前把
            # リュック里探险获得的东西搬回倉庫（用户："通关后自动移"）。
            sec_now = cur_section(conn)
            # ⑮⁸：记录本次评价（最佳值 + 初回 S 評価 BC）+ 明细日志。
            try:
                record_rank(conn, sec_now, rank)
                _ri = conn.state.get("last_rank_info") or {}
                import game_server as _GSR
                _GSR.log("> [评价] section %s -> %s（达成率 %.0f%% 怪 %s/%s "
                         "箱材 %s/%s 戦闘不能=%s Boss回合=%s）"
                         % (sec_now, rank, float(_ri.get("rate") or 0) * 100,
                            (_ri.get("mob") or [0, 0])[0],
                            (_ri.get("mob") or [0, 0])[1],
                            (_ri.get("node") or [0, 0])[0],
                            (_ri.get("node") or [0, 0])[1],
                            _ri.get("ko"), _ri.get("boss_turns")))
            except Exception:
                pass
            inst_now = conn.state.get("dungeon_instance")
            import threading as _th10

            def _reward_after_anime():
                try:
                    if conn.state.get("dungeon_instance") != inst_now:
                        return
                    import items as _IT10
                    _IT10.move_rucksack_to_storage(conn)
                except Exception:
                    pass
                try:
                    push_reward(conn, GAME_SUCCESS,
                                # resultId：客户端 InitLottery 用它查
                                # dgn_result 行（翻牌卡面）；无行回落默认 20。
                                result_id=(_rid or 20),
                                section_id=sec_now,
                                rank=rank, result_json=rjson,
                                gift_json=_gj, prize_type=_ptype,
                                airship_xp=_bonus)
                    import game_server as GS2
                    GS2.log("> [探索] 摸球通关 -> 259 Success（评价 %s，"
                            "分隊経験+%s，翻牌 prizeType=%s gift=%s，战果 %s）"
                            % (rank, _bonus, _ptype, (_gj[:80] or "(无)"),
                               rjson[:120]))
                except Exception:
                    pass
                # 2026-10-31（用户："通关出来以后不能重新选择挑战状，
                # 还是选择完挑战状后的备战状态"）：房主通关 = 本次活动
                # 房间结束，删掉账本记录；客户端再拉 PrivateEventList
                # 就是空列表，ホスト页回到挑挑战状的初始状态。
                try:
                    import private_event as _PEf
                    _PEf.finish_for_master(conn)
                except Exception:
                    pass
                conn.state.pop("event_room_cleared", None)

            # 2026-10-20（用户："结算应该在球动画结束后立即弹出；加速下固定
            # 2 秒延迟太久"）：不再固定 2.0s。客户端最终层球动画结束会发
            # S_DUNGEON 23 → _on_entrance_done 立刻执行；这里保留 5s 兜底，
            # 防旧客户端/丢包时永远不出结算。
            conn.state["_pending_clear_reward"] = _reward_after_anime
            # 私人活动房主通关标记：结算回调若因退本先到而没跑，S_EXIT 兜底
            # 结束房间（private_event.finish_for_master）。
            if conn.state.get("event_dungeon_key"):
                conn.state["event_room_cleared"] = True

            def _fallback_clear_reward():
                cb = conn.state.pop("_pending_clear_reward", None)
                if cb is not None:
                    cb()

            _ft = _th10.Timer(5.0, _fallback_clear_reward)
            _ft.daemon = True
            _ft.start()
        # 通关 = 本次访问结束：清一次性交互记账（下次再进 = 节点重新长出来）
        clear_used_interacts(conn)
        conn.state.pop("dead_mobs", None)     # 已击破怪账（2026-11-01 第 8 条）
        conn.state.pop("dungeon_cp", None)   # 新探索地不继承上一局 CP
        conn.state.pop("in_dungeon", None)
        conn.state.pop("resume_state", None)
        # 楼层进度也随之作废（防"通关后客户端没走到退本就崩/断线"，
        # 层号残留到下次进本 → 直达 BOSS 层；正常退本 S_EXIT 也会清）。
        conn.state.pop("dungeon_floor_idx", None)
        conn.state.pop("dungeon_floor_key", None)
        conn.state.pop("dungeon_floor_name", None)   # 二层链抽签（晚⑪）一并作废
        conn.state.pop("dungeon_floor_names", None)  # 探索地多层抽签（③⁶⁰）
        clear_entry_ap(conn)                         # 本局 AP 记账作废（下一局重扣）
        strip_chest_keys(conn)                       # 古ぼけた鍵离本回收（晚⑨）
        # 日間 9110「探索地攻略 1 回」（摸球通关 = 一次探索地攻略达成）
        try:
            import achv as _A5
            _A5.on_daily(conn, "d_explore")
        except Exception:
            pass
        # 成就全表挂钩：区域成就（该区域全部 section 首通）/ 新人訓練的
        # section 目标（9509/9535/9539/9547）/ 週間 9213（探索地 60 回）
        try:
            import achv as _A6
            _A6.on_dungeon_clear(conn,
                                 conn.state.get("dungeon_instance") or 0,
                                 conn.state.get("dungeon_section") or 0)
        except Exception:
            pass
        # 2026-10-31 好友共斗：私人活动房间记一次通关/水位。
        try:
            import private_event as _PE6
            _PE6.on_section_clear(
                conn, conn.state.get("dungeon_instance") or 0,
                conn.state.get("dungeon_section") or 0)
        except Exception:
            pass
        # 戦闘手帳：ダンジョン攻略回数 +1（2026-10-11）
        try:
            import battlestats as _BS6
            _BS6.dungeon_clear(conn)
        except Exception:
            pass


def _on_break_box(conn, uid):
    """破坏箱（Kind=12）：BreakBoxId -> 奖励组 -> 回 278 + 发奖。

    278 载荷（ReplyBreakBoxHandler 反编译）：intargs = [uid, 12, isLock,
    enable]（InteractiveArgument），strargs = [success, type, sid]：
      type=2 耀晶片箱（CurrencyBreakBoxRequestHandler + SepithFx，显示
             giftbox(sid).Currency 飘字）
      type=5 其它货币箱（CurrencyBreakBoxRequestHandler + ItemFx）
      type=3 物品箱（ItemBreakBoxRequestHandler，显示 giftbox(sid).Items）
      type=0 无内容（DefaultBreakBoxRequestHandler，不显示、不报错）
    sid 必须是 giftbox 行 id（客户端只认 giftbox 表）；奖励组本身查
    itemdrop/giftbox 两张表（见 rewards.resolve_group）。
    """
    import rewards as RW
    info = interact_info(conn, uid) or {}
    kind = int(info.get("kind") or KIND_BREAKBOX)
    if interact_used(conn, uid):
        # 已用掉（防连点竞态）：回 278 "无内容"（DefaultBreakBoxRequestHandler
        # 不显示、不报错）。514 走**短延迟**重推（别立刻砍正在播的动画/音效，
        # 也保证按钮最终隐藏；真正的防崩靠这条安全回包，不靠移除）。不发奖。
        # ⚠️ success 必须是 "1"（2026-10-17 ③⁷⁹j）：客户端
        # BreakBoxCtrler.OnInteractAnimeFinish 只在 Success 为真时
        # `_interactCount--`——回 "0" 会让计数永久 +1，HasInteractExecutable()
        # 永远 false，圆盘（采集/剧情点）从此点不动（实机日志
        # "There has some break box interact is executabling"）。type 0 =
        # DefaultBreakBoxRequestHandler，无内容、无飘字，但会正常减计数。
        conn.push(R.C_DUNGEON, sint32=[[C_BREAK_BOX], [uid, kind, 1, 0]],
                  strings=[["1", "0", "0"]])
        push_remove_later(conn, uid, kind, 1.5)
        return
    box_id = int(info.get("box") or 0)
    # ③⁷⁹j：success 恒 "1"。客户端 BreakBoxCtrler.OnInteractAnimeFinish 只在
    # Success 为真时减 `_interactCount`；回 "0"（哪怕没奖励）会把计数卡死，
    # 之后圆盘/采集永远被 "There has some break box interact is executabling"
    # 拦下。没有可发内容时用 type=0（DefaultBreakBoxRequestHandler：静默）。
    success = "1"
    disp_type = 0
    reply_sid = box_id
    # ③⁷⁷j：七曜回廊水晶（BreakBoxId 5087 + salvage 22009-22022）——按元素发
    # 对应耀晶片；发放量=档位 giftbox 行值、sid=该行（客户端飘字读同表一致）。
    # 日版本进本（instance 124-130）= 2× 档。cum_destroy 计入"オブジェクト
    # ブレイカー"（打碎水晶也是破坏物）。
    if box_id == SEPITH_CRYSTAL_BOX:
        try:
            _sv = int(info.get("salvage") or 0)
        except (TypeError, ValueError):
            _sv = 0
        if _sv in SEPITH_OF_SALVAGE:
            import random as _RND
            import event_dungeon as _EDX
            _day = int(conn.state.get("dungeon_instance") or 0) \
                in _EDX.DAY_INSTANCES
            _amt = _RND.choice(SEPITH_AMTS_DAY if _day
                               else SEPITH_AMTS_NORMAL)
            _cur = SEPITH_OF_SALVAGE[_sv]
            _sid = SEPITH_GIFT_BASE[_cur] + SEPITH_GIFT_SUFFIX[_amt]
            RW.grant_result(conn,
                            {"currency": {_cur: _amt},
                             "items": {}, "roles": {}},
                            tag="七曜水晶 %s" % _sv)
            try:
                import achv as _A12
                _A12.bump(conn, "cum_destroy")
            except Exception:
                pass
            # ③⁸⁰ 続4：BreakBoxSpawner 给箱子挂 IBChangeTileMovableWithLock
            # （CanMove = IsLcok）且初始 CanMove=false。isLock 必须回 **1**
            # 才对应该行为"已破坏/可通行"；旧值 0 会让格子永远走不过去
            # （用户实报"破坏完看不见但走不过去"）。
            conn.push(R.C_DUNGEON,
                      sint32=[[C_BREAK_BOX], [uid, kind, 1, 1]],
                      strings=[["1", "2", str(_sid)]])
            _mark_used(conn, uid)
            push_remove_later(conn, uid, kind, 4.0)
            import game_server as _G10
            _G10.log("> [破坏箱] 七曜水晶 uid=%s salvage=%s%s → 耀晶片(%s)"
                     "×%s（sid %s）"
                     % (uid, _sv, "（日版本2×）" if _day else "",
                        _cur, _amt, _sid))
            return
    if box_id:
        res = RW.resolve_group(box_id)
        if res is None:
            # 兜底（晚⑧）：b5018/b5024/…/b7097 等在 giftbox/itemdrop 里没有行
            # （原版内容在服务端）。用标准耀晶片包 5005 —— 载荷 sid 必须换成
            # 5005（客户端按 giftbox(sid) 渲显示），并留日志。
            import game_server as _GSB
            _GSB.log("! [破坏箱] %s 无掉落数据 → 兜底发 %s"
                     % (box_id, BREAKBOX_FALLBACK_GID))
            res = RW.resolve_group(BREAKBOX_FALLBACK_GID)
            if res is not None:
                reply_sid = BREAKBOX_FALLBACK_GID
        if res is not None:
            RW.grant_result(conn, res, tag="破坏箱 %s" % box_id)
            # 日間 9150「探索で150個素材」= 探索中物品入账（采掘+破坏箱）
            try:
                import achv as _A10
                n = sum(int(v) for v in (res.get("items") or {}).values())
                if n:
                    _A10.on_daily(conn, "d_material", n)
            except Exception:
                pass
            # 隠し4「オブジェクトブレイカー 1000 回」（2026-10-11 全表挂钩）
            try:
                import achv as _A11
                _A11.bump(conn, "cum_destroy")
            except Exception:
                pass
            success = "1"
            if RW.gift_row(reply_sid) is not None:
                cur = res.get("currency") or {}
                if cur:
                    # 耀晶片（32..38）用セピス特效，其余货币用物品特效
                    disp_type = 2 if any(32 <= t <= 38 for t in cur) else 5
                elif res.get("items") or res.get("roles"):
                    disp_type = 3
    else:
        import game_server as GS
        GS.log("! [破坏箱] uid=%s 没有 BreakBoxId（floor_interacts 缺数据？）"
               % uid)
    # ③⁸⁰ 続4：isLock=1（同上：IBChangeTileMovableWithLock 用 IsLcok 当
    # "可通行"；0 会让破坏后的格子依旧被寻路判定为障碍）。
    conn.push(R.C_DUNGEON,
              sint32=[[C_BREAK_BOX], [uid, kind, 1, 1]],
              strings=[[success, str(disp_type), str(reply_sid)]])
    # 一次性：用完从地图抹掉（不然再点第二次客户端会崩协程卡死——
    # 见 USED_INTERACTS 头注释）。成功/失败都算用掉。
    # ⚠️ 514 必须**延迟**（2026-10-11：立刻抹会杀掉 0.5s 后才开播的破坏音效，
    # 用户报"音效不见了"——见 push_remove_later 头注释）。
    _mark_used(conn, uid)
    push_remove_later(conn, uid, kind, 4.0)


def _mira_chest_refusal(conn, uid):
    """这次采掘是"无键的米拉宝箱"？→ 应在推通用交互应答前拦下（晚⑬）。

    判定：动态米拉箱（interact_info.mira）、未用过、库存无「古ぼけた鍵」。
    调用方（S_INTERACT）据此回 enable=0 的应答 + 触发器失败弹窗并 return——
    enable=1 会让客户端把箱子 Status=true（"已开"外观+开箱动画）。
    """
    try:
        info = interact_info(conn, uid) or {}
        if not info.get("mira"):
            return False
        if interact_used(conn, uid):
            return False
        import items as _ITK
        return _ITK.count(conn, CHEST_KEY_IID) < 1
    except Exception:
        return False


def _on_salvage(conn, uid):
    """采掘点/宝箱（Kind=3）：SalvageId -> 奖励组 -> 回 515 + 发奖。

    515 载荷（SalvageHandler 反编译）：
      strargs = [salvageId, success("1"/"0"), GiftBoxResultInfo json, luck]
      GiftBoxResultInfo = {"currency":{type:amt}, "item":{id:amt},
                           "role":{id:amt}} —— 客户端只拿它刷消息栏，
      实际入账由服务器这里做。
    失败判定：salvage_group._failRate（百分数，0=必成功）。
    """
    import rewards as RW
    import random
    info = interact_info(conn, uid) or {}
    if interact_used(conn, uid):
        # 已用掉（防连点/重生对象再点）：回"失败+空结果"。
        # ⚠️ strargs[0] 必须是**真实存在的 salvage id**——客户端 SalvageHandler
        # 无条件 AddInfo(id)，随后 DisplayLog 要按 id 查 salvage_group 行；
        # 回 "0" 会走到 GetRow(0) 的未定义路径（2026-10-14 晚⑩ 现场）。
        _sid = int(info.get("salvage") or 0) or 22009
        conn.push(R.C_DUNGEON, sint32=[[C_SALVAGE], []],
                  strings=[[str(_sid), "0", "", "0"]])
        push_remove_later(conn, uid, KIND_SALVAGE, 1.5)
        return
    salv_id = int(info.get("salvage") or 0)
    mira = int(info.get("mira") or 0)
    if not salv_id:
        import game_server as GS
        GS.log("! [采掘] uid=%s 没有 SalvageId（floor_interacts 缺数据？）"
               % uid)
        # 回一个真实存在的 salvage id（22009=七曜宝箱）——回 "0" 客户端查表
        # 未定义（同上）；载荷=失败空包，无副作用。
        conn.push(R.C_DUNGEON, sint32=[[C_SALVAGE], []],
                  strings=[["22009", "0", "", "0"]])
        return
    fail = 0
    import design
    sg = design.table("salvage_group").get(str(salv_id)) or {}
    fail = int(sg.get("_failRate") or 0)
    success = random.randint(1, 100) > fail
    res = None
    if success:
        if mira:
            # ミラ宝箱（晚⑧）：内容 = ミラ（wiki 实锤）。开箱**必须**有「古ぼけた鍵」。
            # ⚠️ 2026-10-14 晚⑬（用户："应该在开之前就阻止玩家开箱并弹窗提示
            # （原版就是如此），如果像你这样做玩家不小心点到了把箱子开了，后面
            # 拿到钥匙回来也开不了宝箱"）——"回 515 失败空包显示'何も入っていない'"
            # 的方案废除（观感=打开了空箱）。**原版机制（设计表实锤）**：
            #   salvage_group._prepareTrigger = 56301，条件 = 背包 item 112 ≥ 1；
            #   失败触发器 _triggerFailTriggerId = 56900，动作 = _aSysMsgId 1170
            #   「アイテム『古ぼけた鍵』が必要です。」。
            # 服务器推 **C_TRIGGER [0, 56301]（trigger failed）** → 客户端
            # GlobalTriggerFailChecker 自动 SendTriggerCmd(56900)（S_TRIGGER 256）
            # → h_trigger 回 [1, 56900] → GlobalShowSysMsgHandler 弹 1170 确认框。
            # **不推 515**（不播任何"开箱/空箱"结果）、不标记、不抹除——箱子保持
            # 原样；拿到钥匙（怪掉落/重建楼层）后回来照样能开。
            try:
                import items as _ITK9
                _have_key = _ITK9.count(conn, CHEST_KEY_IID) >= 1
            except Exception:
                _have_key = True     # 库存模块异常别把开箱堵死（退化旧行为）
            if not _have_key:
                conn.push(R.C_TRIGGER, uint32=[[512], [0, 56301]])
                import game_server as GS3
                GS3.log("> [采掘] 宝物庫宝箱 uid=%s 无「古ぼけた鍵」→ 触发 56301 "
                        "失败（客户端弹出 1170 提示；箱子不动）" % uid)
                return
            try:
                _ITK9.take(conn, CHEST_KEY_IID, 1)
            except Exception:
                pass
            res = {"currency": {16: mira}, "items": {}, "roles": {}}
        elif salv_id in SEPITH_OF_SALVAGE:
            # 七曜回廊的可破坏物（晚⑧；③⁷⁷e 换皮；③⁷⁷g 木箱+日版本双倍）：
            # 只出对应副本的耀晶片，数量 = **100~200 随机**（用户口径）。
            # ③⁷⁷g：从**日版本**进本（instance 124-130「○セピスの日ドロップUP」）
            # 的局 = 2×（wiki：ドロップ率と大晶にUP，1000~4000 vs 500~2000）。
            import event_dungeon as _EDD
            _day = int(conn.state.get("dungeon_instance") or 0) \
                in _EDD.DAY_INSTANCES
            res = {"currency": {SEPITH_OF_SALVAGE[salv_id]:
                                random.randint(200 if _day else 100,
                                               400 if _day else 200)},
                   "items": {}, "roles": {}}
        else:
            gid = SALVAGE_FALLBACK.get(salv_id, salv_id)
            res = RW.resolve_group(gid)
            if res is None:
                import game_server as GS2
                GS2.log("! [采掘] %s 无掉落数据（giftbox/itemdrop 均无）"
                        % salv_id)
        if res is not None:
            RW.grant_result(conn, res, tag="采掘 %s" % salv_id)
            # 日間「上級挑戦」9150「探索で150個素材を集める」
            #   = 探索中入账的物品数（采掘/破坏箱；每天累计）
            try:
                import achv as _A9
                n = sum(int(v) for v in (res.get("items") or {}).values())
                if n:
                    _A9.on_daily(conn, "d_material", n)
                # 隠し4「オブジェクトブレイカー」（采掘点也算迷宫内オブジェクト）
                _A9.bump(conn, "cum_destroy")
            except Exception:
                pass
    payload = {"currency": {}, "item": {}, "role": {}}
    if res:
        payload = {"currency": {str(k): v for k, v in
                                (res.get("currency") or {}).items()},
                   "item": {str(k): v for k, v in
                            (res.get("items") or {}).items()},
                   "role": {str(k): v for k, v in
                            (res.get("roles") or {}).items()}}
    conn.push(R.C_DUNGEON, sint32=[[C_SALVAGE], []],
              strings=[[str(salv_id), "1" if success else "0",
                        _json(payload), "0"]])
    # 一次性：用完从地图抹掉——否则再点第二次时客户端队列为空，
    # Display() 的 Dequeue 抛 InvalidOperationException 卡死整个副本
    # （见 USED_INTERACTS 头注释）。成功/失败都算用掉（一个点只挖一次）。
    # ⚠️ 延迟推 514：立刻抹会把拾取动画/音效一起砍掉（同破坏箱）。
    # 2026-10-12 深夜10（用户："采集物在动画过后延迟了一会才消失"）：3.0s
    # 太长——采掘动画 ~1s，1.5s 正好"动画刚完就抹"。
    _mark_used(conn, uid)
    push_remove_later(conn, uid, KIND_SALVAGE, 1.5)


def _on_use_skill(conn, arg, strs):
    """副本里放"回复魔法"（DungeonSkillMenu：アーツ里 cost_dungeon>0 的）。

    客户端链路（反编译 DungeonSkillMenu + PlayerDungeon.UseSkill）：
        OnTargetClick -> UseSkill(skillId, casterUid, castees)
        -> S_DUNGEON cmd16：intargs=[skillId]，strargs=[json [[casterUid],[目标uid...]]]
    服务器**必须回 272（REPLY_SKILL）**：strargs[0] = List<RoleUpdate> json
    （{"hp":N,"ep":N,"cp":N}，可缺省、可为 null —— 客户端按**位置**套到
    TeamRoles：下标 0-3 先发、4-7 替补，见 PlayerRole.UpdateTeamRoles）。
    客户端 SkillHandler 收到后派发事件 9/22 复位使用状态。
    **不回 = 玩家点完一点反应都没有**（2026-10-11 实机"回复魔法不生效"的根因）。

    血量账本 = conn.state["role_hp"]（[115] 血量记录，下标 = Order = 队位）。
    上限用 role_hp_max（[115] 各值历史最大——客户端 MaxHp 含装备/石英加成，
    服务器算不出精确值，用见过的最大值近似；满血时不会溢出）。
    回复量 = design power × 2（原版公式在服务器侧无从考证；保证可见）。
    power=0 的（セレスティアル，走 add1 状态）保底按 600 算。
    EP 不扣（服务器没有角色 EP 账本；客户端 EnergyEnough 只管"够不够放"）。
    """
    import json as _j
    skill_id = int(arg[0]) if arg else 0
    caster_uid, targets = "", []
    try:
        if strs and strs[0] and strs[0][0]:
            pair = _j.loads(strs[0][0])
            if pair and pair[0]:
                caster_uid = str(pair[0][0])
            if len(pair) > 1 and pair[1]:
                targets = [str(u) for u in pair[1]]
    except (ValueError, IndexError, TypeError):
        pass
    import game_server as GS
    row = DUNGEON_ARTS.get(str(skill_id))
    if not row:
        # 表外的技能（非副本回复魔法/未来新增）：回空列表让 UI 复位，不发数值
        conn.push(R.C_DUNGEON, sint32=[[C_USE_SKILL], []], strings=[["[]"]])
        GS.log("! [dungeon] UseSkill：skill=%s 不在 dungeon_arts 表（已回空）"
               % skill_id)
        return
    # uid -> 队位：先发（deploy）+ 替补（team_sub），与 [115] 的 Order 对齐
    import player_data as PD
    order_of = {}
    for i, rid in enumerate(PD.deploy_ids(conn)):
        u = PD.base_uid_of(conn, rid)   # 含覚醒变身 uid 覆写
        if u:
            order_of[u] = i
    for j, rid in enumerate(conn.state.get("team_sub") or []):
        u = PD.base_uid_of(conn, rid)
        if u:
            order_of[u] = 4 + j
    hp = list(conn.state.get("role_hp") or [])
    mx = list(conn.state.get("role_hp_max") or [])
    p = int(row.get("power") or 0)
    heal = (p if p > 0 else 600) * 2
    updates = {}
    lines = []
    for u in targets:
        pos = order_of.get(u)
        if pos is None:
            continue
        cur = int(hp[pos]) if pos < len(hp) else 100
        cap = int(mx[pos]) if pos < len(mx) and mx[pos] else cur
        cap = max(cap, cur)
        new = min(cur + heal, cap)
        if pos >= len(hp):
            hp += [0] * (pos + 1 - len(hp))
        hp[pos] = new
        updates[pos] = {"hp": new}
        lines.append("%s: %s->%s" % (u, cur, new))
    conn.state["role_hp"] = hp
    # EP：施法者按设计 cost（= skill._cost_dungeon）扣——客户端 EnergyEnough
    # 只"读" EP 做门槛、从不本地扣（反编译实锤），EP 账本的主人=服务器
    # （2026-10-13 晚⑥；账本与 battle.py 共用 conn.state["role_ep"]）。
    ep_cost = int(row.get("cost") or 0)
    caster_pos = order_of.get(caster_uid)
    if ep_cost > 0 and caster_pos is not None:
        try:
            import battle as _B
            cur_ep = _B._ep_get(conn, caster_pos)
            new_ep = max(0, cur_ep - ep_cost)
            _B._ep_set(conn, caster_pos, new_ep)
            updates.setdefault(caster_pos, {})["ep"] = new_ep
            lines.append("EP %s->%s" % (cur_ep, new_ep))
        except Exception:
            pass
    n = (max(updates.keys()) + 1) if updates else 0
    arr = [updates.get(i) for i in range(n)]   # 按位置；空位 null（客户端会跳过）
    conn.push(R.C_DUNGEON, sint32=[[C_USE_SKILL], []], strings=[[_json(arr)]])
    GS.log("> [dungeon] 回复魔法 %s(%s) caster=%s +%s | %s"
           % (skill_id, row.get("name"), caster_uid or "?",
              heal, "; ".join(lines) or "无有效目标"))


# 自动探索（扫讨）道具掉落（③⁶⁰；2026-10-15 用户裁定版）：
#   基础 = 当前副本掉落列表（section._dropItemString）里的**木石系**
#          （cls 8＝原木の破片/鉱石の欠片/色キューブ）——
#          种类、稀有度**全随机**，共 **15 个**（放回抽样，可重复）。
#          ⚠️ 池 = 被扫讨那一关**自己的**名单（_on_wipe_out: srow =
#          _D.section(sec)）→ 稀有度天然按档受限。全 342 关普查实证：
#          キューブ 中≤Ⅳ（无Ⅴ）/ 上=Ⅰ-Ⅴ / 究=Ⅱ-Ⅴ（无Ⅰ）；
#          破片/欠片 随档位+站点时代抬升。sWIKI 评论的"キューブ15/木石15"
#          ＝此口径（用户勘误：不是同一种×15）。食材（cls 0）不抽
#          （2026-10-15 用户裁定"破片/欠片/キューブのみ"）；推荐状 cls 9
#          同理不抽。
#   + 20% 概率附加**一件饰品**（cls 4）；+ 40% 概率附加**一个石英**
#     （cls 6/7/15）。99/97 两种券同公式。
# （sWIKI 自动探索段："アクセサリーやクオーツなどのドロップ素材の入手"）
_ITEM_CAT = None


def _item_cat():
    """item_catalog.tsv → {id: (name, cls)}（进程内缓存一次）。"""
    global _ITEM_CAT
    if _ITEM_CAT is None:
        _ITEM_CAT = {}
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "item_catalog.tsv"), encoding="utf-8") as f:
                for line in f:
                    if line.startswith("#") or not line.strip():
                        continue
                    p = line.rstrip("\n").split("\t")
                    if len(p) >= 3 and p[0].isdigit():
                        _ITEM_CAT[int(p[0])] = (p[2], int(p[1]))
        except (OSError, ValueError):
            pass
    return _ITEM_CAT


def _wipe_out_drop_items(srow, ticket):
    """自动探索的道具掉落：{itemId: n}。规则见上方注释（用户裁定版）。
    返回空表仅当掉落列表异常（调用方照常发 281 空报告）。"""
    try:
        import random
        cat = _item_cat()
        ds = str(srow.get("_dropItemString") or "")
        ids = [int(x) for x in ds.split(",") if x.strip().isdigit()]
        cls = lambda i: cat.get(i, ("", 0))[1]          # noqa: E731
        pool = [i for i in ids if cls(i) == 8]          # 木石系（破片/欠片/キューブ）
        if not pool:                                    # 数据缺 class 时兜底
            pool = [i for i in ids
                    if cls(i) not in (0, 4, 6, 7, 9, 15)] or list(ids)
        accs = [i for i in ids if cls(i) == 4]
        quartz = [i for i in ids if cls(i) in (6, 7, 15)]
        if not pool:
            return {}
        out = {}
        for _ in range(15):                             # 基础 15 个全随机
            i = random.choice(pool)
            out[i] = out.get(i, 0) + 1
        if accs and random.random() < 0.20:             # +20% 饰品一件
            i = random.choice(accs)
            out[i] = out.get(i, 0) + 1
        if quartz and random.random() < 0.40:           # +40% 石英一个
            i = random.choice(quartz)
            out[i] = out.get(i, 0) + 1
        return out
    except Exception:
        return {}


def _on_wipe_out(conn, arg):
    """扫讨（扫荡券）：立即完成一个**已通关**（评价 S）的探索地。

    客户端链路（PanelDungeonSelect，⑮⁵ 2026-10-15 用户："有扫荡券扫荡不了
    刚通关的东柏斯街道"）：
      扫讨按钮 isEnabled = section.Score == "S"（列表 "11" = rank_of 的
      历史最佳评价；⑮⁸ 评价系统后 = 真评价）
      → ShowWipeOutTickSelect（券列表 = section 行 _wipe_out_tickets）
      → 确认（CheckerArgs：AP/券数）→ SendWipeOut -> cmd 25
         intargs = [selectInstance, selectSection, ticketId]
      → 服务器回 **REPLY_WIPE_OUT(281)** strargs[0]=GiftBoxResultInfo json
        （ReplyWipeOutHandler -> 事件 41 -> CReportData(DungeonRush) 报告）。
    服务器侧：券 id ∈ section._wipe_out_tickets 且背包有券 → 扣 1 张 +
    扣 AP（section._ap_ticket，与进本同源）+ クリアボーナス（分隊経験
    _expValue + dgn_result 翻牌礼包，与摸球通关同源）。
    门槛不满足 → 回空报告（客户端 ErrCode 恒 0，没有错误分支）+ 日志。
    """
    import game_server as GS
    empty = '{"currency":{},"item":{},"role":{}}'
    # arg = [selectInstance, selectSection, ticketId]（SendWipeOut 实参顺序）
    try:
        sec = int(arg[1]) if len(arg) > 1 else 0
    except (TypeError, ValueError):
        sec = 0
    try:
        ticket = int(arg[2]) if len(arg) > 2 else 0
    except (TypeError, ValueError):
        ticket = 0
    import design as _D
    import items as _IT
    srow = _D.section(sec) or {}
    tickets = [int(x) for x in (srow.get("_wipe_out_tickets") or []) if int(x)]
    best = rank_of(conn, sec)          # ⑮⁸：历史最佳评价（旧档已通关 → "S"）
    have = _IT.count(conn, ticket) if ticket else 0
    if best != "S" or ticket not in tickets or have < 1:
        conn.push(R.C_DUNGEON, sint32=[[C_WIPE_OUT], []], strings=[[empty]])
        GS.log("! [扫讨] 拒绝 sec=%s ticket=%s（评价=%r tickets=%s 持券=%s）"
               % (sec, ticket, best, tickets, have))
        return
    _IT.take(conn, ticket, 1)
    ap = int(srow.get("_ap_ticket") or 0)
    if ap > 0:
        try:
            import energy as _E
            _E.spend(conn, 1, ap)
        except Exception:
            pass
    xp = int(srow.get("_expValue") or 0)
    if xp > 0:
        try:
            import leveling as _LV
            _LV.grant(conn, xp)
        except Exception:
            pass
    # 2026-10-27 用户第 7 条：扫讨日版本副本时，礼包耀晶片同样 2×
    try:
        import event_dungeon as _EDW
        _dayw = int(arg[0]) in _EDW.DAY_INSTANCES if arg else False
    except (TypeError, ValueError, IndexError):
        _dayw = False
    _ptype, gj, res, _rid = explore_clear_bonus(sec, day=_dayw)
    # ③⁶⁰ 道具掉落：自动探索应给「アクセサリーやクオーツなど」+ キューブ/木石
    # （见 _wipe_out_drop_items 考证注释；旧实现只发耀晶片=漏）。
    drops = _wipe_out_drop_items(srow, ticket)
    tot = {"currency": dict((res or {}).get("currency") or {}),
           "items": dict((res or {}).get("items") or {}),
           "roles": dict((res or {}).get("roles") or {})}
    for iid, n in drops.items():
        tot["items"][iid] = int(tot["items"].get(iid, 0)) + int(n)
    if res:
        try:
            import rewards as _RW
            _RW.grant_result(conn, res, tag="扫讨 %s" % sec)
        except Exception:
            pass
    if drops:
        try:
            import rewards as _RW2
            _RW2.grant_result(conn, {"currency": {}, "items": drops,
                                     "roles": {}},
                              tag="扫讨掉落 %s" % sec)
        except Exception:
            pass
    if res or drops:
        gj_final = _json({
            "currency": {str(k): v for k, v in tot["currency"].items()},
            "item": {str(k): v for k, v in tot["items"].items()},
            "role": {str(k): v for k, v in tot["roles"].items()}})
    else:
        gj_final = empty
    conn.push(R.C_DUNGEON, sint32=[[C_WIPE_OUT], []], strings=[[gj_final]])
    GS.log("> [扫讨] sec=%s ticket=%s → 券-1 AP-%s 分隊経験+%s 礼包=%s 掉落=%s"
           % (sec, ticket, ap, xp, (gj[:60] or "(无)"),
              (str(drops) if drops else "(无)")))


def _event_rows_for_instance(inst):
    """该 instance 对应的 event_dungeon 设计行 [(event_id, row), ...]。

    同一个 instance 可能有多行（subtype 1/0 或旧 id 别名），解锁条件相同。
    """
    import event_dungeon as ED
    out = []
    for eid, row in (ED._load() or {}).items():
        try:
            if int(row.get("instance") or 0) == int(inst):
                out.append((int(eid), row))
        except (TypeError, ValueError):
            continue
    return out


def _event_instances_for_section(section):
    """哪些事件副本 instance 的楼层链包含该 section（含曜日别名 124-130）。"""
    import event_dungeon as ED
    out = []
    try:
        for i in (ED._event_sections() or {}):
            try:
                if int(section) in ED.sections_of(i):
                    out.append(int(i))
            except (TypeError, ValueError):
                continue
        for i in ED.DAY_INSTANCE_ALIAS:
            try:
                if int(section) in ED.sections_of(i):
                    out.append(int(i))
            except (TypeError, ValueError):
                continue
    except Exception:
        pass
    return out


def _event_entry_allowed(conn, inst, section):
    """活动/特殊副本进本校验：(ok, reason)。

    客户端可以改包直接发任意 [instance, section]。这里复核：
      * section 必须属于某个事件副本的楼层链（event_sections.json）；
      * 该节设计 _unlock_cost > 0 时，必须有未过期的 evt_unlock 记录
        （handlers cmd21/41 用「イベントの鍵」解锁后写入）。
    instance 可以谎报（发个非事件 instance + 事件 section），所以候选
    事件副本由 **section 反查**，不只信 inst；常時/曜日别名共用同一节时
    任一解锁即放行（同一份楼层）。
    未登记/查不到设计行时放行（fail-open，避免把面板本身弄坏）。
    """
    import event_dungeon as ED
    try:
        s = int(section)
    except (TypeError, ValueError):
        return True, ""
    cand = []
    if ED.is_event_instance(inst):
        if s not in ED.sections_of(inst):
            return False, "section %s 不在事件副本 %s 的楼层链" % (s, inst)
        cand.append(int(inst))
    for i in _event_instances_for_section(s):
        if i not in cand:
            cand.append(i)
    if not cand:
        return True, ""                      # 不是事件 section
    now = int(time.time())
    unlocks = conn.state.get("evt_unlock") or {}
    for ci in cand:
        secs = ED.sections_of(ci)
        if s not in secs:
            continue
        i0 = secs.index(s)
        rows = _event_rows_for_instance(ci)
        if not rows:
            return True, ""                  # 没有设计行 → 不拦
        for eid, row in rows:
            costs = list(row.get("unlock_cost") or [])
            try:
                cost = int(costs[i0] or 0) if 0 <= i0 < len(costs) else 0
            except (TypeError, ValueError):
                cost = 0
            if cost <= 0:
                return True, ""              # 免费节
            exp = int(((unlocks.get(str(eid)) or {}).get(str(i0))) or 0)
            if exp > now:
                return True, ""              # 付费节且解锁未过期
    return False, "事件 section %s 未解锁（需先用イベントの鍵）" % s


def entry_allowed(conn, inst, section):
    """S_ENTER 的服务端复核（安全审计 2026-10-30）。返回 (ok, reason)。

    只拦**可重复刷取**的入口，剧情/考试/训练等未在探索地表登记的 section
    一律放行：
      * 普通探索地：站点门 + 逐级推进（explore_unlock.section_enabled），
        且 AP 不足时拒绝进本（此类入口客户端会先自查 AP；剧情触发直进
        不经过这里，因为剧情 section 不在探索地站点表内）；
      * 活动/特殊副本：楼层链 + 用鍵解锁窗口（见 _event_entry_allowed）。

    2026-10-30 用户口径：本任务只改开发版/在线版；离线版不做这些校验。
    """
    if not SC.ONLINE_RULES:
        return True, ""
    try:
        import explore_unlock as EU
        if not EU.section_enabled(conn, section):
            return False, "section %s 未解锁（站点/前序关卡条件不满足）" % section
        if EU.site_of(section) is not None:
            import design as D2
            import energy as E2
            ap = int((D2.section(section) or {}).get("_ap_ticket") or 0)
            if ap > 0 and E2.get(conn, E2.ACTION) < ap:
                return False, "AP 不足（%s < %s）" % (
                    E2.get(conn, E2.ACTION), ap)
    except Exception:
        pass                                 # fail-open（见 explore_unlock 头注）
    try:
        return _event_entry_allowed(conn, inst, section)
    except Exception:
        pass
    return True, ""


def handler(conn, s32, strs):
    """PlayerDungeonServerCmd 的总入口（参数全在 sint32 桶里）。"""
    cmd = s32[0][0] if s32 and s32[0] else None
    arg = s32[1] if len(s32) > 1 else []

    if cmd == S_GET_LIST:
        inst = arg[0] if arg else 0
        # ⚠️ 2026-10-13 晚②：事件副本（イベント探索）的 instance 有登记时，
        # 必须回**它自己的 section 列表**——此前一律回 conn.state 里残留的
        # section（默认 51 試験会場），用户报"每个事件副本都显示实验会场"。
        # 2026-10-14 下午⑲：普通探索地同理——城镇加载时客户端发的
        # GetList(城市行 dungeon_id)（クロスベル市=12）要回**该探索地全部
        # stage 的 section 列表**（以前只回"当前 section"一条，面板上只剩
        # 上次进过的副本；用户实报，见 EXPLORE_INSTANCE_SITES 处注释）。
        import event_dungeon as _ED
        _cleared = [int(s) for s in (conn.state.get("dgn_cleared") or [])]

        def _scores_for(secs):
            return {str(int(s)): rank_of(conn, s) for s in secs}

        _secs = _ED.sections_of(inst)
        if _secs:
            conn.push(R.C_DUNGEON, sint32=[[C_LIST], [inst]],
                      strings=[[instance_list_payload_many(
                          _secs, _cleared, _scores_for(_secs))]])
        else:
            _secs_ex = explore_sections(inst)
            if _secs_ex:
                # ③⁵⁹：解锁门——站点（前置任务+分隊Lv）+ 逐级推进链。
                # 未解锁发 enable=false（客户端隐藏，解锁后下次开面板出现）。
                import explore_unlock as _EU
                _en = {s: _EU.section_enabled(conn, s) for s in _secs_ex}
                # ③⁹⁴（857）：任务进行到步3/4 时在公都列表顶部追加剧情
                # section 1010「公都地下水道」——玩家从这里进故事层
                # 65068_00000（不进普通探索地池）。
                _story = _story_sections_for_list(conn, inst)
                for _s in _story:
                    _en[int(_s)] = True
                _secs_all = list(_story) + list(_secs_ex)
                conn.push(R.C_DUNGEON, sint32=[[C_LIST], [inst]],
                          strings=[[instance_list_payload_many(
                              _secs_all, _cleared, _scores_for(_secs_all),
                              enabled=_en)]])
                import game_server as GS6
                _n_ok, _n_lk, _why = _EU.unlock_report(conn, _secs_ex)
                GS6.log("> [探索] GetList(%s)：普通探索地 %d 个 section"
                        "（%s-%s），解锁 %d / 锁定 %d%s%s"
                        % (inst, len(_secs_ex), _secs_ex[0], _secs_ex[-1],
                           _n_ok, _n_lk, ("（%s）" % _why) if _why else "",
                           ("，剧情入口 %s" % _story) if _story else ""))
            else:
                push_instance_list(conn, inst)

    elif cmd == S_WIPE_OUT:
        # 扫讨（扫荡券）：intargs=[selectInstance, selectSection, ticketId]
        _on_wipe_out(conn, arg)

    elif cmd == S_ENTER:
        inst = arg[0] if arg else 0
        section = arg[1] if len(arg) > 1 else 0
        # 事件副本没带 section（客户端某些路径传 0）→ 用登记表的第一节
        if not section:
            import event_dungeon as _ED2
            _secs2 = _ED2.sections_of(inst)
            if _secs2:
                section = int(_secs2[0])
        # 客户端挑的 section 只要不是 0 就照它进；是 0 就用当前探索地/默认的。
        # ★ 2026-10-30 安全审计：section 来自客户端，必须服务端复核
        #   （未解锁探索地 / 活动副本未付鍵 / AP 不足）。不合法 → 只写日志，
        #   不回 256（客户端停在准备画面，不会进本）。详见 entry_allowed。
        _gm_bypass = bool(conn.state.pop("gm_enter_bypass", 0))
        if section and not _gm_bypass:
            # 2026-10-31 好友共斗：私人活动房间成员/instance 复核。
            try:
                import private_event as _PE
                _ok_p, _why_p = _PE.entry_allowed(conn, inst, section)
                if not _ok_p:
                    import game_server as _GSP
                    _GSP.log("! [安全] 拒绝私人活动进本 instance=%s "
                             "section=%s：%s" % (inst, section, _why_p))
                    return
            except Exception:
                pass
            _ok_e, _why_e = entry_allowed(conn, inst, section)
            if not _ok_e:
                import game_server as _GSE
                _GSE.log("! [安全] 拒绝进本 instance=%s section=%s：%s"
                         % (inst, section, _why_e))
                return
        floor = dict(DEFAULT_FLOOR)
        if section:
            floor["section"] = section
        elif conn.state.get("dungeon_section"):
            floor["section"] = int(conn.state["dungeon_section"])
        conn.state["dungeon_section"] = floor["section"]
        # 在副本内标记（in_dungeon：探索中获得的物品进リュック）
        if inst:
            conn.state["dungeon_instance"] = int(inst)
        # 进本楼层：**同一副本**才读存档续层值（检查点"从当前位置继续"，
        # dungeon_floor_idx 在 SAVE_KEYS）。⚠️ 2026-10-13 晚⑤ 实机修复
        # （用户："风探索地入场直达 BOSS 层，没有普通层"）：旧版只凭 idx
        # 续层——上一个副本（例：計略の森 摸到第 2 层后断线/直接换本）的
        # 层号会漏进新副本，clamp 到最后一层 = 落地就是 BOSS 层。
        # 现在用 dungeon_floor_key="instance:section" 绑定：
        #   同键（重连/检查点恢复同副本）→ 续层；不同键（新副本）→ 从 0 起。
        _fkey = "%s:%s" % (int(inst or 0), int(floor["section"]))
        _same = conn.state.get("dungeon_floor_key") == _fkey
        # ⑮⁸ 评价账目：新一局（非重连续玩）清"战斗不能 / Boss 回合"记录。
        if not _same:
            conn.state.pop("dungeon_ko", None)
            conn.state.pop("dungeon_boss_turns", None)
            conn.state.pop("dungeon_continue", None)   # コンティニュー记录
            # ③⁷⁹j 防重复战斗账（上一局打死的怪 uid；新一局同 uid 会重新出现）
            conn.state.pop("dungeon_mob_done", None)
            conn.state.pop("dungeon_mob_floor", None)
            # 2026-11-01：新探索地不继承上一局的 CP（同探索地换层才继承）
            conn.state.pop("dungeon_cp", None)
            # 2026-11-01 用户第 8 条：dead_mobs / used_interacts 现在进
            # SAVE_KEYS（重登续玩评价保留上一层的击破数），**新一局**必须
            # 清掉——否则同 section 抽到同名楼层会少怪/少采集点。
            conn.state.pop("dead_mobs", None)
            clear_used_interacts(conn)
        # 二层链副本（宝物庫/みっしぃ/普通探索地）：**新一局**要重抽第一层池图——
        # 清掉上一局的残留抽签（同一次访问的重进 _same 保留，floors_of 沿用）。
        if (int(floor["section"]) in TWO_FLOOR_RUNS
                or str(int(floor["section"])) in _explore_runs()) and not _same:
            conn.state.pop("dungeon_floor_name", None)
            conn.state.pop("dungeon_floor_names", None)   # 探索地多层抽签（③⁶⁰）
        fl = floors_of(conn)      # ← 二层链抽签由 floors_of 落账（[池图, BOSS]）
        if _same:
            _saved = int(conn.state.get("dungeon_floor_idx") or 0)
            # ⚠️ 2026-10-31：楼层链改短后（計略の森 5 普通层 → 普通+BOSS），
            # 旧存档的 idx=2 仍在链长内会被 clamp 到最后一层 = 一进本就是 BOSS。
            # 越界（或负数）一律视为新一局，从 0 层开始；合法续层才保留。
            if 0 <= _saved < len(fl):
                idx = _saved
            else:
                idx = 0
                conn.state.pop("dungeon_floor_names", None)
        else:
            idx = 0
        # 新一局清掉上一局的副本内编成覆盖（EditDeployment → cmd23）。
        if not _same:
            conn.state.pop("dungeon_team_order", None)
        conn.state["dungeon_floor_key"] = _fkey
        conn.state["dungeon_floor_idx"] = idx
        # 楼层：section_floors.json 的真实楼层（每 section 一套，见 build_section_floors.py）
        floor["name"] = fl[idx]
        # 进本消耗 AP：section 的 _ap_ticket（EnergyType.Action=1）。
        # 2026-10-10 用户核对：**所有副本都要扣**（section 51 考试场设计就是 15 点，
        # 面板也显示 15）——之前"剧情副本不扣"是开发期豁免，已去掉。
        # ★ 2026-11-02 用户第 2 条：AP 改为**客户端确实建好楼层**
        #   （S_REPLY_GAME_START=18）时才真正扣，见 charge_entry_ap。
        #   旧版在 S_ENTER 就扣：客户端一直不回 18（加载失败/卡住）时玩家
        #   重点出击 → 每点一次扣一次，体力被扣光却始终没进去（在线版实锤
        #   101→56→11）。这里只登记待扣；同一 floor_key 重试/重连不重复登记。
        try:
            import design as _D
            srow = _D.section(floor["section"]) or {}
            _ap = int(srow.get("_ap_ticket") or 0)
            if _ap > 0:
                _pend = conn.state.get("dungeon_ap_pending") or {}
                _paid = conn.state.get("dungeon_ap_paid_key")
                if str(_paid or "") != _fkey and \
                        str(_pend.get("key") or "") != _fkey:
                    conn.state["dungeon_ap_pending"] = {
                        "key": _fkey, "ap": _ap,
                        "section": int(floor["section"] or 0)}
                    import game_server as _GSA
                    _GSA.log("> [探索] 登记进本 AP 待扣 %s（%s），"
                             "等客户端 18 楼层建好" % (_ap, _fkey))
        except Exception:
            pass
        # 古ぼけた鍵（晚⑨）：宝物庫进本发 3 把（item 112「探索地用鍵」注释 +
        # wiki"ダンジョン開始時に3個"）。**判定 = 手上一把都没有就补**，不用
        # _same —— 晚⑮ 实机：服务器重启后 dungeon_floor_key（"108:3203"）残留
        # 存档，再进本被当"重连续层" → 3 把不发（用户"进副本就发放的钥匙
        # 不见了"）。有键时（正常续玩/真断线重连，键还在包里）不重复发。
        # 离开时回收（strip_chest_keys：退本/通关/撤退三个出口）。
        if int(floor["section"]) in MIRA_SECTIONS:
            try:
                import items as _ITK
                if _ITK.count(conn, CHEST_KEY_IID) < 1:
                    _ITK.grant(conn, CHEST_KEY_IID, CHEST_KEY_ON_ENTER)
                    import game_server as _GSK
                    _GSK.log("> [探索] 宝物庫发古ぼけた鍵 x%d（section=%s）"
                             % (CHEST_KEY_ON_ENTER, floor["section"]))
            except Exception:
                pass
        push_enter(conn, inst, floor=floor)
        # 剧情：进门时把 quest 102 推成第 1 步（没接任务就不动）
        import quests as Q2
        Q2.on_dungeon_enter(conn)
        # 封门（launch=4000X 的故事门）：延迟等楼层建好后统一打开。
        # 冷加载实测 ~24s，所以 5/15s 都可能落空 —— 35s 兜底；主通道是
        # 楼层就绪的 ReplyGameStart（cmd18，见下面的分支）。
        import threading as _th
        def _open_gates():
            try:
                open_story_gates(conn)
            except Exception:
                pass
        for _delay in (5.0, 15.0, 35.0):
            _t = _th.Timer(_delay, _open_gates)
            _t.daemon = True           # 别拖住进程退出（离线自测会调 S_ENTER）
            _t.start()
        conn.state.pop("gate_repush_ts", None)
        # 注：fired_interact_triggers（板/进层场景已播名单）**不**在进本时清
        # ——这些"提示/遭遇"场景每次连接只播一遍，重进楼层不重复。

    elif cmd == S_INTERACT:
        # s32 = [uid, kind, x, y]
        # str[0] = [salvaging, simpleBattle, strikeFirst]
        #   （客户端 RMAttackPrepare.SendToServer 里拼的：
        #     simpleBattle = PlayerDungeon.EnableSimpleBattle ? "1" : "0"）
        uid = arg[0] if len(arg) > 0 else 0
        kind = arg[1] if len(arg) > 1 else 0
        sargs = strs[0] if strs else []
        simple = sargs[1] if len(sargs) > 1 else "0"

        # ③⁷⁹j 防重复战斗（2026-10-17 用户："探索地有时候会重复进两次战斗"）。
        # 客户端 RMAttackPrepare 偶发对同一只怪连发两包 S_DUNGEON cmd2
        # （实机：19:06:37/39 uid=101000307；19:09:05/11 uid=101000106——
        # 第二包甚至在第一场打赢发奖之后才到）。服务器以前照单全收 → 连开
        # 两场战斗（第二场凭空再打一只已死的怪、白拿奖励/评价计数）。
        # 这里**整包忽略**（连 258 都不回，否则客户端又把怪加进战斗队列）：
        #   * 战斗进行中（in_battle）= 第一包已经开打；
        #   * 本局这只怪已击破（dungeon_mob_done，push_end_battle 记账）= 等
        #     1.5s 的 514 抹除期间又飘来一包。
        if kind == KIND_MOB:
            _fl = _cur_floor(conn)
            _done = _mob_done_for(conn, _fl)
            _why = None
            if conn.state.get("in_battle"):
                _why = "战斗进行中"
            elif str(uid) in _done:
                _why = "已击破待抹除"
            if _why:
                if _why == "已击破待抹除":
                    # 补推 514，让客户端尽快把这只怪从地图上清掉
                    push_remove_interact(conn, uid, kind, 1)
                import game_server as _GSJ
                _GSJ.log("! [dungeon] 忽略重复战斗请求 uid=%s（%s，floor=%s）"
                         % (uid, _why, _fl))
                return

        # ⚠️ 2026-10-14 晚⑬修（用户："还是把箱子开掉了…点完交互按钮就应该弹出
        # 提示，并且宝箱维持原样"）：**无键的米拉宝箱必须在推通用应答之前拦下**。
        # 通用 push_interact 发的是 [uid, kind, 0, 1]（enable=1）——客户端
        # ReplyInteractHandler → InteractiveHandler → HandleInteractiveArgument
        # → UpdateInteractiveState → `Status=enable` → Trigger() →
        # AnimeStatus=true → **箱子被翻成"已开"并播开箱动画**（客户端
        # output_log 的 SALV-GUARD 现场证据：OnSalvageComplete 跑过）。
        # 正确姿势：回 **uid=0 的空应答**——ReplyInteractHandler 照常派发
        # OnInteractReply（回合机解锁、玩家不卡），而 InteractiveHandler 按 uid
        # 找对象：uid=0 不存在 → 完全无副作用（不翻状态、不进更新表、
        # 不播任何动画，客户端两处 TryGetValue 守卫实锤）。再推 56301 失败 →
        # 客户端自动弹 1170。直接 return——不走 _on_salvage（有键才进那里扣键开箱）。
        if kind == KIND_SALVAGE and _mira_chest_refusal(conn, uid):
            push_interact(conn, 0, kind, is_lock=0, enable=0)
            conn.push(R.C_TRIGGER, uint32=[[512], [0, 56301]])
            import game_server as GS5
            GS5.log("> [采掘] 宝物庫宝箱 uid=%s 无「古ぼけた鍵」→ 拦下（空应答+弹 1170，"
                    "箱子零改动）" % uid)
            return

        # ★ 传送地板（2026-11-01 二次修）：534 必须在 258 **之前**发。
        # 客户端时序（反编译）：258 -> ReplyInteractHandler -> Dispatch(1)
        # -> RMInteractivePrepare.OnInteractReply -> Transfer ->
        # RMInteractiveTrigger.OnStateEnter -> InteractiveActive ->
        # DisplayInteract(PerformTiming.InteractiveTrigger) —— 这一步会**当场**
        # 把当时 CommandCollection 里的指令建成协程；之后才到的 534
        # （PCSetUnitPosition）只被加进集合，等 OnFinish 的 ClearCommand 清掉，
        # 结果就是踩板完全没反应（实机 21:51:45/47 两踩均无动作）。
        # 先发 534：PCSetUnitPosition 入集合 -> 258 进来后再一起执行。
        _warp_tgt = 0
        if kind in (KIND_PRESSURE, KIND_TRIGGER, KIND_SWITCH):
            _warp_tgt = warp_target(_cur_floor(conn), uid)
            if _warp_tgt:
                push_player_transport(conn, uid, _warp_tgt)
                import game_server as _GSw0
                _GSw0.log("> [dungeon] 传送地板 %s -> %s（floor=%s，534 先发）"
                          % (uid, _warp_tgt, _cur_floor(conn)))

        # 先回 258：对怪是 RoleCtrl.AddBattle（排进战斗队列）；
        # 对球/门等是 UpdateInteractiveState（触发机关演出）
        if kind == KIND_ENTRANCE:
            # 2026-11-01（long021 3x 跑图实报）：普通探索地还有怪没清时，
            # 玩家先撞到关底球 → 旧逻辑直接推进/结算，客户端「0/1」与
            # 「球已开」状态错乱卡死。这里回**空交互**（uid=0, enable=0），
            # 不播球动画、不推进；玩家清完怪再摸即可。
            _left = _explore_mobs_left(conn)
            _done = _mob_done_for(conn)
            if _left and not _done:
                push_interact(conn, 0, kind, is_lock=0, enable=0)
                try:
                    import game_server as _GSm
                    _GSm.log("! [探索] 关底球未清怪（floor=%s，剩余 %s，"
                             "本层已击破 0 只）-> 拦下"
                             % (_cur_floor(conn), _left))
                except Exception:
                    pass
                return
            # 关底球：所有楼层（含最终层）enable=1，统一播 open 放大；
            # 最终层随后由 259 结算收尾（2026-10-19 用户实报最终层不放大）。
            _en = _entrance_reply_enable(conn)
            push_interact(conn, uid, kind, is_lock=0, enable=_en)
            try:
                import game_server as _GSe
                _GSe.log("> [探索] 关底球 258 enable=%s（uid=%s，第%s层）"
                         % (_en, uid,
                            int(conn.state.get("dungeon_floor_idx") or 0) + 1))
            except Exception:
                pass
        else:
            push_interact(conn, uid, kind)

        if kind == KIND_GATE:
            # 玩家摸门 = 自愈时机：顺手把剧情门全部重推一遍（客户端重建过
            # floor 场景、此前推送丢了的情况都在这覆盖）。0.5s 延迟让本扇
            # 门的应答先把回合机演出流程走完，再叠批量状态更新。
            import time as _t
            now = _t.time()
            if now - float(conn.state.get("gate_repush_ts") or 0) > 10:
                conn.state["gate_repush_ts"] = now
                schedule_gate_push(conn, 0.5)
            import game_server as GS
            GS.log("> [dungeon] 门交互 uid=%s（已回 258 enable=1）" % uid)
            # quest 102 第 5 窗口：考试会场－2 的门格 9_6 = 猟兵终局点——
            # 摸门 = 开门 + 拉剧情（AVG 10125），剧情完接 60101 战斗
            # （同一格，先剧情后战斗，用户对照视频定稿）；20053 封门 /
            # 门后指定格子为兜底。
            maybe_fire_boss_point(conn, uid)

        if kind == KIND_MOB:
            conn.state["dungeon_mob_uid"] = uid
            # 记下开战所在层：胜利记账按层分桶（同一 uid 可能出现在多层）
            conn.state["dungeon_mob_floor"] = _cur_floor(conn)
            conn.state["battle_won"] = False
            spec = mob_spec_for(conn, uid)
            if simple == "1":
                # 突进/简易战斗模式（玩家在副本界面自己开的）
                # 敌人定义进 state，收尾时按同一套奖励引擎结算（exp/耀晶片）
                if spec:
                    conn.state["battle_mobs"] = spec
                    conn.state.pop("battle_rewarded", None)
                    conn.state.pop("battle_reward_json", None)
                # ★ 2026-10-30 安全审计：只有简易战斗模式才接受 cmd19
                #   （S_SIMPLE_BATTLE，会直接发奖励）。普通战斗进行中改包
                #   发 cmd19 旧实现会白拿一场奖励 —— 见下面分支的守卫。
                if SC.ONLINE_RULES:
                    conn.state["simple_battle"] = 1
                push_simple_battle_init(
                    conn, spec["group"] if spec else MOB_GROUP_ID)
                _auto_win(conn, uid)
            else:
                # 正常模式：走完整战斗（和野外/剧情同一个 PlayerBattle 流程），
                # 敌人是**地图上这只怪**对应的战斗角色
                import battle as B
                B.run_auto_battle(conn, spec)

        elif kind in (KIND_PRESSURE, KIND_TRIGGER, KIND_SWITCH):
            # 压力板/触发区/开关：launch = 剧情事件（quest 102 第 4 步救出靠它），
            # TriggerId = 板自带的剧情触发器（AVG 提示/遭遇对话等，见
            # _fire_interact_trigger 的考证注释）。
            info = interact_info(conn, uid) or {}
            import quests as Q2
            Q2.on_plate(conn, info.get("launch"), floor=_cur_floor(conn))
            _fire_interact_trigger(conn, uid, info)
            # 传送地板的 534 已在 258 之前发（见上面 _warp_tgt 块）；
            # 这里不再重复发 —— 重复的 PCSetUnitPosition 会留在客户端
            # 指令集里，等下一次交互才执行，反而错乱。

        elif kind == KIND_BREAKBOX:
            # 破坏箱：BreakBoxId -> 奖励组（见 _on_break_box）
            _on_break_box(conn, uid)

        elif kind == KIND_SALVAGE:
            # 岩石/宝箱（采掘）：SalvageId -> 奖励组（见 _on_salvage）
            _on_salvage(conn, uid)

        elif kind == KIND_ENTRANCE:
            _on_entrance(conn, uid)

    elif cmd == S_USE_SKILL:
        # 副本"回复魔法"（见 _on_use_skill）：intargs=[skillId]，
        # strargs=[json [[casterUid],[目标uid...]]]
        _on_use_skill(conn, arg, strs)

    elif cmd == S_LEAVE_PRESSURE:
        # [uid, kind] —— 玩家离开压力板，回 273 让它复位
        uid = arg[0] if len(arg) > 0 else 0
        kind = arg[1] if len(arg) > 1 else 0
        push_leave_pressure(conn, uid, kind)

    elif cmd == S_SIMPLE_BATTLE:
        sub = arg[0] if arg else 0
        # ★ 2026-10-30 安全审计：cmd19 会直接结算胜利奖励，必须确认本场
        #   确实是简易战斗（S_INTERACT simple="1" 时置旗标）。普通战斗
        #   进行中改包发 [1]/[2] 旧实现会直接白拿奖励。
        if SC.ONLINE_RULES and sub in (SB_PLAYER_ATTACK, SB_TURN) \
                and not conn.state.get("simple_battle"):
            import game_server as _GSS
            _GSS.log("! [安全] 非简易战斗的 S_SIMPLE_BATTLE[%s] -> 忽略" % sub)
            return
        if sub in (SB_PLAYER_ATTACK, SB_TURN):
            # 没有真正的战斗计算：玩家一动手就判胜收尾（奖励同完整战斗，
            # reward_json 幂等，auto_win 之后再触发不会重复发）。
            reward = None
            if conn.state.get("battle_mobs"):
                try:
                    import battle as _B
                    reward = _B.reward_json(conn, True)
                except Exception:
                    reward = None
            push_simple_battle_end(
                conn, SB_RESULT_WIN,
                reward or {"items": {}, "sepiths": {}, "exps": {}, "death": 0})
        elif sub == SB_RETREAT:
            push_simple_battle_end(conn, SB_RESULT_RETREAT)
        elif sub == SB_CONTINUE:
            conn.push(R.C_DUNGEON, sint32=[[C_SIMPLE_BATTLE], [SBR_CONTINUE]],
                      strings=[[]])
        # SB_LEAVE / SB_ENEMY_ATTACK 不用管

    elif cmd == S_TEAM_ORDER_MODIFY:
        # 同一个 cmd23 有两个来源：EditDeployment 的副本内编成（带下标）
        # 和旧客户端的关底球动画结束（无参数）。带下标必须回 532，否则
        # 保存编成的 loading 永不关闭（2026-11-01 实报）。
        if arg:
            _on_team_order_modify(conn, arg)
        else:
            _on_entrance_done(conn)

    elif cmd == S_TICK:
        pass                            # 回合心跳，不回也没事

    elif cmd == S_RETREAT:
        # 撤退（2026-10-11 晚：用户报"进探索地无法撤退"——cmd7 从没接）。
        # 回 259 Retreat(3)：客户端 BeginResult 对 Retreat 播失败动作 +
        # panel_dungeon_complete 惩罚卡（UICompletePenalty.InitPenalty 直接读
        # Data.ItemLost —— result_payload 已带 "60" 空表），播完自动 ExitGame 回城。
        # ⚠️ 2026-10-13 晚⑤（用户："探索地即使撤退评价也是 S"）：
        # 评价章 = UICompleteRating.Rating = 259 的 rank 字符串，只认 S/A/B/C/D
        # （UICompleteRating.InitRating 反编译，其它值 Log.Error + 无章）。
        # result_payload 恒回 "S"（通关用），撤退是未通关 → **"D"**。
        # 战果 JSON 照样给（惩罚卡记录行需要完整 ResultData）。
        try:
            _rank, rjson, gjson = result_payload(conn)
        except Exception:
            rjson, gjson = "", ""
        push_reward(conn, GAME_RETREAT, section_id=cur_section(conn),
                    rank="D", result_json=rjson, gift_json=gjson)
        clear_used_interacts(conn)
        conn.state.pop("dead_mobs", None)     # 已击破怪账（2026-11-01 第 8 条）
        conn.state.pop("dungeon_cp", None)   # 撤退=本次探索结束，CP 继承作废
        conn.state.pop("in_dungeon", None)
        conn.state.pop("resume_state", None)
        # 撤退 = 本次访问结束：楼层进度作废（同上，防残留到下次进本）
        conn.state.pop("dungeon_floor_idx", None)
        conn.state.pop("dungeon_floor_key", None)
        conn.state.pop("dungeon_floor_name", None)   # 二层链抽签（晚⑪）
        conn.state.pop("dungeon_floor_names", None)  # 探索地多层抽签（③⁶⁰）
        clear_entry_ap(conn)                         # 本局 AP 记账作废（下一局重扣）
        strip_chest_keys(conn)                       # 古ぼけた鍵离本回收（晚⑨）
        try:
            import items as _IT9
            _IT9.move_rucksack_to_storage(conn)     # 撤退：リュック搬回倉庫
        except Exception:
            pass
        import game_server as GS3
        GS3.log("> [探索] 撤退 -> 259 Retreat(3)（惩罚面板）")

    elif cmd == S_EXIT:
        try:
            import items as _IT8
            _IT8.move_rucksack_to_storage(conn)     # 离开副本：リュック搬回倉庫
        except Exception:
            pass
        # 离开副本后不再属于当前私人活动房间；下次从活动面板进会重新 start。
        # 若本次已通关而结算回调没来得及删房（如退本很快），这里兜底结束房主
        # 房间，保证回城后能重新选择挑战状。
        if conn.state.pop("event_room_cleared", None):
            try:
                import private_event as _PEe
                _PEe.finish_for_master(conn)
            except Exception:
                pass
        conn.state.pop("event_dungeon_key", None)
        conn.state.pop("event_dungeon_instance", None)
        push_exit(conn)

    elif cmd == S_REPLY_GAME_START:
        # 客户端进场景后回"游戏开始"，服务器发 276 收尾（内容为空即可）。
        # ★ 2026-11-02 用户第 2 条：这一刻客户端已经把楼层建好，才真正
        #   扣进本 AP（S_ENTER 只登记 pending；不回 18 就不扣）。
        charge_entry_ap(conn)
        conn.push(R.C_DUNGEON, sint32=[[C_GAME_START], []], strings=[[]])
        # 断线续玩：楼层建好后的钩子（v1 只清标记；后续续战在这里做）。
        try:
            import resume_state as _RSf
            _RSf.on_floor_ready(conn)
        except Exception:
            pass
        conn.state.pop("dungeon_is_reconnect", None)
        # ⭐ 这一刻 = 楼层已经建好（客户端 SubSceneFloor.OnReplyGameStart ->
        # BeginTrigger），此前的一切定时推送都可能落在加载窗口里丢掉。
        # 在这里重推剧情门状态才是必达的（1s/4s 两次保稳）。
        schedule_gate_push(conn, 1.0)
        schedule_gate_push(conn, 4.0)
        # quest 102 窗口补推（救出/猟兵场景的板在原版深层楼层，单层 mock 里
        # 进到这个深度时兜底补播；见 quests.on_floor_ready_102）。
        try:
            import quests as Q2
            Q2.on_floor_ready_102(conn)
            # quest 857 公都地下水道のネズミ退治：进入 instance 22 时驱动
            # 故事层 65068_00000 的剧情链（步3 12724 → 步4 12725）。
            Q2.on_floor_ready_857(conn)
        except Exception:
            pass
        # quest 455 行方不明の学芸員：③⁸⁹e 起按用户口径改为**在城镇点
        # 145503 一步步播放**（含 50064/50109 两段漏播），不再由进本驱动。
        # quests.on_floor_ready_455 保留但不再调用，避免同一链在副本内重复播。
