"""
战斗系统的服务端实现。

客户端流程（逆向自 Game.Player.Battle.PlayerBattle）：
    服务器推 StartBattle(201)  ->  HandleServerStart
        用 DataSegment<BattleInput> 收整包，SetBattleRole() + InitBattle()
        -> Event.Dispatch(2)  ->  SceneExploration.OnBattleStart
        -> 切到 battle 子场景，加载 scene_b{battleSceneId}
    服务器推 StartTurn(211)    ->  开始回合，客户端出招
    客户端发 Attack(101) 等    ->  服务器算完推结果

关键约束（踩过的坑都在这）：
  * PlayerBattleServerCmd/ClientCmd 的形状是
        uint32[0]=cmd  /  sint32[0]=参数  /  strings[0]=数据
    三个桶**缺一不可**，少一个 pop_* 就 IndexOutOfRange，被 poll 吞掉后静默卡死。
  * InitBattle 会做 new List<int>(battleInput.totalMobIds) 和
    battleInput.timeline.timelineInfos —— 这两个字段为 null 直接 NRE。
  * BoardDataSet(battleKind) 会 sceneSetTable[battleKind]，
    battleKind 必须是 battle_scene 表 SceneSetTable 的键（0=normal,1=enemy,2..6=boss1..5）。
  * SetBattleRole 里 mobUids[k] 和 mobIds[k] 下标对齐，长度必须一样。
  * mobGroupId / mobIds 都要能在设计表里查到（mob_group / role）。
"""
import math
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import player_data as PD
import role_attrs as RA
import rpc_ids as R
import mq_effects as MQ
import battle_log as BLOG
import world_boss as WB


def _json(mapping) -> str:
    import json
    return json.dumps(mapping, ensure_ascii=False, separators=(",", ":"))


# ---- 服务端 -> 客户端 的战斗命令字（BattleRpcClientCmd）----
C2_START_BATTLE = 201
C2_END_BATTLE = 202
C2_ATTACK = 203
# Retreat 204（BattleRpcClientCmd.Retreat）——**不是 102**：102 是
# 客户端→服务器 的上行 BattleRpcServerCmd.Retreat。旧实现回了 102，
# 客户端 switch 匹配不到（default: Unknown cmd）→ 撤退流程不启动。
C2_RETREAT = 204
C2_SPELL = 205
C2_MOVE = 206
C2_WAIT = 207
C2_END_REWARD = 209
C2_SBREAK = 210
C2_START_TURN = 211
C2_CONTINUE = 212
C2_OPENING_SKILL = 218
C2_ATTR_UPDATE = 224
C2_SKILL_POLLING = 225
C2_END_TURN = 226
# レイドバトル（Challenge）累计伤害：每次造成伤害推 s32=[[累计]]（客户端
# HandleTotalDamage 设 PlayerBattle.TotalDamage；UIChallengeScore 显示）。
C2_TOTAL_DAMAGE = 227

# PollingState.PollingEnd —— SkillPolling 的 intargs[0]，
# 等于它时客户端就不再回 113 继续轮询，等 EndTurn 就行。
POLLING_END = 4

# ③⁷⁹n：开场演出技能 = design skill 100099（_skillScript=battle_battlestart，
# BSC 内含月亮/魔法阵/星环/“BATTLE START”等特效）。见 on_battle_ready。
OPENING_SKILL_ID = 100099


# ---- 取自设计表（peek_battle.py / pick_mobs3.py 验证过）----
BATTLE_SCENE_ID = 1     # battle_scene id=1：ground=scene_b01/scene_b01, normalLayout=101

# ⚠️ 怪物不能随便挑。战斗场景会按 role 的 _modelInfo -> role_model_info._battleModel
# 去拉这几个包，缺一个就是 404，战斗场景加载不出来（包名去掉模型名末尾的 _NN）：
#     art/char/artchar_{模型}
#     data/battle_asset/databattleasset_{模型}_atk
#     data/battle_asset/databattleasset_{模型}_ctk
#     ngui/atlases/nguiatlases_battle_char_{模型}
# 作者 TestData 里写的是 100101/2/3，但 100101 的模型是 nm003，手上没有。
# 这几个是 pick_mobs3.py 从"资源齐备的 102 个模型"里反查出来的 nm001 系，
# 现在只当**默认组**用（野外测试 battle_now.txt）；副本战斗用地图怪自己的
# role（servers/floor_mobs.json，见 dungeon.py）。
DEFAULT_MOB_IDS = [100025, 100026, 100125]      # role 表里的怪物 id，模型 = nm001

# 默认 MOB_GROUP_ID：mob_group id=1：_deployment=0（normal）, _combatState=4。
# 副本战斗用怪自己的 mob_group（floor_mobs.json 的 group）。
MOB_GROUP_ID = 1


def _battle_mobs(conn):
    """这一场战斗的敌人定义。

    conn.state["battle_mobs"]（副本里由 dungeon.py 按地图怪填）：
        {"roles": [21], "uids": ["101000297"], "group": 3661,
         "lv": 1, "spds": [11.0]}
    没填就是默认组（野外/测试用）。
    """
    mobs = conn.state.get("battle_mobs")
    if mobs and mobs.get("roles"):
        return mobs
    return {
        "roles": list(DEFAULT_MOB_IDS),
        "uids": ["mob-local-%d" % (i + 1) for i in range(len(DEFAULT_MOB_IDS))],
        "group": MOB_GROUP_ID,
        "lv": 1,
        "spds": [ROLE_SPD.get(m, DEFAULT_ROLE_SPD) for m in DEFAULT_MOB_IDS],
        "atk": MOB_ATK_SKILL,
    }


# ---------------------------------------------------------------------------
# 战斗站位（2026-10-10 重做：改用原版 bb_scene_b01 布局表的真实槽位）
# ---------------------------------------------------------------------------
# 原版数据链（全部从资源里挖出来核对过，见 _incoming/peek_bb_scene.py）：
#   battle_scene id=1 → data_battle_json_bb_scene_b01.unity3d
#   layout 101（normal 战斗用）:
#     Deployment 层 = 自由布阵区 rect(5,10,7x6)；Enemies 层 = [103,104,…]
#   layout 102/30X 等:
#     Players 层 = 我方固定 4 槽（layer 2）
# 我方固定槽（layer 2）：(8,10)d1 (8,7)d6 (9,9)d4 (7,8)d5
# 敌方 103 层（1 大 + 7 小，大 = 3x3 格中心 (7,4)）：
#   (7,4) (9,5) (11,8) (5,7) (8,7) (12,5) (3,5) (13,3)
# 这也与国服首测视频一致（"我方中央偏右、怪在左上"）。
#
# ⚠️ 站位表放外置文件 servers/deploy_positions.json —— 改完下一场战斗即
# 生效，**不用重启服务器**（每次开战现读）：
#     {"allies": [[x,y,dir], …], "enemies": [[x,y,dir], …]}
# dir = BbDirection（1=Front 4=Right 5=Left 6=Back）。方向只影响开场一瞬：
# 战斗初始化时客户端会对每个单位 LookAt 最近的敌人自动转向。
DEFAULT_ALLY_SLOTS = [(8, 10, 1), (8, 7, 6), (9, 9, 4), (7, 8, 5)]
DEFAULT_ENEMY_SLOTS = [(7, 4, 1), (9, 5, 1), (11, 8, 1), (5, 7, 1),
                       (8, 7, 1), (12, 5, 1), (3, 5, 1), (13, 3, 1)]
_DEPLOY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "deploy_positions.json")


def deploy_slots(side, default):
    """读外置站位表（deploy_positions.json 的 side 数组）；没有/坏了用默认。"""
    import json as _j
    try:
        with open(_DEPLOY_FILE, encoding="utf-8") as f:
            seq = _j.load(f).get(side) or []
        out = []
        for item in seq:
            if len(item) >= 2:
                out.append((int(item[0]), int(item[1]),
                            int(item[2]) if len(item) > 2 else 0))
        if out:
            return out
    except (OSError, ValueError, TypeError):
        pass
    return list(default)


# 编成（S_ROLE 266）自定义站位（2026-10-17 用户实报"编成界面改变战斗站位无效"）：
# 客户端 EditDeployment 的布阵格 = 7 列（item = y*7 + x，x∈0..6）；layout 101
# 的自由布阵区 rect(5,10,7x6) —— 格 (gx,gy) → 战场坐标 **(5+gx, 10+gy)**。
# 玩家没编成过（state 无 deploy_slots）才回落 deploy_positions.json 的固定槽。
def _ally_battle_slots(conn):
    raw = (conn.state.get("deploy_slots") or []) if conn is not None else []
    out = []
    for i in range(0, len(raw) - 1, 2):
        try:
            gx, gy = int(raw[i]), int(raw[i + 1])
        except (TypeError, ValueError):
            break
        if not (0 <= gx <= 6 and 0 <= gy <= 5):
            break
        # ③⁷⁹p（2026-10-18 用户："进入战斗后我方角色都应面朝敌方"）：
        # 敌人恒在我方低 y 侧（敌方槽 y≤8；我方部署区 y=10..15）。
        # 面朝 -Z（= 低 y）对应 BbDirection.Back = 6。旧代码沿用固定布阵层
        # 的 d（1/6/4/5 混用），实机就是四个人各朝各的。
        out.append((5 + gx, 10 + gy, 6))
    return out


def _ally_cells_raw(conn, n=None):
    """我方所有出战 Order 的**固定/自定义**落点（不因敌人挪动）。

    只定义 4 个先发槽（layout 101 的 layer 2）。替补 Order 4-7 没有设计
    槽位；旧版兜底 (8,8+j) 会撞上固定槽 (8,10)/(9,9) 和敌方 (8,7)，
    表现为"人堆里冒出一只怪"。这里把替补放进部署区 rect(5,10,7x6) 的
    空格，且保证所有我方格子互不重复。
    """
    if conn is not None:
        custom = _ally_battle_slots(conn)
    else:
        custom = []
    slots = list(custom) if custom else list(
        deploy_slots("allies", DEFAULT_ALLY_SLOTS))
    if n is None:
        try:
            n = int(enemy_first_order(conn)) if conn is not None else len(slots)
        except Exception:
            n = len(slots)
    n = max(int(n), len(slots))
    used = set()
    for x, y, _d in slots:
        used.add((int(x), int(y)))
    out = []
    taken = set()
    for i in range(n):
        if i < len(slots):
            x, y, d = slots[i]
            x, y = int(x), int(y)
        else:
            x, y, d = None, None, 6
        if x is None or (x, y) in taken:
            # 先按 row-major 扫部署区；跳过其它固定槽与已占用格
            pick = None
            for cy in range(10, 16):
                for cx in range(5, 12):
                    if (cx, cy) not in taken and (cx, cy) not in used:
                        pick = (cx, cy)
                        break
                if pick:
                    break
            if pick:
                x, y = pick
            elif x is None:
                x, y = 8, min(16, 10 + i)
        taken.add((x, y))
        out.append((x, y, 6))
    return out


def _enemy_cells_raw(conn):
    """本场敌方实际占用的原始格子（外置表 + 战斗工具自定义站位）。"""
    e = deploy_slots("enemies", DEFAULT_ENEMY_SLOTS)
    if conn is None:
        return [(int(x), int(y), int(d)) for x, y, d in e]
    try:
        mobs = _battle_mobs(conn)
        n = len(mobs.get("roles") or []) or len(e)
        pos = list(mobs.get("positions") or [])
    except (TypeError, ValueError, AttributeError):
        return [(int(x), int(y), int(d)) for x, y, d in e]
    out = []
    for k in range(n):
        x, y, d = (7, 4 + k, 1)
        if k < len(e):
            x, y, d = int(e[k][0]), int(e[k][1]), int(e[k][2])
        if k < len(pos):
            try:
                x, y = int(pos[k][0]), int(pos[k][1])
                if len(pos[k]) > 2 and int(pos[k][2]):
                    d = int(pos[k][2])
            except (TypeError, ValueError, IndexError):
                pass
        out.append((x, y, d))
    return out


def _safe_enemy_slots(conn):
    """敌方落点：绝不放我方格子/部署区，且敌人之间不重叠。

    2026-11-01 用户第 5 条（第一章困难第 1 关"红圈里生成一只怪"）：
    默认敌方第 5 槽 (8,7) 与我方固定第 2 槽 (8,7) 同格。上一版把**我方**
    挪走，敌人留在红圈/人堆里；正确做法是保留原版我方槽位，改挪敌人。
    """
    raw = _enemy_cells_raw(conn)
    if conn is None or not raw:
        return raw
    players = _ally_cells_raw(conn)
    player_cells = {(int(x), int(y)) for x, y, _d in players}

    def _blocked(x, y, used):
        if (x, y) in used or (x, y) in player_cells:
            return True
        # 部署区 rect(5,10,7x6) = 红圈；敌人不能刷在玩家布阵区
        if 5 <= x <= 11 and 10 <= y <= 15:
            return True
        return False

    base = list(_enemy_cells_raw(None))
    used = set()
    out = []
    for x, y, d in raw:
        x, y = int(x), int(y)
        if _blocked(x, y, used):
            pick = None
            # 先用外置表里其它空槽（离玩家远、按原顺序）
            for bx, by, bd in base:
                if not _blocked(int(bx), int(by), used):
                    pick = (int(bx), int(by), int(bd))
                    break
            # 外置表也用完了：以原格为中心找最近空格（先低 y 敌半场）
            if pick is None:
                for r in range(1, 12):
                    cand = []
                    for dx in range(-r, r + 1):
                        for dy in range(-r, r + 1):
                            if max(abs(dx), abs(dy)) != r:
                                continue
                            nx, ny = x + dx, y + dy
                            if not (0 <= nx <= 16 and 0 <= ny <= 16):
                                continue
                            if _blocked(nx, ny, used):
                                continue
                            cand.append((nx, ny))
                    cand.sort(key=lambda p: (p[1], abs(p[0] - x), p[0]))
                    if cand:
                        pick = (cand[0][0], cand[0][1], 1)
                        break
            if pick:
                x, y, d = pick
        used.add((x, y))
        out.append((x, y, d))
    return out


def _enemy_deploy_cells(conn):
    """本场敌方实际占用的格子（安全化后的位置）。"""
    return [(int(x), int(y)) for x, y, _d in _safe_enemy_slots(conn)]


def _avoid_enemy_overlap(conn, slots):
    """兼容旧调用：安全化后敌人已避开我方，返回原槽位。"""
    return list(slots)


def _ally_slot(conn, order):
    """我方某 order 的出生/归位坐标：自定义编成优先，回落外置固定表。"""
    i = int(order)
    if i < 0:
        return (8, 8, 0)
    slots = _ally_cells_raw(conn)
    if i >= len(slots):
        slots = _ally_cells_raw(conn, i + 1)
    return slots[i]


def deployment_map(conn):
    """map_deployment：键 = 角色在 BattleRoles 里的下标。

    InitBattle 里是 CreateBatRoleProperty(BattleRoles[j], j)，而
    BattleRoleProperty.Order 就是 j；战斗初始化时 BbDataConverter.GetRoleDeploymentInfo(order)
    **直接查 BattlePacket.DeploymentInfos**（= 这个 map_deployment），
    查不到就 return null，紧接着 AppearSetter.Appear 里
    `appearUnit.Deployment.Center = deploymentInfo.Center` 立刻 NullReferenceException，
    战斗场景虽然加载完了但角色摆不下去。

    BattleRoles 的顺序是：TeamRoles[0]（先发）+ TeamRoles[1]（替补）+ 敌人。
    这里给 0~15 都留位置，多出来的键没人查，不影响。
    站位 = 原版槽位表（见上面注释），来自 deploy_positions.json。
    """
    mobs = _battle_mobs(conn)
    n = len(mobs["roles"])
    # ⚠️ 2026-10-16 修（helper 调查 D）：敌方起始 = enemy_first_order（先发+
    # 替补，含"满编时坐替补席的助っ人"）——旧实现用 len(先发)，有替补助っ人
    # 时敌方站位整体错一格。
    n_player = enemy_first_order(conn)
    allies = _ally_cells_raw(conn, n_player)
    enemies = _safe_enemy_slots(conn)
    out = {}
    for i in range(n_player):           # 我方：自定义编成（266）优先，固定槽回落
        x, y, _d = allies[i] if i < len(allies) else (8, 8 + i, 0)
        # ③⁷⁹p：开场全员面朝敌方（BbDirection.Back = 6 = -Z / 低 y 侧）。
        out[str(i)] = {"position": {"x": x, "y": y}, "direction": 6}
    for k in range(n):                  # 敌人：安全落点（避开我方/部署区）
        x, y, d = enemies[k] if k < len(enemies) else (7, 4 + k, 0)
        out[str(n_player + k)] = {"position": {"x": x, "y": y}, "direction": d}
    for i in range(16):                 # 没写到的位置补上，谁查都不会拿到 null
        out.setdefault(str(i), {"position": {"x": 8, "y": 8}, "direction": 0})
    return out


# ---- AT（Action Time）时间轴：与客户端逐位对齐 ----
#
# 客户端的真实模型（TimeLineCtrl，反编译 100598+）：
#   CalcDelay(tarry, Spd) = floor(tarry * 100 / clamp(Spd,0,130), 4)
#   出手后：该单位 Delay += CalcDelay(技能 tarry, 自己的 Spd)，再整体减最小值。
#   Spd = RoleData.SetBaseRole/SetRoleGrow/SetRoleFormula 重建后的整数
#         （装备/石英/衣装/潜在力全算进去），见 role_attrs.py。
#   tarry：普攻/战技/S技 = design skill 的 _delay；アーツ = _spellDelay；
#          道具 = item 的 _delay；移动/待机 = 20。
#
# 2026-10-17 用户报"AT 预览说下一次还是我动，放完战技变敌方动"：
# 旧服务器用固定 1000/Spd 和固定基准延迟、还发**绝对值**，客户端每回合
# CheckNeedSync 都对不上 → Restart 时间轴 → 预览和实际打架。现在两边同一公式、
# 服务器保存的也是归一化（队首 = 0）延迟。
ROLE_SPD = {
    201: 15.163410186767578,    # 旧兜底值（RA 查不到时用）
    302: 15.424359321594238,
    100025: 15.0,
    100026: 15.0,
    100125: 18.0,
}
DEFAULT_ROLE_SPD = 15.0
ATB_INIT_TARRY = 20.0       # 开场所有人先走一个 tarry 20 决定初始顺序
ATB_DEFAULT_TARRY = 30.0    # 技能表查不到时的兜底（design 最常见 _delay=30）
ATB_MOVE_TARRY = 20.0       # RPCMove / RPCStandby 的 GetTarry(20f)

# ---- 月曜日世界BOSS（2026-10-25 用户 docx）----
MONDAY_BOSS_ROLE = 990300
MONDAY_ARTS = (24604, 121, 123)     # ユグドラシエル / クレスト / アダマスガード
MONDAY_GUARD_STATUS = {1: 8041, 2: 8043}   # 物理無効 3回 / 5回（已在 design_6）
MONDAY_PHASE2_STATUS = 200604       # 二阶段本体图标（新 status 行）
MONDAY_DEBUFF_CASES = {
    517, 519, 521, 523, 525, 527, 529, 531, 533, 535, 537,
    539, 541, 673, 675, 677, 679, 681, 683, 685, 687, 689,
    691, 693,
}
MONDAY_BASIC_CASES = {
    1024, 1025, 1040, 1041, 1042, 1043, 1045, 1046,
    1047, 1048, 1056, 1088,
}


def _client_base_spd(conn, order):
    """客户端该单位当前的整数 Spd（不含公会 SPD% 加成）。"""
    rid = order_role(conn, order)
    if rid is not None:
        try:
            uid = PD.base_uid_of(conn, rid)
            s = RA.spd(conn, rid, uid)
            if s:
                return int(s)
        except Exception:
            pass
        return int(round(ROLE_SPD.get(rid, DEFAULT_ROLE_SPD)))
    mobs = _battle_mobs(conn)
    idx = int(order) - enemy_first_order(conn)
    try:
        rid = int((mobs.get("roles") or [])[idx])
    except Exception:
        rid = 0
    # ③⁸⁸（用户第 5 条）：测试战斗 spec 写死的 SPD 必须优先。
    # 旧实现无条件用 RA.mob_spd(rid, lv)，GM 工具里把 SPD 改成 100
    # 也完全被忽略 → 要等 7、8 轮才轮到敌方。
    if mobs.get("spd_override"):
        try:
            arr = mobs.get("spds") or []
            if 0 <= idx < len(arr) and arr[idx] is not None:
                return max(1, int(round(float(arr[idx]))))
        except Exception:
            pass
    if rid:
        try:
            s = RA.mob_spd(rid, int(mobs.get("lv", 1) or 1))
            if s:
                return int(s)
        except Exception:
            pass
    try:
        return int(round(float((mobs.get("spds") or [])[idx])))
    except Exception:
        return int(round(DEFAULT_ROLE_SPD))


def _atb_spd(conn, order):
    """ATB 用的 Spd = 客户端 Spd ×（公会 SPD% + 状态 SPD%，仅我方）。

    公会 SPD% 必须在开场 115 时用 224 把同一个整数推给客户端（见
    apply_guild_battle_bonus），否则两边的 CalcDelay 又对不上。
    ③⁷⁹n：状态 SPD% 同理——_sync_status_attrs 推 224 的同时会把 ATB
    的 u[1] 改成同一个值，两边用同一份 Spd。"""
    spd = _client_base_spd(conn, order)
    if int(order) < enemy_first_order(conn):
        pct = float(_gb(conn, "spd_pct") or 0)
        flat, bpct = _attr_mods(conn, int(order))
        flat = dict(flat)
        pct += float(bpct.get(10, 0))
        _pt = _fx_party_at(conn, order)
        pct += float((_pt.get("attr_pct") or {}).get(10, 0))
        flat[10] = float(flat.get(10, 0)) + float(
            (_pt.get("attr_flat") or {}).get(10, 0))
        if pct or flat.get(10):
            spd = spd * (100.0 + pct) / 100.0 + float(flat.get(10, 0))
        # 2026-10-29 改造词条「疾風」：ATB Spd +6/条。
        try:
            spd += float(_eq_trait_bonus(conn, int(order)).get("wind_spd") or 0)
        except Exception:
            pass
    return max(1, int(round(spd)))


def _atb_tie(u):
    return int(u[3]) if len(u) > 3 else 0


def _normalize_atb(units):
    """整体减最小值（客户端 UpDateDelay 同语义），并重排同延迟的顺序号。

    第 4 位 `tie` 对应客户端的 TimeLineData.ID：出手者克隆体在预览里
    ID += 10000 → 同延迟时排最后。每轮重排后按位次重新编号。"""
    if not units:
        return
    mn = min(int(u[2]) for u in units)
    if mn:
        for u in units:
            u[2] = int(u[2]) - mn
    ordered = sorted(units, key=lambda u: (int(u[2]), _atb_tie(u)))
    for i, u in enumerate(ordered):
        if len(u) > 3:
            u[3] = i
        else:
            u.append(i)


def _atb_units(conn):
    """服务器的出手队列（ATB）。

    每个单位一条 [order, spd, delay, tie]，delay 越小越先动。
    出手一次之后 delay += CalcDelay(tarry, spd)（见 _advance_atb）。"""
    mobs = _battle_mobs(conn)
    # 公会 SPD%（2026-10-17）：ATB 建立在 battle_input 阶段（早于 passive_inject），
    # 这里按需先算一次加成。
    if "guild_bonus" not in conn.state:
        conn.state["guild_bonus"] = _guild_battle_bonus(conn)
    units = []
    spds = {}
    for i, _rid in enumerate(player_starter_roles(conn)):
        spd = _atb_spd(conn, i)
        spds[i] = spd
        units.append([i, spd, RA.calc_delay(ATB_INIT_TARRY, spd), len(units)])
    n_mob = len(mobs.get("roles") or [])
    first = enemy_first_order(conn)
    for k in range(n_mob):
        o = first + k
        spd = _atb_spd(conn, o)
        spds[o] = spd
        units.append([o, spd, RA.calc_delay(ATB_INIT_TARRY, spd), len(units)])
    conn.state["battle_spd"] = spds
    _normalize_atb(units)
    return units


def _timeline_infos(units):
    """把 ATB 转成客户端认的 SyncTimeline 结构。

    字段（RpcTimelineInfo）：order / id / delay。
      * delay —— 离该单位行动还差多少（**已归一化：队首 = 0**）。
      * id    —— 排完序后的位次 + 1。客户端 InitTimeLine -> Sort 会把 ID 覆盖成
                 队内下标 0..n-1，CheckNeedSync 又拿它跟服务器的 id-1 对账，
                 所以服务器的编号必须跟"按 delay 排完"的顺序一致。
    同延迟按 tie（= 客户端 ID 的对应物）排。
    """
    ordered = sorted(units, key=lambda u: (int(u[2]), _atb_tie(u)))
    return {"timeline_infos": {
        str(u[0]): {"order": u[0], "id": i + 1, "delay": int(u[2])}
        for i, u in enumerate(ordered)}}


def _atb_order(conn):
    """按当前 delay 排出出手顺序，返回 order 列表。"""
    units = conn.state.get("atb") or []
    return [u[0] for u in sorted(units,
                                 key=lambda u: (int(u[2]), _atb_tie(u)))]


def _advance_atb(conn, order, tarry=None, use_bonus=True):
    """某个单位出手完，按客户端同一公式推进它的 delay。

    tarry 缺省 = 30（普攻/战技常见值）；アーツ开始咏唱传 spell_delay，
    移动/待机传 20。Rush（AT 奖励 case 21 / NoDelay）时 tarry 强制 0
    ——客户端 GetTarry 也是读 FirstATBonusData.IsNoDelay。"""
    units = conn.state.get("atb") or []
    u = next((x for x in units if x[0] == order), None)
    if u is None:
        return
    t = ATB_DEFAULT_TARRY if tarry is None else float(tarry)
    if use_bonus and _at_bonus_front_case(conn) == 21:
        # ⚠️ 客户端 TimeLinePerformCmd 的 GetTarry 在 HandleEndTurn 里
        # AddATBonusData（弹队首）**之后**执行，实际读到的 IsNoDelay 是
        # 队首之后的那一格。这里仍按"本格 Rush"（= 预览/帮助文本语义）推进：
        # 两者不一致时（恰有一格是 Rush）客户端 CheckNeedSync 会 Restart 到
        # 服务器时间轴——代价是一次 AT 条重建，换来"预览=实际"。
        t = 0.0
    u[2] = int(u[2]) + RA.calc_delay(t, int(u[1]))
    tie = max([_atb_tie(x) for x in units] or [0]) + 1
    if len(u) > 3:
        u[3] = tie
    else:
        u.append(tie)
    _normalize_atb(units)
    try:
        _monday_check_phase(conn)
    except Exception:
        pass


def timeline_payload(conn):
    """BattleInput.timeline —— 服务器下发的**初始出手顺序**。

    ⚠️ 这张表不能省。TimeLineCtrl.AddUnit 第一句就是
        if (!SingletonBase<PlayerBattle>.Instance.Timeline.ContainsKey(unit.Property.Order))
        {
            Log.Warn("AddUnit Fail! The Order: " + ...);
            return;                     // ← 单位**根本不进时间轴**
        }
    AppearSetter.Appear 对每个出场单位都会调 TimeLineManager.AddUnit，
    所以 Timeline 里缺哪个 Order，哪个单位就不在行动队列里。
    全缺（以前发的就是 "timeline": {"timeline_infos": {}}）时 _mainActionQueue 一直是空的：
      * 日志里刷 "AddUnit Fail! The Order: 0/1/2/3 doesn't in ServerTimeline!"
      * 第一击照样能打（攻击是 PerformManager 直接执行的，不查时间轴）
      * 但打完进 SituationJudgeState.OnEnter 时
            _cameraCtrl.Target = _timeLineMng.GetFirst.Doll.CameraHP;
        GetFirst 返回 null，当场 NullReferenceException，回合推进就此断掉。
    """
    conn.state["atb"] = _atb_units(conn)
    # 2026-10-29 改造词条「先手」：开场 AT +20（共鸣 I 再 +10）。
    # 必须在 BattleInput.timeline 下发之前改，客户端初始 AT 条才会一致。
    _efo0 = enemy_first_order(conn)
    for _u in conn.state["atb"]:
        try:
            _o = int(_u[0])
            if _o < _efo0:
                _shift = int(_eq_trait_bonus(conn, _o).get("wind_start_at") or 0)
                if _shift:
                    _u[2] = max(0, int(_u[2]) - _shift)
        except Exception:
            pass
    try:
        _normalize_atb(conn.state["atb"])
    except Exception:
        pass
    # 新战斗：AT 奖励队列（4 格，与 UIATBonus 的图标数一致）
    conn.state["at_bonus_queue"] = [_at_bonus_roll(conn)
                                    for _ in range(AT_BONUS_SLOTS)]
    return _timeline_infos(conn.state["atb"])


def battle_input(conn):
    """构造一份最小可用的 BattleInput。字段名对应 PlayerBattle.BattleInput 的 JsonProperty。"""
    mobs = _battle_mobs(conn)
    roles = list(mobs["roles"])
    uids = list(mobs.get("uids") or [])
    if len(uids) != len(roles):
        uids = [f"mob-local-{i + 1}" for i in range(len(roles))]
    # ③⁷⁸续（2026-10-17 レイド世界BOSS）：enemy_roles（完整 RoleData）直传。
    # SetBattleRole 会把 **mob_ids 的克隆** 与 **enemy_roles** 都加进 BattleRoles，
    # 所以走 enemy_roles 时必须把 mob_ids 置空（client_mob_ids=[]），否则场上有两只。
    if mobs.get("client_mob_ids") is not None:
        client_ids = [int(x) for x in mobs["client_mob_ids"]]
        client_uids = list(mobs.get("client_mob_uids") or [])
        if len(client_uids) < len(client_ids):
            client_uids += ["cmob-%d" % (i + 1)
                            for i in range(len(client_uids), len(client_ids))]
    else:
        client_ids = roles
        client_uids = uids
    conn.state.pop("tarry_sent", None)   # 新战斗：客户端 SkillTarryChange 为空
    _tl = timeline_payload(conn)
    return {
        # BattleType：0=Normal / 1=Arena / 2=Challenge(レイド) / 3=Conquering。
        # レイド挑战/讨伐开战时 challenge.py/conquering 会写 conn.state["battle_type"]
        # （BattleInput.UIType 靠它切 UI 皮/显示伤害计分板）。
        "type": int(conn.state.get("battle_type") or 0),
        "mob_ids": client_ids,
        "mob_uids": client_uids,
        "mob_lv": int(mobs.get("lv", 1)),
        # enemy_roles：不传（None）时客户端判 != null 直接跳过；レイド用完整
        # RoleData 传 990300-990306（含 resume=true + attribute HP 覆盖）。
        "enemy_roles": mobs.get("enemy_roles"),
        "battle_scene_id": int(mobs.get("scene") or BATTLE_SCENE_ID),
        "combat_state": 4,              # EnCombatState，与 mob_group 表一致
        "total_mob_ids": list(mobs.get("total_mob_ids") or roles),
        # InitBattle 里 new List<int>(...) 不能为 null
        "mob_group_id": int(mobs.get("group", MOB_GROUP_ID)),
        "continue": True,
        "deployment": int(mobs.get("deployment") or 0),   # = battleKind，SceneSetTable 的键
        # 撤退率：客户端 HandleDiscLock 在 RetreatRate==0 时
        # `BattleDisc.Lock(EnBattleBtn.Flee)` —— 按钮直接锁住，点击连
        # 102 都不会发（2026-10-23 实机：撤退按钮毫无反应）。
        # 本服统一 100% 放行；实际成功与否由服务器 on_player_retreat 决定。
        "retreat_rate": 100,
        "trigger_id": int(mobs.get("trigger_id") or 0),
        "now_wave": 0,
        "max_wave": 1,
        "has_next": False,
        "map_deployment": deployment_map(conn),
        # AT 奖励（回合顺序条上的加成）。**不能为空**：
        # UIATBonus.InitAT() 建完图标后直接 _info.UpdateInfo(First.Data)，
        # 而 First => Icons[0]，空列表就是 ArgumentOutOfRangeException，
        # 整个 InitUI 协程断掉，战斗界面起不来。
        # 2026-10-17：真实队列（4 格，随机）——队首 = 第一个出手单位的奖励。
        "at_bonus": [_at_bonus_data(b)
                     for b in (conn.state.get("at_bonus_queue") or [])],
        "timeline": _tl,
        # 【探针】故意带一项 cost_update。
        # HandleStartBattle 末尾会 SendRolesHpRecord()，把 _rolesHpRecord 序列化成
        # PlayerBattleServerCmd(115) 发给服务器；而 UpdateRoleData() 会往 _rolesHpRecord
        # 里追加一行 [BattleRoles[0].Hp, BattleRoles[1].Hp, ...]。
        # 所以 **这一行的长度就等于战斗单位总数**，服务器日志里直接读得到。
        # （之前 cost_update 是空列表 -> 不调用 UpdateRoleData -> 发过去的是 "[]"，什么也看不出来。）
        "cost_update": [{"role_update": {}, "role_update_by_status": {}}],
        # StartBattle 的 UpdateRoleData 走 RoleUpdate.SetToRoleData——只认非
        # int.MinValue 字段，**只带 cp 就只改 CP**。客户端建战斗单位时的
        # CP = 服务器账本：新探索地 25；同探索地下一场 = 上一场结束值。
        "roles_data_update": [
            {"role_update": {str(_o): {"cp": _cp_get(conn, _o)}
                             for _o in range(enemy_first_order(conn))},
             "role_update_by_status": {}},
        ],
        "dead_disappear": False,
        "deny_change": False,
        "can_force_retreat": False,
    }


def _battle_role_of(conn, order):
    """Order → role id（我方走 order_role，敌方走 battle_mobs.roles）。"""
    try:
        order = int(order)
        if _is_enemy(conn, order):
            idx = order - enemy_first_order(conn)
            return int((_battle_mobs(conn).get("roles") or [])[idx])
        return int(order_role(conn, order) or 0)
    except Exception:
        return 0


def _is_large_enemy(conn, order):
    """该 Order 是否大体型敌人（免疫击退/牵引等被动位移）。

    2026-10-25 用户第 3 条：「大体型敌人要有无法被动位移的效果」。
    判据 = `role_sizes.json` 的设计 `_size`（0=1x1 / 1=3x3，
    与部署/`_kb_destination` 用的是同一张表）：世界BOSS 990300、
    オークヴィラージ 100113、100128 等都是 3x3；人型 BOSS 902061、
    普通杂鱼 100204 是 1x1。
    """
    try:
        return (_is_enemy(conn, int(order))
                and _deploy_size_class(conn, order) == 1)
    except Exception:
        return False


def _battle_name(conn, order):
    return BLOG.role_name(_battle_role_of(conn, order))


def _common_atk_skill(conn, order):
    """该 Order 的普通攻击技能 id（设计行 `_commonAtk`）。

    連撃的追加 Hit 必须用**普通攻击**做短演出：继续用原战技 id 会让客户端
    把整段战技 BSC 再播一遍（用户实报「爆雷符动画播那么多次，更慢」）。
    普通攻击是该角色自己的 `_commonAtk`，客户端一定预载，动作也最短。
    """
    try:
        order = int(order)
        if _is_enemy(conn, order):
            mobs = _battle_mobs(conn)
            idx = order - enemy_first_order(conn)
            atks = [int(x) for x in (mobs.get("atk_list")
                                     or [mobs.get("atk") or MOB_ATK_SKILL])]
            if atks:
                return atks[idx] if 0 <= idx < len(atks) else atks[0]
        rid = _battle_role_of(conn, order)
        if rid:
            atk = int((role_battle_info().get(str(rid)) or {})
                      .get("atk") or 0)
            if atk:
                return atk
    except Exception:
        pass
    return 0


def _battle_skill_name(sid):
    return BLOG.skill_name(sid)


def _battle_log_begin(conn):
    """新战斗：写日志标题 + 双方名单（工具「战斗日志」页签从头显示）。"""
    # 2026-10-24：先 begin（截断 + battle id +1 + 标题），再算名单。
    # 旧实现把 _battle_mobs/player_starter_roles 放在 begin 之前；其中任何
    # 一处异常都会让整段静默跳过，日志文件里残留上一场的名单头，工具
    # 就会把 Order 名字套错（实机：世界BOSS 战把 Noelle 显示成キングバット）。
    try:
        title = "═══ 战斗开始 · %s ═══" % (
            conn.state.get("player_name") or "玩家")
        BLOG.begin(conn, title)
        mobs = _battle_mobs(conn)
        starters = list(player_starter_roles(conn))
        bench = list(bench_roles(conn))
        efo = enemy_first_order(conn)
        ppl = []
        for i, rid in enumerate(starters):
            ppl.append("Order%d %s(%s)" % (i, BLOG.role_name(rid), rid))
        if ppl:
            BLOG.emit(conn, "我方先发：" + " / ".join(ppl), kind="battle")
        if bench:
            BLOG.emit(conn, "替补：" + " / ".join(
                "%s(%s)" % (BLOG.role_name(rid), rid) for rid in bench),
                kind="battle")
        erows = []
        roles = list(mobs.get("roles") or [])
        hps = list(mobs.get("hps") or [])
        for k, rid in enumerate(roles):
            hp = (" HP%s" % int(hps[k])) if k < len(hps) and hps[k] else ""
            erows.append("Order%d %s(%s)%s"
                         % (efo + k, BLOG.role_name(rid), rid, hp))
        if erows:
            BLOG.emit(conn, "敌方：" + " / ".join(erows), kind="battle")
        BLOG.emit(conn, "战斗类型=%s  场景=%s  敌组=%s  助っ人=%s"
                  % (int(conn.state.get("battle_type") or 0),
                     int(mobs.get("scene") or BATTLE_SCENE_ID),
                     int(mobs.get("group", MOB_GROUP_ID)),
                     conn.state.get("helper_rid") or "无"),
                  kind="battle")
    except Exception as e:
        try:
            import traceback as _tb
            import game_server as GS
            GS.log("! [战斗日志] 开战名单写入失败：%s: %s\n%s"
                   % (type(e).__name__, e, _tb.format_exc()))
        except Exception:
            pass


def push_start_battle(conn):
    """按 DataSegment 协议推 StartBattle：先发片数，再发内容。"""
    # 2026-11-01 用户报「冻结异常状态跨战斗保存」：撤退/异常结束时客户端
    # 可能已经关了战斗 UI，收不到清场 514，状态池残留；下一场同 uid 的
    # 单位（训练关重打时 uid 相同）会直接带着冻结开局。上一场清场时记下
    # 的 (uid,status) 在这里补发一次 Remove（幂等，先于新单位创建）。
    for _su, _ss in (conn.state.pop("status_stale", None) or []):
        try:
            _status_remove(conn, str(_su), int(_ss))
        except Exception:
            pass
    clear_spelling(conn)          # ③⁶¹：新一场战斗，清掉上一场的咏唱账本
    conn.state.pop("pstatus", None)   # ③⁶⁷：新战斗，状态账本从头来
    conn.state.pop("role_flags", None)   # ③⁶⁷续2：旗标账本同步清（新战斗默认全 0）
    conn.state.pop("battle_kills_counted", None)   # ③⁷⁹m 讨伐计数每场只报一次
    conn.state.pop("enemy_survive", None)          # 敌方戦闘不能回避账本每场重置
    conn.state.pop("_cmd_party_flags", None)       # ③⁸⁵ Command 队伍旗标缓存
    # 2026-10-29 装备改造特殊词条：每场重算/重置。
    conn.state.pop("eq_trait_cache", None)
    conn.state.pop("eq_exec_used", None)
    conn.state.pop("eq_crit_chain_this_action", None)
    conn.state.pop("eq_at_extra", None)
    conn.state.pop("eq_indomitable_used", None)
    conn.state.pop("eq_indomitable_force_counter", None)
    _battle_log_begin(conn)
    payload = _json(battle_input(conn))
    conn.push(R.C_BATTLE, uint32=[[C2_START_BATTLE], []], sint32=[[]], strings=[["1"]])
    conn.push(R.C_BATTLE, uint32=[[C2_START_BATTLE], []], sint32=[[]], strings=[[payload]])
    # ③⁶⁷续：被动图标（battle_battlestart，S_STATUS 513）——放在 StartBattle
    # 之后发，客户端建完战斗单位才能落进状态池。
    passive_inject(conn)
    # 2026-10-21 用户第 5 条：观察面板的 伤害+/会心率/会心伤害
    try:
        _sync_observe_stats(conn)
    except Exception as _e:
        _status_log(conn, "! [观察面板] 属性推送失败：%s %s"
                    % (type(_e).__name__, _e))
    # 2026-10-21 战斗工具：敌方全场 BUFF/DEBUFF + 任意被动（状态图标同走 513）
    try:
        _apply_enemy_config(conn)
    except Exception as _e:
        _status_log(conn, "! [战斗工具] 敌方状态挂载失败：%s %s"
                    % (type(_e).__name__, _e))
    return payload


# 玩家普攻技能 id —— **必须按角色设计行的 `_commonAtk` 取**，否则客户端
# 找不到该系攻击动作资源会 "Skill:(xxx) doesn't preload" 卡演出。
#   ナハト（role 1）= 8012（oc001 系）；クロエ（role 301）= 8013（oc002 系）。
# 当前出战 = ナハト（player_data.PLAYER_ROLE id=1）。
PLAYER_ATK_SKILL = 8012
# 敌人（role 100025/100026/100125）的 _commonAtk
MOB_ATK_SKILL = 9001

# BattleRoles 的下标（= BattleRoleProperty.Order）。
#
# ⚠️ 顺序是 TeamRoles[0]（先发）+ TeamRoles[1]（替补）+ 敌人，**人数由服务器自己决定**：
#   * TeamRoles 来自 player_data.TEAM_STARTER_UIDS / TEAM_SUBSTITUE_UIDS
#   * 所以敌方的 Order 必须从 len(TEAM_STARTER_UIDS) + len(TEAM_SUBSTITUE_UIDS) 开始
# 以前这里硬编码 4/5/6，是因为误以为我方有 4 个人（战斗界面下面那 4 条 HP/EP/CP 槽
# 是**固定布局**，空槽也画，跟实际有几个人无关）。
# 那时 TEAM_STARTER_UIDS 是空的 —— 队伍顺序发的是空串，客户端压根没建队伍 ——
# 于是 BattleRoles 里只有 3 只怪，敌人实际在 Order 0/1/2，打 4/5/6 就是 3 个
# "Find Unit Fail!"。现在人数从队伍定义推出来，就不会再对不上了。
PLAYER_COUNT = len(PD.TEAM_STARTER_UIDS)
PLAYER_ORDERS = list(range(PLAYER_COUNT))
# 敌人的 Order 从"我方先发 + 替补"之后开始 —— 人数由服务器自己的队伍定义推出来。
# 数量随每场战斗的怪数变（副本里 = 1 只，野外默认 3 只），所以做成函数。
ENEMY_FIRST_ORDER = PLAYER_COUNT + len(PD.TEAM_SUBSTITUE_UIDS)
# 敌人 0 号位的默认位置（= 外置站位表第一格；攻击目标点缺省值用）。
def enemy_slot0():
    e = deploy_slots("enemies", DEFAULT_ENEMY_SLOTS)
    return (e[0][0], e[0][1])


def player_starter_roles(conn=None):
    """本场我方**先发**的 role id 列表。

    支援（helper）只有在先发**不满 4 人**时才补进先发（客户端
    PlayerRole.AddSupporter：满 4 人就进 teamRoles[1] 替补席）——
    满 4 人时它在替补、**不该出手**（用户实测：先发 4 人行动完支援
    凭空冒出来打怪，就是这里把它当成了先发）。
    """
    if conn is not None:
        roles = [int(r) for r in PD.deploy_ids(conn)]
        # 2026-11-01：副本内 EditDeployment 的编成保存（S_DUNGEON cmd23）
        # 只改**本次副本**的先后卫/先发顺序，不写城镇队伍。这里优先用
        # dungeon_team_order（dungeon.py 的 _on_team_order_modify 写入）。
        _dt = {}
        if conn.state.get("dungeon_instance") is not None:
            _dt = conn.state.get("dungeon_team_order") or {}
            if _dt.get("starters"):
                roles = [int(r) for r in _dt["starters"]]
        rid = conn.state.get("helper_rid")
        # ③⁷⁹p（2026-10-18 实机）：助っ人只在**副本内**进战斗。城镇里的
        # 客户端 TeamRoles 不含 supporter —— 实机 02:56 GM 测试战客户端
        # 115 每行 2 个数（1 玩家 + 1 敌），服务器却按 Lixia+helper 发
        # 2 人 → 敌方 Order 整体后移 1，玩家打"第 1 只敌人"时服务器
        # 当成打了 helper（伤害/微笑 AT+15/CP+30 全不触发），后续目标也
        # 各错一只。helper_rid 在离本后可能还留着，所以必须用
        # dungeon_instance 判定当前是否在副本里。
        #
        # 2026-11-01 助っ人换上场：新版 dungeon_team_order 已按客户端
        # TeamRoles 的完整下标（含助っ人）保存好位置；此时**不能**再按
        # 旧启发式补一次（否则先发/替补里会出现两只助っ人）。旧账本
        # （没有 helper_in_team 键）保持原行为。
        _dt_has_helper = bool(_dt) and ("helper_in_team" in _dt)
        if (rid and len(roles) < 4 and not _dt_has_helper
                and conn.state.get("dungeon_instance") is not None):
            # 不去重：助っ人は独立单位，和先发同角色也要各占一个 order
            # （客户端 AddSupporter 也是直接 Add）
            roles.append(int(rid))
        return roles
    return list(PD.STARTER_ROLE_IDS)


def bench_roles(conn=None):
    """客户端 TeamRoles[1]（替补席）：固定替补 + 先发满 4 人时的助っ人。

    判定用 **deploy 的原始人数**（不是 player_starter_roles —— 那个在不满 4 人
    时已经含助っ人了，用它判断会把助っ人同时算进先发和替补）。"""
    # ⚠️ 2026-10-16 修（helper 调查）：替补来源 = conn.state["team_sub"]
    # （客户端 258 EditTeam 写入，与 role sync 的 team_order_json 同源）。
    # 旧常量 TEAM_SUBSTITUE_ROLE_IDS 恒空——玩家设了正式替补时，敌方
    # 起始 Order 会少算，敌我全体号位错位。
    subs = [int(r) for r in ((conn.state.get("team_sub") or [])
                             if conn is not None else [])]
    if conn is not None:
        # 2026-11-01：副本内编成覆盖（同 player_starter_roles）。
        _dt = (conn.state.get("dungeon_team_order") or {})
        _in_dgn = conn.state.get("dungeon_instance") is not None
        if _in_dgn and _dt.get("subs") is not None:
            subs = [int(r) for r in _dt["subs"]]
        rid = conn.state.get("helper_rid")
        # ③⁷⁹p：同 player_starter_roles —— 助っ人只在副本内算进队伍。
        # 2026-11-01：新版 dungeon_team_order 已按客户端完整 TeamRoles
        # 下标保存助っ人位置，不能再补（否则助っ人可能出现两次）。
        _dt_has_helper = bool(_dt) and ("helper_in_team" in _dt)
        _n_starter = (len(_dt.get("starters") or []) if (_in_dgn and _dt)
                      else len(PD.deploy_ids(conn)))
        if (rid and _n_starter >= 4 and _in_dgn and not _dt_has_helper):
            subs.append(int(rid))
    return subs


def battle_order_roles(conn):
    """本场战斗 Order → role id（先发 + 替补，含换人后的对调）。

    用户 2026-10-23（第 1 条）：后备队员换上场后 passive/command 没加载——
    根因是 order_role 一直读静态的 deploy/team_sub，换人只对调了
    hp/cp/atb 账本，Order 对应的**角色身份**没对调。现在开战固定一张
    `battle_order_roles`，`_swap_orders` 里 a↔b 对调；order_role /
    _passive_fx_build / passive_inject 统一用它。
    """
    # 基础映射每次都按当前队伍现算（deploy/team_sub 改了立即生效），
    # 再叠加换人记录 `battle_order_swap`（{order: role}，_swap_orders 写入）。
    # 这样既能反映换人后的身份，也不会被开战时的旧快照卡住——离线测试
    # 常在 setup 之后才改 deploy；只按长度校验会在人数相同、角色不同时
    # 误用旧身份（例：_test_status S8 把先发换成 62112）。
    try:
        out = list(player_starter_roles(conn)) + list(bench_roles(conn))
    except Exception:
        out = []
    try:
        ov = conn.state.get("battle_order_swap") or {}
        if isinstance(ov, dict):
            for k, v in ov.items():
                i = int(k)
                if 0 <= i < len(out):
                    out[i] = int(v)
    except Exception:
        pass
    try:
        if out and isinstance(conn.state.get("battle_order_roles"), list):
            conn.state["battle_order_roles"] = list(out)
    except Exception:
        pass
    return out


def enemy_first_order(conn=None):
    """敌人 Order 起点 = 先发 + 替补（含"先发满 4 时的助っ人"，它在 order 4）。"""
    return len(player_starter_roles(conn)) + len(bench_roles(conn))


def enemy_orders(conn=None):
    n = len(_battle_mobs(conn)["roles"]) if conn else len(DEFAULT_MOB_IDS)
    return [enemy_first_order(conn) + i for i in range(n)]


def _empty_role_data_update():
    """一个"什么都不改"的 RoleDataUpdate。

    RoleDataUpdate 那两个字段带 [JsonConverter(LuaTableConverter)]：
    只有键**出现**时反序列化才会走到 LuaTableConverter.ReadJson（它总是
    DefaultCreator() 出一个非 null 对象）；键不出现字段就是 null，
    而客户端这边全是无保护的解引用，所以内层两个键必须显式给成 {}。
    """
    return {"role_update": {}, "role_update_by_status": {}}


def _death_update(orders):
    """把指定 Order 的 HP 打成 0。

    ⚠️ **打死人靠的是这个，不是 attackees_info 里的 diff_hp。**
    DamageArgs 只把 diff_hp 存进 `HP` 字段（`DamageArgs` 构造函数：
    `HP = info.diffHp;`），一个字都不往 RoleData 上写 —— diff_hp 只是飘字数字。
    真正改血的是 PlayerBattle.UpdateRoleData -> UpdateByNormalCast，
    它读的是服务器下发的 role_update（RoleUpdate 里 hp/ep/cp 默认 int.MinValue
    表示"这一项不改"），写回 BattleRoles[order]。
    AttackPerformCmd.OnDataUpdate 的顺序正好是：
        UpdateRoleData(cost_update)
        UpdateRoleData(roles_data_update)   ← 血在这里落地
        foreach (damages) if (Defender.Property.Hp <= 0 && !IsDeath) → 记死亡
    所以不填 roles_data_update 的话怪物血量纹丝不动，也就永远死不了、战斗永远不结束。
    """
    return {"role_update": {str(o): {"hp": 0} for o in orders},
            "role_update_by_status": {}}


def _role_update(updates):
    """把指定 Order 的 hp/cp 写成给定值（不同于 _death_update 的固定 0）。

    客户端 UpdateRoleData -> RoleUpdate.SetToRoleData 是**直接赋值**：
    字段带了值（!= int.MinValue）才写，写的就是"最终值"。
    所以服务器自己记血/CP 账本，每次发绝对值。
    血条随之更新；AttackPerformCmd.OnDataUpdate 里再检查 Hp<=0 记死亡。

    updates:  {order: {"hp": 100, "cp": 35, "ep": 40}, ...}（字段可省）
    """
    out = {}
    for o, fields in updates.items():
        item = {}
        if "hp" in fields:
            item["hp"] = int(fields["hp"])
        if "cp" in fields:
            item["cp"] = int(fields["cp"])
        if "ep" in fields:
            item["ep"] = int(fields["ep"])
        if item:
            out[str(o)] = item
    return {"role_update": out, "role_update_by_status": {}}


def attack_info(caster_order, skill_id, target_orders, target_point, damage,
                kill=True, role_update=None, cost_update=None, diffs=None,
                diffs_cp=None, diffs_ep=None, status_map=None,
                cancel_orders=None, extra_status=None, kb_map=None,
                challenge_total=None, main_skill=False, crit_orders=None,
                guard_orders=None, weak_orders=None, resist_orders=None,
                miss_orders=None, show_mob_orders=None):
    """一条 BattleAttackInfo。

    客户端 RPCBattleCmdBase.GetAttackData 的读法：
        Attacker = GetUnit(info.caster[0])        ← caster[0] 是单位的 Order
        Skill    = GetSkill(info.skill)           ← design skill 表 id
        Target   = info.target                    ← Point {x,y}
        attackeeInfo 的**键**是目标的 Order，值里 diff_hp 是飘字数字（负数）

    diffs（2026-10-13 晚，道具回复用）：{order: 飘字值}，给**正值**表示回复
    （回复技能的 Skill.IsInjured=false，客户端自动走回复样式）。
    给了 diffs 就按它逐目标发，不再用 -damage 的均一值。
    diffs_cp / diffs_ep（2026-10-13 晚⑥）：CP/EP 回复的飘字——AttackeeInfo
    本就有 show_cp_diff/diff_cp、show_ep_diff/diff_ep 字段（原版回复药就这么发），
    EP/CP 药走它们，不再借用 diff_hp。
    status_map（晚⑦，复活用）：{order: [StatusDataJSON…]} —— AttackeeInfo.status
    （List<StatusData>）。复活药必须带 {"status_change":1,"status":{"id":538,…}}：
    客户端 DamageArgs.IsResurrect（Defender 死亡 + Add + Case==Resurrect(1057)）
    → TeamCtrl.Remove/AddMember + IsDeath=false + Doll.PlayRecover()（复活演出）。
    """
    if role_update:
        rdu = _role_update(role_update)
    elif kill:
        rdu = _death_update(target_orders)
    else:
        rdu = _empty_role_data_update()
    # 技能消耗（CP/EP）走 cost_update：客户端 AttackPerformCmd.OnDataUpdate
    # 先应用它并刷新 HUD，再应用 roles_data_update（最终值）。这样 CP 的
    # 100→80（消耗）→90（命中+10）→120（微笑+30）能按顺序显示。
    cu = _role_update(cost_update) if cost_update else \
        _empty_role_data_update()
    if diffs is not None or diffs_cp is not None or diffs_ep is not None:
        hpv = diffs or {}
        cpv = diffs_cp or {}
        epv = diffs_ep or {}
        total_damage = sum(int(v) for v in hpv.values())
        # ⚠️ 字段名是 attackees_info（复数），不是 attackee_info！
        # 写错的话 attackeeInfo 保持 null，客户端 GetAttackData 里
        # `foreach (... in info.attackeeInfo)` 直接 NullReferenceException，
        # 而且栈只会指向 GetAttackData，非常难猜。
        atk_info = {}
        for o in target_orders:
            _miss = bool(miss_orders and o in miss_orders)
            item = {"is_hit": not _miss}
            # アナライズ（情報分析）：客户端 DamageArgs.IsWatch
            # （AttackeeInfo.show_mob_info）→ WatchPerformCmd 弹出敌人情报卡。
            if show_mob_orders and o in show_mob_orders:
                item["show_mob_info"] = True
            if crit_orders and o in crit_orders:
                item["is_critical"] = True          # AT 奖励 Critical
            if guard_orders and o in guard_orders:
                item["is_guard"] = True             # AT 奖励 Guard
            if weak_orders and o in weak_orders:
                item["is_overcoming"] = True        # 元素弱点
            if resist_orders and o in resist_orders:
                item["is_resistant"] = True         # 元素耐性
            if diffs is not None and o in hpv and not _miss:
                # ③⁶²：只给"确有伤害/回复值"的目标发飘字——攻击里友方目标
                # （回复/辅助类技能）不在 dmg_float 里，就不发 0 飘字。
                # 未命中（is_hit=false）由客户端 MissFTHandler 飘 MISS，
                # 不能再带 diff_hp（否则会同时出现伤害数字）。
                item["show_hp_diff"] = True
                item["diff_hp"] = int(hpv.get(o) or 0)
            if diffs_cp is not None:
                # ③⁷⁹f（用户）：满了也要飘字——给的永远是该目标的**实际增量**
                # （可能是 0）；所以按"目标在不在表里"决定是否显示，而不是值非 0。
                item["show_cp_diff"] = o in cpv
                item["diff_cp"] = int(cpv.get(o) or 0)
            if diffs_ep is not None:
                item["show_ep_diff"] = o in epv
                item["diff_ep"] = int(epv.get(o) or 0)
            if status_map and o in status_map:
                item["status"] = status_map[o]
            if kb_map and o in kb_map:
                # ③⁶⁷续7：牵引/击退目的地（客户端 DamageArgs.KnockbackPoint
                # = attackees_info[].new_position）。演出把目标挪到该格。
                item["new_position"] = {"x": int(kb_map[o][0]),
                                        "y": int(kb_map[o][1])}
            # ③⁶¹ 驱动解除：client AttackeeInfo.cancel_spell（JsonProperty
            # "cancel_spell"）→ DamageArgs.IsCancelSpell → 对方 IsSpell 时
            # AreaCtrl.RemoveArea→RemoveSpellFx（咏唱取消、FX 熄灭）。
            if cancel_orders and o in cancel_orders:
                item["cancel_spell"] = True
            atk_info[str(o)] = item
    else:
        total_damage = damage * max(1, len(target_orders))
        atk_info = {}
        for o in target_orders:
            _miss = bool(miss_orders and o in miss_orders)
            item = {"is_hit": not _miss}
            # アナライズ（情報分析）：客户端 DamageArgs.IsWatch
            # （AttackeeInfo.show_mob_info）→ WatchPerformCmd 弹出敌人情报卡。
            if show_mob_orders and o in show_mob_orders:
                item["show_mob_info"] = True
            if not _miss:
                item["show_hp_diff"] = True
                item["diff_hp"] = -damage
            if cancel_orders and o in cancel_orders:
                item["cancel_spell"] = True
            if crit_orders and o in crit_orders:
                item["is_critical"] = True
            if guard_orders and o in guard_orders:
                item["is_guard"] = True
            if weak_orders and o in weak_orders:
                item["is_overcoming"] = True
            if resist_orders and o in resist_orders:
                item["is_resistant"] = True
            if status_map and o in status_map:
                item["status"] = status_map[o]
            atk_info[str(o)] = item
    return {
        "caster": [caster_order],
        "skill": skill_id,
        "target": {"x": target_point[0], "y": target_point[1]},
        "is_opening": False,
        # is_main_skill：客户端 AddTimelinePerformCmd(data, info.isMainSkill)
        # 只在 true 时推进它自己的时间轴（用 data.Skill.Delay / 道具 Delay）。
        # 主行动=true（否则客户端时间轴不动 → CheckNeedSync 每回合 Restart，
        # 就是"AT 预览和实际出手不一致"的直接原因）；抢S等附加包=false；
        # アーツ**发动**那一手=false（吟唱开始 103 已经按 SpellDelay 推过了）。
        "is_main_skill": bool(main_skill),
        # ③⁷⁸（2026-10-17 レイド修正）：BattleAttackInfo.total_damage 被客户端
        # 当作**挑战积分**用（AttackData.ChallengeScore = info.totalDamage →
        # ChallengeScore.Play，技能演出结束时显示）。此前发的是本击伤害之和
        # （负数）或 damage×目标数——与累计分互相打架（用户："打死后分数不对"）。
        # challenge 战斗（type=2）统一发累计分（与 227 TotalDamage 同源）。
        "total_damage": int(challenge_total) if challenge_total is not None
        else total_damage,
        "attackees_info": atk_info,
        # ③⁶⁷：extra_status = {order: [StatusData]} —— 客户端 GetAttackData →
        # AddUpdateStatus(GetUnit(order))（BUFF 图标/FX 的专用通道）。
        "extra_status": extra_status or {},
        # ⚠️ cost_update / roles_data_update **必须发**。
        #
        # AttackPerformCmd.OnDataUpdate() 是这么写的（反编译 Game.Battle.Perform.Command）：
        #     SingletonBase<PlayerBattle>.Instance.UpdateRoleData(Data.RoleCostUpdateData);
        #     ...
        #     SingletonBase<PlayerBattle>.Instance.UpdateRoleData(Data.RoleUpdateData);
        # **两次调用都没有 null 检查**，而 UpdateRoleData 第一行就是
        #     UpdateByNormalCast(rolesDataUpdate.roleUpdate)
        # 直接解引用 —— 所以 rolesDataUpdate 为 null 会炸，roleUpdate 为 null 也会炸。
        "cost_update": cu,
        "roles_data_update": rdu,
    }


def _raid_score(conn):
    """レイド战斗（type=2）当前挑战分；非レイド返回 None。

    2026-10-24 用户第 2 条「每回合刷新右上角分数总是先跳到 0」：
    客户端把每条 BattleAttackInfo.total_damage 当挑战分（ChallengeScore.Play）。
    CP/毒跳字等**演出用 info** 以前没带 challenge_total → total_damage=0，
    每次都会把右上角刷成 0，再被下一条恢复。所有 info 统一带当前累计分。

    2026-10-27 用户第 3 条：分数必须**只跟 BOSS 开局 HP 挂钩**。
    旧实现发 challenge_dmg（累计实际伤害），BOSS 吃到 AT 奖励回复后，
    回血量也被算成"伤害"，右上角会显示 11xx 万（超过初始 1000 万）。
    现在按血量账本算净值：开战 HP − 当前 HP，夹在 [0, 开战 HP]。
    回血让当前 HP 回升时分数会相应减少，绝不会超过 BOSS 初始 HP。
    """
    try:
        if conn.state.get("battle_type") != 2:
            return None
        boss = conn.state.get("challenge_boss") or {}
        hp_before = int(boss.get("hp_before") or 0)
        if hp_before > 0:
            try:
                hps = _mob_hp_ledger(conn)
                cur = int(float(hps[0])) if hps else hp_before
            except Exception:
                cur = hp_before
            return max(0, min(hp_before, hp_before - cur))
        # 没有 challenge_boss（老测试/异常路径）→ 退回累计伤害
        return int(conn.state.get("challenge_dmg") or 0)
    except Exception:
        pass
    return None


def _raid_add_damage(conn, amount):
    """レイド：把一笔对敌伤害加到挑战分并推 227（异常/固定伤害等旁路用）。"""
    try:
        amount = int(amount or 0)
        if amount <= 0 or conn.state.get("battle_type") != 2:
            return
        total = int(conn.state.get("challenge_dmg") or 0) + amount
        conn.state["challenge_dmg"] = total
        score = _raid_score(conn)
        if score is None:
            score = total
        conn.push(R.C_BATTLE, uint32=[[C2_TOTAL_DAMAGE], []],
                  sint32=[[int(score)]], strings=[[]])
    except Exception:
        pass


def _apply_death(conn, orders):
    """把服务器账本里这几个 Order 的血量记成 0。

    账本来自客户端上报的 cmd 115（RolesHpRecord）：
        HandleStartBattle 末尾一包 = 开场满血；TurnEndState 一包 = 该回合结束时的血量。
    中间不会有别的同步，所以服务器要自己跟着改，
    否则下一回合再算"打谁/打死没有"时用的还是旧血量。
    """
    hp = conn.state.get("role_hp")
    if not hp:
        return
    for o in orders:
        if 0 <= o < len(hp):
            if int(hp[o] or 0) > 0:
                try:
                    BLOG.system(conn, "%s（Order%d）被击倒（HP 0）"
                                % (_battle_name(conn, o), int(o)))
                except Exception:
                    pass
            hp[o] = 0
    conn.state["role_hp"] = hp


# 死亡滞留的 ATB 延迟。⚠️ 不能拿 9,000,000 当"是否滞留"的判定阈值：
# `_park_dead_in_atb` 设成 9,000,000 后，每次 `_advance_atb` 末尾的
# `_normalize_atb` 都会整体减去队首延迟（通常几十）→ 死者的 delay 变成
# 8,999,9xx，**< 9,000,000**。旧换人/复活判断用 `>= 9000000` 就漏掉，
# 替补上场后 AT 仍停在 9000 多（wa243 实机）。
ATB_PARK_DELAY = 9000000
ATB_PARK_MIN = 1000000      # 任何超过 100 万的延迟都视为"滞留/永不轮到"


def _park_dead_in_atb(conn, orders):
    """把被打死的单位"滞留"在出手队列（ATB）里：延迟拉到极大，永不再轮到。

    ⚠️⚠️ **绝不能从列表里删掉**（2026-10-10 深夜客户端日志实锤）：
    客户端在死亡检查点会用 226 的 SyncTimeline **重建时间轴**，重建时对
    BattleRoles 里的每个单位都要 AddUnit——如果服务器的时间轴里没有死怪，
    日志报 `AddUnit Fail! The Order: 3 doesn't in ServerTimeline!`，
    客户端时间轴从此缺项 → 后续 GetFirst/判定全崩 → **整个客户端卡死**
    （用户实测的"战斗结束卡死"，11:00 和 11:13 两次现场日志都是这个）。
    之前的"删除死怪"修的是另一个 bug（死怪照常轮到、服务器给死人推动作
    → 回合冻结）——滞留同时解决两边：
      * 还在时间轴里 → AddUnit/重建永远成功；
      * delay 巨大 → 永远不是队首，客户端和服务器都不会让它行动。
    """
    atb = conn.state.get("atb")
    if not isinstance(atb, list):
        return
    dead = set(int(o) for o in orders)
    for u in atb:
        if u[0] in dead:
            if int(u[2]) < ATB_PARK_MIN:
                try:
                    BLOG.system(conn, "%s（Order%d）倒下 → 退出行动队列"
                                % (_battle_name(conn, u[0]), int(u[0])))
                except Exception:
                    pass
            u[2] = max(int(u[2]), ATB_PARK_DELAY)


def _unpark_atb(conn, orders):
    """复活：把滞留（delay=9000000，_park_dead_in_atb）的单位拉回出手队列。

    客户端侧复活的单位由 DamageArgs.ResurrectUnits 自动重加时间轴
    （反编译 99924 收集 → TimeLinePerformCmd 82950 _timeLineMng.Resurrect），
    服务器这边把 delay 重置为 CalcDelay(20, Spd)——与客户端的
    TimeLineCtrl.Resurrect 完全一致（否则 226 的 SyncTimeline 继续把它
    排在 900 万之后，复活单位永远轮不到，还会跟客户端本地重建对不上）。
    """
    atb = conn.state.get("atb")
    if not isinstance(atb, list):
        return
    rev = set(int(o) for o in orders)
    mx = max([_atb_tie(u) for u in atb] or [0])
    for u in atb:
        if u[0] in rev and int(u[2]) >= ATB_PARK_MIN:
            # 客户端 Resurrect：TimeLineData(unit, CalcDelay(20f, unit))
            # + ID = count+1（同延迟时排最后）
            try:
                BLOG.system(conn, "%s（Order%d）复活 → 重新进入行动队列"
                            % (_battle_name(conn, u[0]), int(u[0])))
            except Exception:
                pass
            u[2] = RA.calc_delay(20.0, int(u[1]))
            mx += 1
            if len(u) > 3:
                u[3] = mx
            else:
                u.append(mx)


def on_player_retreat(conn):
    """102 Retreat（上行）：玩家在战斗菜单选「撤退」。

    客户端链路（反编译，wa215 修正）：
      菜单「撤退」→ FleeState → `PlayerBattle.Retreat()` 发上行 **102**
      → 服务器回**下行 204**（BattleRpcClientCmd.Retreat）；客户端
        `HandleRetreat(intargs)`：`IsRetreat = intargs[0] > 0`、
        `RetreatRate = intargs[1]`、_eventType=4
      → 226 EndTurn 派发 event 4 → RPCFlee 完成 → FleeMsg 弹出
      → 玩家点击 → FleeSuccessState 播逃跑音效（Deinitialize）
      → 客户端发 107 EndReward → 服务器 push_end_reward 回 209/202。

    这里直接放行（100%）。
      * 副本内：客户端自行回楼层（battle_lost 分支不推 SwitchCity）；
      * 剧情战：battle_lost 收尾会解除剧情战占位，可回场景重试。
    """
    if not conn.state.get("in_battle"):
        return False
    # ★ 2026-10-28 用户第 6 条（战斗中撤退有时候会卡住）：
    #   `battle_retreat` 以前**从不清除**——第一场撤退后再开新战斗，第二次
    #   撤退请求会在这里被忽略、服务器什么都不回 → 客户端 FleeState 永远等
    #   不到 event 4（204/226），表现为"撤退卡住"。现在：重复请求也重发
    #   204+226（幂等，客户端会重新弹 FleeMsg）；标记在开战/收场时清掉。
    _again = bool(conn.state.get("battle_retreat"))
    conn.state["battle_retreat"] = True
    # 不计胜利；push_end_reward 的 battle_lost 分支负责清占位/收尾。
    conn.state["battle_lost"] = True
    conn.state.pop("story_battle_trigger", None)
    try:
        BLOG.system(conn, "═══ 撤退：玩家选择离开战斗%s ═══"
                    % ("（重复请求，重发 204/226）" if _again else ""))
    except Exception:
        pass
    # S_BATTLE **204**（下行 Retreat）[IsRetreat=1, RetreatRate=100]。
    # ⚠️ wa214 回了 102 —— 那是上行命令号，客户端 OnClientCmdReceived 的
    # switch 里没有 102（default: Unknown cmd），FleeState 的 RPCFlee 永远
    # 等不到 event 4。wa215 修正为 204。
    conn.push(R.C_BATTLE, uint32=[[C2_RETREAT], []],
              sint32=[[1, 100]], strings=[[]])
    # event 4 只由 226 EndTurn 的 `Event.Dispatch(_eventType)` 派发
    # （HandleRetreat 把 _eventType 设成 4）。没有 226 → RPCFlee 不结束，
    # FleeMsg 不弹、撤退演出不播。
    try:
        _tl = _json(_timeline_infos(conn.state.get("atb") or []))
        _ab = _json(_next_at_bonus(conn))
    except Exception:
        _tl = _json({"timeline_infos": {}})
        _ab = _json({"id": 0, "on_turn_start": False})
    conn.push(R.C_BATTLE, uint32=[[C2_END_TURN], []], sint32=[[]],
              strings=[[_tl, _ab]])
    # ⚠️ 不在这里推 202：客户端 FleeMsg 等**玩家点击**后才 OnMsgClose →
    # IsFleeSuccess → 逃跑音效 → Deinitialize → EndReward(107)。服务器在
    # 107（push_end_reward）里回 209/202；提前推 202 会把 IsRetreat 清成
    # false（HandleServerEnd 无条件赋值），逃跑演出会被跳过。
    return True


def _finish_retreat(conn):
    """撤退收尾（测试/兜底用）：EndBattle(false)。正常流程走 107→209/202。"""
    push_end_battle(conn, win=False)


def on_sbreak(conn):
    """108 SBreak：客户端请求放 S 技（或被断技）。

    回 210 [1] **放行**（客户端 PlayerBattle.HandleSBreak：intargs[0]==1 ->
    IsSbreaking=true + 派发事件 8，S技演出/结算继续走）。不回就卡在"放S技
    卡死"（2026-10-08 用户报的问题）。
    成就：每次 S技 = 9511「S-Craft 10回」+ 週間 9210「S-Craft 100回」计数
    （2026-10-11 全表挂钩批次；这是 S技 在协议里唯一可见的信号）。
    """
    conn.push(R.C_BATTLE, uint32=[[C2_SBREAK], []], sint32=[[1]], strings=[[]])
    try:
        BLOG.action(conn, "收到 S-Break（S技）请求 → 放行 210[1]")
    except Exception:
        pass
    try:
        import achv as _A
        _A.on_scraft(conn)
        import battlestats as _BS
        _BS.sbreak(conn)      # 戦闘手帳：S-Break発動回数 +1（2026-10-11）
    except Exception:
        pass


# コンティニュー用的战斗公共技能（客户端 InitOrderAll →
# BattleResUtil.OrderBattleCommonSkill 预载 100000-100100 的脚本）。
# 100001: script=battle_at / add1=538(Resurrect) /
#         add1_param=[2,100,2,100,3,100]（HP/EP/CP 各 100% 回复）。
CONTINUE_SKILL = 100001
CONTINUE_STATUS_PARAMS = [2, 100, 2, 100, 3, 100]


def on_continue(conn, args=None):
    """110 Continue —— 全员战斗不能后玩家选「コンティニュー」。

    客户端链路（反编译）：GameLoseState.OnClick(true) → RPCContinue →
    PlayerBattle.Continue()（先把 IsBattleFinish 置 false）→ 发 110
    `[1, costType]`；服务器回 212：
        sint32[0] = ContinuedTimes（ContinueMenu 的价格/剩余次数用）
        strargs[0] = bool JSON（客户端只反序列化，不读值）
        strargs[1] = List<BattleAttackInfo> JSON（复活演出）
        strargs[2] = SyncTimeline JSON {"timeline_infos": {...}}

    复活演出用 **战斗公共技能 100001**（battle_at）。它在客户端
    OrderBattleCommonSkill 里随战斗场景预载，不会报 "doesn't preload"。
    每个战斗不能的 Order 在 attackees_info[o].status 挂 status 538
    （_case=1057 Resurrect）→ DamageArgs.IsResurrect → TeamCtrl.Remove/
    AddMember + IsDeath=false + Doll.PlayRecover()。HP/EP/CP 的**绝对值**
    走 role_update 落地——RestartPerformCmd.ResetFlag 只对 HP>0 的单位
    清 IsDeath，光有 status 不恢复 HP 的话复活后会立刻再判死。
    """
    import json as _j
    times = int(conn.state.get("battle_continue_times") or 0) + 1
    conn.state["battle_continue_times"] = times
    conn.state.pop("battle_lost", None)
    conn.state["in_battle"] = True
    # 副本评价「ノーコンクリア」：本局只要续过关就记一笔（跨战斗保留，
    # 由 dungeon S_ENTER 新一局清）。
    if conn.state.get("dungeon_instance"):
        conn.state["dungeon_continue"] = 1

    rh = conn.state.get("role_hp") or []
    n = enemy_first_order(conn)
    # 补足账本长度（正常不会缺；缺了按 0 = 战斗不能处理）
    while len(rh) < n:
        rh.append(0)
    maxes = _player_max_hp(conn)
    hist = conn.state.get("role_hp_max") or []
    cp = conn.state.setdefault("cp", {})
    role_upd = {}
    status_map = {}
    revived = []
    for o in range(n):
        cur = int(rh[o] or 0)
        # 满血上限：115 历史最大值（含装备）> 设计值 > 当前值
        m = int(hist[o]) if o < len(hist) and int(hist[o] or 0) > 0 else 0
        if not m:
            m = int(maxes.get(o) or 0)
        if m <= 0:
            m = max(cur, 1)
        role_upd.setdefault(o, {})["hp"] = m
        rh[o] = m
        if cur <= 0:
            status_map[o] = [{"status_change": 1, "status": {
                "id": 538, "case_params": list(CONTINUE_STATUS_PARAMS),
                "tick_counter": -1, "event_counter": -1}}]
            revived.append(o)
        # EP：满（100%）。拿不到上限（0）就不动，别把 EP 清成 0。
        try:
            mx_ep = _max_ep(conn, o)
            if mx_ep > 0:
                _ep_set(conn, o, mx_ep)
                role_upd[o]["ep"] = mx_ep
        except Exception:
            pass
        # CP：100%（上限 200）
        cp[o] = CP_MAX
        role_upd[o]["cp"] = CP_MAX
    conn.state["role_hp"] = rh
    if revived:
        _unpark_atb(conn, revived)
        # 2026-10-22 用户实报"队伍全灭选择用 BC 复活以后 AT 排到猴年马月"：
        # `_unpark_atb` 只把死者从 9000000 拉回 **CalcDelay(20, spd)**（约
        # 33-40），而敌方当前 delay 往往已被归一化到 0~5 —— 客户端 212 的
        # SyncTimeline 直接照发这些绝对值，复活队会齐刷刷排在 AT 条最右端。
        # 原版复活是"下一手就能动"：把复活单位钉到当前最小 delay（归一化后
        # =0），tie 排在同 delay 的既有单位之后（当前队首先演完），再整体
        # 归一化后下发。
        atb = conn.state.get("atb") or []
        if atb:
            _rev = set(int(o) for o in revived)
            _mn = min(int(u[2]) for u in atb)
            _tie = max([_atb_tie(u) for u in atb] or [0])
            for u in atb:
                if int(u[0]) not in _rev:
                    continue
                u[2] = _mn
                _tie += 1
                if len(u) > 3:
                    u[3] = _tie
                else:
                    u.append(_tie)
            _normalize_atb(atb)

    atb = conn.state.get("atb") or []
    tl = _timeline_infos(atb) if atb else {"timeline_infos": {}}
    _challenge_total = _raid_score(conn)
    info = attack_info(0, CONTINUE_SKILL, list(range(n)), player_pos(conn), 0,
                       kill=False, role_update=role_upd, diffs={},
                       status_map=status_map or None,
                       challenge_total=_challenge_total)
    conn.push(R.C_BATTLE, uint32=[[C2_CONTINUE], []], sint32=[[times]],
              strings=[["true", _json([info]), _json(tl)]])
    # 败北时 push_end_battle 清过 BUFF（514）；复活后把被动图标重新挂上。
    try:
        passive_inject(conn)
    except Exception:
        pass
    _status_log(conn, "> [战斗] コンティニュー #%s：全员复活 HP=%s（刚复活 %s）"
                % (times, [int(x) for x in rh[:n]], revived))
    return True


C2_CHANGE = 222


def _swap_orders(conn, a, b):
    """换人后把服务器按 Order 记的账本对调（hp/cp/atb 速度）。

    Order 4+ = 替补（含"先发满 4 人时被客户端放进 TeamRoles[1] 的助っ人"，
    PlayerRole.AddSupporter：满 4 人就进 teamRoles[1]）。
    """
    for key in ("role_hp", "role_hp_initial", "role_hp_max"):
        arr = conn.state.get(key)
        if isinstance(arr, list) and len(arr) > max(a, b):
            arr[a], arr[b] = arr[b], arr[a]
    cp = conn.state.get("cp")
    if isinstance(cp, dict) and (a in cp or b in cp):
        va, vb = cp.get(a, CP_INIT), cp.get(b, CP_INIT)
        cp[a], cp[b] = vb, va
    # wa216：Order→role 的身份先对调（下面的 _atb_spd 要用新身份算速度）。
    # 记在 `battle_order_swap`（battle_order_roles 每次现算后叠加），
    # 不直接改快照——快照会因 deploy 变化而过期。
    m = battle_order_roles(conn)
    _has_map = len(m) > max(a, b)
    if _has_map:
        conn.state.setdefault("battle_order_swap", {})[int(a)] = int(m[b])
        conn.state["battle_order_swap"][int(b)] = int(m[a])
        conn.state["battle_order_roles"] = battle_order_roles(conn)
    atb = conn.state.get("atb")
    if isinstance(atb, list):
        ea = next((u for u in atb if u[0] == a), None)
        eb = next((u for u in atb if u[0] == b), None)
        if ea and eb:
            # 两边都在时间轴（正常先发互换）：延迟/顺序号对调，
            # 速度按**换后身份**重算（不能沿用旧角色的 SPD）。
            # 没有完整身份映射（离线测试/队伍数据缺失）时退回对调 SPD，
            # 保持旧语义——否则两个 Order 的 SPD 都会被算成兜底值。
            ea[2], eb[2] = eb[2], ea[2]
            if len(ea) > 3 and len(eb) > 3:
                ea[3], eb[3] = eb[3], ea[3]
            if _has_map:
                ea[1] = _atb_spd(conn, a)
                eb[1] = _atb_spd(conn, b)
            else:
                ea[1], eb[1] = eb[1], ea[1]
        elif ea:
            # 替补 Order 不在 ATB（_atb_units 只建先发+敌人）。
            # 旧实现只换 HP 不换 speed/delay：a 若是刚倒下的先发，
            # delay 仍停在 _park_dead_in_atb 的 9000000 →
            # 换上来的人"排到猴年马月"。
            # 2026-10-25 用户第 5 条：即使按 CalcDelay(20,SPD) 重排（≈33-40），
            # 其余存活单位已被归一化到 0~几 → 替补仍然排到最右边。改为
            # **接到当前最早行动的位置**（min delay，tie 排末尾），和
            # コンティニュー复活同一套（"下一手就能动"）。
            ea[1] = _atb_spd(conn, a)
            if int(ea[2]) >= ATB_PARK_MIN:
                _others = [int(u[2]) for u in atb if u is not ea]
                _mn = min(_others) if _others else 0
                ea[2] = _mn
                if len(ea) > 3:
                    ea[3] = max([_atb_tie(u) for u in atb] or [0]) + 1
        elif eb:
            eb[1] = _atb_spd(conn, b)
            if int(eb[2]) >= ATB_PARK_MIN:
                eb[2] = RA.calc_delay(20.0, int(eb[1]))
                if len(eb) > 3:
                    eb[3] = max([_atb_tie(u) for u in atb] or [0]) + 1
        spd = conn.state.setdefault("battle_spd", {})
        for o in (a, b):
            u = next((x for x in atb if x[0] == o), None)
            if u is not None:
                spd[o] = int(u[1])
        _normalize_atb(atb)


def on_change(conn, args):
    """112 Change —— 入れ替え（把替补/助っ人换上场，用户报的"替换支援上场卡住"）。

    请求：PlayerBattle.Change(asker, target) -> 112 intargs=[asker, target]。
    客户端 HandleChange(222, PlayerBattle.cs:1137)：
        intargs = [mode, asker, target]；mode==1 = 执行换人
        （BattleRoles[asker]<->[target]、TeamRoles[0][asker]<->[1][target-4]），
        mode!=1 = 取消路径（changeCancel）。
        strargs[0] **必须是 SyncTimeline**（"timeline_infos"），照抄会 NRE。
    不回 222 的话：客户端在换人那一步永远等 → 卡死（本次实录 [112][1,4]）。
    """
    asker = int(args[0]) if len(args) > 0 else 0
    target = int(args[1]) if len(args) > 1 else -1
    mode = 1 if target >= 4 else 0          # target<4 / -1：取消路径
    # 2026-10-25：石化/气绝/睡眠/冻结时不许换人（换人也是行动）。回 222
    # mode=0（取消路径），客户端会正常收尾，不会卡在等回包。
    if mode == 1:
        # 战斗不能的强制交代**不受异常状态影响**（2026-10-25 用户第 6 条：
        # 死亡单位身上还留着石化 110，旧逻辑把强制换人当"石化中换人"取消
        # → 客户端收到 222 mode=0 后卡死）。只有活人主动换人才查行动封锁。
        _rh_chg = conn.state.get("role_hp") or []
        _asker_dead = (0 <= asker < len(_rh_chg)
                       and int(_rh_chg[asker] or 0) <= 0)
        _cb = None if _asker_dead else _action_block_status(conn, asker)
        if _cb:
            _bcase, _bname, _bsid = _cb
            atb = conn.state.get("atb")
            tl = _timeline_infos(atb) if atb else timeline_payload(conn)
            conn.push(R.C_BATTLE, uint32=[[C2_CHANGE], []],
                      sint32=[[0, asker, target]], strings=[[_json(tl)]])
            try:
                BLOG.action(conn, "%s（Order%d）中了「%s」（status %s）"
                                  " → 换人取消"
                            % (_battle_name(conn, asker), asker,
                               _bname, _bsid))
            except Exception:
                pass
            return
    if mode == 1:
        _swap_orders(conn, asker, target)
    atb = conn.state.get("atb")
    tl = _timeline_infos(atb) if atb else timeline_payload(conn)
    conn.push(R.C_BATTLE, uint32=[[C2_CHANGE], []],
              sint32=[[mode, asker, target]], strings=[[_json(tl)]])
    if mode == 1 and isinstance(conn.state.get("battle_order_roles"), list):
        # wa216（用户第 1 条）：后备上场后要重新加载被动/Command——
        # 重算 passive_fx（数值层）+ 重挂图标/状态（passive_inject）。
        # 222 先推、再注入：客户端按包序先完成换人，513 才能落到新单位。
        # 没有 battle_order_roles = 不在战斗流程里（测试直接调 on_change），
        # 不做注入，避免产生无关包。已有映射则补推 513/224。换人后新上场者
        # 之前在场下没有 role_fx 账本，passive_inject 会按换后的身份重建。
        try:
            # 换人只重建当前场上单位的被动，保留仍在倒数的限时被动账本。
            passive_inject(conn, preserve_timed=True)
        except Exception:
            try:
                import game_server as _GC
                _GC.log("> [战斗] 换人后 passive 重载失败（已忽略）")
            except Exception:
                pass
        # docx：世界BOSS 阶段全队 DEBUFF 在换人上场时重新附加
        try:
            _wb_reapply_party_status(conn, [int(target)])
        except Exception:
            pass
    import game_server as GS
    GS.log("> [battle] Change(入れ替え) asker=%s target=%s mode=%s"
           % (asker, target, mode))
    try:
        if mode == 1:
            BLOG.action(conn, "换人：%s（Order%d）↔ %s（Order%d）"
                        % (_battle_name(conn, asker), asker,
                           _battle_name(conn, target), target))
        else:
            BLOG.action(conn, "换人取消（asker=%s target=%s）"
                        % (asker, target))
    except Exception:
        pass


def push_start_turn(conn, infos=None):
    """211 StartTurn —— AT 奖励阶段的应答。

    客户端 ATBonusState 每个单位回合都会问一次（RPCATBonus.OnSendRPC ->
    StartTurn() -> 109）。这一路（RPCATBonus.HandleCmd）会把 battleAttackInfo
    里每条都演一遍，但**不推进时间轴**（没调 AddTimelinePerformCmd）——所以：
      * 战斗开场 114 的握手：infos=None → 空列表（只放行状态机）；
      * 109 的 AT 奖励：infos = 回复演出的 BattleAttackInfo（③⁷⁹b）——
        客户端 AttackPerformCmd 会走 ShowHpBar（角色模型下的血条动画）+
        飘字；旧实现只推 224 AttrUpdate，血条瞬间跳变、没有动画。
    """
    # wa215：待飘的 CP 变化随 211 一起演出（RPCATBonus.HandleCmd 会逐条
    # AttackPerformCmd，不推进时间轴）。绝大多数 CP 变化在动作收尾的 225
    # 里就飘掉了；这里是兜底（例如回合开始 CP+、没有动作可挂的场合）。
    _cp_infos = _cp_float_pop(conn)
    if _cp_infos:
        infos = list(infos or []) + _cp_infos
    # 先同步 -delay 被动/status（219/220），再让客户端进入选招预览。
    try:
        _monday_check_phase(conn)
    except Exception:
        pass
    _push_tarry_changes(conn)
    conn.push(R.C_BATTLE, uint32=[[C2_START_TURN], []], sint32=[[]],
              strings=[[_json(list(infos or []))]])
    return list(infos or [])


def _flush_pending_status_removes(conn, extra_status=None, status_map=None):
    """把 _status_tick 记下的到期状态并进本包 extra_status 的 Remove。

    同一包若刚重新挂上同 id（刷新），不能再发 Remove（会把新图标清掉）。
    ⚠️ 2026-11-01 实机卡死：敌人被反击打死后，服务器仍把它的到期状态
    （14187/14188/14189）作为 status_change=2 发出去；客户端
    `UpdateStatusPerformCmd.SafeUpdateStatus → UIBattleStatusIconCtrl.
    RemoveStatus → BattleDoll.TopHP → HardpointConfBase.HpLookup`
    对已销毁的 doll 取 hardpoint → NullReferenceException，演出协程中断，
    整场战斗永久卡住。**死人不再发 Remove**（514 已清共享池，图标随尸体消失）。
    """
    _pending = conn.state.pop("pending_status_remove", None)
    if not _pending:
        return extra_status
    extra_status = dict(extra_status or {})
    _cur_add = set()
    for _src in (extra_status, status_map or {}):
        for _o, _lst in (_src or {}).items():
            for _b in (_lst or []):
                _sd = (_b or {}).get("status") or {}
                if int((_b or {}).get("status_change") or 1) == 1:
                    _cur_add.add((str(_o), int(_sd.get("id") or 0)))
    for _po, _psid, _pp in _pending:
        if (str(_po), int(_psid)) in _cur_add:
            continue
        # 死者没有可挂图标的 doll；Remove 会让客户端 NRE 卡死整场。
        try:
            if not _named_order_alive(conn, int(_po)):
                continue
        except Exception:
            pass
        # ⚠️ 2026-10-22 实机卡死：微笑等 pstatus 条目没有 params
        # （`_smile_apply` 只写 id/case/left）。客户端 RemoveStatus →
        # GainOrLoseAttr.HasIcon → GetCaseParam(1) 直接
        # ArgumentOutOfRangeException，整场战斗卡死。Remove 载荷的
        # case_params 必须至少 6 项：缺的用 status 设计行补齐。
        _p6 = [int(x) for x in (_pp or [])]
        if len(_p6) < 6:
            _row = _status_meta().get(str(int(_psid))) or {}
            _base = [int(x) for x in (_row.get("caseParams") or [])]
            _p6 = (_p6 + _base + [0] * 6)[:6]
        else:
            _p6 = _p6[:6]
        extra_status.setdefault(str(_po), []).append({
            "status_change": 2,
            "status": {"id": int(_psid), "case_params": _p6,
                       "tick_counter": 0, "event_counter": 0}})
    return extra_status


def push_action(conn, caster_order, target_orders, skill_id, move_to,
                target_point, damage=9999, kill=False, role_update=None,
                cost_update=None, spell=False, extra_infos=None, diffs=None,
                diffs_cp=None,
                diffs_ep=None, status_map=None, cancel_orders=None,
                extra_status=None, kb_map=None, advance=True, tarry=None,
                main_skill=True, crit_orders=None, guard_orders=None,
                weak_orders=None, resist_orders=None, miss_orders=None,
                at_shift=0, post_infos=None, status_tick=True,
                show_mob_orders=None):
    """把一个单位的动作推给客户端：203(移动) + 225(技能轮询) + 226(回合结束)。

    spell=True（アーツ/魔法，来自客户端 103）时改成 **205(Spell) + 225 + 226** ——
    2026-10-10 深夜实锤（用户"第二个怪物战斗结束卡死"）：
      * 客户端アーツ流程的 RPC 处理器是 RPCArt（Game.Battle.TargetHandler.Hand），
        `protected override int EventType => 5` —— 它等的是 **event 5**。
      * event 5 只有 HandleSpell(205) 会设：_battleCmd=new + spellingInfo + _eventType=5。
      * RPCArt.HandleCmd 第一行就读 `cmd.spellingInfo.skillId` —— spellingInfo
        只由 205 的 JSON 填。以前用 203 Attack 冒充（_eventType=3）：RPCArt 等不到
        event 5，池子里又没有 RPCAttack 去接 event 3（玩家点的是アーツ，挂的是 RPCArt）
        → 226 派发的事件没人处理，动作永远演不完，客户端从那一刻起不再发任何
        RPC（客户端日志实锤：11:21:58 之后日志全停，连接还活着但主线程卡死）。
    205 的格式（PlayerBattle.cs:877 HandleSpell；BattleRpcClientCmd.Spell = 205）：
        intargs[0] = 施法者 Order —— **原始值**（直接 BattleRoles[index]，不减 1）
        strargs[0] = SpellingInfo JSON：
            skill_id            = アーツ技能 id（客户端 103 里带的就是它）
            target_point        = 目标点 {x,y}（客户端 103 里带的点）
            target_uid          = 留空
            target_battle_order = 目标 Order + 1（OnDeserialized 会 -1；0 表示无）
    225 载荷槽位也要换：RPCArt 不看 battleAttackInfo（第一槽），它把
    **battleTickInfo（第二槽）** 转成攻击演出（HandleTick → GetAttackData →
    AttackPerformCmd —— 掉血、飘字、cost/role 更新全在这）。所以 spell=True 时
    info 放第二槽；第一槽（DataSegment 载荷，RPCArt 用不到但协议上要有）给 "[]"。

    这是战斗真正的动作通道，逆向自 PlayerBattle：
      * Attack(203)        -> HandleAttack：只设 _battleCmd.movePosition 和 _eventType=3
      * SkillPolling(225)  -> HandleSkillPolling：strargs[0]/[1] 分别累加进
                              _battleCmd.battleAttackInfo / battleTickInfo；
                              intargs[0] == PollingState.PollingEnd(4) 时不再让客户端回 113
      * EndTurn(226)       -> HandleEndTurn：strargs[0]=SyncTimeline、strargs[1]=ATBonusData，
                              然后 Event.Dispatch(_eventType=3) -> RPCAttack.HandleCmd
                              -> AddMovePerformCmd + OnHandleAttack + AddUpdateStatusPerformCmd
    只有这条路径会调 AddTimelinePerformCmd，也就是说**只有它会推进客户端时间轴**。
    （RPCATBonus 那条不会，所以 211 只能当握手。）

    caster_order 不必等于客户端时间轴的队首 —— 服务器说谁打就谁打，
    但 AddMovePerformCmd 用的是队首单位，所以 move_to 给队首自己的位置最安全（等于不移动）。
    """
    if spell:
        # ③⁶³：同 push_cast_start —— target_point/target_battle_order 按
        # skill_target.s_maps 二选一（给错 → 客户端强转 InvalidCast 卡死）
        if _skill_select_map(skill_id) and target_point:
            sp = {"skill_id": int(skill_id),
                  "target_point": {"x": target_point[0], "y": target_point[1]},
                  "target_uid": "",
                  "target_battle_order": 0}
        else:
            sp = {"skill_id": int(skill_id),
                  "target_point": None,
                  "target_uid": "",
                  "target_battle_order": (int(target_orders[0]) + 1)
                  if target_orders else 0}
        conn.push(R.C_BATTLE, uint32=[[C2_SPELL], []],
                  sint32=[[int(caster_order)]], strings=[[_json(sp)]])
    else:
        conn.push(R.C_BATTLE, uint32=[[C2_ATTACK], []], sint32=[[]],
                  strings=[[_json({"x": move_to[0], "y": move_to[1]})]])

    # ③⁷⁸ レイド（battle_type=2）：攻击包的 total_damage 发累计积分（客户端演出
    # 结束显示 ChallengeScore），不是本击伤害。
    _ct = _raid_score(conn)
    # 到期状态的图标/FX 清场：_status_tick 只推了 S_STATUS 514（更新池），
    # 客户端头顶图标/FX 要等攻击包的 UpdateStatusPerformCmd。把到期项塞进
    # 本包 extra_status 的 Remove（status_change=2）→ 立刻 RemoveStatusFx。
    extra_status = _flush_pending_status_removes(
        conn, extra_status, status_map)
    # ③⁷⁹p：微笑系 CP 飘字是给**出手者自己**的——attack_info 只遍历
    # target_orders，把 diffs_cp 里多出来的 Order（自己）补进去，客户端就会
    # 在动作结束演出时给该单位飘 "+30"（与 AT 奖励回复同一通道）。
    _info_targets = list(target_orders)
    # ③⁸⁰：diffs_cp 里出现的 Order（出手者自己）补进 attackees_info，客户端
    # 才会在动作演出里给该单位飘 CP 数字。
    # ⚠️ status_map / extra_status **不能**在这里补：微笑 AT+15 的 status 8057
    # 若挂进主攻击的 attackees_info，出手者会被当成承伤目标 ——
    # `DamageArgs.IsHit=true` + 技能 IsInjured → 客户端 PlayInjured（角色自己
    # 播受击动作），飞道具类技能（爆雷符）还会把道具演到自己身上。
    # AT UP 跳字改走**主攻击之后的独立 info**（post_infos，skill 100000，
    # is_hit=false），见 on_player_attack 的微笑段。
    for _src in (diffs_cp or {},):
        for _o in _src:
            try:
                _oi = int(_o)
            except (TypeError, ValueError):
                continue
            if _oi not in _info_targets:
                _info_targets.append(_oi)
    # wa215：这些目标的 CP 变化已经用本包的 diff_cp 飘字 → 从待飘队列摘掉，
    # 否则动作收尾的 225 会再飘一次同一个数字。
    if diffs_cp:
        _cp_float_clear(conn, diffs_cp.keys())
    # 2026-10-24：「ダメージを受ける度にAT+N」的 8057 AT UP 演出——
    # 由 _apply_player_damage 转交过来，只有被伤害者本身是本手目标才带。
    status_map = _merge_pending_at_up(conn, status_map, target_orders)
    info = attack_info(caster_order, skill_id, _info_targets, target_point,
                       damage, kill=kill, role_update=role_update,
                       cost_update=cost_update,
                       diffs=diffs, diffs_cp=diffs_cp, diffs_ep=diffs_ep,
                       status_map=status_map, cancel_orders=cancel_orders,
                       extra_status=extra_status, kb_map=kb_map,
                       challenge_total=_ct, main_skill=main_skill,
                       crit_orders=crit_orders, guard_orders=guard_orders,
                       weak_orders=weak_orders, resist_orders=resist_orders,
                       miss_orders=miss_orders,
                       show_mob_orders=show_mob_orders)
    # 225 的载荷走 **DataSegment 分片协议**（终版 DLL 反汇编实测：
    # _skillPollingDataSegment.Recover(strargs[0])；第一包是片数 "1"，
    # 第二包才是攻击列表 JSON，且第二包的 strargs[1] 是 battleTickInfo）。
    # 之前直接塞 JSON —— Recover 把 JSON 数组当片数（Int32）解析，
    # 报 "Cannot deserialize JSON array into type 'System.Int32'"，
    # 动作全部没有演出（2026-10-09 实机确认并修复）。
    conn.push(R.C_BATTLE, uint32=[[C2_SKILL_POLLING], []], sint32=[[POLLING_END]],
              strings=[["1"]])
    # ⚠️ 死人"滞留"（不是删除）：留时间轴里但延迟拉到极大——删除会让
    # 客户端重建时间轴时 AddUnit 失败直接卡死（见 _park_dead_in_atb 注释）。
    if kill:
        _apply_death(conn, target_orders)
        _park_dead_in_atb(conn, target_orders)
    # wa215：把 _status_tick **挪到主 225 之前**，这样行动结束产生的
    # 毒/炎伤跳字和 CP 飘字可以并进同一个 225 的 battleTickInfo——客户端
    # 先演主攻击（HandleCmd）、再演 tick（HandleTick），效果与旧版
    # 「主 225 + 追加 225」完全一致，但少一包、测试工具也好取主载荷。
    _float_infos = None
    if status_tick:
        _status_tick(conn, caster_order)   # ③⁶⁷：出手者回合结束，buff 回卷
        # 毒/炎伤/冻结的跳字（_status_tick 放进 _dot_float_infos）
        _float_infos = conn.state.pop("_dot_float_infos", None)
    # CP 飘字（攻击/挨打/被动/Command 的增减）：必须在 _status_tick 之后，
    # 属性/被动/行动结束 CP 变化都发生在那里。
    _cp_infos = _cp_float_pop(conn)
    if _cp_infos:
        _float_infos = list(_float_infos or []) + _cp_infos
    # 2026-10-25 用户第 2 条：アースグロウ 的 HP 持续回复也走本手的
    # battleTickInfo（正向 diff_hp → 绿字 + UIBattleInfo.Refresh 刷新血条）。
    # 以前只在 _push_end_turn 里弹，玩家攻击/施法结束的这一跳永远不显示。
    _regen_infos = _regen_float_pop(conn)
    if _regen_infos:
        _float_infos = list(_float_infos or []) + _regen_infos
    # extra_infos：抢先演出的额外动作（敌方抢S，见"敌方抢S"一节）——
    # 放在 info **前面**，客户端按列表顺序逐个演出（先 S技、再玩家这一手）。
    # post_infos：主攻击**之后**的附加演出（微笑 AT+15 的 8057 跳字/小光效，
    # 用 skill 100000 + is_hit=false，避免把出手者算成承伤目标）。
    infos = (list(extra_infos or []) + [info] + list(post_infos or []))
    _tick_json = _json(_float_infos) if _float_infos else "[]"
    if spell:
        # アーツ：info 放 battleTickInfo（第二槽），见函数头注释
        conn.push(R.C_BATTLE, uint32=[[C2_SKILL_POLLING], []],
                  sint32=[[POLLING_END]],
                  strings=[["[]", _json(infos + (_float_infos or []))]])
    else:
        conn.push(R.C_BATTLE, uint32=[[C2_SKILL_POLLING], []],
                  sint32=[[POLLING_END]],
                  strings=[[_json(infos), _tick_json]])
    if advance:
        _advance_atb(conn, caster_order, tarry)
    if at_shift:
        # ③⁷⁹p（2026-10-18 用户）：微笑系「AT+15」必须在**这一手的延迟
        # 计算完之后**再扣 15（例：战技延迟算完与敌方只差 14 → AT+15 后
        # 下一手应是我方）。直接对最终 delay 做减法并夹到 0——不是先扣
        # 再算，避免中间 max(0) 把不足 15 的部分吞掉。
        # アーツ发动那一手 advance=False（吟唱开始 103 已按 SpellDelay 推过），
        # 也要在这里补扣。
        _atb_shift(conn, caster_order, -int(at_shift))
        _normalize_atb(conn.state["atb"])
    conn.push(R.C_BATTLE, uint32=[[C2_END_TURN], []], sint32=[[]],
              strings=[[_json(_timeline_infos(conn.state["atb"])),
                        _json(_next_at_bonus(conn))]])
    # 2026-10-24：8057 AT UP 只是演出触发（无图标）——本手包已带出去，
    # 立刻 514 摘状态；光效由下一个攻击包的 extra_status Remove 清掉。
    _clear_pending_at_up(conn)
    return info


# ---- AT 奖励（AT bonus）----
#
# 数据：at_bonus 表（121 行）只用到 6 种 case / 7 个图标：
#   case 0  none（icon 1100）
#   case 1  AddStatusStart —— 1101 HP回复 num% / 1102 EP回复 num% /
#                            1103 CP回复 +num（帮助文本 4084）
#   ⚠️ ③⁷⁹d（2026-10-17 用户："cp和ep弄反了"）实锤：atlas 实际图标是
#   1101=红心(HP) / 1102=蓝心 / 1103=绿心；战斗 HUD 颜色 EP=蓝、CP=绿
#   （shots\sup_03_battle.png：EP 条蓝、CP 条绿），设计表里也正是
#   1102↔info 1122(TL_ATtext_epheal)、1103↔1123(TL_ATtext_cpheal)。
#   即 **1102=EP%、1103=CP 平值**；此前按 sprite 名 restorecp/restoreep
#   接反（那两个 sprite 名是数据笔误），导致"CP 图标加 EP、EP 图标加 CP"。
#   case 11 即死（icon 1104）：这一手攻击把目标 HP 清零（即死耐性无效；
#           我们目前没有耐性数据，先全额）
#   case 12 Critical（icon 1106）：攻击/魔法/回复 ×1.5
#   case 13 Guard（icon 1108）：**负面奖励**——这一回合该单位的攻击必定被
#           对方 guard（出手 0 伤害）。旗标挂在攻击者身上（③⁷⁹f 用户口径）。
#   case 21 Rush/NoDelay（icon 1109）：连续行动 2 次（tarry=0）
#
# 队列语义（客户端 PlayerBattle.ATBonusDatas / UIBonus）：
#   开场 4 格；每个单位回合开始 ActiveFirst() 用掉队首；动作结束
#   (DeathPerformCmd / TimeLinePerformCmd) 里 AddATBonusData 把队首移除、
#   把 226 里的新奖励加到队尾。服务器用同一个队列，队首 = 当前出手者的奖励。
AT_BONUS_SLOTS = 4
# (id, 权重)：id 来自 at_bonus 表（3=HP10 4=HP50 5=EP10 6=EP50 7=CP10
# 8=CP50 109=Rush 110=即死 111=Critical 251=Guard 2=无）
# ⚠️ 5/6 的 icon 是 1102=蓝心=EP；7/8 的 icon 是 1103=绿心=CP（③⁷⁹d 实锤）。
# ⚠️ Rush 权重先设 0：客户端 TimeLinePerformCmd 的 GetTarry 在弹队首之后执行，
# 实际读的是**下一格**的 IsNoDelay（反编译实锤的 off-by-one）。照实机实现的话
# 预览与实际会差一格；按"本格 Rush"实现则每次 Rush 相邻格都要 Restart 时间轴。
# 在客户端补丁修好 GetTarry 之前，先不随机发放 Rush（机制代码保留，见 _advance_atb）。
AT_BONUS_POOL = ((2, 45), (3, 14), (4, 4), (5, 12), (6, 4), (7, 10),
                 (8, 3), (109, 0), (111, 3), (251, 2), (110, 1))


def _at_bonus_roll(conn):
    # 离线自测用开关：随机奖励会让"固定伤害/固定顺序"的旧断言偶发失败，
    # _run_tests.py 给子进程设 AKATSUKI_NO_AT_BONUS=1（→ 全部 none）。
    if os.environ.get("AKATSUKI_NO_AT_BONUS") == "1":
        return 2
    import random as _r
    total = sum(w for _i, w in AT_BONUS_POOL)
    x = _r.random() * total
    acc = 0
    for bid, w in AT_BONUS_POOL:
        if w <= 0:
            continue
        acc += w
        if x < acc:
            return int(bid)
    return 2


def _at_bonus_data(bid):
    row = RA.at_bonus_row(bid)
    return {"id": int(bid),
            # 回合开始就用掉/生效的（回复、Rush）图标立即隐藏；Critical/Guard/
            # 即死要在这一轮里一直显示 → on_turn_start=false
            "on_turn_start": int(row["case"]) in (1, 21)}


def _at_bonus_front_case(conn):
    q = conn.state.get("at_bonus_queue") or []
    return int(RA.at_bonus_row(q[0])["case"]) if q else 0


def _push_attr(conn, order, attr, value):
    """224 AttrUpdate：直接改客户端 RoleData 的某个属性（绝对值）。"""
    conn.push(R.C_BATTLE, uint32=[[C2_ATTR_UPDATE], []],
              sint32=[[int(order), int(attr), int(value)]], strings=[[]])


def _initial_mob_hps(conn, n):
    """建账初值：线上只取服务器设计值；离线保持旧行为（优先客户端 115）。

    2026-10-30 用户口径：本任务只改开发版/在线版；离线版不做安全审计的
    血量账本改动，仍按旧逻辑优先读 role_hp（115 RolesHpRecord）。
    """
    import server_config as _SC
    mobs = _battle_mobs(conn)
    if _SC.ONLINE_RULES:
        hps = [float(x) for x in (mobs.get("hps") or [])]
        if len(hps) < n:
            hps = hps + [100.0] * (n - len(hps))
        elif len(hps) > n:
            hps = hps[:n]
        return hps
    efo = enemy_first_order(conn)
    role_hp = conn.state.get("role_hp") or []
    enemy_hp = [int(role_hp[efo + i]) for i in range(n)
                if efo + i < len(role_hp)]
    return enemy_hp if len(enemy_hp) == n \
        else list(mobs.get("hps") or [100] * n)


def _mob_hp_ledger(conn):
    """敌方血量账本（同 push_action 的建账逻辑）。

    ★ 2026-10-30 安全审计：**线上**账本初值只取服务器设计值
    mobs["hps"]，不再从客户端 115（RolesHpRecord）的敌方条目初始化
    （旧实现让改包客户端一发 115 报「敌人全 0 血」就能把 mob_hp 种成 0）。
    离线版保持旧逻辑，见 _initial_mob_hps。
    """
    hps = conn.state.get("mob_hp")
    if hps is not None:
        return hps
    mobs = _battle_mobs(conn)
    n = len(mobs.get("roles") or [])
    hps = _initial_mob_hps(conn, n)
    conn.state["mob_hp"] = hps
    return hps


def _at_bonus_begin(conn, order):
    """该单位回合开始：队首 AT 奖励生效（不弹队列——弹队列在 226 时）。

    回复类走 224 AttrUpdate 立刻落地（103 咏唱开始没有 role_update 通道，
    这样アーツ也能马上看到 HP/EP/CP 回复）；即死/暴击/防御挂本回合旗标，
    由伤害计算读取。"""
    order = int(order)
    # 上一轮留给这个单位的旗标先清掉（Guard 持续到自己的下一回合）
    for key in ("at_death_actor", "at_crit_actor", "at_guard"):
        d = conn.state.get(key)
        if isinstance(d, dict):
            d.pop(order, None)
    # ③⁷⁹b：109 回合开始时已经把回复类奖励**演出 + 落地**（_at_bonus_turn_start），
    # 这里只跳过**同一回合序号 + 同一单位**的重复加血。
    # ⚠️ 2026-10-22（用户实报"Guard 回合放魔法没被抵挡"）：旧实现 pop
    # `at_bonus_done_order` 后只比 order——上一回合的回复 done 标记会残留，
    # 在 103 咏唱开始时把本回合的 Guard/Critical 旗标直接跳过；103 的 226
    # 又把队列推进到下一格，101 发动时 `is_art_fire` 不再调 _at_bonus_begin
    # → 本回合的 Guard 永远不会挂上。改用 `at_bonus_applied=[seq,order]`
    # 精确到"本回合序号"，并在 103/101 都允许重新按当前队首挂旗标。
    _seq = int(conn.state.get("at_bonus_turn_seq") or 0)
    _applied = conn.state.get("at_bonus_applied")
    if (isinstance(_applied, list) and len(_applied) == 2
            and int(_applied[0]) == _seq and int(_applied[1]) == order):
        return
    conn.state.pop("at_bonus_done_order", None)
    q = conn.state.get("at_bonus_queue") or []
    if not q:
        return
    row = RA.at_bonus_row(q[0])
    case, icon, num = int(row["case"]), int(row["icon"]), int(row["num"])
    is_enemy = _is_enemy(conn, order)
    msg = None
    if case == 1 and icon == 1101:
        if is_enemy:
            hps = _mob_hp_ledger(conn)
            mobs = _battle_mobs(conn)
            idx = order - enemy_first_order(conn)
            if 0 <= idx < len(hps) and int(hps[idx]) > 0:
                hps_list = list(mobs.get("hps") or [])
                mx = int(hps_list[idx]) if idx < len(hps_list) and hps_list[idx] \
                    else int(hps[idx])
                heal = max(1, mx * num // 100)
                new = min(mx, int(hps[idx]) + heal)
                hps[idx] = new
                _push_attr(conn, order, 1, new)
                msg = "HP +%s（→%s/%s）" % (heal, new, mx)
        else:
            rh = conn.state.get("role_hp") or []
            mx_list = conn.state.get("role_hp_max") or []
            if 0 <= order < len(rh) and int(rh[order]) > 0:
                mx = int(mx_list[order]) if order < len(mx_list) \
                    and int(mx_list[order] or 0) > 0 else None
                if not mx:
                    rid = order_role(conn, order)
                    a = None
                    if rid:
                        try:
                            a = RA.player_attrs(
                                conn, rid, PD.base_uid_of(conn, rid))
                        except Exception:
                            a = None
                    mx = int(a[2]) if a else int(rh[order])
                heal = max(1, mx * num // 100)
                new = min(mx, int(rh[order]) + heal)
                rh[order] = new
                conn.state["role_hp"] = rh
                _push_attr(conn, order, 1, new)
                msg = "HP +%s（→%s/%s）" % (heal, new, mx)
    elif case == 1 and icon == 1102:
        # ③⁷⁹d：1102 = 蓝心 = EP（num 是百分比）。旧实现按 sprite 名
        # restorecp 当成 CP —— 用户看到的"CP/EP 反了"就是这里。
        if not is_enemy:
            cur = _ep_get(conn, order)
            mx = _max_ep(conn, order)
            heal = max(1, mx * num // 100)
            # 2026-10-25 用户第 2 条：EP 回复不能反而扣 EP。
            # 旧 `min(mx, cur+heal)` 在 cur 已经高于 mx（上限暂时变小/
            # 测试阵容 EP9999 被取消等）时会把 EP 拉回 mx → 实机表现为
            # "吃到 EP 回复反而掉 EP"。满了/超上限时本次不加也不减。
            if mx > 0 and cur > mx:
                _status_log(
                    conn, "! [AT奖励] Order %s EP %s 高于当前上限 %s"
                          " → 本次不加也不扣" % (order, cur, mx))
            if mx > 0 and cur >= mx:
                new = cur
            else:
                new = min(mx, cur + heal) if mx > 0 else cur + heal
            _ep_set(conn, order, new)
            if new != cur:
                # 没有实际变化时不要用服务器账本覆盖客户端（账本可能暂时
                # 落后于客户端 → 看起来像"回复把 EP 扣了"）。
                _push_attr(conn, order, 3, new)
            msg = "EP +%s（→%s/%s）" % (new - cur, new, mx)
    elif case == 1 and icon == 1103:
        # 1103 = 绿心 = CP（num 是平值）。
        cur = _cp_get(conn, order)
        new = min(CP_MAX, cur + num)
        _cp_add(conn, order, new - cur)
        _push_attr(conn, order, 5, new)
        msg = "CP +%s（→%s）" % (new - cur, new)
    elif case == 11:
        conn.state.setdefault("at_death_actor", {})[order] = True
        msg = "即死（这一手攻击秒杀目标）"
    elif case == 12:
        conn.state.setdefault("at_crit_actor", {})[order] = True
        msg = "Critical（攻击/魔法/回复 ×1.5）"
    elif case == 13:
        conn.state.setdefault("at_guard", {})[order] = True
        msg = "Guard（本回合你的攻击会被对方 guard）"
    elif case == 21:
        msg = "Rush（连续行动 2 次）"
    if msg:
        try:
            _status_log(conn, "> [AT奖励] Order %s 回合开始：%s（id %s）"
                        % (order, msg, int(q[0])))
            BLOG.at_bonus(conn, "%s（Order%d）的 AT 奖励发动：%s"
                          % (_battle_name(conn, order), int(order), msg))
        except Exception:
            pass


# AT 奖励演出用的技能 id：100000 = 原版 AT 奖励专用技能。
#   客户端 PlayerBattle.ATBonusSkill = 100000（反编译常量，实机只有相机轨）。
#   OrderBattleCommonSkill 把 100000-100100 全部随战斗场景预载。
# ③⁷⁹h（2026-10-17 用户："AT奖励CPEP不是这个特效，好像只是身上出现一点光效
# 而已，没有这么长的动画"）：原版身上那点光 = **status fx 6**。status_fx
# 资源包（webroot\data\data_status_fx_data_1.unity3d）里 id 6 的 _name 就是
# "atbonus"（_oneShot=0，挂点 hp_eff_body）。对应 status 表 901-906：
#   901 HP10% / 902 HP50% / 903 EP10% / 904 EP50% / 905 CP10 / 906 CP50
# （全部 _fx=6、_iconId=0、_fxOnFloatingText=151/152/153；context 2 含
# ShowOnBattle）。客户端 AttackPerformCmd.OnEndFx 按 attackees 的 status
# 调 Doll.AddStatusFx(6)，UpdateStatusPerformCmd 的队尾重建再按状态池保活。
# 此前用 arts_wt07/08/09（100007/8/9）是"回复术"整段动作演出，太长，错误。
AT_BONUS_SKILL = 100000
AT_BONUS_STATUS = {
    (1101, 10): 901, (1101, 50): 902,
    (1102, 10): 903, (1102, 50): 904,
    (1103, 10): 905, (1103, 50): 906,
}


def _at_bonus_status_id(icon, num):
    """AT 奖励图标+数值 → 对应的"回复 status"id（fx=6 atbonus）。"""
    sid = AT_BONUS_STATUS.get((int(icon), int(num)))
    if sid:
        return sid
    # 原版只有 10/50 两档；其他数值按同族 10 档发（数值以 diff_* 为准）
    return {1101: 901, 1102: 903, 1103: 905}.get(int(icon))


def _at_bonus_status_params(icon, num):
    """status 901-906 的 case_params：HP/EP 是百分比(2)、CP 是平值(1)。"""
    return [1 if int(icon) == 1103 else 2, int(num), 0, 0, 0, 0]


_ATTR_LABEL = {1: "HP", 2: "最大HP", 3: "EP", 4: "最大EP", 5: "CP",
               6: "STR", 7: "DEF", 8: "ATS", 9: "ADF", 10: "SPD",
               11: "MOV", 12: "DEX", 13: "AGL", 14: "RNG"}


def _fixed_damage_1078(conn, caster, target, params, skill_id, hps,
                       hp_after, dmg_float, survived_targets=None,
                       guard=False):
    """case 1078（DamageByCasterAttr）：技能命中时**立即**结算的固定伤害。

    爆雷符・SP 等技能的 add 11162/12298 参数 = [属性, 倍率%]：
      11162 [6,5000]  = 施术者 STR×50
      12298 [6,10000] = 施术者 STR×100（ステルス・SP 中）
    客户端 StatusCase 里 `DamageByCasterAttr.TickCounterCap => -1`（无回合），
    说明它本来就不是持续状态——原版在命中当下就打这笔伤害，无视减伤。
    以前这里误把 params[0]（STR=6）当成回合数挂成 6 回合的状态，既没有
    立即伤害又多出一个状态；现在改为立即结算、不挂状态。
    """
    efo = enemy_first_order(conn)
    attr = int(params[0]) if params else 0
    rate = int(params[1]) if len(params) > 1 else 0
    if not attr or not rate:
        return 0
    target = int(target)
    if target < efo:
        return 0                      # 1078 目前只出现在对敌攻击上
    # AT 奖励 Guard（挂在出手者身上）：这一手的所有伤害都被目标挡住，
    # 包括 case 1078 的固定伤害。以前 Guard 只把主伤害 d 置 0，1078 在
    # 后面独立结算，导致"基本攻击被挡、固定伤害照常扣血"。
    if guard:
        hp_after[target] = int(hps[target - efo])
        try:
            BLOG.damage(
                conn, "%s 的「%s」固定伤害 → %s：被 Guard 抵消（%s×%d）"
                % (_battle_name(conn, int(caster)),
                   _battle_skill_name(skill_id), _battle_name(conn, target),
                   _ATTR_LABEL.get(attr, "attr%d" % attr), rate // 100))
        except Exception:
            pass
        return 0
    idx = target - efo
    if not (0 <= idx < len(hps)) or int(hps[idx]) <= 0:
        return 0
    if int(caster) >= efo:
        base = _enemy_combat_attr(conn, int(caster), attr, magic=(attr == 8))
    else:
        base = _player_combat_attr(conn, int(caster), attr)
    dmg = max(1, int(round(float(base) * rate / 100.0)))
    before = int(hps[idx])
    new = max(0, before - dmg)
    survived = False
    if dmg >= before and _enemy_survive_take(conn, target):
        new = 1
        survived = True
        if survived_targets is not None:
            survived_targets.add(target)
    applied = before - new
    hps[idx] = new
    hp_after[target] = new
    # 2026-10-22 用户口径：固定伤害和主伤害**合并显示**（「还是像之前一样
    # 合并就好了，我后面看到日志里的信息了」）。所以并进本手 dmg_float，
    # 客户端用一个合计跳字；不再单独发 post_info。
    # 2026-10-24：击杀时跳字用完整固定伤害 dmg，不被剩余 HP 截断。
    dmg_float[target] = int(dmg_float.get(target, 0)) - (
        int(dmg) if new <= 0 else applied)
    _raid_add_damage(conn, applied)
    try:
        BLOG.damage(
            conn, "%s 的「%s」固定伤害 → %s：%d（%s×%d，无视减伤；"
            "HP %d → %d）%s"
            % (_battle_name(conn, int(caster)),
               _battle_skill_name(skill_id), _battle_name(conn, target),
               applied, _ATTR_LABEL.get(attr, "attr%d" % attr),
               rate // 100, before, new,
               "　[戦闘不能回避发动，HP 停 1]" if survived else ""))
    except Exception:
        pass
    return applied


def _instakill_survive(conn, target, hps, hp_after, dmg_float,
                       survived_targets):
    """即死命中时先结算「戦闘不能回避」。

    被动原文：『一撃での戦闘不能を無効化』——只是**无效这次即死**，不是
    伤害，所以 HP **保持原值**（旧版错误地把它压到 1，导致随后的 6 连撃
    只能打出 1 点就秒杀，用户看不到 6 次固定伤害）。
    返回 True = 被回避（没死，HP 不变，消耗 1 次回避次数）。
    返回 False = 没有回避被动/次数用尽 → 调用方照常秒杀。
    """
    efo = enemy_first_order(conn)
    target = int(target)
    idx = target - efo
    if not (0 <= idx < len(hps)):
        return False
    if not _enemy_survive_take(conn, target):
        return False
    hp_after[target] = int(hps[idx])
    if survived_targets is not None:
        survived_targets.add(target)
    try:
        BLOG.status(
            conn, "%s 的戦闘不能回避发动：即死被无效（HP 保持 %d）"
            % (_battle_name(conn, target), int(hps[idx])))
    except Exception:
        pass
    return True


def _heal_gain(conn, order):
    """714/715 Increase/DecreaseGainHp → 回复量倍率。"""
    try:
        fx = _fx_role(conn, int(order)) or {}
        pt = _fx_party_at(conn, order)
        mods = _combat_status_mods(conn, int(order))
        nb = _named_buff_agg(conn, int(order))
        pct = (float(fx.get("gain_hp") or 0)
               + float(pt.get("gain_hp") or 0)
               + float(mods.get("gain_hp") or 0)
               + float(nb.get("gain_hp") or 0))
        return max(0.0, 1.0 + pct / 100.0)
    except Exception:
        return 1.0


def _at_bonus_turn_start(conn):
    """③⁷⁹b/③⁷⁹d/③⁷⁹h（2026-10-17）：109 = ATBonusState，队首奖励生效。

    把回复类（case 1：HP/EP/CP）做成一条 **BattleAttackInfo** 随 211 回给客户端：
      * attackees_info[order].diff_hp / diff_cp / diff_ep = 回复量（飘字）
      * roles_data_update = 绝对值落地
      * skill = 100000（客户端常量 ATBonusSkill；battle_at 只有相机轨）
      * attackees_info[order].status = 901-906（_fx=6 "atbonus" 身上小光效）
    → 客户端 AttackPerformCmd.OnDataUpdate 立即改值 + ShowHpBar 播放血条动画，
      OnEndFx 按 status.Fx 调 Doll.AddStatusFx(6)。
    ③⁷⁹h（用户："好像只是身上出现一点光效而已，没有这么长的动画"）：此前用
    arts_wt07/08/09 的整段回复动作演出是错的；原版就是技能 100000 + status
    fx 6。513 先于 211 推，保证队尾全量重建不把 fx 清掉。
    ③⁷⁹d：**已经满了也照发演出包**（不带 diff/role_update）——小光效照亮。
    非回复类（即死/暴击/防御/Rush）不在此处理，仍由 _at_bonus_begin 在
    出手时挂旗标。返回 List[BattleAttackInfo dict]（可能为空）。
    """
    q = conn.state.get("at_bonus_queue") or []
    if not q:
        return []
    orders = _atb_order(conn)
    if not orders:
        return []
    order = int(orders[0])
    seq = int(conn.state.get("at_bonus_turn_seq") or 0)
    if conn.state.get("at_bonus_applied") == [seq, order]:
        return []                    # 同一回合重复的 109（resume 等）不重复回复
    row = RA.at_bonus_row(q[0])
    case, icon, num = int(row["case"]), int(row["icon"]), int(row["num"])
    if case != 1:
        # ③⁷⁹d 诊断：非回复类（Guard/Critical/即死/Rush）在**回合开始时**
        # 只记录队首，不问 flag；flag 由出手时的 _at_bonus_begin 挂（那里
        # 会再记一条）。用户复验 Guard 时对照这两条的时间即可判断
        # "打的时候 Guard 是否已经进入这一回合"。
        if case in (11, 12, 13, 21):
            try:
                _status_log(conn, "> [AT奖励] Order %s 回合开始：队首 id %s"
                                  "（case %s）" % (order, int(q[0]), case))
            except Exception:
                pass
        return []
    is_enemy = _is_enemy(conn, order)
    role_upd = {}
    # diffs 保持非 None：值再空也走"逐目标"分支 → attackees_info 里仍有
    # 该单位（is_hit），客户端就会播演出；只是不飘字、不改数值。
    diffs = {}
    diffs_cp = None
    diffs_ep = None
    msg = None
    if icon == 1101:                 # HP +num%
        if is_enemy:
            hps = _mob_hp_ledger(conn)
            mobs = _battle_mobs(conn)
            idx = order - enemy_first_order(conn)
            if not (0 <= idx < len(hps)) or int(hps[idx]) <= 0:
                return []
            cur = int(hps[idx])
            hp_list = list(mobs.get("hps") or [])
            mx = int(hp_list[idx]) if idx < len(hp_list) and hp_list[idx] \
                else cur
            heal = max(1, mx * num // 100)
            new = min(mx, cur + heal)
            if new <= cur:
                diffs = {order: 0}       # ③⁷⁹f：满了也飘 0
                msg = "HP +0（已满）"
            else:
                hps[idx] = new
                role_upd[order] = {"hp": new}
                diffs = {order: new - cur}
                msg = "HP +%s（→%s/%s）" % (new - cur, new, mx)
        else:
            rh = conn.state.get("role_hp") or []
            mx_list = conn.state.get("role_hp_max") or []
            if not (0 <= order < len(rh)) or int(rh[order]) <= 0:
                return []
            cur = int(rh[order])
            mx = int(mx_list[order]) if order < len(mx_list) \
                and int(mx_list[order] or 0) > 0 else 0
            if not mx:
                rid = order_role(conn, order)
                a = None
                if rid:
                    try:
                        a = RA.player_attrs(
                            conn, rid, PD.base_uid_of(conn, rid))
                    except Exception:
                        a = None
                mx = int(a[2]) if a else cur
            heal = max(1, int(round(mx * num / 100.0
                                    * _heal_gain(conn, order))))
            new = min(mx, cur + heal)
            if new <= cur:
                diffs = {order: 0}       # ③⁷⁹f：满了也飘 0
                msg = "HP +0（已满）"
            else:
                rh[order] = new
                conn.state["role_hp"] = rh
                role_upd[order] = {"hp": new}
                diffs = {order: new - cur}
                msg = "HP +%s（→%s/%s）" % (new - cur, new, mx)
    elif icon == 1102:               # EP +num%（③⁷⁹d：蓝心 = EP）
        if is_enemy:
            return []
        cur = _ep_get(conn, order)
        mx = _max_ep(conn, order)
        heal = max(1, mx * num // 100)
        # 2026-10-25 用户第 2 条：回复不能反而扣 EP（见 _at_bonus_begin 同款）。
        if mx > 0 and cur > mx:
            _status_log(
                conn, "! [AT奖励] Order %s EP %s 高于当前上限 %s"
                      " → 本次不加也不扣" % (order, cur, mx))
        if mx > 0 and cur >= mx:
            new = cur
        else:
            new = min(mx, cur + heal) if mx > 0 else cur + heal
        if new <= cur:
            diffs_ep = {order: 0}        # ③⁷⁹f：满了也飘 0
            msg = "EP +0（已满）"
        else:
            _ep_set(conn, order, new)
            role_upd[order] = {"ep": new}
            diffs_ep = {order: new - cur}
            msg = "EP +%s（→%s/%s）" % (new - cur, new, mx)
    elif icon == 1103:               # CP +num（③⁷⁹d：绿心 = CP）
        cur = _cp_get(conn, order)
        new = min(CP_MAX, cur + num)
        if new <= cur:
            diffs_cp = {order: 0}        # ③⁷⁹f：满了也飘 0
            msg = "CP +0（已满）"
        else:
            # wa215：这一笔已经通过 211 的 diffs_cp 飘字 → 不再进队列
            _cp_add(conn, order, new - cur, show=False)
            role_upd[order] = {"cp": new}
            diffs_cp = {order: new - cur}
            # ③⁷⁹f（用户例子）：160 + 50 → 上限 200，应飘 **40**（实际增量）
            msg = "CP +%s（→%s）" % (new - cur, new)
    else:
        return []
    pos = _enemy_pos(conn, order) if is_enemy else _order_pos(conn, order)
    # レイド（battle_type=2）：total_damage 是挑战分（BOSS 开局 HP − 当前 HP），
    # 别让回复量顶掉它。
    _ct = _raid_score(conn)
    # ③⁷⁹h：原版 AT 奖励 = 技能 100000（只有相机轨，无长动画）+ status
    # 901-906（_fx=6 "atbonus"：身上的小光效）。513 必须**先于** 211 回包
    # 进入客户端状态池，否则队尾全量重建会把刚挂上的 fx 清掉（③⁶⁷续12）。
    status_map = None
    sid = _at_bonus_status_id(icon, num)
    if sid:
        params = _at_bonus_status_params(icon, num)
        if is_enemy:
            # 敌方没有可用的状态池 uid → 不发 status（避免半截光效）
            status_map = None
        else:
            status_map = {order: [_status_data(sid, params)]}
            uid = _unit_uid(conn, order)
            if uid:
                _status_append(conn, uid, sid, params)
                # 本次行动结束 _status_tick 递减到 0 → 514 解除；doll 上的
                # fx 随下一个攻击包的队尾重建一起消失（原版也是亮一下）。
                _st_case = {1101: 256, 1102: 258, 1103: 260}.get(int(icon), 0)
                conn.state.setdefault("pstatus", {}).setdefault(
                    str(int(order)), []).append(
                        {"id": int(sid), "case": _st_case, "left": 1})
        try:
            _status_log(conn, "> [AT奖励] Order %s 挂 status %s"
                              "（fx 6 atbonus）" % (order, sid))
        except Exception:
            pass
    info = attack_info(order, AT_BONUS_SKILL, [order], pos, 0, kill=False,
                       role_update=role_upd or None,
                       diffs=diffs, diffs_cp=diffs_cp, diffs_ep=diffs_ep,
                       status_map=status_map,
                       main_skill=False, challenge_total=_ct)
    conn.state["at_bonus_done_order"] = order
    conn.state["at_bonus_applied"] = [seq, order]
    try:
        _status_log(conn, "> [AT奖励] Order %s 回合开始：%s（id %s，演出包）"
                    % (order, msg, int(q[0])))
        BLOG.at_bonus(conn, "%s（Order%d）的 AT 奖励回复：%s"
                      % (_battle_name(conn, order), int(order), msg))
    except Exception:
        pass
    return [info]


def _at_bonus_flag(conn, order, key):
    d = conn.state.get(key)
    return bool(isinstance(d, dict) and d.get(int(order)))


def _next_at_bonus(conn):
    """EndTurn 的第二个字符串：这一回合的 AT 奖励。

    客户端 AddATBonusData 会做 ATBonusDatas[0] / RemoveAt(0) / Add(新的)，
    队列空了就 IndexOutOfRange，所以要一直补。服务器同步弹队首、补新 roll。
    """
    q = conn.state.get("at_bonus_queue")
    if not isinstance(q, list) or not q:
        q = [_at_bonus_roll(conn) for _ in range(AT_BONUS_SLOTS)]
    else:
        q.pop(0)
        q.append(_at_bonus_roll(conn))
    conn.state["at_bonus_queue"] = q
    # ③⁷⁹b：回合序号 +1——109 的回复演出按 (序号, order) 去重（同一回合
    # 重复的 109 / resume 不会二次加血）。
    conn.state["at_bonus_turn_seq"] = \
        int(conn.state.get("at_bonus_turn_seq") or 0) + 1
    return _at_bonus_data(q[-1])


def push_end_battle(conn, win=True):
    """202 EndBattle。

    strargs = [win 的 JSON, Reward 的 JSON, List<BattleAttackInfo> 的 JSON]

    客户端 HandleServerEnd 只是把 IsBattleFinish / IsGameWin / RewardData 记下来，
    真正"通关"是在下一次 TurnEndState.OnEnter：
        if (IsBattleFinish) { IsGameWin ? NormalGameWin(IsWin=true) : IsLose=true; }
    所以这一包可以在任意时刻发 —— 只要之后还会走到 TurnEndState（每个动作演完都会）。
    """
    # 2026-11-01 用户第 2 条：同探索地内 CP 继承——战斗结束先把当前 CP
    # 按角色记入 dungeon_cp，下一场开战恢复（换层同样保留）。
    try:
        remember_dungeon_cp(conn)
    except Exception:
        pass
    payload = ["true" if win else "false", _json(reward_json(conn, win)), "[]"]
    conn.push(R.C_BATTLE, uint32=[[C2_END_BATTLE], []], sint32=[[]], strings=[payload])
    try:
        BLOG.system(conn, "═══ 战斗结束：%s ═══" % ("胜利" if win else "败北"))
    except Exception:
        pass
    # 战斗生命周期标记（2026-10-17）：正常运行到 202 = 战斗已在客户端收尾，
    # 清掉标记——_send_back_to_city 只在"标记还在"（被打断的战斗）时补 202。
    conn.state.pop("in_battle", None)
    conn.state.pop("battle_retreat", None)   # 撤退标记随本场结束清除
    clear_spelling(conn)          # ③⁶¹：战斗结束，清待发动的咏唱
    _status_clear_all(conn)       # ③⁶⁷：清 BUFF 图标（推 514）+ 账本
    # 记胜负。副本里打完要抹怪（push_end_reward 里看这个标记），
    # 输了当然不抹。
    conn.state["battle_won"] = win
    # ③⁷⁹j 防重复战斗：胜利瞬间把这只怪的 uid 记进本局 done 表——
    # push_end_reward → 1.5s 后才推 514 抹除，这个窗口里客户端的重复
    # Interact Ready Start Battle 包（实机 19:09:11 就发生在发奖后 1s）
    # 不该再开第二场。dungeon 的 KIND_MOB 入口查这张表。
    # 2026-11-02：按开战楼层分桶 {floor: [uid]}——怪 uid 跨层会复用
    # （5009 第2层普通怪与 BOSS 层都是 101000173），平铺表会把 BOSS
    # 误判成"已击破待抹除"→ 不开战还把 BOSS 从地图上抹掉。
    if win:
        _du = conn.state.get("dungeon_mob_uid")
        if _du is not None:
            _dfl = str(conn.state.get("dungeon_mob_floor") or "")
            _dd = conn.state.get("dungeon_mob_done")
            if not isinstance(_dd, dict):
                _dd = {}
                conn.state["dungeon_mob_done"] = _dd
            _lst = _dd.setdefault(_dfl, [])
            if str(_du) not in _lst:
                _lst.append(str(_du))
    # 评价系统（⑮⁸）：Boss 战胜利 → 记录本场回合数（取最大 = 最拖的一场）。
    if win and conn.state.get("battle_is_boss"):
        try:
            acts = int(conn.state.get("battle_boss_acts") or 0)
            old = int(conn.state.get("dungeon_boss_turns") or 0)
            conn.state["dungeon_boss_turns"] = max(old, acts)
        except Exception:
            pass
    if win:
        # 戦闘手帳：戦闘勝利 +1 + 魔獣図鑑「登録」（幂等：一场只记一次）
        try:
            import battlestats as _BS
            if not conn.state.get("bstats_win_counted"):
                conn.state["bstats_win_counted"] = True
                _BS.battle_win(conn)
        except Exception:
            pass
        # 快速战斗（战斗训练）：**胜利这一刻**就把对应任务结算掉——
        # 客户端的战斗结算画面 / 面板的"クリア済み"标记要在结算时就已经是
        # 完成状态（放到 +5s 的收尾钩子里实测太晚：玩家回来时还显示未完成）。
        try:
            import training as T
            T.after_battle(conn, int((conn.state.get("battle_mobs") or {})
                                     .get("trigger_id") or 0))
        except Exception:
            pass
        # 无限之塔（2026-10-21）：胜利 → 完成 quest 60500+层号 + 授星 +
        # triggerOnReward 礼盒（Q.complete 内）。客户端回街区后面板重开时
        # CheckTopStage 看到 Completed → 自动解锁下一层。
        try:
            import endless_tower as _ET
            _ET.after_battle(conn, int((conn.state.get("battle_mobs") or {})
                                       .get("trigger_id") or 0))
        except Exception:
            pass
        # ③⁷⁹m 讨伐计数步（353 手配魔獣等）：本场击破的敌方 role 报给
        # quests.on_enemy_killed（写 killed_mobs + 推 529；达成后补推 check）。
        # 每场只报一次（push_start_battle 清标记）；胜利 = 敌方全灭。
        if not conn.state.get("battle_kills_counted"):
            conn.state["battle_kills_counted"] = True
            try:
                import quests as _QK
                _roles = list((conn.state.get("battle_mobs") or {})
                              .get("roles") or [])
                if _roles:
                    _QK.on_enemy_killed(conn, _roles)
            except Exception:
                pass


_EMPTY_REWARD = {"items": {}, "sepiths": {}, "exps": {}, "death": 0}


def reward_json(conn, win):
    """HandleServerEnd 里 IsGameWin 为真时读 strargs[1] 反序列化成 Reward。

    胜利时按 design 表结算（rewards.battle_reward）：经验（ProvideExp =
    role._exp + (lv-1)*2，我方全员同额）/ 耀晶片（giftbox(_giftGroup).
    Currency）/ 掉落（itemdrop(_dropGroup) 抽一格）。结算带副作用（入账+
    推送），所以**同一场只算一次**（battle_rewarded 幂等标记，run_auto_battle
    开局清掉）。

    Reward json（Game.Player.Battle.Reward 反编译）：
        items   {itemId: amount}
        sepiths {CurrencyType: amount}
        exps    {order: [角色 Exp, 主石英 Exp]}，Exp={old_lv,new_lv,exp}
        death   int
    注意 exps[order] **必须两个元素**：ResultData.CreateUnitResult 无条件
    读 exp[1]（主石英），少一个 = 战斗结算画面 IndexOutOfRange。
    """
    if not win:
        return dict(_EMPTY_REWARD)
    if conn.state.get("battle_rewarded"):
        return conn.state.get("battle_reward_json") or dict(_EMPTY_REWARD)
    out = dict(_EMPTY_REWARD)
    try:
        import rewards as RW
        out = RW.battle_reward(conn)
        # 训练关的说明食材/关卡物品塞进「獲得物一覧」（实际发放仍在回城）
        try:
            import training as _T
            _T.extend_reward_json(conn, out)
        except Exception:
            pass
    except Exception:
        import traceback
        try:
            import game_server as GS
            GS.log("! [战斗] 奖励结算异常：")
            for line in traceback.format_exc().splitlines():
                GS.log("    " + line)
        except Exception:
            pass
    conn.state["battle_rewarded"] = True
    conn.state["battle_reward_json"] = out
    return out


def push_end_reward(conn):
    """奖励界面点完之后的收尾。客户端 EndReward(107) -> 服务器 EndReward(209)。"""
    conn.push(R.C_BATTLE, uint32=[[C2_END_REWARD], []], sint32=[[]], strings=[[]])
    # ★ 延后的分隊等级推送（通用规则）：战斗里入账的分隊经验在**击杀瞬间**
    #   只改状态、不推 513——否则客户端收到的 Lv 变化会当场弹「升级」横幅
    #   （用户实机：放 S 技击杀的一瞬就弹，应该在战斗结束返回城镇后才出现）。
    #   客户端 EndReward(107) = 结算画面点完、即将返回城镇——在这里补推，
    #   横幅随"回城"出现。训练/剧情/副本战斗都走这条 107→209 收尾。
    if conn.state.pop("player_level_push_pending", False):
        try:
            import leveling as LV
            LV.push_update(conn)
            import game_server as GS
            GS.log("> [等级] 战斗收尾：补推分隊 Lv%s（升级横幅在回城时弹）"
                   % LV.level_of(conn))
        except Exception:
            pass
    mobs = conn.state.get("battle_mobs") or {}
    is_trigger_battle = bool(mobs.get("trigger_id"))
    # 副本里开的剧情战（考试 60101 猟兵战等）会带 story_battle_in_dungeon 标记。
    in_dungeon = bool(conn.state.pop("story_battle_in_dungeon", False)) \
        or conn.state.get("dungeon_mob_uid") is not None
    # ★ 2026-10-26（用户：考试会场第三战后光点/第二层不播剧情）：
    #   _remove_dungeon_mob 的 notify 里要读 battle_mobs 的 group/cls 交给
    #   quests.on_kill（考试三只静态怪 group 101/102/103）。旧顺序先把
    #   battle_mobs pop 掉再调用 → group=None → on_kill 里 int(None) 抛异常
    #   被静默吞掉 → 第 1 步只走通用 on_enemy_killed 记 killed_mobs=1，
    #   110206（2×100101）永远不满足，后续光点/第二层全部不播。
    #   先取 mobs 再交给 _remove_dungeon_mob，最后才清 battle_mobs。
    _remove_dungeon_mob(conn, mobs)
    # ★ 2026-10-26（用户：手配魔獣战斗无限循环）：结算开始即清掉本场
    #   spec。旧实现只在败北/下一场 run_auto_battle 时覆盖，胜利后
    #   battle_mobs 一直残留——151 的「已在战斗中」判断会把上一场训练战
    #   当成 151 重推，且结算时 _training_battle 读到旧 trigger →
    #   跳过 after_story_battle，任务步永远不推进。
    #   本函数后面都用局部 mobs；_training_battle 改用 _training_trigger。
    conn.state.pop("battle_mobs", None)
    # レイドバトル（Challenge）：结算收尾 = 累计伤害/名次落账 + 奖励 + 推
    # C_CHALLENGE 786（客户端靠它重开 panel_challenge）。客户端打完像训练战
    # 一样自己回街区 → 不需要 SwitchCity（下面无 trigger_id 自然跳过）。
    if conn.state.get("challenge_battle"):
        try:
            import challenge as _CH
            _CH.on_battle_end(conn)
        except Exception:
            pass
    # レイドボス討伐（Conquering）：结算 = credit/进度落账 + 推 20/24 + 还原出战队。
    if conn.state.get("conquering_battle"):
        try:
            import conquering as _CQ
            _CQ.on_battle_end(conn)
        except Exception:
            pass
    # 战斗里真的升级过（battle_levelups>0）才重推角色同步 —— 没升级就跳过，
    # 副本中推全量 role sync 没收益、还有搅乱客户端队伍数据的风险。
    if conn.state.get("battle_levelups"):
        import threading

        def _resync_roles():
            try:
                import handlers as H2
                H2.push_role_sync(conn)
                # 2026-10-11：连 Level 实体一起重推（角色面板/状态页按
                # role-local-<rid> 的 Level 显示等级；只推 role sync 时
                # 部分界面还停旧等级——用户报"每场都显示 3→4"的可疑源）
                H2.push_level_sync(conn)
            except Exception:
                pass
        threading.Timer(5.0, _resync_roles).start()
    # 战斗掉落角色（③⁷⁹：关底咪西 BOSS 等）：结算面板关掉后补推角色同步 +
    # 561(CreateType=3 ItemDrop) —— 客户端 GlobalCarouselHandler 收到非 Normal
    # 的角色更新 → PanelRewardNotifier type 6「角色获得」通知。资料在
    # rewards.battle_reward 里登记（含已拥有时的複製体）。
    _role_gain = conn.state.pop("battle_role_gain", None)
    if _role_gain:
        import threading as _th_rg

        def _role_gain_sync():
            try:
                import handlers as H2
                H2.push_level_sync(conn)   # 複製体 uid 也要 Level 实体
                H2.push_role_sync(conn)    # 角色表入账（结算已结束，安全）
                H2.push_role_got(conn, _role_gain.get("roles") or [])
            except Exception:
                pass

        _th_rg.Timer(2.0, _role_gain_sync).start()
    # 败北后放弃（GameLoseState → Deinitialize → EndReward → 107）：
    # 不走剧情推进链（after_story_battle 会把败北当胜利去推 AVG/任务步），
    # 只做回满 + 回城。コンティニュー（110→212）则根本不会走到这里。
    if conn.state.get("battle_lost"):
        # 战败 → 解除"剧情战已开"占位，允许玩家回场景后重新点光点接战
        # （351 步2 等；胜利时占位保留到 after_story_battle 收尾）。
        conn.state.pop("story_battle_trigger", None)
        # ★ 2026-10-28 用户第 3/6 条：撤退不会走 push_end_battle（204+226
        # 由客户端 FleeSuccess 自行收尾），旧实现这里**不清战斗标记/状态**
        # → in_battle 挂到下一场、battle_retreat 永远为 True（下一场撤退
        # 被忽略=卡住）、上一场的 buff/图标残留。这里统一清掉。
        conn.state.pop("in_battle", None)
        conn.state.pop("battle_retreat", None)
        clear_spelling(conn)
        _status_clear_all(conn)
        import threading
        threading.Timer(2.5, _restore_after_loss, args=(conn,)).start()
        if is_trigger_battle and not in_dungeon \
                and not _training_trigger(mobs.get("trigger_id")) \
                and _should_push_switchcity(conn):
            threading.Timer(1.5, _return_to_city_after_loss,
                            args=(conn,)).start()
        else:
            import game_server as GS3
            GS3.log("> 战斗败北：客户端自行返回场景（不推 SwitchCity）")
        return

    if is_trigger_battle:
        tid_battle = int(mobs.get("trigger_id") or 0)
        # 无限之塔（2026-10-21）：客户端打完会自己回街区并重开 panel_tower
        # （SubSceneDistrict.CheckAndOpenPanelEndlessTower 用 OpenGroupId），
        # 不能推 SwitchCity（会重载街区），也不该走剧情收尾链。
        try:
            import endless_tower as _ET
            if _ET.is_tower_trigger(tid_battle):
                import game_server as _GSET
                _GSET.log("> 无限之塔结束：不推回城/剧情链（客户端自行返回并重开面板）")
                return
        except Exception:
            pass
        if _training_trigger(mobs.get("trigger_id")):
            # 战斗训练（quickbattle）：客户端打完会**自己**切回街区
            # （OnBattleStart 记了 BattleBackScene=district，Deinitialize ->
            # BattleToExploration -> SwitchSubScene(district)），面板由
            # SubSceneDistrict.OnSceneSwitched -> CheckAndOpenPanelQuickBattle
            # 自动重开、GetInitIndices 用 _lastSelectedTERow 停在原章节。
            # ★ 服务器不要再推 SwitchCity：客户端自返回和它总在同一秒竞争，
            #   后到的那次会让街区整个**重载一遍**（用户报的"退出战斗加载了
            #   两次"），而且第二次重载还会把刚重开的面板顶掉（isEnteredBattle
            #   已消费，不会再重开 → 用户报的"退出后没回到训练面板"）。
            #   结算（星级 + check 触发器）在胜利刹那就发过了（push_end_battle）。
            import game_server as GS
            GS.log("> 战斗训练结束：不推回城（客户端自行返回街区并重开面板）")
            return
        # ★ 2026-10-26（用户：302 异常事故调查2 剧情战斗打了两遍）：
        #   结算（107→209）到收尾链（after_story_battle）之间有最长 5s 的
        #   窗口。玩家在这段时间再点同一个任务光点，会重播"进行中场景"
        #   （302 步5 = 50099/AVG 10201），AVG 尾的剧情战斗触发器又被客户端
        #   上报 → 同一场战斗再开一遍。实机 20:39:27 结算 → 20:39:32 点
        #   53205 → 50099 重播 → 20:39:34 又发 60301。
        #   这里留"收尾进行中"标记，quests._fire_pending_scene 看到就忽略
        #   重播；_after_story_battle 结束时清除。
        conn.state["story_battle_clearing"] = tid_battle
        import threading
        if in_dungeon:
            # 副本里开的剧情战（考试 60101 猟兵战）：客户端打完会像普通
            # 摸怪战一样自己切回楼层场景——**不能推 SwitchCity**（否则把
            # 考生传送回城）。只补收尾链（等它回到楼层上再推 110231）。
            # ⚠️ 原 5s：用户实测"战斗后剧情延迟好几秒"——收到 EndReward
            # （= 玩家点完结算，战斗开始关闭）后 2s 客户端已回到楼层，
            # 收尾链改 2s。
            threading.Timer(2.0, _after_story_battle,
                            args=(conn, tid_battle)).start()
            return
        # 剧情战斗（序章那种）：客户端打完会关掉 battle 子场景，**序章期**
        # 停在黑屏（BattleBackScene 为空 → CloseSubScene，没人拉它回来），
        # 得靠服务器推 Exploration **SwitchCity** 回城：
        #     HandleSwitchCity -> Dispatch(64) -> SceneExploration.ChangeToCity
        #     -> ChangeToDistrict（进城镇）。
        # ★ 2026-10-16（用户报"打完基尔巴特回城加载出现了2次"）：新手期之后
        #   客户端**自己会回街区**（与训练战同机制；实机日志实锤：战斗结束
        #   0 秒客户端就发 GetList(城区) 回家请求）。再推 SwitchCity 会把
        #   街区整个重载第二遍。101 已完成 → 一律不推；101 未完成（序章期）
        #   → 保留旧推法（那时客户端没有可自回的场景）。
        import threading
        if int(tid_battle or 0) == 60004:
            # 序章新手战（森林の魔狼）：**先剧情、后回城**（2026-10-10 用户
            # 实机对照视频："先进入剧情，再返回城镇；实测是先回城后触发剧情"）。
            # 这里**不推 SwitchCity** —— 战斗子场景关闭后直接 fire AVG 10002
            # （trigger 110127，带自己的背景在收尾画面上播）；剧情结尾客户端
            # 发回 110128 → design.exec_trigger 完成 101 并把玩家送回克洛斯贝尔。
            # 兜底见 quests._prologue_scene_watchdog（+360s 仍未完成 → 先回城）。
            threading.Timer(3.5, _after_story_battle,
                            args=(conn, tid_battle)).start()
            return
        if _should_push_switchcity(conn):
            threading.Timer(2.0, _send_back_to_city, args=(conn,)).start()
        else:
            import game_server as GS3
            GS3.log("> 剧情战斗结束：客户端自行回街区（不推 SwitchCity）")
        # 剧情战斗的收尾链（如 104 第 6 步伏击战 → 110411 = AVG 10012 +
        # 全部步骤完成）：回城切换走完后 5s 再推，保证客户端已经回到街区
        # 场景（AVG 由 SceneExploration 处理）；客户端自回时同样等 5s。
        # ★ 2026-10-18 16:00 用户（356）："战斗结束后立刻播放下一步动画"
        #   → 354/356 的温泉魔兽战（60352/60353）收尾 AVG 缩短到 1.5s。
        # ★ 2026-10-19 用户（453 アルモリカ村の魔獣退治）："战斗结束后接下来
        #   的剧情跳出来太慢了"——60451 同样改成 1.5s；455 的剧情战 60452
        #   （AVG 12317 尾）也按同一节奏。
        _after_delay = _post_battle_delay(tid_battle)
        threading.Timer(_after_delay, _after_story_battle,
                        args=(conn, tid_battle)).start()


def _training_trigger(tid):
    """战斗 trigger 是否属于战斗训练（training_event 表反查）。"""
    tid = int(tid or 0)
    if not tid:
        return False
    try:
        import training as T
        return T.is_training_trigger(tid)
    except Exception:
        return False


def _training_battle(conn):
    """当前这场触发战斗是否属于战斗训练（battle_mobs.trigger_id 反查）。"""
    return _training_trigger(
        (conn.state.get("battle_mobs") or {}).get("trigger_id"))


# 剧情战斗胜利 → 收尾 AVG 的延迟（秒）。用户实报"剧情跳出来太慢"的批次
# 用 1.5s（客户端此时已回到街区/楼层）；其余保持 5s 观察窗。
# 2026-10-20（用户："公都警察训练战后剧情动画要立刻衔接上"）：
#   758 的两场模拟战 60755/60756 也改成 1.5s——BattleBackScene 已回街区，
#   5s 的观察窗只会让玩家以为又卡住了。
# 2026-10-20 晚（823 アイリ再び）：60718（mob 1564）同样 1.5s——
#   用户："爱丽再临主线战斗过后播放剧情动画太慢了"。
FAST_STORY_BATTLE_DELAYS = (60352, 60353, 60451, 60452, 60755, 60756,
                            60718)


def _post_battle_delay(tid):
    return 1.5 if int(tid or 0) in FAST_STORY_BATTLE_DELAYS else 5.0


def _after_story_battle(conn, battle_tid):
    """剧情战斗结算后的补链（在 _send_back_to_city 之后跑）。"""
    try:
        try:
            import quests as Q
            Q.after_story_battle(conn, battle_tid)
        except Exception:
            pass
        try:
            import training as T
            T.after_battle(conn, battle_tid)
        except Exception:
            pass
    finally:
        # 收起"结算→收尾链"窗口标记（见 push_end_reward 里设置的注释）。
        # 放在 finally：收尾链中途报错也必须解锁，否则玩家点光点会一直被吞。
        conn.state.pop("story_battle_clearing", None)


def _should_push_switchcity(conn):
    """剧情战结束后服务器要不要推 SwitchCity 回城。

    2026-10-16 实机结论（用户报"打完基尔巴特回城加载出现了2次"）：
    新手期（quest 101）结束之后的剧情战，客户端打完会**自己回街区**
    （BattleBackScene 记录了来源场景；日志实锤战斗结束 0 秒就发
    GetList(城区) 回家请求）。服务器再推 SwitchCity = 街区重载第二遍。
    序章期（101 未完）客户端没有可自回的场景（停在黑屏），仍需服务器推。
    """
    try:
        import quests as Q
        return not Q.done(conn, Q.Q101)
    except Exception:
        return True     # 兜底：保持旧行为


def _return_to_city_after_loss(conn):
    """败北放弃后把客户端送回城镇。

    不走 _send_back_to_city——那里会给"未开始的主线"自动接 101，败北时
    不能推进任务（用户规则：任务/剧情不能替他推）。只切城。
    """
    try:
        city = int(conn.state.get("last_city") or 101)
        mp = int(conn.state.get("last_map") or (101 if city == 101 else 100))
        conn.push(R.C_EXPLORATION, uint32=[[5], [city, mp]], strings=[[]])
        import game_server as GS
        GS.log("> 战斗败北：推 Exploration SwitchCity(%s, %s) 回城" % (city, mp))
    except Exception:
        pass


def _restore_after_loss(conn):
    """败北放弃后的收尾：清战斗账本 + 重推角色同步。

    客户端 HandleEndReward → SetBackBattleRole 会把战斗中的 0 HP 写回
    TeamRoles；不重推角色同步的话角色面板/下一场战斗还是死的。服务器
    角色数据不含 HP 字段，重推 = 客户端按等级/装备重建满血。
    """
    try:
        conn.state.pop("role_hp", None)
        conn.state.pop("battle_lost", None)
        conn.state.pop("battle_mobs", None)
        import handlers as H
        H.push_role_sync(conn)
        import game_server as GS
        GS.log("> [战斗] 败北收尾：清战斗血量账本 + 重推角色同步（全队回复）")
    except Exception:
        pass


def _send_back_to_city(conn):
    """剧情战斗后把客户端送回城市（last_city/last_map，默认 101=クロスベル）。"""
    try:
        # ★ 2026-10-17（用户报"编成换人进战斗卡死、换回原编队还卡"实机根因）：
        # 战斗**未正常结束**就被送回（GM「强制回城镇」按钮、异常路径）时，
        # 客户端收不到 EndBattle(202) → PlayerBattle.OnBattleFinish 不跑 →
        # **TeamRoles 跨战斗冻结 + 战斗状态悬挂**：之后每场新战斗的
        # ServerTimeline 与客户端冻结的旧队伍对不上 → TimeLineCtrl AddUnit
        # Fail → HandleStartTurn NullRef → 演出/回合断死。
        # 这里补一条 202（win=false，不触发奖励结算——reward_json(false)
        # 给空档），让客户端正常收尾清 TeamRoles。
        # 正常打完的战斗在 push_end_battle 已清标记，不会重复补。
        if conn.state.pop("in_battle", None):
            conn.push(R.C_BATTLE, uint32=[[C2_END_BATTLE], []], sint32=[[]],
                      strings=[[_json(False)]])
            clear_spelling(conn)
            _status_clear_all(conn)
            import game_server as _GS0
            _GS0.log("> ⚠ 战斗中被送回：补推 EndBattle(202) 让客户端清队伍缓存")
        # 序章打完之后自动接上主线 101（"遊撃士協会へ"）：
        # 城镇里有主线任务追踪，也不会再触发开场 AVG 重播（101 Pending
        # 不等于 Startable，SceneExploration.OnPanelLoaded 走正常进城分支）。
        import quests as Q
        if not Q.started(conn, Q.Q101) and not Q.done(conn, Q.Q101):
            Q.start(conn, Q.Q101)
        city = int(conn.state.get("last_city") or 101)
        mp = int(conn.state.get("last_map") or (101 if city == 101 else 100))
        conn.push(R.C_EXPLORATION, uint32=[[5], [city, mp]], strings=[[]])
        import game_server as GS
        GS.log("> 剧情战斗结束：推 Exploration SwitchCity(%s, %s) 回城" % (city, mp))
    except Exception:
        pass


def _remove_dungeon_mob(conn, mobs=None):
    """副本里打赢的怪，回楼层后要从地图上抹掉（REMOVE_INTERACT 514）。

    时机：客户端收到 209 之后才会关闭战斗子场景、回到楼层
    （SceneDungeon.OnBattleEndReward -> RoundStart），所以延迟一点再推，
    等它人回到地板上。输了不抹。

    打完顺手把击杀报给 quest102 剧情机（第 1~3 步按击杀数推进，
    Boss 房那只 _mobClass=2 的算"猟兵"）。

    ★ 2026-10-26：mobs 由 push_end_reward 在清 `battle_mobs` **之前**
      传入；不传时才回读 conn.state（兼容旧调用/测试）。
    """
    uid = conn.state.pop("dungeon_mob_uid", None)
    conn.state.pop("dungeon_mob_floor", None)
    if uid is None or not conn.state.get("battle_won"):
        return
    if mobs is None:
        mobs = conn.state.get("battle_mobs") or {}
    group = mobs.get("group")
    cls = int(mobs.get("cls", 0))
    import threading

    def later():
        try:
            import dungeon as D
            D.push_remove_interact(conn, uid, D.KIND_MOB)
            # 本层怪全清后，把"封门"（kind=5/launch=99999，NonInteractive 的
            # 大门）由服务器打开（Boss 层那只回城球就靠它放行）
            D.maybe_open_sealed_gates(conn, uid)
        except Exception:
            pass
        # ⚠️ 战斗结束回楼层时客户端会**重建 floor 场景**，所有门重刷回
        # DefaultOn=false（= 关死）。此前推过的"开"全丢——打完怪门过不去就是
        # 这个（2026-10-10 用户实机）。等它回到地板上把剧情门重新推一遍：
        # 107(EndReward) 之后 ~2s 场景就切回去了（热缓存），5/15s 两发保稳。
        try:
            import dungeon as D2
            D2.schedule_gate_push(conn, 5.0)
            D2.schedule_gate_push(conn, 15.0)
        except Exception:
            pass

    def notify():
        try:
            import quests as Q2
            kind = conn.state.pop("last_hit_kind", "normal")
            Q2.on_kill(conn, group, cls,
                       is_arts=(kind == "arts"), is_craft=(kind == "craft"),
                       uid=uid)
        except Exception:
            pass

    threading.Timer(1.5, later).start()
    # 抹怪 1 秒后再报进度，等玩家从战斗结算回到楼层、画面稳住再弹 AVG
    threading.Timer(2.5, notify).start()


def _quest_arts_only(conn):
    """quest 102 窗口 2：只有「普通攻撃が効かない魔獣」——group 102 / role 100102。

    原版考试层 `60001_00000` 有 3 只静态魔獣：100101（DEF 34/ADF 40）、
    100102（DEF 121/ADF 5）、100103（DEF 17/ADF 15）。只有 100102 是
    高物防低魔防的那只，文本 60032/6003 也是单数。旧实现按「窗口 2 的
    所有非首战怪」一刀切，导致 100101/100103 也被弹开；2026-10-31 改为
    只按当前战斗的敌方 role 判定。

    ★ 第 1 战那只（q102.first_uid）仍然放行：离开副本/重启后同一只静态怪
    会重新长出来，它只是普通杂鱼，不该被当成アーツ教学对象。"""
    uid = conn.state.get("dungeon_mob_uid")
    if uid is None:
        return False
    try:
        import quests as Q2
        if Q2.window_of(conn, 102) != Q2.WIN_ARTS:
            return False
        mobs = _battle_mobs(conn)
        roles = []
        for _r in (mobs.get("roles") or []):
            try:
                roles.append(int(_r))
            except (TypeError, ValueError):
                continue
        if 100102 not in roles:
            return False
        first = (conn.state.get("q102") or {}).get("first_uid")
        if first is not None and str(first) == str(uid):
            return False
        return True
    except Exception:
        return False


def _is_boss_battle(conn):
    """这一场是不是"关底 Boss 战"（评价系统用）：在副本里且当前层 = 最后一层。

    普通探索地/宝物庫的最后一层 = BOSS 单间层（见 floors_of 二层链），
    评价条件之一"ボス戦を数ターンで終わらせる"（玩家实机考据，见 README
    §③⁵⁸）就按这里的 109 回合数度量。
    """
    if conn.state.get("dungeon_instance") is None:
        return False
    if conn.state.get("dungeon_floor_idx") is None:
        return False
    try:
        import dungeon as D
        fl = D.floors_of(conn)
        idx = int(conn.state.get("dungeon_floor_idx") or 0)
        return bool(fl) and idx >= len(fl) - 1
    except Exception:
        return False


def run_auto_battle(conn, mobs=None):
    """发起一场战斗（只推 StartBattle）。

    后续全部由客户端自己的请求驱动，见下面三个 on_* 函数和 handlers.h_battle。
    以前这里用 threading.Timer 定时推回合，但战斗场景首次加载要 60 秒以上
    （要下载一堆 scene_b*/battle_asset），定时推会赶在资源就绪之前到达，
    把客户端状态搞乱（表现是 CreateBattleBoard 里 ResManager.GetCloneBatBoard
    返回 null 然后 NRE）。所以一律改成"客户端先问、服务器才答"。

    mobs：这一场的敌人定义（副本里由 dungeon.py 按地图怪给）：
        {"roles": [21], "uids": ["101000297"], "group": 3661,
         "lv": 1, "spds": [11.0], "hps": [100.0]}
    剧情战斗可以带 "scene"/"deployment"/"trigger_id" 三个可选字段。
    不给就是默认组（野外测试）。
    抢S 相关可选字段："scrafts": [S技id…]、"enemy_cp": 开局CP、
    "hp_override": True（敌人血量直接按 hps 进账本，测试用）。
    """
    conn.state.pop("role_hp", None)
    conn.state.pop("role_hp_initial", None)
    # role_hp_max 每场重建：开场 115 是客户端真实上限（含装备），公会 HP%
    # 在 apply_guild_battle_bonus 里基于它再放大；旧账留着会被二次放大。
    conn.state.pop("role_hp_max", None)
    conn.state.pop("role_hp_base_max", None)   # ③⁸⁶ 115 原始上限（HP% 基数）
    conn.state.pop("battle_start_attr_done", None)  # ③⁸⁶ 开局属性落地标记
    conn.state.pop("passive_timed", None)       # ③⁸⁶ 限时被动状态账本
    conn.state.pop("guild_bonus", None)     # 战斗开始时按当前公会设施重算
    # 公会低減系 proc 账本（2026-10-17）：前 3 回合内 2%/设施
    conn.state.pop("guild_proc_window", None)
    conn.state.pop("guild_proc_cfg", None)
    conn.state.pop("guild_debuff", None)
    conn.state.pop("guild_proc_status", None)
    conn.state.pop("mob_hp", None)
    conn.state.pop("first_battle_hp_applied", None)
    conn.state.pop("prologue_training_hp_applied", None)
    # 奖励结算幂等标记（push_end_battle 可能被多条路径各触发一次）
    conn.state.pop("battle_rewarded", None)
    conn.state.pop("battle_reward_json", None)
    conn.state.pop("battle_levelups", None)
    # 角色掉落（关底 BOSS 掉咪西等）：结算时登记，EndReward 后再推角色同步 +
    # 「角色获得」通知——新一场开始先清掉，防上一场残留跨场弹窗。
    conn.state.pop("battle_role_gain", None)
    # AT 奖励演出（③⁷⁹b）：新一场从第 0 回合开始
    conn.state.pop("at_bonus_done_order", None)
    conn.state.pop("at_bonus_applied", None)
    conn.state["at_bonus_turn_seq"] = 0
    conn.state.pop("bstats_win_counted", None)   # 戦闘手帳胜利计数幂等标记
    # 败北/コンティニュー账本（2026-10-17）：每场战斗从 0 开始
    conn.state.pop("battle_lost", None)
    conn.state.pop("battle_continue_times", None)
    # 2026-10-28 用户第 6 条：撤退标记不能跨场残留（上一场撤退过 →
    # 下一场再点撤退会被忽略、客户端卡在 FleeState）。
    conn.state.pop("battle_retreat", None)
    # ★ 2026-10-30 安全审计：普通战斗开始必须撤销简易战斗旗标，否则
    #   上一场简易战斗的残留会让本场 dungeon cmd19 直接白拿奖励。
    conn.state.pop("simple_battle", None)
    # 玩家位置账本归位到部署点（本场战斗期间的移动会持续更新它）
    conn.state["player_pos"] = _player_home_pos(conn)
    # ★ ③⁸⁹d（2026-10-19 用户实报"莉夏放S技先走到上次移动的位置再放"）：
    #   **per-order 的移动账本必须每场清零**。旧实现只重置 player_pos，
    #   player_pos_by_order / enemy_pos 跨战斗残留 → 新一场第一次动作的
    #   203 move_to 用了上一场的坐标（S技最明显：先走到旧位置再演）。
    #   实测日志：22:56 在 5137 移动到 (9,14) → 22:58 的下一场 SBreak
    #   仍按 (9,14) 走位；23:11 移动到 (3,10) → 23:14 的 BOSS 战再走一次。
    conn.state["player_pos_by_order"] = {}
    conn.state["enemy_pos"] = {}
    # wa216（用户第 1 条：后备上场没加载 passive/command）：本场固定的
    # Order→role 映射（先发 + 替补）。换人时 _swap_orders 同步对调，
    # order_role / _passive_fx_build / passive_inject 都以它为准。
    conn.state["battle_order_swap"] = {}
    conn.state["battle_order_roles"] = (
        list(player_starter_roles(conn)) + list(bench_roles(conn)))
    # CP 账本按副本开局值重置（每场独立）
    conn.state["cp"] = {}
    # wa215：待飘 CP 队列也清空（上一场残留的入口不会飘到这一场）
    conn.state.pop("cp_float_q", None)
    conn.state.pop("regen_float_q", None)
    # EP 账本同样按场重置（客户端每场从 RoleData.Ep=MaxEp 重建战斗单位，
    # 见 EP 账本一节；重置=懒种子，首次访问时按 MaxEp 种下）
    conn.state["role_ep"] = {}
    if mobs:
        conn.state["battle_mobs"] = mobs
    else:
        conn.state.pop("battle_mobs", None)
    # 战斗生命周期标记（2026-10-17）：战斗开始 → push_end_battle 清除。
    # 用于 _send_back_to_city 判断"战斗未正常结束就被送回"（GM 强制回城等）
    # ——那种情况要补一条 EndBattle(202)，否则客户端 TeamRoles 跨战斗冻结。
    conn.state["in_battle"] = True
    # 评价系统（⑮⁸ 2026-10-15）：标记 Boss 战 + 本场回合计数（109 次数）。
    # 结束（push_end_battle 胜利）时把计数并进 dungeon_boss_turns（取最大）。
    conn.state["battle_is_boss"] = _is_boss_battle(conn)
    conn.state["battle_boss_acts"] = 0
    # ---- 敌方 CP 开局值（抢S 用，2026-10-12 深夜12）----
    # 敌方默认从 0 攒（不能吃 _cp_get 的 CP_INIT 兜底，不然杂鱼/Boss
    # 一开局就能抢S）；玩家单位开局用原版 CP_INIT=25。测试 spec 可带
    # "enemy_cp"（如 95 —— 一次交手后过 100 触发抢S）。
    _efo = enemy_first_order(conn)
    # 世界BOSS 通用状态（七曜日 role 990300-990306）。
    # 兼容旧字段：monday_boss / monday_hp_max（challenge._start_battle 与
    # GM worldboss 仍会带），新代码优先用 world_boss_role。
    conn.state.pop("world_boss", None)
    conn.state.pop("monday_boss", None)
    _wb_role = 0
    if mobs:
        try:
            _wb_role = int(mobs.get("world_boss_role") or 0)
        except (TypeError, ValueError):
            _wb_role = 0
        if not _wb_role and mobs.get("monday_boss"):
            try:
                _wb_role = int((mobs.get("roles") or [0])[0])
            except (TypeError, ValueError, IndexError):
                _wb_role = 0
        if not _wb_role and (conn.state.get("battle_type") == 2
                             or conn.state.get("challenge_battle")
                             or mobs.get("world_boss")):
            try:
                _cand = int((mobs.get("roles") or [0])[0])
            except (TypeError, ValueError, IndexError):
                _cand = 0
            if WB.is_boss_role(_cand):
                _wb_role = _cand
        if _wb_role and WB.is_boss_role(_wb_role):
            _wbs = _wb_build_state(conn, mobs, _efo, _wb_role)
            conn.state["world_boss"] = _wbs
            conn.state["monday_boss"] = _wbs   # 旧测试/GM 兼容别名
    _cp0 = 0
    if mobs and mobs.get("enemy_cp") is not None:
        _cp0 = int(mobs.get("enemy_cp"))
    for _i in range(len(_battle_mobs(conn)["roles"])):
        conn.state["cp"][_efo + _i] = _cp0
    # 我方账本显式种 CP_INIT（原版 25；与 StartBattle 下发的
    # roles_data_update cp 一致）。
    for _i in range(_efo):
        conn.state["cp"][_i] = CP_INIT
    # 探索地内跨战斗继承 CP（2026-11-01 用户第 2 条）：同一探索地的下一场
    # 战斗沿用上一场结束时的 CP（换层也继承）；新探索地由 dungeon.S_ENTER
    # 清掉 dungeon_cp，自然回到 CP_INIT=25。
    _restore_dungeon_cp(conn)
    # 测试用血量覆盖：直接写进账本（正常战斗仍走"客户端 115 上报后惰性初始化"）
    if mobs and mobs.get("hp_override") and mobs.get("hps"):
        conn.state["mob_hp"] = [float(h) for h in mobs["hps"]]
    # 戦闘手帳（手帳「戦闘」页）：累積/一般戦闘 +1 + 魔獣図鑑「遭遇」登记
    #（2026-10-11 用户报"手帐里战斗标签下的数据不计数，全是0"）
    try:
        import battlestats as _BS
        _BS.battle_start(conn)
    except Exception:
        pass
    push_start_battle(conn)


# ---------------------------------------------------------------------------
# 剧情战斗（trigger 的 _aBattleEnable 动作）
# ---------------------------------------------------------------------------

_TRIGGER_MOBS = None


def _load_trigger_mobs():
    """trigger_mobs.json（build_trigger_mobs.py 生成）：mob_group -> 战斗参数。

    大乱闘（book=2）的阵容由 build_royale_rosters.py 从 quest._descOnPending
    的「ＢＯＳＳ／協力者」文本生成，覆盖到同名 mob_group（8011-8068）。
    无限之塔（mob_group 23571-23770）由 build_tower_mobs.py 从 swiki
    200 层敌人表还原（tower_mobs.json），同样覆盖到 trigger_mobs。
    trigger_mob_spec 的 roster / random_pool 分支会直接使用。
    """
    global _TRIGGER_MOBS
    if _TRIGGER_MOBS is None:
        import json
        here = os.path.dirname(os.path.abspath(__file__))
        try:
            with open(os.path.join(here, "trigger_mobs.json"),
                      encoding="utf-8") as f:
                _TRIGGER_MOBS = json.load(f)
        except (OSError, ValueError):
            _TRIGGER_MOBS = {}
        for overlay in ("royale_rosters.json", "tower_mobs.json"):
            try:
                with open(os.path.join(here, overlay),
                          encoding="utf-8") as f:
                    for mg, tab in json.load(f).items():
                        base = dict(_TRIGGER_MOBS.get(str(mg)) or {})
                        base.update(tab)
                        _TRIGGER_MOBS[str(mg)] = base
            except (OSError, ValueError):
                pass
    return _TRIGGER_MOBS


def _roster_spec(tab, ros, mob_group, scene, trigger_id):
    """roster 列表 -> run_auto_battle 的 mobs 定义（roster/random 共用）。"""
    return {
        "roles": [int(e["role"]) for e in ros],
        "uids": ["tmob-%s-%d" % (mob_group, i + 1) for i in range(len(ros))],
        "group": int(mob_group),
        "lv": 1,
        "spds": [float(e.get("spd", 15.0)) for e in ros],
        "hps": [float(e.get("hp", 100.0)) for e in ros],
        "atk": int(tab.get("atk") or MOB_ATK_SKILL),
        "atk_list": [int(e.get("atk") or tab.get("atk") or MOB_ATK_SKILL)
                     for e in ros],
        "cls": int(tab.get("cls", 0)),
        "scene": int(scene or BATTLE_SCENE_ID),
        "deployment": int(tab.get("deployment", 0)),
        "trigger_id": int(trigger_id or 0),
    }


def _apply_trigger_overrides(mob_group, spec, uids=None):
    """战斗工具对 trigger 战（战斗训练 / 无限之塔 / 剧情战）的覆盖。

    工具用合成楼层键 "trig:<mob_group>" 展示这些关；保存的 uid：
      * roster / 单怪：tmob-<mg>-<下标>（tmob 从 1 开始）
      * 随机池：      tpool-<mg>-<池下标>（tpool 从 1 开始）
    服务器在这里把 role/hp/spd/atk/lv 以及全场状态/被动/站位叠加到 spec。
    """
    try:
        import mob_overrides as MO
    except Exception:
        return spec
    floor = "trig:%d" % int(mob_group)
    uids = list(uids or spec.get("uids") or [])
    n = len(spec.get("roles") or [])
    lv = 0
    per_st, per_ps, pos = [], [], []
    for i in range(n):
        uid = uids[i] if i < len(uids) else ""
        ov = MO.get(floor, uid) if uid else {}
        if ov:
            r = int(ov.get("role") or 0)
            if r:
                spec["roles"][i] = r
            if ov.get("hp") is not None:
                spec["hps"][i] = float(ov["hp"])
            if ov.get("spd") is not None:
                spec["spds"][i] = float(ov["spd"])
            a = int(ov.get("atk") or 0)
            if a:
                if len(spec.get("atk_list") or []) <= i:
                    spec["atk_list"] = [int(spec.get("atk") or MOB_ATK_SKILL)] * n
                spec["atk_list"][i] = a
                spec["atk"] = a
            if ov.get("def") is not None:
                if len(spec.get("defs") or []) < n:
                    spec["defs"] = [None] * n
                spec["defs"][i] = float(ov["def"])
            if ov.get("adf") is not None:
                if len(spec.get("adfs") or []) < n:
                    spec["adfs"] = [None] * n
                spec["adfs"][i] = float(ov["adf"])
            if ov.get("lv") and not lv:
                lv = int(ov["lv"])
        per_st.extend(MO.enemy_statuses(floor, uid))
        per_ps.extend(MO.enemy_passives(floor, uid))
        p = MO.enemy_positions(floor, uid) if uid else []
        pos.append(list(p[0]) if p else None)
    if lv:
        spec["lv"] = lv
    st = list(MO.enemy_statuses(floor, None)) + per_st
    if st:
        spec["enemy_statuses"] = st
    ps = list(MO.enemy_passives(floor, None)) + per_ps
    if ps:
        spec["enemy_passives"] = [int(x) for x in ps]
    if any(p is not None for p in pos):
        base = deploy_slots("enemies", DEFAULT_ENEMY_SLOTS)
        full = []
        for i in range(n):
            if pos[i] is not None:
                full.append(list(pos[i]))
            elif i < len(base):
                x, y, d = base[i]
                full.append([x, y, d])
            else:
                full.append([7, 4 + i, 1])
        spec["positions"] = full
    return spec


def _tune_trigger_spec(spec, trigger_id, mob_group):
    """战斗训练（book0 ch>=1）/ 大乱斗（book2）的难度覆盖。

    2026-10-25 用户：训练关除序章外每关 6 只、训练/大乱斗数值加强。
    由 training_tuning.apply 生成 enemy_roles（完整 RoleData attribute）。
    """
    try:
        import training_tuning as TT
        if TT.tune_for(trigger_id):
            return TT.apply(spec, trigger_id, mob_group)
    except Exception:
        try:
            import game_server as _GSt
            import traceback as _tbt
            _GSt.log("! [训练] 难度覆盖失败 trigger=%s mob=%s："
                     % (trigger_id, mob_group))
            for _ln in _tbt.format_exc().splitlines():
                _GSt.log("    " + _ln)
        except Exception:
            pass
    # 2026-10-25 用户第 2 条：无限之塔的战技 AI 也全部开启。
    # 塔的敌人走普通 mob_ids（OrderMobs 预载 row.skills），BSC 都有；
    # 1.0 = 有可用战技且 CP 够时必定使用。
    try:
        import endless_tower as _ET
        if _ET.is_tower_trigger(trigger_id):
            spec["enemy_craft_rate"] = 1.0
    except Exception:
        pass
    return spec


def _is_first_prologue_battle(conn, trigger_id):
    """2026-10-26 用户第 2 条：序章第一场新手战（trigger 60004）。

    只在 quest 101 尚未完成时认定；101 完成后的重放/调试战不套 30 HP。
    """
    if int(trigger_id or 0) != 60004:
        return False
    try:
        import quests as _Q
        return not _Q.done(conn, _Q.Q101)
    except Exception:
        return True


def trigger_mob_spec(conn, mob_group, scene, trigger_id=0, count=None):
    """把 trigger 行的 (mob_group, battle_scene) 翻成一份 mobs 定义。

    找不到表（不该发生，2094 个都解析过）就返回 None。
    tab 三种形态：
      * {"roster": [{role,hp,spd,atk,skin…}...]} —— 混合怪种编成（序章训练关
        / 无限之塔 1-194、196-199 层）；每个元素 = 一只敌人的完整参数；
      * {"random_pool": [...], "random_count": [lo,hi]} —— 每次开战随机抽
        4-6 人（无限之塔 195/200 层，wiki 原版就是ランダム）；
      * {"role":…, "count":n} —— 单一怪种 ×N（其余关卡/剧情战）。
    """
    tab = _load_trigger_mobs().get(str(mob_group))
    if not tab:
        return None
    if tab.get("random_pool"):
        import random
        pool = list(tab["random_pool"])
        rng = tab.get("random_count") or [4, 6]
        lo = max(1, int(rng[0]))
        hi = max(lo, int(rng[1]))
        n = random.randint(lo, hi)
        ros = random.sample(pool, min(n, len(pool)))
        spec = _roster_spec(tab, ros, mob_group, scene, trigger_id)
        keys = []
        for e in ros:
            try:
                idx = pool.index(e)
            except ValueError:
                idx = -1
            keys.append("tpool-%s-%d" % (mob_group, idx + 1) if idx >= 0
                        else "")
        uids = [keys[i] or spec["uids"][i] for i in range(len(keys))]
        spec = _tune_trigger_spec(spec, trigger_id, mob_group)
        return _apply_trigger_overrides(mob_group, spec, uids)
    if tab.get("roster"):
        spec = _roster_spec(tab, list(tab["roster"]), mob_group, scene,
                            trigger_id)
        spec = _tune_trigger_spec(spec, trigger_id, mob_group)
        return _apply_trigger_overrides(mob_group, spec)
    n = int(count or tab.get("count") or 2)
    role = int(tab["role"])
    spec = {
        "roles": [role] * n,
        "uids": ["tmob-%s-%d" % (mob_group, i + 1) for i in range(n)],
        "group": int(mob_group),
        "lv": 1,
        "spds": [float(tab.get("spd", 15.0))] * n,
        "hps": [float(tab.get("hp", 100.0))] * n,
        "atk": int(tab.get("atk") or MOB_ATK_SKILL),
        "cls": int(tab.get("cls", 0)),
        "scene": int(scene or BATTLE_SCENE_ID),
        "deployment": int(tab.get("deployment", 0)),
        "trigger_id": int(trigger_id or 0),
    }
    # 2026-10-26 用户第 2 条：新手第一场（森林の魔狼 / 60004）怪物 HP=30。
    # 只改这一场的 hps；其他剧情战/副本/训练不受影响。客户端血条上限也要
    # 在开场 115 后用 224 改成 30，否则只是服务器账本变 30、界面还是设计值。
    if _is_first_prologue_battle(conn, trigger_id):
        spec["hps"] = [30.0] * n
        spec["first_battle_hp"] = 30.0
    spec = _tune_trigger_spec(spec, trigger_id, mob_group)
    return _apply_trigger_overrides(mob_group, spec)


def start_trigger_battle(conn, mob_group, scene, trigger_id=0, count=None):
    """剧情触发器里的战斗动作：服务器直接推 StartBattle。

    流程（序章实测）：AVG 播完 -> 客户端发 SendTriggerCmd(256,[tid]) ->
    服务器 exec_trigger 看到 _aBattleEnable -> 这里推 StartBattle。
    战斗本身复用 run_auto_battle 那套"客户端先问、服务器才答"的状态机。
    """
    if conn.state.get("dungeon_floor_idx") is not None:
        # 副本里开的剧情战（考试 60101 猟兵战等）：结算时不推 SwitchCity
        # （客户端像摸怪战一样自己切回楼层），见 push_end_reward。
        conn.state["story_battle_in_dungeon"] = True
    spec = trigger_mob_spec(conn, mob_group, scene, trigger_id, count)
    if spec is None:
        import game_server as GS
        GS.log("! 剧情战斗 mob_group %s 不在 trigger_mobs.json，用默认组" % mob_group)
        spec = {"roles": list(DEFAULT_MOB_IDS),
                "uids": ["mob-local-%d" % (i + 1) for i in range(len(DEFAULT_MOB_IDS))],
                "group": MOB_GROUP_ID, "lv": 1,
                "spds": [ROLE_SPD.get(m, DEFAULT_ROLE_SPD) for m in DEFAULT_MOB_IDS],
                "atk": MOB_ATK_SKILL,
                "scene": int(scene or BATTLE_SCENE_ID),
                "trigger_id": int(trigger_id or 0)}
    # 2026-10-27 用户第 6 条：七曜セピス探索地内的剧情战也按元素固定背景；
    # 其他活动副本不改。
    try:
        import event_dungeon as _ED3
        _scene3 = _ED3.sepith_battle_scene(
            conn.state.get("dungeon_instance"))
        if _scene3 is not None:
            spec["scene"] = int(_scene3)
            import game_server as _GS3
            _GS3.log("> [セピス副本] 固定战斗背景 → battle_scene %s"
                     % spec["scene"])
    except Exception:
        pass
    run_auto_battle(conn, spec)


def _unit_cells(conn, order):
    """该单位在部署格上的脚印（1x1 / 3x3）。"""
    x, y = _order_battle_pos(conn, int(order))
    sz = _deploy_size_class(conn, int(order))
    return [(int(x) + dx, int(y) + dy)
            for dx in range(-sz, sz + 1)
            for dy in range(-sz, sz + 1)], int(sz)


def _occupied_cells(conn, exclude_order):
    """其他存活单位占用的格子（含 3x3 脚印）。

    2026-11-01 实机：`_enemy_move_to` 只按直线走、不查占用，6 只近战怪
    全被算到玩家旁边的同一格 (9,12)。客户端 A* 会绕开占用格、各自停在
    不同位置 → 服务器坐标（全 (9,12)）与画面完全脱节：提欧自动范围
    以服务器坐标选靶，就会“打到画面上相隔很远的敌人”，反击射程同理。
    """
    occ = set()
    orders = list(range(enemy_first_order(conn))) + list(enemy_orders(conn))
    for o in orders:
        try:
            o = int(o)
        except (TypeError, ValueError):
            continue
        if o == int(exclude_order):
            continue
        try:
            if not _named_order_alive(conn, o):
                continue
            cells, _sz = _unit_cells(conn, o)
        except Exception:
            continue
        occ.update(cells)
    return occ


def _in_attack_range(a, b, rng):
    """客户端同款射程判定：欧几里得距离 <= 有效射程（技能 _rng + RNG）。

    客户端 `RoleDeployment.GetDistance` = `Point.Distance`（√(dx²+dy²)），
    不是曼哈顿距离。自动/半自动以前用 |dx|+|dy|，斜角 2,2 在 RNG=3 时
    客户端能打（2.83<=3）而服务器判 4>3 → 自动先走位/不打。
    """
    try:
        return math.hypot(int(b[0]) - int(a[0]),
                          int(b[1]) - int(a[1])) <= float(rng)
    except (TypeError, ValueError, IndexError):
        return False


def _walk_endpoint(conn, order, start, target, stop, mov):
    """近似客户端 AStar+PathCutter：从 start 走最多 mov 步、绕开占用格，
    返回离 target 最近的可达格（优先落点本身，被占则选最近空位）。

    客户端 `MapManager.GetMovePath` 会把自身从地图上临时拿掉后跑 A*，
    其他单位都是障碍；服务器旧实现只做直线位移 → 多只怪叠在同一格。
    """
    try:
        sx, sy = int(start[0]), int(start[1])
        tx, ty = int(target[0]), int(target[1])
        stop = max(0, int(stop))
        mov = max(1, int(mov))
        if _in_attack_range((sx, sy), (tx, ty), stop):
            return (sx, sy)
        _cells, sz = _unit_cells(conn, order)
        lo, hi = (1, 15) if sz else (0, 16)
        occ = _occupied_cells(conn, order)

        def _free(cx, cy):
            for dx in range(-sz, sz + 1):
                for dy in range(-sz, sz + 1):
                    x, y = cx + dx, cy + dy
                    if x < lo or x > hi or y < lo or y > hi:
                        return False
                    if (x, y) in occ:
                        return False
            return True

        best = (sx, sy)
        best_key = (math.hypot(tx - sx, ty - sy), 0)
        seen = {(sx, sy)}
        frontier = [(sx, sy)]
        for step in range(1, mov + 1):
            nxt = []
            stop_best = None
            stop_best_d = 1 << 30
            for x, y in frontier:
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = x + dx, y + dy
                    if (nx, ny) in seen or not _free(nx, ny):
                        continue
                    seen.add((nx, ny))
                    nxt.append((nx, ny))
                    d = math.hypot(tx - nx, ty - ny)
                    # 旧行为：走到射程内就停（不要越过 stop 继续贴近目标）。
                    if d <= stop and d < stop_best_d:
                        stop_best = (nx, ny)
                        stop_best_d = d
                    key = (d, step)
                    if key < best_key:
                        best_key = key
                        best = (nx, ny)
            if stop_best is not None:
                return stop_best
            frontier = nxt
            if not frontier:
                break
        return best
    except Exception:
        return (int(start[0]), int(start[1]))


def _skill_move_to(conn, caster, targets, skill_id, point):
    """战技/普攻的 203 move_to：射程不够时先走到目标附近再发动。

    wa179b（用户第 4 条）：以前 move_to 恒为出手者当前位置，所有战技都
    原地释放。现在按 design skill 的 `_rng`：
      * 自身圆心技能（self_only=1）→ 原地；
      * 目标在 rng 内（rng=0 视为相邻 1 格）→ 原地；
      * 否则沿 caster→目标 的直线走，最多 MOV 格，停在距目标 rng 的格子。
    只处理玩家打敌人；敌方 AI 用自己的走位逻辑。
    """
    pos = _order_pos(conn, caster)
    row = _skill_range_table().get(str(int(skill_id)))
    if not row or _is_enemy(conn, caster):
        return pos
    try:
        rng = float(row[0])
        self_only = int(row[1])
        # 2026-10-24：`_plusRoleRng=1` 的技能射程 = 技能 _rng + 角色 RNG
        # （角色 RNG 取客户端最终值，含装备/被动/状态）。旧实现只看 _rng，
        # 普通攻击（_rng=0）一律按 1 格，导致「相同 RNG 射程不同」。
        if len(row) > 3 and int(row[3] or 0):
            rng += float(_hit_attr(conn, caster, 14))
    except (IndexError, TypeError, ValueError):
        return pos
    if self_only:
        return pos
    if targets:
        t = int(targets[0])
        if t < enemy_first_order(conn):
            return pos                      # 支援/回复友方 → 不移动
    # 101 的 strs[3] 是客户端实际点选的格子（单位目标时=目标脚下）。
    # 优先用它，避免服务器 enemy_pos 账本过期导致"明明在面前还要走"。
    try:
        if point and "x" in point and "y" in point:
            tpos = (int(point["x"]), int(point["y"]))
        elif targets:
            tpos = _enemy_pos(conn, int(targets[0]))
        else:
            tpos = pos
    except (TypeError, ValueError):
        tpos = _enemy_pos(conn, int(targets[0])) if targets else pos
    dist = math.hypot(int(tpos[0]) - int(pos[0]),
                      int(tpos[1]) - int(pos[1]))
    stop = max(1, int(round(rng)))          # rng 0 = 需要相邻
    if dist <= stop:
        return pos
    try:
        mov = max(1, int(_player_combat_attr(conn, caster, 11)))
    except Exception:
        mov = 1
    # 2026-11-01：改为客户端同款「绕开占用格」的可达落点，避免多单位
    # 叠在同一格（服务器坐标与画面脱节的根因）。
    return _walk_endpoint(conn, caster, pos, tpos, stop, mov)


def _enemy_move_to(conn, order, skill_id, target_pos):
    """敌方出手的 move_to：按技能有效射程走位，不再一律贴到玩家身边。

    2026-10-24：旧实现无论技能射程多少都 `near=(玩家x+1, 玩家y)`——世界BOSS
    的 3 格/全图技能也先走到近战位，タイム(24623) 的 10 格吸引因此看不出
    效果（已经贴脸）。现在：
      * 目标在有效射程内 → 原地放；
      * 否则朝目标走，最多 MOV 格，停在射程边缘。
    射程 = skill._rng + (plusRoleRng ? 敌方 RNG : 0)，与玩家侧同口径。
    """
    try:
        pos = _enemy_pos(conn, order)
        row = _skill_range_table().get(str(int(skill_id))) or []
        if not row:
            return pos
        rng = float(row[0])
        if len(row) > 3 and int(row[3] or 0):
            rng += float(_hit_attr(conn, order, 14))
        stop = max(1, int(round(rng)))
        tx, ty = int(target_pos[0]), int(target_pos[1])
        x, y = int(pos[0]), int(pos[1])
        if abs(tx - x) + abs(ty - y) <= stop:
            return (x, y)
        try:
            mov = max(1, int(_hit_attr(conn, order, 11)))
        except Exception:
            mov = 1
        # 客户端 A* 会绕开占用格；旧直线走法让多只怪叠到同一格
        # （2026-11-01 实机：6 只全在 (9,12)，自动范围因此打到“很远”的敌人）。
        return _walk_endpoint(conn, order, pos, (tx, ty), stop, mov)
    except Exception:
        return _enemy_pos(conn, order)


def _dot_end_turn(conn, order):
    """毒/炎傷/冻结：**被异常者行动回合结束后**结算一次。

    2026-10-22 用户修正：不是在 109 回合开始，而是在该单位这一手结束
    （`_status_tick` 内）结算；毒 5% / 炎伤 6% / 冻结 7% 最大 HP。
    冻结同时会因 `_ACTION_BLOCK_CASES` 无法行动；伤害不致死（最低留 1 HP）。
    返回 [(case, label, applied, hp, new), …]。
    """
    try:
        order = int(order)
        seq = int(conn.state.get("at_bonus_turn_seq") or 0)
        key = "%s:%s" % (seq, order)
        if conn.state.get("dot_end_applied") == key:
            return []
        conn.state["dot_end_applied"] = key
        efo = enemy_first_order(conn)
        out = []
        is_enemy = _is_enemy(conn, order)
        for case, sid, label in ((1046, 101, "毒"),
                                 (1047, 102, "炎傷"),
                                 (1048, 103, "冻结")):
            _dot_entry = _status_entry(conn, order, case)
            if not _dot_entry:
                continue
            pct = int(STATUS_DOT_PCT.get(case) or STATUS_DOT_PERCENT)
            # 改造词条「灼熱」：层数越高每回合伤害越高；「延焼」+50%。
            if case == _BURN_CASE and _dot_entry.get("eq_burn"):
                _st = max(1, min(3, int(_dot_entry.get("eq_stacks") or 1)))
                pct = 8 + (_st - 1) * 4
                _src = _dot_entry.get("src")
                _src = -1 if _src is None else int(_src)
                if _src >= 0 and _eq_has_trait(conn, _src, "burn_spread"):
                    pct = int(round(pct * 1.5))
                label = "灼熱"
            if is_enemy:
                idx = order - efo
                hps = _mob_hp_ledger(conn)
                if not (0 <= idx < len(hps)):
                    continue
                hp = int(hps[idx])
                # wa179b：enemy_roles 的 MaxHp 在 RoleData.attribute["2"]，
                # 旧版取 mobs["hps"]（测试战斗可能是 1）→ 炎伤只扣 1 点。
                _mx = int((_enemy_base_attrs(conn, order) or {}).get(2) or 0)
                if _mx <= 0:
                    _hp_list = _battle_mobs(conn).get("hps") or []
                    _mx = int(_hp_list[idx]) if idx < len(_hp_list) else hp
                mx = max(int(hp), _mx) if _mx > 0 else hp
            else:
                rh = conn.state.get("role_hp") or []
                if not (0 <= order < len(rh)):
                    continue
                hp = int(rh[order])
                rhm = conn.state.get("role_hp_max") or []
                mx = int(rhm[order]) if order < len(rhm) and rhm[order] else hp
            if hp <= 1 or mx <= 0:
                continue
            dmg = max(1, int(round(mx * pct / 100.0)))
            new = max(1, hp - dmg)
            applied = hp - new
            if applied <= 0:
                continue
            if is_enemy:
                _mob_hp_ledger(conn)[order - efo] = new
            else:
                conn.state["role_hp"][order] = new
            # 2026-10-24 用户第 3 条：世界BOSS吃到异常伤害（毒/炎伤/冻结）
            # 也要计入挑战分。旧实现只在攻击主路径累加 challenge_dmg，
            # DOT 走 _status_tick 完全不进分。
            if is_enemy:
                _raid_add_damage(conn, applied)
            # 血条用 224 立刻更新；伤害数字则挂进**当前动作的 225**
            # （_status_tick 在 push_action 的 225 之后、226 之前执行，
            #  客户端 _battleCmd 还活着，再补一个 225 会把飘字追加进同一
            #  次演出）。由 push_action 统一发，见 _dot_float_infos。
            _push_attr(conn, order, 1, new)
            try:
                _pos = _enemy_pos(conn, order) if is_enemy \
                    else _order_pos(conn, order)
                _pi = attack_info(
                    order, 100000, [order], _pos, 0, kill=False,
                    diffs={int(order): -int(applied)},
                    role_update={int(order): {"hp": int(new)}},
                    main_skill=False, challenge_total=_raid_score(conn))
                _pi["attackees_info"][str(int(order))]["is_hit"] = True
                conn.state.setdefault("_dot_float_infos", []).append(_pi)
            except Exception:
                pass
            out.append((case, label, applied, hp, new))
            try:
                BLOG.damage(
                    conn, "%s（Order%d）行动结束受到「%s」%d 伤害"
                    "（最大HP×%d%%，HP %d → %d）"
                    % (_battle_name(conn, order), order, label, applied,
                       pct, hp, new))
            except Exception:
                pass
        return out
    except Exception:
        return []


# ---------------------------------------------------------------------------
# 2026-10-29 装备改造特殊词条（eq_traits）：灼熱 / 会心
# 数据在 item.attr["eq_traits"] = {槽位: key}，由 equip_affix.role_traits
# 按角色穿着装备汇总。战斗侧只读 key，不碰客户端状态结构。
# ---------------------------------------------------------------------------
_BURN_SID = 102
_BURN_CASE = 1047


def _eq_trait_keys(conn, order):
    """该 Order 的装备特殊词条 key 列表（按战斗缓存）。"""
    try:
        rid = _battle_role_of(conn, int(order))
        cache = conn.state.setdefault("eq_trait_cache", {})
        k = str(rid)
        if k not in cache:
            import equip_affix as _EA
            cache[k] = _EA.role_traits(conn, rid)
        return cache[k]
    except Exception:
        return []


def _eq_trait_bonus(conn, order):
    import equip_affix as _EA
    try:
        return _EA.trait_bonus(_eq_trait_keys(conn, order))
    except Exception:
        return _EA.trait_bonus([])


def _eq_has_trait(conn, order, key):
    return key in _eq_trait_keys(conn, order)


def _eq_burn_entry(conn, target):
    it = _status_entry(conn, int(target), _BURN_CASE)
    if it and it.get("eq_burn"):
        return it
    return None


def _eq_burn_apply(conn, caster, target, add=1):
    """给敌人挂/刷新灼熱（复用 status 102 炎傷图标与每回合伤害）。"""
    try:
        target = int(target)
        pstat = conn.state.setdefault("pstatus", {})
        seq = pstat.setdefault(str(target), [])
        old = None
        for it in seq:
            if int(it.get("case") or 0) == _BURN_CASE and it.get("eq_burn"):
                old = it
                break
        stacks = min(3, (int(old.get("eq_stacks") or 1) if old else 0)
                     + max(1, int(add)))
        if old is not None:
            seq.remove(old)
        params = [2, 0, 0, 0, 0, 0]
        seq.append({
            "id": _BURN_SID, "case": _BURN_CASE, "left": 2,
            "params": params, "src": int(caster), "fresh": False,
            "eq_burn": True, "eq_stacks": stacks,
        })
        uid = _enemy_uid(conn, target)
        if uid:
            _status_remove(conn, uid, _BURN_SID)
            _status_append(conn, uid, _BURN_SID, params)
        _status_log(conn, "> [改造词条] Order %s 的灼熱 → Order %s"
                          "（%s 层，2 回合）" % (caster, target, stacks))
        return stacks
    except Exception:
        return 0


def _eq_burn_clear(conn, target):
    """移除灼熱状态 + 图标，并登记攻击包的 Remove FX。"""
    try:
        target = int(target)
        pstat = conn.state.get("pstatus") or {}
        seq = pstat.get(str(target)) or []
        old = None
        keep = []
        for it in seq:
            if int(it.get("case") or 0) == _BURN_CASE and it.get("eq_burn"):
                old = it
                continue
            keep.append(it)
        if old is None:
            return False
        if keep:
            pstat[str(target)] = keep
        else:
            pstat.pop(str(target), None)
        uid = _enemy_uid(conn, target)
        if uid:
            _status_remove(conn, uid, _BURN_SID)
        try:
            conn.state.setdefault("pending_status_remove", []).append(
                (target, _BURN_SID,
                 [int(x) for x in (old.get("params") or [])]))
        except Exception:
            pass
        _status_log(conn, "> [改造词条] Order %s 的灼熱解除" % target)
        return True
    except Exception:
        return False


def _eq_trait_atk(conn, order):
    """特殊词条结算用的攻击力（STR/ATS 取高者）。"""
    try:
        rid = _battle_role_of(conn, int(order))
        uid = PD.base_uid_of(conn, rid)
        full = RA.player_attrs(conn, rid, uid) or {}
        return max(1.0, float(full.get(6) or 0), float(full.get(8) or 0))
    except Exception:
        return 100.0


def _cp_turn_gain(conn):
    """260 GainCp：轮到该单位时回复 CP（每回合一次）。"""
    try:
        orders = _atb_order(conn)
        if not orders:
            return 0
        order = int(orders[0])
        if _is_enemy(conn, order):
            return 0
        seq = int(conn.state.get("at_bonus_turn_seq") or 0)
        key = [seq, order]
        if conn.state.get("cp_turn_applied") == key:
            return 0
        fx = _fx_role(conn, order) or {}
        pt = _fx_party_at(conn, order)
        mods = _combat_status_mods(conn, order)
        gain = (float(fx.get("cp_per_turn") or 0)
                + float(pt.get("cp_per_turn") or 0)
                + float(mods.get("cp_per_turn") or 0))
        # 制圧準備 Ⅰ-Ⅲ：「行動開始時にCPがN未満」条件付きの毎ターンCP+N
        _cur = _cp_get(conn, order)
        for _src in (fx, pt, mods):
            for _pair in (_src.get("cp_per_turn_below") or []):
                try:
                    if _cur < int(_pair[0]):
                        gain += float(_pair[1])
                except (TypeError, ValueError, IndexError):
                    continue
        if gain <= 0:
            return 0
        conn.state["cp_turn_applied"] = key
        new = _cp_add(conn, order, int(round(gain)))
        _push_attr(conn, order, 5, new)          # RoleAttribute.Cp
        BLOG.system(conn, "%s（Order%d）回合开始 CP +%d（→%d）"
                    % (_battle_name(conn, order), order,
                       int(round(gain)), new))
        return new
    except Exception:
        return 0


def on_start_turn_request(conn):
    """客户端 109 StartTurn —— AT 奖励阶段，客户端在问"这一手怎么打"。

    ATBonusState.OnEnter -> Request.RPCType = ATBonus -> RPCATBonus.OnSendRPC
        -> PlayerBattle.StartTurn() -> PlayerBattleServerCmd(109)
    服务器回 StartTurn(211)：客户端 HandleStartTurn 反序列化成
    List<BattleAttackInfo>，Dispatch(10) 交给 RPCATBonus.HandleCmd。

    但这条路径不推进时间轴，所以动作等客户端下一包 111 RequestAction 再给
    （见 on_action_request）；这里只补 AT 奖励的**演出包**（③⁷⁹b：回复类
    用 BattleAttackInfo 下发，客户端才有血条增长动画/飘字）。

    ⑮⁸ 2026-10-15：这里顺带数 Boss 战的"回合数"（每次 109 = 玩家面对一手，
    近似一回合），供评价系统判断"ボス戦を数ターンで終わらせる"。
    """
    if conn.state.get("battle_is_boss"):
        conn.state["battle_boss_acts"] = \
            int(conn.state.get("battle_boss_acts") or 0) + 1
    infos = _at_bonus_turn_start(conn)
    # 毒/炎傷/冻结改为**行动结束**时结算（见 _status_tick → _dot_end_turn），
    # 这里不再在回合开始扣血。
    # 260 GainCp（ホーリープロテクト等）：轮到该单位行动时回复 CP。
    _cp_turn_gain(conn)
    # case 1078 不是延迟状态：技能命中时立即结算（见 on_player_attack 的
    # _fixed_damage_1078）。这里不再做回合开始结算。
    return push_start_turn(conn, infos)


def _is_enemy(conn, order):
    """敌人都在我方（先发 + 替补 + 支援）之后。"""
    return order >= enemy_first_order(conn)


def _player_home_pos(conn=None):
    """我方 order 0 的部署位（自定义编成优先，回落外置表第一格）。"""
    x, y, _d = _ally_slot(conn, 0)
    return (x, y)


def player_pos(conn):
    """玩家单位当前在战场上的位置（格子坐标）。

    服务器一开始不知道玩家走哪去了 —— 战斗中玩家的位置由"移动请求
    (104)"汇报，这里记着那份账本。攻击的 move_to 必须用**当前位置**：
    用固定部署位的话，玩家走到怪旁边一攻击就会被演出"拉回初始位"
    （用户原话："明明走到怪物面前了，却要走远再攻击"）。
    """
    return conn.state.get("player_pos") or _player_home_pos(conn)


def _alive_player_orders(conn):
    """存活的我方 Order 列表——**只含场上单位**（先发区 0..先发数-1）。

    ⚠️ 2026-10-16（用户实报"敌人有时候会攻击到场上不存在的角色（助っ人）"）：
    旧实现把 bench_roles 也算进来——满编 4 人时助っ人坐替补席（客户端
    TeamRoles[1]，反编译实锤 appear=false：不在场上、不可被选中），服务器
    却把它当活目标 → 敌方每动约 1/5 概率打向没有出现在场上的助っ人。
    换人（112）后"上场集合"仍是从 0 开始的前 N 个 Order，语义不变。
    """
    n_field = len(player_starter_roles(conn))
    rh = conn.state.get("role_hp") or []
    out = []
    for o in range(n_field):
        if o < len(rh) and int(rh[o]) <= 0:
            continue
        out.append(o)
    return out or [0]


def player_battle_orders(conn):
    """我方全体 Order（先发 0..n-1 + 替补席 n..）。含替补 = 换人目标的编号空间。

    ⚠️ 不是败北判定的集合：替补不在场上、不能自己行动，败北只看先发
    （见 _all_players_dead / 2026-10-31 网页反馈 #6）。
    """
    return list(range(max(0, enemy_first_order(conn))))


def _all_players_dead(conn):
    """**场上先发**全员 HP<=0。账本不完整（客户端还没上报 115）时不算全灭。

    ⚠️ 2026-10-31 用户网页反馈 #6（大乱斗被击败后无法自动退出）：
    旧实现用 enemy_first_order（先发 + 替补）——后排替补有活人就永远
    不算全灭；前排全倒、玩家拒绝换人后，敌人只能对着尸体一直打
    （在线日志 20:28:20 起「Order 9 命中 Order 0（-0 HP → 0）」）。
    替补席不在场上、只有换人（112）才会上场，所以败北判定只看先发；
    替补是否还有活人由 _has_live_bench 单独处理（客户端会先弹换人）。
    """
    rh = conn.state.get("role_hp") or []
    n = len(player_starter_roles(conn))
    if n <= 0 or len(rh) < n:
        return False
    return all(int(rh[o] or 0) <= 0 for o in range(n))


def _has_live_bench(conn):
    """替补席还有活人 = 客户端会逐个弹换人，此时先不判负。

    账本没覆盖到替补时保守返回 True（交给下一回合的 on_action_request
    兜底），避免把「没收到 115」误判成全灭。
    """
    n_field = len(player_starter_roles(conn))
    n_all = enemy_first_order(conn)
    if n_all <= n_field:
        return False
    rh = conn.state.get("role_hp") or []
    if len(rh) < n_all:
        return True
    return any(int(rh[o] or 0) > 0 for o in range(n_field, n_all))


def _declare_battle_lost(conn):
    """判负收尾：标记 battle_lost + 推 EndBattle(false)。返回 True。"""
    conn.state["battle_lost"] = True
    conn.state["battle_continue_times"] = int(
        conn.state.get("battle_continue_times") or 0)
    push_end_battle(conn, win=False)
    _status_log(conn, "> [战斗] 场上全员战斗不能 → EndBattle(false)"
                      "（等待コンティニュー／あきらめる）")
    return True


def _park_dead_players(conn):
    """HP<=0 的我方单位滞留出 ATB（同打死的怪：留时间轴里但永不轮到）。"""
    rh = conn.state.get("role_hp") or []
    n = min(enemy_first_order(conn), len(rh))
    dead = [o for o in range(n) if int(rh[o] or 0) <= 0]
    if dead:
        _park_dead_in_atb(conn, dead)
    return dead


def _after_player_damage(conn):
    """我方掉血落地后的统一收尾：滞留死者 + 全灭推 EndBattle(false)。

    ⚠️ 必须在动作包（push_action 的 226）**之前**调用：客户端
    TurnEndState.OnEnter 立刻读 IsBattleFinish，202 晚到就进不了
    GameLoseState（与胜利路径同一条铁律，见自动战斗处的注释）。

    2026-10-31 网页反馈 #6：场上先发全灭但**替补还有活人**时先不判负——
    客户端 DeathCheckState 会逐个弹换人（接受就能继续打）。玩家全部
    拒绝后，下一回合由 on_action_request 的兜底判负。
    返回 True = 本场已判负（battle_lost）。
    """
    _park_dead_players(conn)
    if conn.state.get("battle_lost"):
        return True
    if not _all_players_dead(conn):
        return False
    if _has_live_bench(conn):
        return False
    return _declare_battle_lost(conn)


def _pick_player_target(conn, order=None):
    """敌方 AI 选打击目标：存活我方里**随机**一个。

    ③⁶³（用户报"敌人基本只打队首的人"）：旧实现恒打 PLAYER_ORDERS[0]。
    ③⁶⁷：隐身（case 1049，月光蝶）中的单位跳过；全隐身时才放行全体。
    2026-10-22：挑発（case 1088/1089）时强制打施加者（status.src）。
    `order` 不给时读 conn.state["_pick_target_order"]（兼容旧测试里
    只接收 conn 的 lambda）。
    """
    import random as _rd
    if order is None:
        order = conn.state.get("_pick_target_order")
    orders = _alive_player_orders(conn)
    if order is not None:
        for it in ((conn.state.get("pstatus") or {})
                   .get(str(int(order))) or []):
            if int(it.get("case") or 0) not in (1088, 1089):
                continue
            src = int(it.get("src") or 0)
            if src < enemy_first_order(conn) and src in orders:
                _status_log(conn, "> [状态] Order %s 的挑発 → 强制攻击 Order %s"
                            % (int(order), src))
                return src
    if _monday_is_boss(conn, order):
        _pick = _wb_pick_extra_target(conn, order, orders)
        if _pick is not None:
            return _pick
    pstat = conn.state.get("pstatus") or {}
    vis = [o for o in orders
           if not any(int(b.get("case") or 0) == 1049
                      for b in (pstat.get(str(o)) or []))]
    pick = int(_rd.choice(vis or orders))
    # ③⁶⁷续6：选靶证据（实机核对隐身用）。
    _status_log(conn, "> [战斗] 敌选靶 → Order %s（存活 %s，因隐身跳过 %s）"
                % (pick, orders, [o for o in orders if o not in vis]))
    return pick


def _order_pos(conn, order):
    """我方某 Order 当前所在的格子：优先 per-order 移动账本（104 记录），
    其次部署位，最后回落到 order 0 的家位。"""
    m = conn.state.get("player_pos_by_order") or {}
    p = m.get(str(int(order)))
    if p:
        return (int(p[0]), int(p[1]))
    x, y, _d = _ally_slot(conn, order)   # 自定义编成（266）优先
    return (x, y)


def _enemy_pos(conn, order):
    """敌方某 Order 当前所在的格子（③⁶⁴）。

    账本 `enemy_pos`（近战/战技走过去时记 near）→ 部署位 → 敌 0 位。
    **アーツ发动必须用它当 move_to**（原地释放，魔法全图不需要走位）——
    旧实现 move_to=玩家旁边，怪每次放法都走到人堆里。
    """
    m = conn.state.get("enemy_pos") or {}
    p = m.get(str(int(order)))
    if p:
        return (int(p[0]), int(p[1]))
    e = _safe_enemy_slots(conn)
    i = int(order) - enemy_first_order(conn)
    if 0 <= i < len(e):
        return (e[i][0], e[i][1])
    return enemy_slot0()


def _kb_distance_of(skill_id):
    """该 skill 的 _kbDistance（battle_meta 第 6 位；负=牵引 正=击退 0=无）。"""
    row = _battle_meta().get(str(int(skill_id))) or []
    return int(row[5]) if len(row) > 5 else 0


_ROLE_SIZES = None


def _role_sizes():
    """role._size：0=1x1（EnDeploymentSize.One）/ 1=3x3（Three）。"""
    global _ROLE_SIZES
    if _ROLE_SIZES is None:
        import json as _j
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "role_sizes.json"), encoding="utf-8") as f:
                _ROLE_SIZES = {int(k): int(v) for k, v in _j.load(f).items()}
        except (OSError, ValueError):
            _ROLE_SIZES = {}
    return _ROLE_SIZES


def _deploy_size_class(conn, order):
    """该 Order 的部署尺寸：0=1x1 / 1=3x3（role 设计表 _size）。"""
    try:
        order = int(order)
        idx = order - enemy_first_order(conn)
        roles = _battle_mobs(conn).get("roles") or []
        if 0 <= idx < len(roles):
            return int(_role_sizes().get(int(roles[idx]), 0))
    except Exception:
        pass
    return 0


def _sync_kb_target_point(conn, targets, point):
    """击退/牵引前，用 101 的 target point 同步目标格（客户端 CurrTile）。

    世界BOSS 走 enemy_roles 时，服务器没有它的实际部署坐标（`enemy_pos`
    可能是默认 slot0，例如 (15,12)），而客户端 BOSS 实际在北面 (7,4)。
    不修正就会沿错误的连线推（2026-10-23 用户实报：BOSS 在北、Cassius
    在南，却被推到西边）。只对单目标技能生效：多目标技能的点是点击位置，
    不能把所有目标叠到同一格。
    返回 True = 已用点坐标覆盖账本。
    """
    try:
        if len(targets) != 1:
            return False
        px, py = int(point.get("x")), int(point.get("y"))
        if not (0 <= px <= 16 and 0 <= py <= 16):
            return False
        t = int(targets[0])
        old = _enemy_pos(conn, t)
        conn.state.setdefault("enemy_pos", {})[str(t)] = (px, py)
        if old != (px, py):
            _status_log(conn, "> [战斗] 目标位置同步：Order %s %s → (%s,%s)"
                              "（101 点）" % (t, old, px, py))
        return True
    except (TypeError, ValueError, AttributeError, KeyError):
        return False


def _kb_destination(conn, caster, target_order, kb_n, direction=4):
    """③⁶⁷续7：沿 施法者→目标 的连线把目标移 |kb_n| 格。

    负值=朝施法者拉（龙爪斬 _kbDistance=-3），正值=推离。不踩施法者格子、
    不出 17x17 边界（贴到相邻格为止）。返回 (x, y)。

    wa179b（用户第 5 条）：百烈撃（_kbDirection=4 FromCasterToTarget，
    _kbDistance=5）的击退是**沿连线推到地图最边缘**，不是只推 5 格。
    约定：direction=4 且 |kb_n|>=5 时 steps 放大到地图尺寸（走到边界/
    被挡为止）；其它正值仍按格数（普攻 1 格等）。"""
    # 2026-10-24：敌我通用坐标（旧实现 caster 走 _order_pos、target 走
    # _enemy_pos，敌方技能把玩家当目标时两边的账本都取错）。
    cx, cy = _order_battle_pos(conn, caster)
    tx, ty = _order_battle_pos(conn, target_order)
    steps = abs(int(kb_n))
    if steps <= 0:
        return (tx, ty)
    if int(kb_n) > 0 and int(direction) == 4 and steps >= 5:
        steps = 17                       # 17x17 地图：足够走到任一边界
    dx = 0 if tx == cx else (1 if tx > cx else -1)
    dy = 0 if ty == cy else (1 if ty > cy else -1)
    # direction=4 FromCasterToTarget = 推离；5 FromTargetToOpponent = 拉近
    # （タイム 24623 / ダークマター 24622：10 格吸引）。
    sign = -1 if (int(kb_n) < 0 or int(direction) == 5) else 1
    # 3x3 大怪（world boss / 100128 等）的部署点是**中心格**，足迹是
    # 中心 ±1；中心只能落在 1..15。旧实现按 1x1 放到 16，客户端
    # SetUnitToMap 索引 [17] 越界 → 百烈撃击退世界BOSS 时整场卡死
    # （2026-10-23 实报）。1x1 仍为 0..16。
    _sz = _deploy_size_class(conn, target_order)
    _csz = _deploy_size_class(conn, caster)
    _lo = 1 if _sz else 0
    _hi = 15 if _sz else 16
    # 吸引（kb<0 / direction=5）：走到**施法者旁边**就停，不能沿对角线
    # 擦身而过继续拖到地图角落（2026-10-25 用户："暗物质吸引方向不对"）。
    # 停止距离要同时算双方足迹：1x1 目标 + 1x1 施法者 = 中心距离 1；
    # 3x3 施法者拉 1x1 目标 = 中心距离 2（不能落进 BOSS 脚印里）。
    _pull = (int(kb_n) < 0 or int(direction) == 5)
    _stop_dist = 1 + _sz + _csz
    nx, ny = tx, ty
    for _ in range(steps):
        nxx, nyy = nx + sign * dx, ny + sign * dy
        if not (_lo <= nxx <= _hi and _lo <= nyy <= _hi) \
                or (nxx, nyy) == (cx, cy):
            break
        nx, ny = nxx, nyy
        if _pull and max(abs(nx - cx), abs(ny - cy)) <= _stop_dist:
            break
    return (nx, ny)


# 会让单位无法行动的异常（StatusCase）：
#   1040 Stun 气绝 / 1041 Petrify 石化 / 1045 Sleep 睡眠 / 1048 Freeze 冻结
# 混乱 1042 不跳过（原版是随机目标），中毒 1046 / 炎伤 1047 只掉血。
_ACTION_BLOCK_CASES = {
    1040: "气绝",
    1041: "石化",
    1045: "睡眠",
    1048: "冻结",
}


# 「造成伤害 → 回复」类 status case（1081-1087）。它们描述的是**出手者自己**
# 把伤害转换成 HP/EP/CP，不是给目标挂 debuff —— 原版技能表没有 target 字段，
# 早期实现一律挂到技能目标上，于是「ブラッディクロス・EX(1340141)」的
# 吸血 status 605 被挂到了敌人身上（2026-10-22 用户实报谢莉吸血无效）。
# 这些 case 统一挂到 caster，并在本次行动结算伤害后读取。
_SELF_STATUS_CASES = {1081, 1082, 1083, 1084, 1085, 1086, 1087}

# case 256-261：HP/EP/CP 的即时增减（StatusCase.GainHp/LoseHp/GainEp/
# LoseEp/GainCp/LoseCp）。skill_adds 的 params = [ValueType, 值, …]：
#   1 Point / 2 Percent（按最大值）/ 3 ToPoint（设为绝对值）/
#   4 ToPercent（设为最大值的百分比）。
# 这些是"挂上即结算"的资源变化，不是持续状态（客户端 GainOrLoseAttr 的
# TickCounterCap=-1，实际由服务器结算数值）。矩阵 2026-10-23 实锤：
# 999908 的 status 25（LoseHp 100%）原先没扣血。
_RESOURCE_CASES = {
    256: ("hp", 1), 257: ("hp", -1),
    258: ("ep", 1), 259: ("ep", -1),
    260: ("cp", 1), 261: ("cp", -1),
}

# 友方 BUFF 里不写 pstatus 的瞬时/标记 case（其余持久 BUFF 都进账本，
# 否则 121738 ホーリーブレス・改 的 1058/768/1068 只有 extra_status —
# 攻击包结束就没了，图标/计数器/到期全不工作）。
# case 0/1 由调用处的 `case > 1` 排除（Basic/占位不写账本）。
_ALLY_INSTANT_CASES = {1056, 1057, 1078}


def _resource_delta(cur, maxv, params, sign):
    """case 256-261 的 params → 实际增减量（已含 Gain/Lose 方向）。"""
    p = [int(x or 0) for x in (params or [])]
    vt = p[0] if p else 1
    val = p[1] if len(p) > 1 else 0
    maxv = int(maxv or 0)
    if vt == 3:                       # ToPoint：设为绝对值
        return int(val) - int(cur)
    if vt == 4:                       # ToPercent：设为最大值的百分比
        return int(round(maxv * val / 100.0)) - int(cur)
    if vt == 2:                       # Percent：按最大值
        mag = int(round(maxv * val / 100.0))
    else:                             # Point（含未知值类型）
        mag = int(val)
    return sign * mag


def _apply_resource_cases(conn, caster, targets, efo, adds, hps, hp_after,
                          dmg_float, role_upd, miss_targets):
    """结算 skill_adds 里的 HP/EP/CP 增减（case 256-261）。

    必须在 role_upd 建好之后、dead_now 判定之前调用。返回
    (额外敌方伤害, CP 飘字 dict, EP 飘字 dict)。
    """
    efo = int(efo)
    enemy = [int(t) for t in targets if int(t) >= efo]
    ally = [int(t) for t in targets if int(t) < efo]
    # 与状态挂载同口径：纯敌向技能 → 作用在敌人；自身/友方技能 → 我方。
    to_enemy = bool(enemy) and not ally
    extra_dmg = 0
    hp_diff = {}
    cp_diff = {}
    ep_diff = {}
    for add_id, params, _r in adds:
        try:
            add_id = int(add_id)
        except (TypeError, ValueError):
            continue
        case = int(_status_cases().get(str(add_id)) or 0)
        spec = _RESOURCE_CASES.get(case)
        if not spec:
            continue
        attr, sign = spec
        for t in (enemy if to_enemy else ally):
            if t in miss_targets:
                continue
            if t >= efo:
                i = int(t) - efo
                if not (0 <= i < len(hps)):
                    continue
                cur = int(hps[i])
                if attr == "hp":
                    # 上限以**本场战斗实际 MaxHp**为准：GM 测试战斗 /
                    # hp_override 时 mobs["hps"] 才是客户端显示的血条上限
                    # （设计表 MaxHp 可能只有 1184，拿它做百分比会把 10M
                    # 的测试桩直接截断到 1184）。
                    _mobs = _battle_mobs(conn)
                    caps = (_mobs.get("hps") or [])
                    cap = int(float(caps[i])) if i < len(caps) else 0
                    design = int(round(float(
                        (_enemy_base_attrs(conn, t) or {}).get(2) or 0)))
                    maxv = cap if _mobs.get("hp_override") else design
                    if maxv <= 0:
                        maxv = design or cap
                    delta = _resource_delta(cur, maxv, params, sign)
                    new = max(0, cur + delta)
                    if maxv > 0 and cur <= maxv:
                        new = min(maxv, new)
                    applied = new - cur
                    if not applied:
                        continue
                    hps[i] = new
                    hp_after[t] = new
                    dmg_float[t] = int(dmg_float.get(t, 0)) + applied
                    role_upd.setdefault(t, {})["hp"] = int(new)
                    hp_diff[int(t)] = applied
                    if applied < 0:
                        extra_dmg += -applied
                        _raid_add_damage(conn, -applied)
                        _wake_sleep_on_damage(conn, t, -applied)
                    _status_log(
                        conn, "> [状态] 资源变化 case %s：敌方 Order %s"
                              " HP %d → %d（status %s）"
                        % (case, t, cur, new, add_id))
                elif attr == "cp":
                    cur = _cp_get(conn, t)
                    delta = _resource_delta(cur, CP_MAX, params, sign)
                    new = _cp_add(conn, t, delta)
                    role_upd.setdefault(t, {})["cp"] = int(new)
                    cp_diff[int(t)] = new - cur
                    _status_log(
                        conn, "> [状态] 资源变化 case %s：敌方 Order %s"
                              " CP %d → %d（status %s）"
                        % (case, t, cur, new, add_id))
                # 敌方没有 EP 账本：case 258/259 忽略
                continue
            # ---- 我方/自身 ----
            if attr == "hp":
                rh = conn.state.setdefault("role_hp", [])
                rmx = conn.state.get("role_hp_max") or []
                if not (0 <= t < len(rh)):
                    continue
                cur = int(rh[t])
                maxv = int(rmx[t]) if t < len(rmx) else 0
                delta = _resource_delta(cur, maxv, params, sign)
                new = max(0, cur + delta)
                if maxv > 0:
                    new = min(maxv, new)
                if new == cur:
                    continue
                rh[t] = new
                role_upd.setdefault(t, {})["hp"] = int(new)
                dmg_float[t] = int(dmg_float.get(t, 0)) + (new - cur)
                hp_diff[int(t)] = new - cur
                _status_log(
                    conn, "> [状态] 资源变化 case %s：Order %s HP %d → %d"
                          "（status %s）" % (case, t, cur, new, add_id))
            elif attr == "ep":
                cur = _ep_get(conn, t)
                maxv = _max_ep(conn, t)
                delta = _resource_delta(cur, maxv, params, sign)
                new = max(0, cur + delta)
                if maxv > 0:
                    new = min(maxv, new)
                if new == cur:
                    continue
                _ep_set(conn, t, new)
                role_upd.setdefault(t, {})["ep"] = int(new)
                ep_diff[int(t)] = new - cur
                _status_log(
                    conn, "> [状态] 资源变化 case %s：Order %s EP %d → %d"
                          "（status %s）" % (case, t, cur, new, add_id))
            elif attr == "cp":
                cur = _cp_get(conn, t)
                delta = _resource_delta(cur, CP_MAX, params, sign)
                new = _cp_add(conn, t, delta)
                if new == cur:
                    continue
                role_upd.setdefault(t, {})["cp"] = int(new)
                cp_diff[int(t)] = new - cur
                _status_log(
                    conn, "> [状态] 资源变化 case %s：Order %s CP %d → %d"
                          "（status %s）" % (case, t, cur, new, add_id))
    # 返回完整差值（含出手者）。调用方在传给 push_action 的 diffs_cp/
    # diffs_ep 前再剔除出手者（主攻击 attackees_info 不能出现出手者，
    # 否则客户端会把它当承伤目标播受击动作）。
    return extra_dmg, hp_diff, cp_diff, ep_diff


# 2026-11-01 用户：エオリアS技「CP最大時に使用すると…」的追加效果未实装；
# エリィ（オーラレイン）也有同类效果（CP 最大时完全回复）。
# skill 131081/131143 等设计表里的「CP最大版」已经把追加 status 写死在
# _addN 里；玩家实际使用的 131071/131141/128461 没有这些 add，服务器必须在
# 施放瞬间按 CP==200 补挂。数值/回合与 note 一致：
#   エオリア 131071/131072：DEF+30%/5 回合
#   エオリア 131141/131142：STR/ATS+25%/3 回合 + DEF+30%/5 回合
#   エリィ オーラレイン系：HP 完全回复（另含全状態異常解除）
_CPMAX_DEF_SKILLS = {2403, 131071, 131072}
_CPMAX_STR_ATS_SKILLS = {131141, 131142}
_CPMAX_FULL_HEAL_SKILLS = {
    2354, 4756,
    128461, 128462, 128471, 128472,
    143461, 143462, 143471, 143472,
}
# 这些 S技说明都带「全状態異常解除」（131081/131143 系也一并覆盖）。
_CPMAX_STATUS_CLEAR_SKILLS = (
    _CPMAX_DEF_SKILLS | _CPMAX_STR_ATS_SKILLS
    | _CPMAX_FULL_HEAL_SKILLS
    | {131081, 131082, 131143, 131144}
)
_CPMAX_DEF_ADD = (516, [5, 2, 30, 0, 0, 0], 1)
_CPMAX_STR_ATS_ADDS = [
    (514, [3, 2, 25, 0, 0, 0], 1),   # status 514 = case 516 STR+25%
    (518, [3, 2, 25, 0, 0, 0], 1),   # status 518 = case 520 ATS+25%
    (516, [5, 2, 30, 0, 0, 0], 1),   # status 516 = case 518 DEF+30%
]


def _cpmax_extra_adds(skill_id):
    """CP 满 200 时给艾欧里亚 S技补的 status add 列表。"""
    try:
        sid = int(skill_id)
    except (TypeError, ValueError):
        return []
    out = []
    if sid in _CPMAX_DEF_SKILLS:
        out.append(_CPMAX_DEF_ADD)
    if sid in _CPMAX_STR_ATS_SKILLS:
        out.extend(_CPMAX_STR_ATS_ADDS)
    return out


def _apply_resurrect_cases(conn, caster, targets, efo, adds, role_upd,
                           dmg_float, miss_targets, full_heal=False):
    """skill_adds case 1057（Resurrect）：S技的回复/复活结算。

    艾莉 S技 オーラレイン 的附加 status 538（case 1057）参数 =
    `[hpType,hpVal,epType,epVal,cpType,cpVal]`（与复活药/Continue 同构；
    ValueType 1=Point / 2=Percent / 3=ToPoint / 4=ToPercent）。

    旧实现只把 538 塞进 extra_status（光效通道），服务器账本不动 →
    活人不回血、死者 HP 仍是 0（客户端 ResetFlag 立刻又判死），就是
    玩家实报的「艾莉大招回血、复活都丢失」。

    这里按参数结算**我方**目标：
      * 活着 → HP/EP/CP 回复（role_upd 绝对值 + dmg_float 绿字）；
      * 战斗不能 → 按 hp 值复活（至少 1），EP/CP 同参数从 0 起算。
      * `full_heal=True`（オーラレイン 在 CP 最大时）→ HP 直接回满，
        死者满血复活；EP/CP 仍按原参数。
    返回被复活的目标（调用方负责 `_unpark_atb`）。
    """
    revived = []
    if not adds:
        return revived
    efo = int(efo)
    for add_id, params, _r in adds:
        try:
            case = int(_status_cases().get(str(int(add_id))) or 0)
        except (TypeError, ValueError):
            continue
        if case != 1057:
            continue
        p = [int(x) for x in (params or [])]
        p = (p + [0, 0, 0, 0, 0, 0])[:6]
        hp_p, ep_p, cp_p = p[0:2], p[2:4], p[4:6]
        for t in [int(x) for x in targets if int(x) < efo]:
            if t in miss_targets:
                continue
            rh = conn.state.setdefault("role_hp", [])
            rmx = conn.state.get("role_hp_max") or []
            if not (0 <= t < len(rh)):
                continue
            cur = int(rh[t])
            maxv = int(rmx[t]) if t < len(rmx) else 0
            dead = cur <= 0
            base = 0 if dead else cur
            new = base + _resource_delta(base, maxv, hp_p, +1)
            if dead:
                new = max(1, new)
                revived.append(t)
            new = max(0, new)
            if maxv > 0:
                new = min(maxv, new)
            if full_heal and maxv > 0:
                new = maxv
            if new != cur:
                rh[t] = new
                role_upd.setdefault(t, {})["hp"] = int(new)
                dmg_float[t] = int(dmg_float.get(t, 0)) + (new - cur)
            # EP（参数为 0/0 = 不处理）
            if ep_p != [0, 0]:
                cur_e = _ep_get(conn, t)
                max_e = _max_ep(conn, t)
                base_e = 0 if dead else cur_e
                new_e = base_e + _resource_delta(base_e, max_e, ep_p, +1)
                new_e = max(0, new_e)
                if max_e > 0:
                    new_e = min(max_e, new_e)
                if new_e != cur_e:
                    _ep_set(conn, t, int(new_e))
                    role_upd.setdefault(t, {})["ep"] = int(new_e)
            # CP（参数为 0/0 = 不处理）
            if cp_p != [0, 0]:
                cur_c = _cp_get(conn, t)
                base_c = 0 if dead else cur_c
                new_c = base_c + _resource_delta(base_c, CP_MAX, cp_p, +1)
                new_c = max(0, min(CP_MAX, new_c))
                if new_c != cur_c:
                    _cp_add(conn, t, new_c - cur_c, show=False)
                    role_upd.setdefault(t, {})["cp"] = int(new_c)
            _status_log(
                conn, "> [状态] 复活/回复 case 1057：Order %s HP %d → %d"
                      "（status %s%s）"
                % (t, cur, int(rh[t]) if 0 <= t < len(rh) else new,
                   add_id, "，复活" if dead else ""))
    return revived


def _action_block_status(conn, order):
    """该 Order 当前是否有"无法行动"的异常 → (case, 中文名, status id)。"""
    # ③⁸⁵ 撃鉄：行動不能（Command 具名 debuff，不经过 pstatus）
    try:
        if _named_buff_agg(conn, int(order)).get("stun"):
            return 1040, "行動不能（撃鉄）", 0
    except Exception:
        pass
    try:
        for it in ((conn.state.get("pstatus") or {})
                   .get(str(int(order))) or []):
            sid = int(it.get("id") or 0)
            case = int(it.get("case")
                       or _status_cases().get(str(sid)) or 0)
            if case not in _ACTION_BLOCK_CASES:
                continue
            if int(it.get("left") or 0) <= 0:
                continue
            return case, _ACTION_BLOCK_CASES[case], sid
    except Exception:
        pass
    return None


def _is_normal_attack_skill(conn, order, skill_id):
    """该技能是否是这个角色的普攻/反击技（BanCrafts 不应拦它）。"""
    try:
        rid = order_role(conn, int(order))
        if rid is None:
            return False
        tab = role_battle_info().get(str(int(rid))) or {}
        return int(skill_id) in (int(tab.get("atk") or 0),
                                 int(tab.get("counter") or 0))
    except Exception:
        return False


def _force_status_wait(conn, order, reason):
    """封技/封魔等：这一手强制待機并结束回合。"""
    order = int(order)
    _at_bonus_begin(conn, order)
    _spelling_del(conn, order)
    try:
        BLOG.action(conn, "%s（Order%d）%s → 本回合待機"
                    % (_battle_name(conn, order), order, reason))
    except Exception:
        pass
    conn.push(R.C_BATTLE, uint32=[[C2_WAIT], []], sint32=[[]],
              strings=[[]])
    _push_end_turn(conn, order)
    return True


def _confused_alive(conn, order):
    """混乱行动用：存活同阵营（不含自己）/ 敌对阵营。"""
    order = int(order)
    if _is_enemy(conn, order):
        efo = enemy_first_order(conn)
        hps = _mob_hp_ledger(conn)
        same = [o for o in enemy_orders(conn)
                if o != order and 0 <= o - efo < len(hps)
                and int(hps[o - efo]) > 0]
        other = [o for o in _alive_player_orders(conn) if o != order]
    else:
        rh = conn.state.get("role_hp") or []
        same = [o for o in range(min(enemy_first_order(conn), len(rh)))
                if o != order and int(rh[o]) > 0]
        hps = _mob_hp_ledger(conn)
        efo = enemy_first_order(conn)
        other = [o for o in enemy_orders(conn)
                 if 0 <= o - efo < len(hps) and int(hps[o - efo]) > 0]
    return same, other


def _normal_attack_skill(conn, order):
    """该单位普通攻击技能 id（混乱时强制使用的普攻）。"""
    try:
        if _is_enemy(conn, int(order)):
            idx = int(order) - enemy_first_order(conn)
            atks = (_battle_mobs(conn).get("atk_list")
                    or [_battle_mobs(conn).get("atk") or MOB_ATK_SKILL])
            return int(atks[idx % len(atks)] or MOB_ATK_SKILL)
        rid = order_role(conn, int(order))
        return int((role_battle_info().get(str(int(rid))) or {})
                   .get("atk") or PLAYER_ATK_SKILL)
    except Exception:
        return PLAYER_ATK_SKILL


def _confused_damage(conn, attacker, target, skill_id):
    """混乱普攻的通用伤害（敌我、同阵营都能打）。"""
    import random as _rd
    row = _battle_meta().get(str(int(skill_id))) or [100.0, 0, 0]
    power = float(row[0] or 0)
    magic = bool(row[1]) if len(row) > 1 else False
    element = int(row[6] or 0) if len(row) > 6 else 0
    element = _attack_element(conn, int(attacker), skill_id, element)
    if _is_enemy(conn, int(attacker)):
        atk = _enemy_combat_attr(conn, int(attacker), 8 if magic else 6, magic)
    else:
        atk = _player_combat_attr(conn, int(attacker), 8 if magic else 6)
    if _is_enemy(conn, int(target)):
        dfn = _enemy_combat_attr(conn, int(target), 9 if magic else 7, magic)
    else:
        dfn = _player_combat_attr(conn, int(target), 9 if magic else 7)
    if atk <= 0:
        return max(1, int(PLAYER_HURT_DAMAGE))
    emult, _weak, _resist = _element_total_mult(
        conn, int(attacker), int(target), element)
    dmg = atk * power / 100.0 * emult * \
        _rd.uniform(1 - PLAYER_DMG_RANDOM, 1 + PLAYER_DMG_RANDOM) - dfn
    afx = _fx_role(conn, int(attacker)) or {}
    apt = _fx_party_at(conn, int(attacker)) \
        if not _is_enemy(conn, int(attacker)) else {}
    amods = _combat_status_mods(conn, int(attacker))
    rate = (float(amods["dmg_rate"])
            + float(afx.get("dmg_pct") or 0)
            + float(apt.get("dmg_pct") or 0)
            + _skill_type_bonus(amods, skill_id, magic)
            + _skill_type_bonus(afx, skill_id, magic)
            + _skill_type_bonus(apt, skill_id, magic))
    dmg *= 1.0 + rate / 100.0
    dmg += (float(amods["dmg_point"]) + float(afx.get("dmg_point") or 0)
            + float(apt.get("dmg_point") or 0))
    crit_rate = (float(amods["crit_rate"]) + float(afx.get("crit") or 0)
                 + float(apt.get("crit") or 0)
                 + float(amods["extra_crit"])
                 + float(afx.get("extra_crit") or 0)
                 + float(apt.get("extra_crit") or 0))
    if crit_rate > 0 and _rd.random() * 100.0 < crit_rate:
        ce = (float(amods["crit_extra"]) + float(afx.get("crit_extra") or 0)
              + float(apt.get("crit_extra") or 0))
        dmg *= _crit_multiplier(ce)
    # 受击侧最终减伤
    tmods = _combat_status_mods(conn, int(target))
    tflat, tpct = _attr_mods(conn, int(target))
    rr = float(tmods["receive_rate"]) + float(tpct.get(26, 0))
    rp = float(tmods["receive_point"]) + float(tflat.get(27, 0))
    if not _is_enemy(conn, int(target)):
        tpt = _fx_party_at(conn, int(target))
        rr += float((tpt.get("attr_pct") or {}).get(26, 0))
        rp += float((tpt.get("attr_flat") or {}).get(27, 0))
    # 狂気：攻撃クラフト的被ダメージ减少效果无视
    _ign = float((_named_buff_agg(conn, int(attacker))
                  .get("dmg_reduce_ignore")) or 0) \
        if _skill_type_of(skill_id) == 2 else 0.0
    if _ign:
        rr *= max(0.0, 100.0 - _ign) / 100.0
    if rr or rp:
        dmg = dmg * max(0.0, 100.0 - rr) / 100.0 - rp
    return max(1, int(round(dmg)))


def _confused_act(conn, order):
    """混乱（case 1042）：普攻队友 / 普攻敌人 / 只移动到随机位置 三选一。

    2026-10-22 用户拍板。服务器替该单位执行，手动/自动/敌方 AI 都走这里。
    """
    import random as _rd
    order = int(order)
    _spelling_del(conn, order)
    same, other = _confused_alive(conn, order)
    choices = ["move"]
    if same:
        choices.append("ally")
    if other:
        choices.append("enemy")
    kind = _rd.choice(choices)
    if kind == "move":
        x, y = _rd.randint(0, 16), _rd.randint(0, 16)
        if _is_enemy(conn, order):
            conn.state.setdefault("enemy_pos", {})[str(order)] = (x, y)
        else:
            conn.state["player_pos"] = (x, y)
            conn.state.setdefault("player_pos_by_order", {})[str(order)] = (x, y)
        conn.push(R.C_BATTLE, uint32=[[C2_MOVE], []], sint32=[[]],
                  strings=[[_json({"x": x, "y": y})]])
        _push_end_turn(conn, order)
        try:
            BLOG.action(conn, "%s（Order%d）混乱 → 只移动到 (%d,%d)"
                        % (_battle_name(conn, order), order, x, y))
        except Exception:
            pass
        return True
    target = int(_rd.choice(same if kind == "ally" else other))
    skill = _normal_attack_skill(conn, order)
    dmg = _confused_damage(conn, order, target, skill)
    role_upd = {}
    applied = 0
    if _is_enemy(conn, target):
        efo = enemy_first_order(conn)
        hps = _mob_hp_ledger(conn)
        idx = target - efo
        old = int(hps[idx]) if 0 <= idx < len(hps) else 0
        surv = bool(old > 0 and dmg >= old and _enemy_survive_take(conn, target))
        new = 1 if surv else max(0, old - dmg)
        applied = old - new
        if 0 <= idx < len(hps):
            hps[idx] = new
        conn.state["mob_hp"] = hps
        role_upd[target] = {"hp": new}
        if applied > 0:
            _wake_sleep_on_damage(conn, target, applied)
        if new <= 0:
            try:
                _apply_death(conn, [target])
                _park_dead_in_atb(conn, [target])
                import achv as _AK
                _AK.on_kills(conn, 1)
            except Exception:
                pass
            try:
                if all(int(h) <= 0 for h in hps):
                    push_end_battle(conn, win=True)
            except Exception:
                pass
    else:
        applied, _procd = _apply_player_damage(
            conn, target, dmg, magic=False, reacquire=True)
        rh = conn.state.get("role_hp") or []
        if 0 <= target < len(rh):
            role_upd[target] = {"hp": int(rh[target])}
        if applied > 0:
            _wake_sleep_on_damage(conn, target, applied)
        _after_player_damage(conn)
    if applied > 0:
        role_upd.setdefault(order, {})["cp"] = _cp_add(
            conn, order, CP_GAIN_ATTACK)
        role_upd.setdefault(target, {})["cp"] = _cp_add(
            conn, target, CP_GAIN_HURT, show=False)
    pos = _order_battle_pos(conn, order)
    tpos = _order_battle_pos(conn, target)
    # 2026-10-22 用户："混乱的时候敌人会在很远的地方攻击我"——混乱普攻
    # 以前 move_to 给出手者**原地**，近战怪隔着半张地图挥爪。超出自身 RNG
    # 时先走到目标相邻格（与敌方普通 AI 同一表现），并把位置记账。
    try:
        _rng = max(1, int(round(_hit_attr(conn, int(order), 14))))
        if (abs(int(pos[0]) - int(tpos[0]))
                + abs(int(pos[1]) - int(tpos[1]))) > _rng:
            pos = (int(tpos[0]) + 1, int(tpos[1]))
            if _is_enemy(conn, int(order)):
                conn.state.setdefault("enemy_pos", {})[str(int(order))] = pos
            else:
                conn.state["player_pos"] = pos
                conn.state.setdefault(
                    "player_pos_by_order", {})[str(int(order))] = pos
    except Exception:
        pass
    # 混乱普攻打倒正在驱动アーツ的队友：清咏唱账本 + 伤害包带
    # cancel_spell（否则驱动光圈/法术区域残留，用户实报"特效卡住"）
    _cancel_orders = []
    try:
        _rh_cf = conn.state.get("role_hp") or []
        if (not _is_enemy(conn, target) and applied > 0
                and 0 <= int(target) < len(_rh_cf)
                and int(_rh_cf[int(target)]) <= 0
                and _spelling_del(conn, target)):
            _cancel_orders.append(int(target))
    except Exception:
        pass
    # 混乱也是玩家的一次行动 → 金曜 doom 倒计时 -1（世界BOSS 专用）
    try:
        if not _is_enemy(conn, order):
            _wb_after_player_action(conn, order)
    except Exception:
        pass
    push_action(conn, order, [target], skill, pos, tpos,
                damage=0, kill=False, role_update=role_upd,
                cancel_orders=_cancel_orders or None,
                diffs={target: -applied}, main_skill=True,
                tarry=RA.skill_delay(skill)[0])
    try:
        BLOG.action(
            conn, "%s（Order%d）混乱 → 普攻%s %s（%s）造成 %d 伤害"
            % (_battle_name(conn, order), order,
               "队友" if kind == "ally" else "敌人",
               _battle_name(conn, target), _battle_skill_name(skill),
               int(applied)))
    except Exception:
        pass
    return True


# ---------------------------------------------------------------------------
# 七曜日世界BOSS（role 990300-990306 / 仅世界BOSS战 + GM 世界BOSS测试）
# 行为数据见 world_boss.py（用户 2026-10-26 docx）。
# 旧函数名保留 _monday_* 以兼容既有测试/GM；内部对七只通用。
# ---------------------------------------------------------------------------
def _wb_build_state(conn, mobs, efo, role):
    """开战状态。HP/攻防等数值仍由测试面板/spec 提供，这里只记机制账本。"""
    import random as _rd
    p = WB.profile_for_role(role) or {}
    mx = mobs.get("world_boss_hp_max") or mobs.get("monday_hp_max")
    if mx is None:
        mx = (conn.state.get("challenge_boss") or {}).get("hp_max")
    if mx is None:
        try:
            mx = (mobs.get("hps") or [1])[0]
        except (TypeError, ValueError, IndexError):
            mx = 1
    try:
        start_hp = float((mobs.get("hps") or [0])[0] or 0)
    except (TypeError, ValueError, IndexError):
        start_hp = 0.0
    p2 = bool(float(mx or 0) > 0 and start_hp > 0
              and start_hp <= float(mx) * 0.20)
    elems = WB.formula_elements(p)
    if elems is None:
        elems = WB.roll_sunday_elements(_rd)
    st = {
        "active": True,
        "role": int(role),
        "weekday": int(p.get("weekday") or 0),
        "name": p.get("name") or "世界BOSS",
        "role_name": p.get("role_name") or "",
        "boss_order": int(efo),
        "phase": 2 if p2 else 1,
        "phase_done": False,
        "phase_pending": p2,
        "hp_max": float(mx or 1),
        "initial_alive": len(player_starter_roles(conn)),
        # 兼容旧测试字段
        "guard_used": {"2": False} if p2 else {},
        "icon": False,
        "icon_pending": p2,
        # 七只通用机制账本
        "guard_hits": 0,
        "revive_used": False,
        "mode": "A", "mode_layers": 5,
        "evade_layers": 2, "evade_phase": "A",
        "doom": {}, "debuffs": {},
        "forte_stack": 0,
        "elements": list(elems),
        "phase_queue": [],
        "reactive_queue": [],
        "darkmatter_queued": False,
        "labels": {},
    }
    try:
        import game_server as _GSW
        _GSW.log("> [世界BOSS] %s（role %s）初始化：HP %s/%s，元素 %s%s"
                 % (st["name"], role, int(start_hp), int(float(mx or 0)),
                    WB.all_element_text(st["elements"]),
                    "，进场即二阶段" if p2 else ""))
    except Exception:
        pass
    return st


def _wb_state(conn):
    st = conn.state.get("world_boss")
    if not isinstance(st, dict) or not st.get("active"):
        st = conn.state.get("monday_boss")
    return st if isinstance(st, dict) and st.get("active") else None


def _wb_profile(conn):
    st = _wb_state(conn)
    return WB.profile_for_role((st or {}).get("role")) if st else None


def _monday_state(conn):
    return _wb_state(conn)


def _monday_is_boss(conn, order):
    st = _monday_state(conn)
    if not st:
        return False
    try:
        return int(order) == int(st.get("boss_order", -1))
    except (TypeError, ValueError):
        return False


def _wb_is_boss(conn, order):
    return _monday_is_boss(conn, order)


def _monday_phase(conn):
    st = _monday_state(conn)
    return int(st.get("phase") or 1) if st else 1


def _monday_alive_players(conn):
    try:
        return list(_alive_player_orders(conn))
    except Exception:
        return []


def _monday_apply_phase2(conn, st):
    """兼容旧调用：交给通用阶段处理。"""
    return _wb_apply_phase(conn, st)


def _monday_check_phase(conn):
    """兼容旧调用：交给通用阶段判定。"""
    return _wb_check_phase(conn)


def _monday_damage_mult(conn, caster, target):
    """旧版“少人/二阶段/挑衅”加伤已按 2026-10-26 docx 移除。

    docx 没有这些倍率；保留函数名给旧测试/调用方，返回 1.0。
    """
    return 1.0


def _monday_boss_resist(conn, order, add_id, case):
    """世界BOSS 的抵抗率覆盖（world_boss.PROFILES.resist）；None=用设计组。

    GM/测试面板的 `resist` 绝对值仍优先（101:100 等）。
    """
    if not _monday_is_boss(conn, order):
        return None
    try:
        aid, ca = int(add_id), int(case)
    except (TypeError, ValueError):
        return None
    # 战斗工具/世界BOSS测试页的 resist 绝对覆盖优先（101:100 等）
    try:
        _ov = (_battle_mobs(conn).get("resist") or {})
        _keys = {aid}
        if aid == 141 or ca == 1056:
            _keys.add(200001)
        if ca in (262, 263):
            _keys.add(199999)
        if ca in MONDAY_DEBUFF_CASES:
            _keys.add(200000)
        for _k in _keys:
            if str(int(_k)) in _ov:
                return float(_ov[str(int(_k))])
    except Exception:
        pass
    p = _wb_profile(conn)
    cat = WB.status_category(aid, ca)
    if p and cat:
        # 火曜 docx：能力低下除 STR/ATS 降低 100% 吃（不抵抗）以外 50% 免疫
        if p.get("str_ats_down_full") and cat == "stat_down" \
                and WB.is_str_or_ats_down(aid, ca):
            return 0.0
        r, _turns = WB.resist_for(p, cat)
        if r is not None:
            return float(r)
    return None


def _monday_boss_adjust_params(conn, order, add_id, case, params):
    """docx 的强制回合数（炎伤/冻结等 1 回合，能力低下 2 回合）。"""
    if not _monday_is_boss(conn, order):
        return [int(x) for x in (params or [])]
    p = [int(x) for x in (params or [])]
    p = (p + [0, 0, 0, 0, 0, 0])[:6]
    try:
        aid, ca = int(add_id), int(case)
    except (TypeError, ValueError):
        return p
    prof = _wb_profile(conn)
    cat = WB.status_category(aid, ca)
    if prof and cat:
        # 火曜：STR/ATS 降低「按正常回合数」，不吃能力低下的强制 2 回合
        if prof.get("str_ats_down_full") and cat == "stat_down" \
                and WB.is_str_or_ats_down(aid, ca):
            return p
        _r, turns = WB.resist_for(prof, cat)
        if turns is not None:
            p[0] = int(turns)
    return p


def _monday_boss_choose_action(conn, order, ban_all, block_arts,
                               block_craft, arts_ok, crafts_ok):
    """docx 的行动权重（七只通用）：普攻10 / 战技40 / アーツ40 / 待机5 / 移动5。

    封技→只剩アーツ，封魔→战技/普攻；两者都封→待机。
    """
    if ban_all and block_arts:
        return "wait"
    if ban_all:
        return "art" if arts_ok else "wait"
    if block_arts:
        return "craft" if crafts_ok and not block_craft else "normal"
    p = _wb_profile(conn)
    wn, wc, wa, ww, wm = WB.weights(p)
    opts = ["normal", "craft", "art", "wait", "move"]
    weights = [wn, wc, wa, ww, wm]
    if not arts_ok or block_arts:
        weights[2] = 0.0
    if not crafts_ok or block_craft:
        weights[1] = 0.0
    if sum(weights) <= 0:
        return "normal"
    import random as _rd
    return _rd.choices(opts, weights=weights, k=1)[0]


def _monday_boss_move_dest(conn, order):
    """月曜 BOSS 随机移动落点：3×3 中心限制 1..15，避开占用格并遵守 MOV。

    旧实现 `randint(0,16)` 会让 3×3 BOSS 中心落到 0/16（足迹出界），
    也可能和我方/其他敌人重叠。这里按脚印格检查；没有合法落点时原地。
    """
    import random as _rd
    order = int(order)
    cx, cy = _enemy_pos(conn, order)
    sz = _deploy_size_class(conn, order)
    lo, hi = (1, 15) if sz else (0, 16)
    try:
        mov = max(1, int(_hit_attr(conn, order, 11)))
    except Exception:
        mov = 1
    # 其他存活单位的脚印（含 3×3 的 ±1）
    occupied = set()
    others = list(_alive_player_orders(conn))
    hps = _mob_hp_ledger(conn)
    efo = enemy_first_order(conn)
    for _o in enemy_orders(conn):
        _i = int(_o) - efo
        if 0 <= _i < len(hps) and float(hps[_i] or 0) > 0:
            others.append(int(_o))
    for _o in others:
        if int(_o) == order:
            continue
        try:
            ox, oy = _order_battle_pos(conn, int(_o))
            osz = _deploy_size_class(conn, int(_o))
        except Exception:
            continue
        for dx in range(-osz, osz + 1):
            for dy in range(-osz, osz + 1):
                occupied.add((int(ox) + dx, int(oy) + dy))
    cand = []
    for x in range(max(lo, cx - mov), min(hi, cx + mov) + 1):
        for y in range(max(lo, cy - mov), min(hi, cy + mov) + 1):
            if (x, y) == (cx, cy):
                continue
            if max(abs(x - cx), abs(y - cy)) > mov:
                continue
            cells = [(x + dx, y + dy)
                     for dx in range(-sz, sz + 1)
                     for dy in range(-sz, sz + 1)]
            if any(not (lo <= cxx <= hi and lo <= cyy <= hi)
                   for cxx, cyy in cells):
                continue
            if any(c in occupied for c in cells):
                continue
            cand.append((x, y))
    return _rd.choice(cand) if cand else (cx, cy)


def _monday_boss_wait_or_move(conn, order, kind):
    import random as _rd
    _spelling_del(conn, order)
    if kind == "move":
        x, y = _monday_boss_move_dest(conn, order)
        conn.state.setdefault("enemy_pos", {})[str(int(order))] = (x, y)
        conn.push(R.C_BATTLE, uint32=[[C2_MOVE], []], sint32=[[]],
                  strings=[[_json({"x": int(x), "y": int(y)})]])
        try:
            BLOG.action(conn, "%s（Order%d）月曜BOSS 行动：移動 → (%d,%d)"
                        % (_battle_name(conn, order), int(order), x, y))
        except Exception:
            pass
    else:
        conn.push(R.C_BATTLE, uint32=[[C2_WAIT], []], sint32=[[]],
                  strings=[[]])
        try:
            BLOG.action(conn, "%s（Order%d）月曜BOSS 行动：待機"
                        % (_battle_name(conn, order), int(order)))
        except Exception:
            pass
    _push_end_turn(conn, order)
    return True


def _monday_boss_self_art_fire(conn, caster, skill_id):
    """自身强化类：不经过伤害结算。

    旧版处理 121 クレスト / 123 アダマスガード；2026-10-26 起也处理
    world_boss profile 的 self_arts（火曜 24611 代用フォルテ）。
    """
    st = _monday_state(conn)
    if not st:
        return False
    if int(skill_id) not in (121, 123):
        return _wb_self_buff_action(conn, caster, int(skill_id))
    phase = int(st.get("phase") or 1)
    uid = _enemy_uid(conn, caster)
    pstat = conn.state.setdefault("pstatus", {})
    seq = pstat.setdefault(str(int(caster)), [])
    sid, case, params, left = 0, 0, [], 0
    if int(skill_id) == 121:
        sid, case = 516, 518
        params, left = [5, 2, 25, 0, 0, 0], 5
    elif int(skill_id) == 123:
        used = st.setdefault("guard_used", {})
        if used.get(str(phase)):
            _status_log(conn, "! [月曜BOSS] アダマスガード 本阶段已使用过，跳过")
            return False
        sid = MONDAY_GUARD_STATUS.get(phase, 8041)
        case = 770
        params = [0, 20008, 100, 0, 0, 0]
        left = 3 if phase <= 1 else 5
        used[str(phase)] = True
    else:
        return False
    old = [it for it in seq if int(it.get("id") or 0) == int(sid)]
    if old:
        # クレスト 同样可叠一层（case 518，25+25=50，图标转红）。
        _stacked = _stack_buff_params(skill_id, case, old[-1], params)
        if _stacked is not None:
            params = _stacked
        seq[:] = [it for it in seq if int(it.get("id") or 0) != int(sid)]
        if uid:
            _status_remove(conn, uid, int(sid))
    seq.append({"id": int(sid), "case": int(case), "left": int(left),
                "params": list(params), "src": int(caster),
                "src_skill": int(skill_id), "fresh": True,
                # 物理無効盾的 left = 剩余次数，只在被击时 -1，不按回合回卷
                "no_tick": int(sid) in (8041, 8043)})
    if uid:
        _status_append(conn, uid, int(sid), params)
    try:
        _sync_status_attrs(conn, int(caster))
    except Exception:
        pass
    role_upd = {int(caster): {"cp": _cp_add(conn, caster, CP_GAIN_ATTACK)}}
    smap = {int(caster): [_status_data(int(sid), params)]}
    try:
        _wb_after_boss_action(conn, caster)      # 行动结束被动（世界BOSS）
    except Exception:
        pass
    push_action(conn, caster, [int(caster)], int(skill_id),
                move_to=_enemy_pos(conn, caster),
                target_point=_enemy_pos(conn, caster),
                damage=0, kill=False, role_update=role_upd, diffs={},
                status_map=smap,
                # 驱动时间在 205 已推；这里补释放后的 _delay 硬直
                advance=True,
                tarry=RA.skill_delay(int(skill_id))[0],
                # 2026-11-02：主行动必须 is_main_skill=true。客户端 226 每次都会
                # 弹 AT 队列（AddATBonusData），而**左侧图标**只在主行动
                # TimeLinePerformCmd（或 DeathPerformCmd）里 Next() 一格。
                # 这里填 false → 队列转了图标不动，下一回合图标/效果错位一回合
                # （大乱闘玩家实报）。
                main_skill=True)
    try:
        BLOG.action(
            conn, "%s（Order%d）发动アーツ「%s」（%s）→ 自身强化"
                  "（status %s / %s回合）"
                  % (_battle_name(conn, caster), int(caster),
                     _battle_skill_name(skill_id), int(skill_id),
                     sid, left))
    except Exception:
        pass
    _status_log(conn, "> [月曜BOSS] 自身アーツ %s → status %s（%s 回合）"
                % (skill_id, sid, left))
    return True


def _wb_self_buff_action(conn, caster, skill_id):
    """世界BOSS 的 self_arts（目前火曜 24611 代用フォルテ：STR/ATS+25%）。"""
    p = _wb_profile(conn)
    if not p:
        return False
    caster = int(caster)
    # 24611 的动画是魔塊烈風，但 docx 把它作为フォルテ使用；机制按 buff。
    specs = []
    if int(skill_id) == 24611:
        specs = [(516, 518, [5, 2, 25], "STR+25%"),
                 (520, 522, [5, 2, 25], "ATS+25%")]
    if not specs:
        return False
    pstat = conn.state.setdefault("pstatus", {})
    seq = pstat.setdefault(str(caster), [])
    smap = {}
    uid = _enemy_uid(conn, caster)
    for sid, case, params, lab in specs:
        seq[:] = [it for it in seq if int(it.get("id") or 0) != int(sid)]
        seq.append({"id": int(sid), "case": int(case), "left": int(params[0]),
                    "params": list(params), "src": caster,
                    "src_skill": int(skill_id), "fresh": True})
        if uid:
            _status_remove(conn, uid, int(sid))
            _status_append(conn, uid, int(sid), params)
        smap.setdefault(caster, []).append(_status_data(int(sid), params))
        _status_log(conn, "> [世界BOSS] %s → 自身 %s（status %s）"
                    % ((p.get("self_arts") or {}).get(int(skill_id), "自强化"),
                       lab, sid))
    try:
        _sync_status_attrs(conn, caster)
    except Exception:
        pass
    push_action(
        conn, caster, [caster], int(skill_id),
        move_to=_enemy_pos(conn, caster),
        target_point=_enemy_pos(conn, caster),
        damage=0, kill=False, diffs={},
        role_update={caster: {"cp": _cp_add(conn, caster, CP_GAIN_ATTACK)}},
        status_map=smap, advance=True,
        # is_main_skill=true 与 AT 图标同步有关（见 _monday_boss_self_art_fire 注释）
        tarry=RA.skill_delay(int(skill_id))[0], main_skill=True)
    try:
        BLOG.action(conn, "%s（Order%d）发动「%s」（%s）→ 自身强化 %s"
                    % (_battle_name(conn, caster), caster,
                       _battle_skill_name(skill_id), skill_id,
                       " / ".join(s[3] for s in specs)))
    except Exception:
        pass
    return True


def _monday_boss_try_petrify(conn, order, target, status_map, resist_orders):
    """兼容旧调用：交给世界BOSS通用 on-hit 被动。"""
    try:
        _wb_on_hit(conn, order, target, status_map, resist_orders)
    except Exception:
        pass


def _wb_unit_alive(conn, order):
    try:
        order = int(order)
        if order >= enemy_first_order(conn):
            idx = order - enemy_first_order(conn)
            hps = _mob_hp_ledger(conn)
            return 0 <= idx < len(hps) and int(hps[idx]) > 0
        rh = conn.state.get("role_hp") or []
        return 0 <= order < len(rh) and int(rh[order]) > 0
    except Exception:
        return False


def _wb_boss_hp(conn):
    st = _wb_state(conn) or {}
    try:
        idx = int(st.get("boss_order", -1)) - enemy_first_order(conn)
        hps = _mob_hp_ledger(conn)
        if 0 <= idx < len(hps):
            return float(hps[idx]), float(st.get("hp_max") or 0)
    except Exception:
        pass
    return 0.0, float(st.get("hp_max") or 0)


def _wb_apply_status(conn, order, sid, case, turns, params=None, src=None,
                     src_skill=0, status_map=None, label="", force=False,
                     resist_orders=None):
    """给玩家/世界BOSS 挂状态（pstatus + 513 + 属性/旗标同步）。

    force=True 用于 docx 明确“必挂”的阶段全队 DEBUFF（不经抗性 roll）。
    """
    try:
        order = int(order)
        if not _wb_unit_alive(conn, order):
            return False
        sid, case = int(sid), int(case)
        if not force and _status_resisted(conn, order, sid, case):
            if resist_orders is not None and order < enemy_first_order(conn):
                resist_orders.add(order)
            return False
        p = [int(x) for x in (params or [])]
        if not p:
            p = [int(turns), 0, 0, 0, 0, 0]
        p = (p + [0, 0, 0, 0, 0, 0])[:6]
        if turns is not None:
            p[0] = int(turns)
        pstat = conn.state.setdefault("pstatus", {})
        seq = pstat.setdefault(str(order), [])
        if [it for it in seq if int(it.get("id") or 0) == sid]:
            seq[:] = [it for it in seq if int(it.get("id") or 0) != sid]
            uid_old = (_enemy_uid(conn, order)
                       if order >= enemy_first_order(conn)
                       else _unit_uid(conn, order))
            if uid_old:
                _status_remove(conn, uid_old, sid)
        seq.append({"id": sid, "case": case, "left": int(p[0]),
                    "params": list(p), "src": int(src if src is not None
                                                  else order),
                    "src_skill": int(src_skill), "fresh": False})
        uid = (_enemy_uid(conn, order) if order >= enemy_first_order(conn)
               else _unit_uid(conn, order))
        if uid:
            _status_append(conn, uid, sid, p)
        # 世界BOSS 被挂状态后的 docx 反应（火曜叠层重置 / 土曜ダークマター）
        if order >= enemy_first_order(conn):
            _wb_on_boss_status(conn, order, sid, case)
        if status_map is not None and order < enemy_first_order(conn):
            status_map.setdefault(order, []).append(_status_data(sid, p))
        try:
            _sync_role_flags(conn, order)
        except Exception:
            pass
        try:
            _sync_status_attrs(conn, order)
        except Exception:
            pass
        _status_log(conn, "> [世界BOSS] %s → Order %s status %s"
                          "（case %s，%s 回合）%s"
                    % (label or "挂状态", order, sid, case, p[0],
                       "（强制）" if force else ""))
        try:
            BLOG.status(conn, "%s（Order%d）获得 status %s（case %s，%s回合）%s"
                        % (_battle_name(conn, order), order, sid, case, p[0],
                           "　" + label if label else ""))
        except Exception:
            pass
        return True
    except Exception:
        return False


def _wb_apply_party_status(conn, spec, label="", orders=None):
    """阶段全队 DEBUFF（docx：任何复活/换人上场都要重新附加）。"""
    if not spec:
        return 0
    n = 0
    targets = (list(orders) if orders is not None
               else _alive_player_orders(conn))
    for o in targets:
        if not _wb_unit_alive(conn, int(o)):
            continue
        if _wb_apply_status(conn, int(o), spec.get("id"),
                            _status_case_of(spec.get("id")),
                            spec.get("turns"), spec.get("params"),
                            src=0, label=label or spec.get("label") or "",
                            force=True):
            n += 1
    return n


def _wb_reapply_party_status(conn, orders=None):
    """阶段全队 DEBUFF 的补挂（复活/换人上场时调用；未进二阶段则跳过）。"""
    st = _wb_state(conn)
    p = _wb_profile(conn)
    if not st or not p or int(st.get("phase") or 1) < 2:
        return 0
    ps = WB.phase_party_status(p)
    if not ps:
        return 0
    return _wb_apply_party_status(conn, ps, ps.get("label") or "",
                                  orders=orders)


# 水曜「死亡后复活一次」的被动图标：status 2602 = case1058 / event0 /
# eventCounterCap0 / icon 1078（bless 天使图标），不会显示数字。
# docx 里该图标是一张金色天使图；text 转换时丢失，2026-10-26 从 docx
# word/media 重新提取并比对 atlas_battlestate 后选定。
_WB_WED_REVIVE_ICON = 2602

# 2026-10-28 用户第 1/2/7/8 条：七曜 BOSS 的常驻被动图标。
# 全部选用 **case 1（AddStatusStart，无属性副作用）** 的 status 作为图标载体
# （2026-10-28 status 表实查：_eventCounterVisible=0 → 数字 = caseParams[0]）：
#   水曜 heal_per_turn → 2256（icon 1051 restorehp）
#   水曜 heal_steal   → 2083（icon 1060 hp_buff）
#   木曜 A 层闪避     → 90018（icon 958 star_dedodge_debuff，数字=层数）
#   木曜 B 层受伤+50% → 90071（icon 963 star_dying_buff，数字=层数）
#   土曜 固定15%      → 90059（icon 959 star_dehurt_buff）
#   土曜 ダークマター → 5069（icon 1085 jail；case1024 但只作图标，
#                        pstatus 条目标 icon_only=True，AI/状态判定跳过）
#   土曜 魔法免疫     → 12（icon 1054 reflectspelldmg）
#   日曜 A 模式       → 27（icon 1161 art_blue，数字=层数）
#   日曜 B 模式       → 28（icon 1162 art_purple，数字=层数）
#   日曜 物理免疫     → 100001（icon 1012 immunephysdmg）
_WB_ICON_WED_HEAL = 2256
_WB_ICON_WED_STEAL = 2083
_WB_ICON_THU_A = 90018
_WB_ICON_THU_B = 90071
_WB_ICON_SAT_FIXED = 90059
_WB_ICON_SAT_DARK = 5069
_WB_ICON_SAT_MAGIC = 12
_WB_ICON_SUN_A = 27
_WB_ICON_SUN_B = 28
_WB_ICON_SUN_PHYS = 100001


def _wb_icon_apply(conn, order, sid, params=None, label="",
                   icon_only=False):
    """世界BOSS 常驻/层数图标（case1 载体，no_tick，数字=params[0]）。

    同 id 同参数已存在 → no-op（每次行动结束都能安全调用）。
    参数变化（层数 -1 / A↔B 切换）→ 先 514 再 513 重挂，客户端数字刷新。
    """
    try:
        order, sid = int(order), int(sid)
        p = [int(x) for x in (params or [])]
        p = (p + [0, 0, 0, 0, 0, 0])[:6]
        pstat = conn.state.setdefault("pstatus", {})
        seq = pstat.setdefault(str(order), [])
        cur = next((it for it in seq
                    if int(it.get("id") or 0) == sid), None)
        if cur is not None \
                and [int(x) for x in (cur.get("params") or [])] == p:
            return False
        uid = (_enemy_uid(conn, order) if order >= enemy_first_order(conn)
               else _unit_uid(conn, order))
        if cur is not None:
            seq[:] = [it for it in seq
                      if int(it.get("id") or 0) != sid]
            if uid:
                _status_remove(conn, uid, sid)
        ent = {"id": sid, "case": _status_case_of(sid), "left": 99,
               "params": list(p), "src": order, "no_tick": True,
               "fresh": True}
        if icon_only:
            ent["icon_only"] = True
        seq.append(ent)
        if uid:
            _status_append(conn, uid, sid, p)
        _status_log(conn, "> [世界BOSS] %s：Order %s 图标 status %s%s"
                    % (label or "图标", order, sid,
                       ("（%s 层）" % p[0]) if p and p[0] else ""))
        return True
    except Exception:
        return False


def _wb_wood_icon(conn, order, phase, layers):
    """木曜：A/B 层数图标切换（A=闪避层数 2，B=受伤+50% 层数 3）。"""
    try:
        order, layers = int(order), int(layers)
        if phase == "A":
            _wb_remove_status_from_order(conn, order, _WB_ICON_THU_B,
                                         "木曜 B层图标")
            if layers > 0:
                return _wb_icon_apply(
                    conn, order, _WB_ICON_THU_A,
                    [layers, 0, 0, 0, 0, 0], "木曜 A层闪避")
            return 0
        _wb_remove_status_from_order(conn, order, _WB_ICON_THU_A,
                                     "木曜 A层图标")
        if layers > 0:
            return _wb_icon_apply(
                conn, order, _WB_ICON_THU_B,
                [layers, 0, 0, 0, 0, 0], "木曜 B层 被击+50%")
        return 0
    except Exception:
        return 0


def _wb_sun_mode_icon(conn, order, mode, layers):
    """日曜：A/B 模式层数图标（5 层，每行动 -1，到 0 轮换）。"""
    try:
        order, layers = int(order), int(layers)
        if mode == "A":
            _wb_remove_status_from_order(conn, order, _WB_ICON_SUN_B,
                                         "日曜 B模式图标")
            if layers > 0:
                return _wb_icon_apply(
                    conn, order, _WB_ICON_SUN_A,
                    [layers, 0, 0, 0, 0, 0], "日曜 A模式（只受战技）")
            return 0
        _wb_remove_status_from_order(conn, order, _WB_ICON_SUN_A,
                                     "日曜 A模式图标")
        if layers > 0:
            return _wb_icon_apply(
                conn, order, _WB_ICON_SUN_B,
                [layers, 0, 0, 0, 0, 0], "日曜 B模式（只受导力魔法）")
        return 0
    except Exception:
        return 0


def _wb_remove_status_from_order(conn, order, sid, label=""):
    """从 pstatus + 客户端状态池移除一个状态（世界BOSS 专用）。"""
    try:
        order, sid = int(order), int(sid)
        seq = ((conn.state.get("pstatus") or {}).get(str(order)) or [])
        if not any(int(it.get("id") or 0) == sid for it in seq):
            return False
        seq[:] = [it for it in seq if int(it.get("id") or 0) != sid]
        uid = (_enemy_uid(conn, order)
               if order >= enemy_first_order(conn) else _unit_uid(conn, order))
        if uid:
            _status_remove(conn, uid, sid)
        try:
            _sync_role_flags(conn, order)
            _sync_status_attrs(conn, order)
        except Exception:
            pass
        _status_log(conn, "> [世界BOSS] %s：Order %s 解除 status %s"
                    % (label or "解除", order, sid))
        return True
    except Exception:
        return False


def _wb_apply_boss_passive_icons(conn):
    """开战时给 BOSS 挂常驻被动图标（docx 中带图标的被动）。

    2026-10-28 用户第 1/2/7/8 条：水/木/土/日四只的被动图标之前完全没挂
    （只有水曜复活），实机看不到任何图标。这里按 docx 顺序补齐：
      水：回合回复 / 回复吸收 / 复活一次
      木：A 层闪避（2 层，数字随魔法命中 -1）、B 层图标在切换时挂
      土：固定 15% / ダークマター / 魔法免疫
      日：A/B 模式（5 层）+ 物理免疫
    """
    st = _wb_state(conn)
    p = _wb_profile(conn)
    if not st or not p:
        return 0
    boss = int(st.get("boss_order", -1))
    n = 0
    # ---- 水曜 ----
    if p.get("heal_per_turn"):
        n += 1 if _wb_icon_apply(
            conn, boss, _WB_ICON_WED_HEAL, [0, 0, 0, 0, 0, 0],
            "水曜 回合回复（图标）") else 0
    if p.get("heal_steal"):
        n += 1 if _wb_icon_apply(
            conn, boss, _WB_ICON_WED_STEAL, [0, 0, 0, 0, 0, 0],
            "水曜 回复吸收（图标）") else 0
    if p.get("revive_once") and not st.get("revive_used"):
        # params[0]=0 → 客户端按「常驻无数字」显示；pstatus 的 left 另给 99，
        # 避免下一次 _status_tick 立刻把图标清掉。
        if _wb_apply_status(conn, boss, _WB_WED_REVIVE_ICON, 1058, None,
                            [0, 0, 0, 0, 0, 0], src=boss,
                            label="水曜 复活一次（图标）", force=True):
            seq = ((conn.state.get("pstatus") or {}).get(str(boss)) or [])
            for it in seq:
                if int(it.get("id") or 0) == _WB_WED_REVIVE_ICON:
                    it["left"] = 99
            n += 1
    # ---- 木曜 ----
    if p.get("layer_cycle"):
        n += 1 if _wb_wood_icon(
            conn, boss, st.get("evade_phase") or "A",
            int(st.get("evade_layers") or 0)) else 0
    # ---- 土曜 ----
    if p.get("fixed_pct"):
        n += 1 if _wb_icon_apply(
            conn, boss, _WB_ICON_SAT_FIXED, [0, 0, 0, 0, 0, 0],
            "土曜 固定15%伤害（图标）") else 0
    if p.get("darkmatter_skill"):
        n += 1 if _wb_icon_apply(
            conn, boss, _WB_ICON_SAT_DARK, [0, 0, 0, 0, 0, 0],
            "土曜 ダークマター（图标）", icon_only=True) else 0
    if p.get("magic_immune"):
        n += 1 if _wb_icon_apply(
            conn, boss, _WB_ICON_SAT_MAGIC, [0, 0, 0, 0, 0, 0],
            "土曜 魔法免疫（图标）") else 0
    # ---- 日曜 ----
    if p.get("mode_cycle"):
        n += 1 if _wb_sun_mode_icon(
            conn, boss, st.get("mode") or "A",
            int(st.get("mode_layers") or 5)) else 0
        if p.get("physical_immune"):
            n += 1 if _wb_icon_apply(
                conn, boss, _WB_ICON_SUN_PHYS, [0, 0, 0, 0, 0, 0],
                "日曜 物理免疫（图标）") else 0
    return n


def _wb_strip_shields(conn, order):
    """金曜 doom：无视护盾 → 清掉护盾状态与具名护盾账本。"""
    try:
        order = int(order)
        seq = ((conn.state.get("pstatus") or {}).get(str(order)) or [])
        drop = []
        for it in seq:
            meta = _status_meta().get(str(int(it.get("id") or 0))) or {}
            if int(meta.get("case") or 0) in (768, 769, 770, 771, 772, 773):
                drop.append(int(it.get("id") or 0))
        for sid in drop:
            _wb_remove_status_from_order(conn, order, sid,
                                         "金曜 doom 无视护盾")
        fx = _fx_role(conn, order)
        if isinstance(fx, dict) and fx.get("shields"):
            fx["shields"] = []
            _status_log(conn, "> [世界BOSS] 金曜 doom：Order %s 的具名护盾清除"
                        % order)
    except Exception:
        pass


# 金曜 docx：解除 7 种能力低下所需的 BUFF（技能名包含即算）
_WB_FRIDAY_CLEANSE = (
    ("シルフィード", (127,)),          # MOV 降低
    ("フォルトゥナ", (121, 123)),      # ATS / ADF 降低
    ("クレスト", (119,)),              # DEF 降低（含ラ・クレスト）
    ("セイント", (117, 119)),          # STR / DEF 降低
    ("フォルテ", (117,)),              # STR 降低（含ラ・フォルテ）
    ("クロノドライブ", (125,)),        # SPD 降低
)


def _wb_friday_cleanse_on_skill(conn, caster, skill_id, targets):
    """金曜：按 docx 的解除条件清掉对应能力低下。

    * 指定 BUFF → 解除该 BUFF 目标身上的对应低下；
    * 攻击型导力魔法打中 BOSS → 解除施法者身上的 DEX 降低。
    """
    st = _wb_state(conn)
    p = _wb_profile(conn)
    if not st or not p or int(p.get("weekday") or -1) != 4 \
            or not p.get("doom") or _is_enemy(conn, int(caster)):
        return
    nm = _battle_skill_name(skill_id) or ""
    for key, ids in _WB_FRIDAY_CLEANSE:
        if key in nm:
            for o in (targets or []):
                for sid in ids:
                    _wb_remove_status_from_order(
                        conn, int(o), sid, "金曜 %s" % key)
            break
    try:
        row = _battle_meta().get(str(int(skill_id))) or []
        magic = bool(row[1]) if len(row) > 1 else False
        power = float(row[0] or 0)
    except Exception:
        magic, power = False, 0.0
    if magic and power > 0:
        boss = int(st.get("boss_order", -1))
        if boss in [int(t) for t in (targets or [])]:
            _wb_remove_status_from_order(conn, int(caster), 129,
                                         "金曜 攻击导力魔法")


def _status_case_of(sid):
    try:
        return int((_status_meta().get(str(int(sid))) or {}).get("case") or 0)
    except Exception:
        return 0


def _wb_apply_phase(conn, st):
    """HP≤20% 的“全场一次”阶段效果。"""
    if not st or st.get("phase_done"):
        return False
    st["phase_done"] = True
    st["phase"] = 2
    p = WB.profile_for_role(st.get("role"))
    if not p:
        return False
    boss = int(st.get("boss_order", -1))
    kind = p.get("phase") or ""
    # 阶段全队 DEBUFF（先挂，保证后续复活/换人也看得到；换人重挂由
    # _wb_after_player_action/复活路径再补，见 docx）。
    ps = WB.phase_party_status(p)
    if ps:
        _wb_apply_party_status(conn, ps, ps.get("label") or "")
    # 周日的 A/B 模式不从阶段重置；周五从阶段开始 doom 7 层。
    if kind == "monday_double":
        # アダマスガード：docx = 抵挡 5 次物理攻击（仅本条被动驱动）
        st["guard_hits"] = 5
        st["guard_used"]["2"] = True
        _wb_apply_status(conn, boss, MONDAY_GUARD_STATUS.get(2, 8043),
                         770, 5, [0, 20008, 100, 0, 0, 0],
                         src=boss, label="アダマスガード（物理5次）",
                         force=True)
    elif kind == "doom":
        _wb_apply_doom(conn, st)
    elif kind == "photon":
        st["phase_queue"] = [{"kind": "art", "skill": 24624,
                              "label": "フォトンシュート", "fixed_pct": 85},
                             {"kind": "art", "skill": 24624,
                              "label": "フォトンシュート", "fixed_pct": 85}]
    # 其余阶段的攻击アーツ排队，在该 BOSS 下一次行动时优先释放。
    q = WB.phase_queue(p)
    if q and kind not in ("monday_double", "photon"):
        st["phase_queue"] = list(q)
    elif kind == "monday_double":
        st["phase_queue"] = [{"kind": "art", "skill": 24604,
                              "label": "ユグドラシエル"}]
    st["phase_pending"] = False
    try:
        import game_server as _GSWP
        _GSWP.log("> [世界BOSS] %s 进入阶段2（HP≤20%%）：%s"
                  % (st.get("name") or p.get("name"), kind))
        BLOG.status(conn, "%s 进入阶段2（HP≤20%%）：%s"
                    % (st.get("name") or p.get("name"), kind))
    except Exception:
        pass
    return True


def _wb_apply_doom(conn, st):
    """金曜日：每角色随机 4 种 DEBUFF + 7 层倒计时。"""
    import random as _rd
    choices = [
        (WB.ST_MOV_DOWN, 527, [99, 1, 3], "MOV-3"),
        (WB.ST_DEX_DOWN, 529, [99, 2, 80], "DEX-80%"),
        (WB.ST_ADF_DOWN, 523, [99, 2, 80], "ADF-80%"),
        (WB.ST_ATS_DOWN, 521, [99, 2, 80], "ATS-80%"),
        (WB.ST_DEF_DOWN, 519, [99, 2, 80], "DEF-80%"),
        (WB.ST_STR_DOWN, 517, [99, 2, 80], "STR-80%"),
        (WB.ST_SPD_DOWN, 525, [99, 2, 20], "SPD-20%"),
    ]
    for o in _alive_player_orders(conn):
        picks = _rd.sample(choices, 4)
        got = []
        for sid, case, params, label in picks:
            if _wb_apply_status(conn, o, sid, case, 99, params,
                                src=st.get("boss_order"), label=label,
                                force=True):
                got.append(label)
        st.setdefault("doom", {})[str(o)] = 7
        # 7 层倒计时：status 2469 = icon 1087（炸弹倒计时），case706
        # 参数 [7,0,0] → 客户端按 TickCounterCap=7 显示 7→0，无属性副作用。
        _wb_apply_status(conn, o, 2469, 706, 7, [7, 0, 0, 0, 0, 0],
                         src=st.get("boss_order"),
                         label="厄运7层（倒计时图标）", force=True)
        _status_log(conn, "> [世界BOSS] 金曜 doom：Order %s 随机4种 %s，7层"
                    % (o, " / ".join(got)))


def _wb_check_phase(conn):
    st = _wb_state(conn)
    if not st:
        return False
    if st.get("phase_pending"):
        return _wb_apply_phase(conn, st)
    if int(st.get("phase") or 1) >= 2:
        return False
    cur, mx = _wb_boss_hp(conn)
    if mx <= 0 or cur <= 0 or cur > mx * 0.20:
        return False
    st["phase_pending"] = True
    return _wb_apply_phase(conn, st)


def _wb_on_hit(conn, order, target, status_map, resist_orders):
    """普攻/战技命中后的 docx 被动（25% 异常/即死）。"""
    st = _wb_state(conn)
    p = _wb_profile(conn)
    if not st or not p or not _wb_is_boss(conn, order):
        return
    effects = WB.on_hit_effects(p)
    if not effects:
        return
    import random as _rd
    for eff in effects:
        if _rd.random() * 100.0 >= float(eff.get("chance") or 0):
            continue
        sids = list(eff.get("statuses") or [])
        if not sids:
            continue
        sid = int(_rd.choice(sids))
        if sid == WB.ST_INSTAKILL:
            # 金曜：即死（抗性/一撃死无效照常）
            if _fx_role(conn, target).get("instant_death_immune") \
                    or _status_resisted(conn, target, sid, 1056):
                resist_orders.add(int(target))
                continue
            rh = conn.state.get("role_hp") or []
            if 0 <= int(target) < len(rh):
                rh[int(target)] = 0
                _push_attr(conn, int(target), 1, 0)
                _status_log(conn, "> [世界BOSS] 金曜被动即死：Order %s"
                            % int(target))
                try:
                    _after_player_damage(conn)
                except Exception:
                    pass
            continue
        case = _status_case_of(sid)
        params = [int(eff.get("turns") or 3), 0, 0, 0, 0, 0]
        _wb_apply_status(conn, target, sid, case,
                         eff.get("turns") or 3, params,
                         src=order, label=eff.get("label") or "",
                         status_map=status_map,
                         resist_orders=resist_orders)


_ROLE_CLASS = None


def _wb_role_class(conn, order):
    """客户端 role._class：1=防御型（docx「防御型角色」口径）。"""
    global _ROLE_CLASS
    if _ROLE_CLASS is None:
        try:
            import json as _jc
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "role_class.json"), encoding="utf-8") as f:
                _ROLE_CLASS = _jc.load(f)
        except (OSError, ValueError):
            _ROLE_CLASS = {}
    try:
        rid = order_role(conn, int(order))
        return int(_ROLE_CLASS.get(str(int(rid))) or 0)
    except Exception:
        return 0


def _wb_is_defensive(conn, order):
    return _wb_role_class(conn, order) == 1


def _wb_pick_extra_target(conn, order, orders):
    """docx 的选靶规则：HP<20% 优先；火曜防御型 50% 优先。"""
    st = _wb_state(conn)
    p = _wb_profile(conn)
    if not st or not p or not _wb_is_boss(conn, order):
        return None
    import random as _rd
    rh = conn.state.get("role_hp") or []
    mx = conn.state.get("role_hp_max") or []
    low = []
    for o in orders:
        try:
            if 0 <= int(o) < len(rh) and 0 <= int(o) < len(mx) \
                    and float(mx[int(o)] or 0) > 0 \
                    and float(rh[int(o)] or 0) / float(mx[int(o)]) < 0.20:
                low.append(int(o))
        except (TypeError, ValueError, ZeroDivisionError):
            continue
    if low:
        pick = int(_rd.choice(low))
        _status_log(conn, "> [世界BOSS] 优先攻击 HP<20%% 的我方：Order %s"
                    % pick)
        return pick
    d = p.get("defensive") or {}
    if d.get("target_pct") and _rd.random() * 100.0 < float(d["target_pct"]):
        defs = [int(o) for o in orders if _wb_is_defensive(conn, int(o))]
        if defs:
            pick = int(_rd.choice(defs))
            _status_log(conn, "> [世界BOSS] 火曜优先防御型目标：Order %s"
                        % pick)
            return pick
    return None


def _wb_forced_art_targets(conn, order, skill_id):
    """阶段/被动强制アーツ（跳过咏唱直接发动）的目标解析。

    docx 的「HP≤20% 立刻发动」技能大多是全图/范围（skill_targets.area=0
    或半径），和客户端 101 原本会带回来的 attackees 等价；用服务器的目标侧
    + area 解析再现。单体技则取 docx 的优先目标（HP<20% / 防御型）或随机。
    """
    try:
        ti = _skill_target_info(int(skill_id))
        side = _target_side(ti["select"], ti["smaps"], ti["cast"])
        if side in ("self", "ally"):
            return [int(order)]
        low = _wb_pick_extra_target(conn, order, _monday_alive_players(conn))
        first = int(low) if low is not None else _pick_player_target(conn)
        pt = _order_pos(conn, first)
        tg = _resolve_targets_on_side(conn, "ally", int(skill_id), pt, [],
                                      anchor=None, caster=None)
        return tg or [first]
    except Exception:
        try:
            return [_pick_player_target(conn)]
        except Exception:
            return []


def _wb_damage_block(conn, caster, target, skill_id, magic):
    """返回 True = 本次伤害归 0（世界BOSS 的免疫/闪避/模式限制）。"""
    st = _wb_state(conn)
    p = _wb_profile(conn)
    # 每次判定前清掉上一次的"闪避 MISS"标记（player_damage 逐目标调用）。
    try:
        conn.state.pop("_wb_evade_orders", None)
    except Exception:
        pass
    if not st or not p or not _wb_is_boss(conn, target):
        return False
    stype = _skill_type_of(skill_id)      # 1普攻/2战技/3アーツ
    # 土曜：魔法免疫（含魔法战技/导力魔法）
    if p.get("magic_immune") and magic:
        _status_log(conn, "> [世界BOSS] 土曜 魔法免疫 → 伤害归 0")
        return True
    # 日曜：A=只受战技伤害 / B=只受导力魔法伤害；普攻两种模式都 0
    if p.get("mode_cycle"):
        mode = st.get("mode") or "A"
        allowed = (stype == 2) if mode == "A" else (stype == 3)
        if not allowed:
            _status_log(conn, "> [世界BOSS] 日曜模式%s：只受%s伤害 → 归 0"
                        % (mode, "战技" if mode == "A" else "导力魔法"))
            return True
        if p.get("physical_immune") and not magic and stype != 2:
            _status_log(conn, "> [世界BOSS] 日曜 物理免疫 → 归 0")
            return True
    # 木曜：物理 80% 闪避（A 层）；导力魔法命中 → A 层 -1
    if p.get("layer_cycle"):
        if not magic and stype in (1, 2) \
                and st.get("evade_phase") == "A" \
                and int(st.get("evade_layers") or 0) > 0:
            import random as _rd
            if _rd.random() * 100.0 < float(p.get("evade_physical") or 0):
                # 2026-10-28 用户第 2 条：闪避要能看到（客户端 MISS 飘字）。
                # player_damage 只拿到 0 伤害，无法区分"闪避"和"免疫" →
                # 记一个标记，攻击循环把该目标加进 miss_targets。
                try:
                    conn.state.setdefault(
                        "_wb_evade_orders", set()).add(int(target))
                except Exception:
                    pass
                _status_log(conn, "> [世界BOSS] 木曜 物理闪避（A层 %s）"
                            % st.get("evade_layers"))
                return True
        elif magic and st.get("evade_phase") == "A" \
                and int(st.get("evade_layers") or 0) > 0:
            st["evade_layers"] = int(st["evade_layers"]) - 1
            _wb_wood_icon(conn, target, "A", st["evade_layers"])
            _status_log(conn, "> [世界BOSS] 木曜 导力魔法命中：A层 -1（剩 %s）"
                        % st["evade_layers"])
            if st["evade_layers"] <= 0:
                st["evade_phase"] = "B"
                st["evade_layers"] = 3
                _wb_wood_icon(conn, target, "B", 3)
                _wb_apply_status(conn, target, 207, 707, 3, [3, 1, 50],
                                 src=target, label="木曜B层 被击+50%",
                                 force=True)
                _status_log(conn, "> [世界BOSS] 木曜 切换 B层（3层，被击+50%）")
    # 月曜：アダマスガード 物理 5 次
    if int(st.get("guard_hits") or 0) > 0 and not magic and stype in (1, 2):
        st["guard_hits"] = int(st["guard_hits"]) - 1
        _status_log(conn, "> [世界BOSS] 月曜 アダマスガード：物理伤害无效"
                          "（剩 %s 次）" % st["guard_hits"])
        return True
    return False


def _wb_modify_boss_hit_damage(conn, order, target, skill_id, damage,
                               is_craft=False, magic=False, is_art=False):
    """世界BOSS 打中玩家后的 docx 修正：火曜防御型减半/自DEBUFF、
    土曜固定15%最大HP、金曜吸血50%。"""
    st = _wb_state(conn)
    p = _wb_profile(conn)
    if not st or not p or not _wb_is_boss(conn, order):
        return damage
    target = int(target)
    # 火曜：フォルテ/ラ・フォルテ 叠层 → 自身伤害 +10%/层（上限 50%）
    _fstack = int(st.get("forte_stack") or 0)
    if _fstack > 0:
        damage = max(1, int(round(float(damage)
                                  * (1.0 + 0.10 * _fstack))))
        _status_log(conn, "> [世界BOSS] 火曜 伤害+%s%%（叠层 %s）→ %s"
                    % (10 * _fstack, _fstack, damage))
    # 金曜：战技/普攻吸血 50%（跳字由调用方补 HP 更新；アーツ不适用）
    if p.get("lifesteal") and not is_art and (
            is_craft or _skill_type_of(skill_id) == 1):
        heal = max(0, int(round(float(damage)
                                * float(p["lifesteal"]) / 100.0)))
        if heal > 0:
            _wb_heal_boss(conn, heal, "金曜 吸血")
    # 土曜：普攻/战技固定 15% 目标最大 HP（不受 DEF 影响；アーツ不适用）
    if p.get("fixed_pct") and not is_art and (
            is_craft or _skill_type_of(skill_id) == 1):
        try:
            mxp = conn.state.get("role_hp_max") or []
            mxv = float(mxp[target]) if 0 <= target < len(mxp) else 0.0
            if mxv > 0:
                damage = max(1, int(round(
                    mxv * float(p["fixed_pct"]) / 100.0)))
                _status_log(conn, "> [世界BOSS] 土曜 固定 %s%% 最大HP → %s"
                            % (p["fixed_pct"], damage))
        except Exception:
            pass
    # 火曜：防御型目标伤害减半 + 自身被击伤害 +50% 3回合
    d = p.get("defensive") or {}
    if d.get("half_damage") and _wb_is_defensive(conn, target):
        damage = max(1, int(damage) // 2)
        _status_log(conn, "> [世界BOSS] 火曜 防御型目标 → 伤害减半（%s）"
                    % damage)
        if d.get("self_debuff"):
            _wb_apply_status(conn, order, WB.ST_TAKE_MORE, 707, 3,
                             [3, 1, 50], src=target,
                             label="火曜 攻击防御型后自DEBUFF 被击+50%",
                             force=True)
    # 火曜：玩家フォルテ/ラフォルテ 的“BOSS伤害+10%”在玩家 buff 路径处理
    return damage


def _wb_queue_heal_float(conn, order, delta):
    """BOSS 自身回血的跳字（正值）：借 regen_float_q，在动作收尾 225 播放。"""
    try:
        if int(delta) > 0:
            conn.state.setdefault("regen_float_q", []).append(
                (int(order), int(delta)))
    except Exception:
        pass


def _wb_heal_boss(conn, heal, label=""):
    """给世界BOSS回血（截 hp_max）+ 推血条 + 排队跳字。返回实际回复量。"""
    st = _wb_state(conn)
    if not st or int(heal or 0) <= 0:
        return 0
    try:
        boss = int(st.get("boss_order", -1))
        hps = _mob_hp_ledger(conn)
        idx = boss - enemy_first_order(conn)
        mx = float(st.get("hp_max") or 0)
        if not (0 <= idx < len(hps)):
            return 0
        old = int(hps[idx])
        new = min(int(mx), old + int(heal)) if mx > 0 else old + int(heal)
        if new <= old:
            return 0
        hps[idx] = new
        _push_attr(conn, boss, 1, int(new))
        _wb_queue_heal_float(conn, boss, new - old)
        _status_log(conn, "> [世界BOSS] %s +%s（→%s）"
                    % (label or "回复", new - old, int(new)))
        return new - old
    except Exception:
        return 0


def _wb_heal_steal(conn, amount, healer_order=0):
    """水曜：我方用导力魔法回复 HP 时，50% 概率按回复量的 50% 回复自身。"""
    st = _wb_state(conn)
    p = _wb_profile(conn)
    if not st or not p or not p.get("heal_steal"):
        return
    import random as _rd
    if _rd.random() * 100.0 >= 50.0:
        return
    heal = max(0, int(round(float(amount)
                            * float(p["heal_steal"]) / 100.0)))
    if heal > 0:
        _wb_heal_boss(conn, heal, "水曜 回复吸收")


# 土曜 ダークマター 触发用的状态分类（docx：异常 / 能力低下 分开计数）
_WB_ABNORMAL_CASES = frozenset((
    1046, 1041, 1047, 1048, 1024, 1025, 1043, 1045, 1040, 1042,
    1088, 1089,
))
_WB_STATDOWN_CASES = frozenset((
    517, 519, 521, 523, 525, 527, 529, 531, 533, 535, 537, 539, 541,
))


# 火曜「フォルテ叠层」的 DMG 图标（design sprite 901/902：
# ui_icon_state_dmg_buff / dmg_buffmax）。status 2366 = icon 901、
# case 1068；2144 = icon 902（叠满 5 层/50%）。客户端只按 status 的
# icon 画图；数值仍由 _wb_modify_boss_hit_damage 的 10%/层计算。
_WB_FIRE_DMG_STATUS = 2366
_WB_FIRE_DMG_MAX_STATUS = 2144
_WB_FIRE_DMG_PARAMS = [0, 0, 0, 0, 0, 0]


def _wb_fire_icon(conn, order, stack):
    """火曜：按当前叠层挂/换/撤 DMG 图标（0=撤，1-4=普通，5=MAX）。"""
    try:
        order = int(order)
        stack = int(stack)
        uid = _enemy_uid(conn, order)
        pstat = conn.state.setdefault("pstatus", {})
        seq = pstat.setdefault(str(order), [])
        for sid in (_WB_FIRE_DMG_STATUS, _WB_FIRE_DMG_MAX_STATUS):
            seq[:] = [it for it in seq if int(it.get("id") or 0) != int(sid)]
            if uid:
                _status_remove(conn, uid, int(sid))
        if stack <= 0:
            return
        sid = _WB_FIRE_DMG_MAX_STATUS if stack >= 5 else _WB_FIRE_DMG_STATUS
        seq.append({"id": int(sid), "case": 1068, "left": 99,
                    "params": list(_WB_FIRE_DMG_PARAMS), "src": 0,
                    "no_tick": True, "fresh": True})
        if uid:
            _status_append(conn, uid, int(sid), list(_WB_FIRE_DMG_PARAMS))
        _status_log(conn, "> [世界BOSS] 火曜 DMG 图标 → status %s（叠层 %s）"
                    % (sid, stack))
    except Exception:
        pass


def _wb_on_boss_status(conn, order, add_id, case):
    """BOSS 身上新挂状态时的 docx 反应。

    * 火曜：我方任何形式附加 STR/ATS 降低 → BOSS 伤害 +10% 叠层归零。
    * 土曜：异常状态 ≥2 种 或 能力低下 ≥2 种 → 立即 ダークマター
      （50% 最大HP；无视自身异常/AT，排到下一次行动强制释放）。
    """
    st = _wb_state(conn)
    p = _wb_profile(conn)
    if not st or not p or not _wb_is_boss(conn, order):
        return
    try:
        aid, ca = int(add_id or 0), int(case or 0)
    except (TypeError, ValueError):
        return
    d = p.get("defensive") or {}
    if d.get("forte_stack") and WB.is_str_or_ats_down(aid, ca):
        if int(st.get("forte_stack") or 0) > 0:
            st["forte_stack"] = 0
            _wb_fire_icon(conn, order, 0)
            _status_log(conn, "> [世界BOSS] 火曜 STR/ATS 降低 → "
                              "伤害提升叠层重置为 0%（DMG 图标已撤）")
    sid = p.get("darkmatter_skill")
    if not sid or st.get("darkmatter_queued"):
        return
    seq = ((conn.state.get("pstatus") or {}).get(str(int(order))) or [])
    abn, down = set(), set()
    for it in seq:
        if it.get("icon_only"):
            continue          # ダークマター 图标载体本身不算异常状态
        c = int(it.get("case") or 0)
        if c in _WB_ABNORMAL_CASES:
            abn.add(int(it.get("id") or 0))
        elif c in _WB_STATDOWN_CASES:
            down.add(int(it.get("id") or 0))
    if len(abn) >= 2 or len(down) >= 2:
        st["darkmatter_queued"] = True
        st["reactive_queue"] = [{
            "kind": "art", "skill": int(sid), "label": "ダークマター",
            "fixed_pct": float(p.get("darkmatter_pct") or 50),
        }]
        _status_log(conn, "> [世界BOSS] 土曜 异常%d种/能力低下%d种 → "
                          "ダークマター 待发（50%% 最大HP）"
                    % (len(abn), len(down)))


def _wb_on_player_buff_skill(conn, caster, skill_id):
    """火曜：我方成功释放 フォルテ/ラ・フォルテ → BOSS 伤害 +10%（可叠 5 层）。"""
    st = _wb_state(conn)
    p = _wb_profile(conn)
    if not st or not p:
        return
    d = p.get("defensive") or {}
    if not d.get("forte_stack") or _is_enemy(conn, int(caster)):
        return
    nm = _battle_skill_name(skill_id) or ""
    if "フォルテ" not in nm:
        return
    cur = int(st.get("forte_stack") or 0)
    if cur >= 5:
        _status_log(conn, "> [世界BOSS] 火曜 フォルテ叠层已满（50%%）")
        _wb_fire_icon(conn, st.get("boss_order", -1), 5)
        return
    st["forte_stack"] = cur + 1
    _wb_fire_icon(conn, st.get("boss_order", -1), st["forte_stack"])
    _status_log(conn, "> [世界BOSS] 火曜 我方「%s」→ BOSS 伤害 +10%%"
                      "（%s/5 = +%s%%）"
                % (nm, st["forte_stack"], 10 * st["forte_stack"]))


def _wb_try_revive(conn, hps, hp_after, role_upd=None):
    """水曜：首次被击倒时以 15% 最大 HP 复活（全场一次）。"""
    st = _wb_state(conn)
    p = _wb_profile(conn)
    if not st or not p or not p.get("revive_once") or st.get("revive_used"):
        return False
    try:
        boss = int(st.get("boss_order", -1))
        idx = boss - enemy_first_order(conn)
        if not (0 <= idx < len(hps)) or int(hps[idx]) > 0:
            return False
        mx = float(st.get("hp_max") or 0)
        if mx <= 0:
            return False
        new = max(1, int(round(mx * float(p["revive_once"]) / 100.0)))
        st["revive_used"] = True
        hps[idx] = float(new)
        hp_after[boss] = new
        if role_upd is not None:
            role_upd.setdefault(boss, {})["hp"] = new
        _push_attr(conn, boss, 1, new)
        # docx：复活后图标消失
        _wb_remove_status_from_order(conn, boss, _WB_WED_REVIVE_ICON,
                                     "水曜 复活消耗")
        _status_log(conn, "> [世界BOSS] 水曜 复活：HP %s%%（%s），本场仅一次"
                    % (p["revive_once"], new))
        try:
            BLOG.status(conn, "水曜日世界BOSS 复活（最大HP的%s%%）"
                        % p["revive_once"])
        except Exception:
            pass
        return True
    except Exception:
        return False


def _wb_after_boss_action(conn, order):
    """BOSS 行动结束：水曜回复/木曜层数/土曜清异常/日曜模式层数。"""
    st = _wb_state(conn)
    p = _wb_profile(conn)
    if not st or not p or not _wb_is_boss(conn, order):
        return
    # 水曜：每回合结束回复最大 HP 2%；毒/炎伤时停止且图标消失
    if p.get("heal_per_turn"):
        has_dot = (_status_entry(conn, order, 1046)
                   or _status_entry(conn, order, 1047))
        if has_dot:
            # docx：有毒/炎伤时该被动及图标消失；异常结束后重新加载。
            _wb_remove_status_from_order(conn, order, _WB_ICON_WED_HEAL,
                                         "水曜 毒/炎伤 → 回复图标")
        else:
            _wb_icon_apply(conn, order, _WB_ICON_WED_HEAL,
                           [0, 0, 0, 0, 0, 0], "水曜 回合回复")
            cur, mx = _wb_boss_hp(conn)
            heal = max(1, int(round(mx * float(p["heal_per_turn"]) / 100.0)))
            if cur > 0 and mx > 0 and cur < mx:
                _wb_heal_boss(conn, heal, "水曜 回合回复")
    # 木曜：B 层（3）每行动 -1；A 层被魔法打掉，这里不处理
    if p.get("layer_cycle") and st.get("evade_phase") == "B":
        st["evade_layers"] = max(0, int(st.get("evade_layers") or 0) - 1)
        _wb_wood_icon(conn, order, "B", st["evade_layers"])
        _status_log(conn, "> [世界BOSS] 木曜 B层 -1（剩 %s）"
                    % st["evade_layers"])
        if st["evade_layers"] <= 0:
            st["evade_phase"] = "A"
            st["evade_layers"] = 2
            uid = _enemy_uid(conn, order)
            if uid:
                _status_remove(conn, uid, 207)
            _wb_wood_icon(conn, order, "A", 2)
            _status_log(conn, "> [世界BOSS] 木曜 回到 A层（2层闪避）")
    # 土曜：行动结束清除自身所有异常/能力低下
    if p.get("clear_debuffs_end"):
        seq = (conn.state.get("pstatus") or {}).get(str(int(order))) or []
        # icon_only 的图标载体（ダークマター jail 5069 = case1024）不参与
        # 清异常，否则每回合都被当"封技"清掉 → 图标闪烁/消失。
        drop = [it for it in seq
                if not it.get("icon_only")
                and int(it.get("case") or 0) in (
                    1046, 1047, 1048, 1024, 1025, 1043, 1045, 1040,
                    1041, 1042,
                    517, 519, 521, 523, 525, 527, 529, 531, 533, 535,
                    537, 539, 541)]
        if drop:
            seq[:] = [it for it in seq if it not in drop]
            for it in drop:
                uid = _enemy_uid(conn, order)
                if uid:
                    _status_remove(conn, uid, int(it.get("id") or 0))
            _status_log(conn, "> [世界BOSS] 土曜 行动结束清除自身异常 %s 条"
                        % len(drop))
        # 清完状态后，ダークマター 的触发锁随之复位
        st["darkmatter_queued"] = False
    # 日曜：A/B 各 5 层，每行动 -1；到 0 切换
    if p.get("mode_cycle"):
        st["mode_layers"] = max(0, int(st.get("mode_layers") or 0) - 1)
        if st["mode_layers"] <= 0:
            st["mode"] = "B" if st.get("mode") == "A" else "A"
            st["mode_layers"] = 5
            _status_log(conn, "> [世界BOSS] 日曜 切换模式 → %s（5层）"
                        % st["mode"])
        else:
            _status_log(conn, "> [世界BOSS] 日曜 模式%s 层数 -1（剩 %s）"
                        % (st.get("mode"), st["mode_layers"]))
        _wb_sun_mode_icon(conn, order, st.get("mode") or "A",
                          int(st["mode_layers"]))


def _wb_after_player_action(conn, order):
    """玩家行动结束：金曜 7 层倒计时；火曜回复/换人重挂等。"""
    st = _wb_state(conn)
    p = _wb_profile(conn)
    if not st or not p:
        return
    if p.get("doom"):
        d = st.setdefault("doom", {})
        left = int(d.get(str(int(order)), 0) or 0)
        if left > 0:
            left -= 1
            d[str(int(order))] = left
            seq = (conn.state.get("pstatus") or {}).get(str(int(order))) or []
            has_bad = False
            for it in seq:
                if int(it.get("case") or 0) in (
                        517, 519, 521, 523, 525, 527, 529):
                    has_bad = True
                    break
            _status_log(conn, "> [世界BOSS] 金曜 doom：Order %s 层数 → %s%s"
                        % (order, left, "（有属性低下）" if has_bad else ""))
            if left <= 0 and has_bad:
                rh = conn.state.get("role_hp") or []
                if 0 <= int(order) < len(rh):
                    rh[int(order)] = 0
                    _push_attr(conn, int(order), 1, 0)
                    # docx：该 KO「无视复活 / 护盾」→ 本场禁止复活；
                    # 护盾状态与具名护盾账本一并清除（HP 直接归零本身
                    # 已绕过所有伤害减免，这里只清理残留图标/次数）。
                    conn.state.setdefault("wb_no_revive", {})[
                        str(int(order))] = True
                    _wb_strip_shields(conn, int(order))
                    _status_log(conn, "> [世界BOSS] 金曜 doom 归零："
                                      "Order %s 战斗不能（无视复活/护盾）"
                                % order)
                    try:
                        _after_player_damage(conn)
                    except Exception:
                        pass


def _wb_instant_death_cap(conn, target, damage):
    """月曜：即死只把 HP 削减到 20%（docx）。返回修正后的伤害。"""
    st = _wb_state(conn)
    p = _wb_profile(conn)
    if not st or not p or not _wb_is_boss(conn, target):
        return damage
    if p.get("instant_cap_pct"):
        cur, mx = _wb_boss_hp(conn)
        if mx > 0:
            cap = mx * float(p["instant_cap_pct"]) / 100.0
            # 即死最多只能把 HP 削减到 20%；已在 20% 以下时不再掉血
            return max(0, int(cur - cap)) if cur > cap else 0
    return damage


def on_action_request(conn, ai_mode=None):
    """客户端 111 RequestAction —— 轮到队首那个单位了，问服务器它干什么。

    SituationJudgeState 判定队首归属后进 AIState（开了自动战斗的话我方单位也走这里），
    AIState.OnEnter -> RPCAI.OnSendRPC -> RequestAction() -> 111。

    服务器按自己的 ATB 队列取出该出手的单位，用 push_action 把动作推过去。

    * 敌方：服务器替它出手（③⁶³ 起**随机**选存活我方当目标；真实伤害
      4%/5%/アーツ 6%）。
    * 我方：**只有自动战斗（BattleAiMode）开着的时候才会走到这里** ——
      手动模式下玩家单位的回合由玩家在 UI 上出招，客户端发 101
      （见 on_player_attack），根本不会发 111。
      万一 111 还是来了（AI 没关干净），这里兜底替它一击清场，
      免得整场战斗卡死在等玩家操作上。
    """
    # 2026-10-17 公会低減系（563xx）：每次单位动作前判定一次（前 3 回合 2%）。
    guild_proc_tick(conn)
    order = _atb_order(conn)[0]
    conn.state["_pick_target_order"] = int(order)

    # 2026-10-31 网页反馈 #6（大乱斗被击败后无法自动退出）：场上先发
    # 全灭、玩家又把换人全部拒绝后，客户端仍会进入下一回合。此时不能再
    # 让敌人对着尸体出手（在线日志 20:28:20 起 Order 9 反复命中已倒下的
    # Order 0，-0 HP）。先推 202(false) 判负，再回一个 207 待機 + 226：
    # 客户端在 TurnEndState 看到 IsBattleFinish 才会真正进 GameLoseState。
    if conn.state.get("in_battle") and _all_players_dead(conn):
        _at_bonus_begin(conn, order)
        _declare_battle_lost(conn)
        conn.push(R.C_BATTLE, uint32=[[C2_WAIT], []], sint32=[[]],
                  strings=[[]])
        _push_end_turn(conn, order)
        return True

    # 2026-10-22（用户实报"敌人中了气绝还能继续行动"）：异常状态必须先拦
    # 行动。之前只在客户端侧判断（111 的 AiMode=0），但敌方 AI 是服务器
    # 直接推的，完全没看 pstatus → 中了气绝/石化/睡眠/冻结照样出手。
    # 处理：AT 奖励照常结算（回合开始），然后 207 待機 + 226（_push_end_turn
    # 会推进 ATB 并把该状态的剩余回合 -1）。
    _block = _action_block_status(conn, order)
    if _block:
        _bcase, _bname, _bsid = _block
        _at_bonus_begin(conn, order)
        _pend = _spelling_del(conn, order)
        try:
            import game_server as _GB
            _GB.log("> [战斗] Order %s 因 %s（status %s / case %s）无法行动 → 待機"
                    % (order, _bname, _bsid, _bcase))
            BLOG.action(
                conn, "%s（Order%d）中了「%s」（status %s）→ 本回合无法行动，待機"
                % (_battle_name(conn, order), int(order), _bname, _bsid))
            if _pend:
                BLOG.status(conn, "%s 的咏唱因「%s」中断（skill %s）"
                            % (_battle_name(conn, order), _bname,
                               _pend.get("skill")))
        except Exception:
            pass
        conn.push(R.C_BATTLE, uint32=[[C2_WAIT], []], sint32=[[]],
                  strings=[[]])
        _push_end_turn(conn, order)
        return True

    # 混乱（1042）：服务器替它执行「普攻队友 / 普攻敌人 / 随机移动」之一。
    # 必须放在"未发动咏唱"之前，否则中了混乱的咏唱单位会照常把魔法放完。
    if _status_has_case(conn, order, 1042):
        _at_bonus_begin(conn, order)
        return _confused_act(conn, order)

    # ③⁶¹：队首有"未发动的咏唱"——正常是客户端 ArtSituation→ArtCastState 自动
    # 发 101 的场面（见 on_player_attack 的 is_art_fire）；万一 111 先到（时序
    # 竞争/防御），这里替它发动（构造 fake 101 走同一条判定）。
    pend = _spelling_get(conn, order)
    if pend:
        import json as _jp
        sid = int(pend.get("skill") or 0)
        if _is_enemy(conn, order):
            # ③⁶³：发动时打**吟唱开始选定的那个目标**（账里存着；别又回队首）
            _t = pend.get("target")
            tgt = int(_t) if _t is not None else _pick_player_target(conn)
            pt = pend.get("point") or _order_pos(conn, tgt)
        else:
            eo = enemy_orders(conn)
            tgt = eo[0] if eo else 0
            pt = pend.get("point") or enemy_slot0()
        fake = [_jp.dumps([order + 1]), _jp.dumps([tgt + 1]),
                _jp.dumps(sid), _jp.dumps({"x": pt[0], "y": pt[1]})]
        return on_player_attack(conn, fake, is_spell=True)

    # AT 奖励：这个单位的回合开始（アーツ"发动"不算新回合，上面已 return）
    _at_bonus_begin(conn, order)

    if _is_enemy(conn, order):
        idx = order - enemy_first_order(conn)
        # ⚠️ 敌人攻击的技能要按**这只怪的 role** 取（floor_mobs.json 的 atk，
        # 即 role._commonAtk）。用错系的技能（比如给 oc000 的怪发 nm001 的
        # 9001）客户端会报 "Skill:( nm001_atk ) dosen't preload !" 然后
        # 演出卡死 —— 移动后第一个敌方回合就卡那里。
        mobs = _battle_mobs(conn)
        atks = mobs.get("atk_list") or [mobs.get("atk") or MOB_ATK_SKILL]
        skill = atks[idx % len(atks)] or MOB_ATK_SKILL
        # ---- ③⁶¹ 敌方 AI：アーツ（概率）> 战技（有 CP 才用）> 普攻 ----
        # 技能表 = mob_skills.json（role 的 _skill1..6/_addSkills 槽位）。
        # 取舍概率为拍板值（ENEMY_ART_CHANCE / ENEMY_CRAFT_CHANCE，可调）。
        import random as _rd
        try:
            _role = int(mobs["roles"][idx])
        except Exception:
            _role = 0
        _info = mob_skill_info(_role)
        _special_boss = _monday_is_boss(conn, order)
        _special_action = None
        _craft = 0
        _cp_before = _cp_get(conn, order)
        # ③⁶³：测试战斗 spec 可覆盖アーツ概率（enemy_art_rate，缺省 = 0.35）；
        # 目标 = 随机存活我方（旧实现恒打队首，用户报"敌人基本只打队首"）
        _rate = mobs.get("enemy_art_rate")
        _rate = float(_rate) if _rate is not None else ENEMY_ART_CHANCE
        # 封技（case 1024）：「攻撃とクラフト、Sクラフトが使用不能」
        # （text 75543 实锤）——普攻也不能用；只剩アーツ可以放。
        # ③⁸⁵ Command：サマーバケーション/ヒートアップ 只封クラフト/アーツ，
        # 普攻仍可用；因此 block_craft 与 封技（全禁）分开判断。
        _ban_all = _status_has_case(conn, order, 1024)
        _block_craft = _ban_all or _named_flag(conn, order, "block_craft")
        _block_arts = (_status_has_case(conn, order, 1025)
                       or _named_flag(conn, order, "block_arts"))
        _arts_ok = bool(_info["arts"]) and not _block_arts
        _forced = None
        if _special_boss:
            _wb_check_phase(conn)
            _st_m = _wb_state(conn) or {}
            _prof = _wb_profile(conn) or {}
            _special_arts = list(_prof.get("arts") or [])
            _special_crafts = list(_prof.get("crafts") or [])
            _info = {"crafts": _special_crafts, "arts": _special_arts}
            _arts_ok = bool(_special_arts) and not _block_arts
            _crafts_ok = bool(_special_crafts) and not _block_craft
            _special_action = _monday_boss_choose_action(
                conn, order, _ban_all, _block_arts, _block_craft,
                _arts_ok, _crafts_ok)
            # 反应排队（土曜 ダークマター）> 阶段排队 优先
            _q = _st_m.get("reactive_queue") or []
            if _q:
                _forced = _q.pop(0)
                _special_action = "art"
            if not _forced:
                _q = _st_m.get("phase_queue") or []
                if _q:
                    _forced = _q.pop(0)
                    _special_action = "art"
            if _forced:
                # docx：阶段/被动强制技能「无视自身异常状态」——封魔/封技
                # 也不能阻止（仅本条强制动作放行）。
                _arts_ok = True
                _block_arts = False
            if _special_action in ("wait", "move"):
                return _monday_boss_wait_or_move(conn, order, _special_action)
            _rate = 1.0 if _special_action == "art" else 0.0
            try:
                _alive_m = len(_monday_alive_players(conn))
                _init_m = int(_st_m.get("initial_alive") or _alive_m)
                _cur_m, _mx_m = _wb_boss_hp(conn)
                BLOG.action(
                    conn, "%s（Order%d）%s 第%d阶段：行动=%s"
                          "（存活 %d/%d，HP %.0f%%）"
                          % (_battle_name(conn, order), int(order),
                             _st_m.get("name") or "世界BOSS",
                             int(_st_m.get("phase") or 1),
                             {"art": "アーツ", "craft": "战技",
                              "normal": "普攻", "wait": "待機",
                              "move": "移动"}.get(_special_action,
                                                  _special_action),
                             _alive_m, _init_m,
                             100.0 * _cur_m / max(1.0, _mx_m)))
            except Exception:
                pass
        if _arts_ok and ((_ban_all and not _block_arts)
                         or _rd.random() < _rate):
            _sid = (int(_forced.get("skill"))
                    if _forced and _forced.get("skill")
                    else int(_rd.choice(_info["arts"])))
            if _forced:
                _status_log(conn, "> [世界BOSS] 强制技能：%s（%s）"
                            % (_forced.get("label") or "",
                               _sid))
                if _forced.get("fixed_pct"):
                    conn.state.setdefault("_wb_fixed_pct", {})[
                        str(int(order))] = float(_forced["fixed_pct"])
            _self_arts = (_prof.get("self_arts") or {}) if _special_boss else {}
            if _special_boss and _sid in _self_arts:
                # 2026-10-26 修 NameError：函数名是 _monday_boss_self_art_fire
                # （火曜 24611 等 self_arts 也走这里）。旧名 `_wb_self_art_fire`
                # 不存在 → 火曜 GM 测试战 23:30:47 服务器线程抛异常、战斗卡死。
                return _monday_boss_self_art_fire(conn, order, _sid)
            if _special_boss and _forced:
                # ★ 2026-10-28 用户第 5 条：所有世界BOSS 的「HP≤20% 立即
                # 释放魔法」按 docx 应**跳过咏唱直接发动**。以前也是走
                # push_cast_start（205 咏唱 + 10 秒驱动）才由客户端 101 发动。
                # 强制技能（phase_queue / reactive_queue）改为服务器直接
                # 结伤害，走 203+225+226（演出仍然是该技能本体）。
                _tg = _wb_forced_art_targets(conn, order, _sid)
                try:
                    _part = (_order_pos(conn, _tg[0]) if _tg
                             else _order_pos(conn, order))
                except Exception:
                    _part = _enemy_pos(conn, order)
                _status_log(
                    conn, "> [世界BOSS] 强制技能直接发动（跳过咏唱）：%s"
                          "（%s）→ %s"
                    % (_forced.get("label") or "", _sid, _tg))
                return _enemy_art_fire(conn, order, _sid, _tg,
                                       {"x": int(_part[0]),
                                        "y": int(_part[1])})
            if _special_boss and _sid in (121, 123):
                _tgt = int(order)
            else:
                # 2026-10-25：辅助アーツ的目标是敌方自己（不是玩家）。
                _ti_a = _skill_target_info(_sid)
                _side_a = _target_side(_ti_a["select"], _ti_a["smaps"],
                                       _ti_a["cast"])
                if _side_a in ("self", "ally"):
                    _tgt = int(order)
                else:
                    _tgt = _pick_player_target(conn)
            _pt = _order_pos(conn, _tgt)
            _spelling_set(conn, order, _sid, _tgt, _pt)
            _cp_add(conn, order, CP_GAIN_ATTACK)
            # ③⁸⁵ マッドネススマイル：アーツ駆動時間/使用後ディレイ +70%。
            # 本引擎敌アーツ只有「开始咏唱」这一次 ATB 推进，两个 +70% 合并
            # 为同一次延迟（取较大值，不叠加成 +140%）。
            _adelay = float(RA.skill_delay(_sid)[1])
            # 24604 ユグドラシエル在表里是 _subType=2 的クラフト（spellDelay=0），
            # 被世界BOSS当アーツ用 → 驱动时间 0 = 秒放。没有 spellDelay 的
            # 技能退回 _delay（行动后延迟）当驱动时间，至少不是瞬发。
            if _adelay <= 0:
                _adelay = float(RA.skill_delay(_sid)[0]) or 20.0
            try:
                _nb_e = _named_buff_agg(conn, order)
                _apct = max(float(_nb_e.get("art_cast_pct") or 0),
                            float(_nb_e.get("art_delay_pct") or 0))
                if _apct:
                    _adelay = _adelay * (100.0 + _apct) / 100.0
                    _status_log(conn, "> [指挥] Order %s アーツ驱动+%s%%"
                                "（%s → %.1f）"
                                % (order, int(_apct),
                                   int(RA.skill_delay(_sid)[1]), _adelay))
            except Exception:
                pass
            push_cast_start(conn, order, _sid, _tgt, _pt, _adelay)
            try:
                import game_server as _GC
                _GC.log("> [战斗] 敌 Order %s 开始咏唱アーツ %s（%s・延时%s）"
                        % (order, _sid, skill_meta(_sid).get("name") or "",
                           skill_meta(_sid).get("spell_delay")))
                BLOG.action(
                    conn, "%s（Order%d）开始咏唱アーツ「%s」（%s）→ 目标：%s"
                    % (_battle_name(conn, order), int(order),
                       _battle_skill_name(_sid), int(_sid),
                       _battle_name(conn, _tgt)))
            except Exception:
                pass
            return True
        if _ban_all:
            # 封技下普攻/战技/S技都不可用；没有アーツ可放 → 本回合待機
            return _force_status_wait(
                conn, order,
                "中了「封技」（status 104 / case 1024）→ 普攻/战技/S技不可用")
        if _special_boss:
            # 世界BOSS 的 _skill1..3 是预载技能；不走 craft_learning 过滤。
            _afford = list(_info.get("crafts") or [])
        else:
            _afford = [c for c in _enemy_ai_crafts(conn, mobs, _info)
                       if _enemy_craft_cost(c, _cp_before, conn, order)
                       <= _cp_before]
        # ③⁸⁵ サマーバケーション/ヒートアップ：クラフト/アーツ使用不可
        if _block_craft:
            _afford = []
        # ③⁸⁹：测试战斗 spec 可覆盖战技概率（enemy_craft_rate，缺省 0.5）
        _crate = mobs.get("enemy_craft_rate")
        _crate = float(_crate) if _crate is not None else ENEMY_CRAFT_CHANCE
        if _special_boss:
            _crate = 1.0 if _special_action == "craft" else 0.0
        if _afford and _rd.random() < _crate:
            _craft = int(_rd.choice(_afford))
            skill = _craft
        # 近战怪要**走到玩家旁边再打**：
        #   * target_point 以前给的是怪自己的位置 -> 原地朝脚下挥爪，
        #     看起来像"隔着半张地图打人"（用户报的问题）；
        #   * move_to = 玩家相邻格，让演出先把怪挪到玩家身边。
        # ③⁶³：目标从"恒队首"改为**随机存活我方**（用该目标的当前位置）。
        po = _pick_player_target(conn)
        pp = _order_pos(conn, po)
        # 2026-10-24：按技能射程走位（旧实现一律贴到玩家 +1 格，远程技能
        # 和 タイム 的吸引都被"已经贴脸"掩盖）。
        near = _enemy_move_to(conn, order, int(skill or 0), pp)
        # ③⁶⁴：近战怪走过去以后位置变了——记账（アーツ发动要"原地"，用它）
        conn.state.setdefault("enemy_pos", {})[str(order)] = near
        # **真扣血**（之前只飘字不改血——用户报的问题）：
        # 玩家血量账本在 conn.state["role_hp"]（下标 = Order，含我方+敌方）。
        # 2026-10-17：败北流程实装，血量可以到 0（不再钳在 1 HP）。
        # ⚠️ 2026-10-11 修（用户报"被击血量下降但血条还是满的"）：伤害从
        # 固定 7 改成**目标最大血的 4%** —— 7/4756 只有 0.15%，role_update
        # 落地了、血条按比例画出来看着纹丝不动（115 血量记录实锤在降）。
        # 上限取 role_hp_max（[115] 历史最大值），没有就退回当前血。
        role_upd = {}
        rh = conn.state.get("role_hp") or []
        damage = PLAYER_HURT_DAMAGE
        crit_orders = set()
        guard_orders = set()
        weak_orders = set()
        resist_orders = set()
        _procd = False
        _emiss = False
        _death_fx = False
        _miss_orders = set()
        if len(rh) > po:
            # ③⁸⁸（用户第 1/5 条）：敌方伤害也走属性公式——
            #   敌 STR/ATS（spec 或客户端怪物公式）× skill.power/100
            #   × 元素倍率 × 乱数 − 我方最终 DEF/ADF（含装备/回路/状态）。
            damage, _emagic, _eweak, _eresist, _ecrit = \
                _enemy_attack_damage(conn, order, int(skill), po)
            # 2026-10-22 用户第 3 条：敌方攻击也掷命中（MISS 时飘 MISS、
            # 不扣血；后续即死/异常/挨打 CP 都不结算）。
            _ehit_ok, _ehit_pct = roll_hit(conn, order, po, int(skill))
            if not _ehit_ok:
                _emiss = True
                _miss_orders.add(po)
                damage = 0
                # ③⁸⁷ 回避成功触发（旋風/狂気/風の守護/報復反击前的
                # 净化等）。只对实际闪避的我方角色结算。
                try:
                    _passive_on_evade(conn, po, order)
                except Exception:
                    pass
            if _ecrit and not _emiss:
                crit_orders.add(po)
            if _eweak and not _emiss:
                weak_orders.add(po)
            if _eresist and not _emiss:
                resist_orders.add(po)
            # ③⁸⁷：敌方固定伤害模式（fixmode enemy X）只作为 GM 测试覆盖
            _fde = _fixed_damage_mode(conn).get("enemy")
            if _fde is not None:
                damage = max(1, int(_fde))
            # AT 奖励（敌我同享）：Critical ×1.5 / Guard 0 / 即死清零
            _death_fx = False
            if _at_bonus_flag(conn, order, "at_crit_actor"):
                damage = int(round(damage * 1.5))
                crit_orders.add(po)
            # ③⁷⁹f：Guard 挂在**攻击者**（这只怪）身上 → 它的这一手被玩家 guard
            if _at_bonus_flag(conn, order, "at_guard"):
                damage = 0
                crit_orders.discard(po)
                guard_orders.add(po)
                try:
                    _status_log(conn, "> [AT奖励] Guard 生效：Order %s 的攻击"
                                      "被 Order %s guard" % (order, po))
                except Exception:
                    pass
            elif _at_bonus_flag(conn, order, "at_death_actor") \
                    and int(rh[po]) > 0 and not _emiss:
                if _fx_role(conn, po).get("instant_death_immune"):
                    _status_log(conn, "> [状态] Order %s 的「一撃での戦闘不能"
                                      "を無効化」发动：即死被挡下" % po)
                    resist_orders.add(po)       # 客户端 RESIST 飘字
                else:
                    damage = int(rh[po])
                    _death_fx = True
                    _status_log(conn, "> [AT奖励] 敌 Order %s 的即死效果："
                                      "Order %s 被秒杀" % (order, po))
            # ③⁹⁰：敌方技能自带即死（skill_adds case1056）→ 先查异常抗性/
            # 即死无效；抵抗时只显示 RESIST，不秒杀。
            _ik = _skill_instakill_add(skill)
            if _ik and int(rh[po]) > 0 and not _death_fx and not _emiss:
                _ik_id, _ik_case, _ik_p = _ik
                if (_fx_role(conn, po).get("instant_death_immune")
                        or _status_resisted(conn, po, _ik_id, _ik_case)):
                    resist_orders.add(po)
                    _status_log(conn, "> [状态] Order %s 抵抗即死（技能 %s）"
                                % (po, skill))
                else:
                    import random as _rik
                    _ch = _instakill_chance(skill)
                    _status_log(conn, "> [状态] 技能 %s 即死判定：%.0f%%"
                                      "（技能 LV%s）" %
                                (skill, _ch * 100,
                                 int(_skill_chain(skill).get("lv") or 1)))
                    if _rik.random() < _ch:
                        damage = int(rh[po])
                        _death_fx = True
                        _status_log(conn, "> [状态] 技能 %s 的即死发动："
                                          "Order %s 被秒杀" % (skill, po))
            # 世界BOSS 的命中修正（火曜/土曜/金曜）
            if _special_boss and not _emiss and not _death_fx \
                    and not guard_orders:
                damage = _wb_modify_boss_hit_damage(
                    conn, order, po, int(skill), damage,
                    is_craft=bool(_craft), magic=bool(_emagic))
            # ③⁷⁹g：不死蝶系的戦闘不能回避 / 魔法攻撃無効在统一入口结算
            if not _emiss:
                damage, _procd = _apply_player_damage(
                    conn, po, damage, magic=_emagic, reacquire=True)
                rh = conn.state.get("role_hp") or rh
            else:
                damage = 0
                _procd = False
            # ③⁸⁰ 続16：即死真的把人打倒（而非被回避/无效）才挂 141 光效。
            if _death_fx and int(rh[po]) <= 0:
                _status_log(conn, "> [AT奖励] Order %s 挂 status 141（即死 fx5）"
                            % po)
            else:
                _death_fx = False
            role_upd[po] = {"hp": rh[po]}
            # ③⁹²（2026-10-22 用户第 4 条）：戦闘不能回避是「回避」不是
            # 复活。旧实现写 HP=0 + 538 想触发 PlayRecover，但客户端
            # AttackPerformCmd.OnDataUpdate 会把该单位加进 Deaths，
            # DeathPerformCmd 随后照常播死亡动作（dead_disappear=false）
            # → 实机看到"先战斗不能再爬起来"。原版数据 status 12309
            # （case 1058）_fx=0，没有复活演出；正解是 HP 停在 1、不进死亡。
            # 2026-10-17 败北流程：死者滞留 + 全员 0 HP → 先推 202(false)。
            _after_player_damage(conn)
            # ③⁶⁷续6：命中证据（实机核对隐身用）。
            _status_log(conn, "> [战斗] 敌 Order %s %s命中 Order %s（-%s HP → %s）"
                        % (order, "战技" if _craft else "近战", po, damage,
                           rh[po]))
            try:
                _eflags = []
                if guard_orders:
                    _eflags.append("Guard（伤害归 0）")
                if crit_orders:
                    _eflags.append("暴击×1.5")
                if weak_orders:
                    _eflags.append("弱点")
                if resist_orders:
                    _eflags.append("抗性")
                BLOG.action(
                    conn, "%s（Order%d）使用 %s「%s」（%s）→ %s"
                    % (_battle_name(conn, order), int(order),
                       "战技" if _craft else "普攻",
                       _battle_skill_name(skill), int(skill),
                       _battle_name(conn, po)))
                BLOG.damage(
                    conn, "%s → %s：造成 %d 伤害（HP → %d）%s"
                    % (_battle_name(conn, order), _battle_name(conn, po),
                       int(damage), int(rh[po]),
                       ("　[" + " / ".join(_eflags) + "]") if _eflags else ""))
            except Exception:
                pass
        # CP：怪出手 +10、玩家挨打 +5；③⁶¹ 战技改成扣 _costBattle（不 +10）
        if _craft:
            role_upd.setdefault(order, {})["cp"] = _cp_add(
                conn, order, -int(skill_meta(_craft).get("cost") or 0))
        else:
            role_upd.setdefault(order, {})["cp"] = _cp_add(conn, order, CP_GAIN_ATTACK)
        if not _emiss:
            role_upd.setdefault(po, {})["cp"] = _cp_add(
                conn, po, CP_GAIN_HURT, show=False)
        # 敌方技能自带的"造成伤害 → 回复"（1081-1087）：同样挂在**敌方
        # 自己**身上，并按本击实际伤害回 HP/CP。玩家侧走 on_player_attack
        # 的 _adds0；敌方 AI 以前完全不处理 add（只有即死），谢莉的
        # ブラッディクロス・EX 当敌人时也不吸血。
        _self_adds = []
        for _aid, _pm, _rp in (_skill_adds().get(str(int(skill))) or []):
            _aid = _battle_status_id(_aid)
            _case = int(_status_cases().get(str(_aid)) or 0)
            if _case in _SELF_STATUS_CASES:
                _self_adds.append((_aid, _case,
                                   [int(x) for x in (_pm or [])]))
        if _self_adds:
            _pstat_e = conn.state.setdefault("pstatus", {})
            _seq_e = _pstat_e.setdefault(str(int(order)), [])
            _uid_e = _enemy_uid(conn, int(order))
            for _aid, _case, _pm in _self_adds:
                _left = (_pm[0] if _pm and 1 <= _pm[0] <= 99
                         else STATUS_TURNS_DEFAULT)
                if [it for it in _seq_e
                        if int(it.get("id") or 0) == int(_aid)]:
                    _seq_e[:] = [it for it in _seq_e
                                 if int(it.get("id") or 0) != int(_aid)]
                    if _uid_e:
                        _status_remove(conn, _uid_e, int(_aid))
                _seq_e.append({"id": int(_aid), "case": int(_case),
                               "left": int(_left), "params": _pm,
                               "src": int(order), "src_skill": int(skill),
                               "fresh": True})
                if _uid_e:
                    _status_append(conn, _uid_e, _aid, _pm)
                _status_log(conn, "> [状态] 敌方 Order %s 获得自身转换状态 "
                                  "%s（case %s，%s 回合）"
                            % (order, _aid, _case, _left))
            _cm_e = _combat_status_mods(conn, int(order))
            if damage > 0:
                _heal_e = max(
                    0, int(round(damage * float(_cm_e.get("lifesteal") or 0)
                                 / 100.0))
                    + int(round(float(_cm_e.get("heal_point") or 0))))
                # ③⁸⁵ HP回復量-100%（ヘビースノー/プレッシャー/
                # サンシャインクラッド）：敌方吸血/回复也归 0。
                try:
                    _heal_e = int(round(
                        _heal_e * _heal_gain(conn, int(order))))
                except Exception:
                    pass
                if _heal_e > 0:
                    _mh_e = _mob_hp_ledger(conn)
                    _idx_e = int(order) - enemy_first_order(conn)
                    if 0 <= _idx_e < len(_mh_e):
                        _caps_e = _battle_mobs(conn).get("hps") or []
                        _cap_e = (int(float(_caps_e[_idx_e]))
                                  if _idx_e < len(_caps_e) else 0)
                        _new_e = int(_mh_e[_idx_e]) + _heal_e
                        if _cap_e > 0:
                            _new_e = min(_cap_e, _new_e)
                        _old_e = int(_mh_e[_idx_e])
                        if _new_e != _old_e:
                            _mh_e[_idx_e] = _new_e
                            role_upd.setdefault(order, {})["hp"] = _new_e
                            try:
                                BLOG.system(
                                    conn, "%s（Order%d）伤害转换回复 HP +%d"
                                          "（→ %d）"
                                    % (_battle_name(conn, int(order)),
                                       int(order), _new_e - _old_e, _new_e))
                            except Exception:
                                pass
                _cpg_e = max(
                    0, int(round(damage * float(_cm_e.get("cp_convert") or 0)
                                 / 100.0))
                    + int(round(float(_cm_e.get("cp_convert_point") or 0))))
                if _cpg_e > 0:
                    role_upd.setdefault(order, {})["cp"] = _cp_add(
                        conn, int(order), _cpg_e)
        # 敌方 MISS 且我方在普攻射程内 → 我方普攻反击（必中）
        _counter_infos = []
        if _emiss:
            _ci = player_counter_info(conn, po, order)
            if _ci is not None:
                _counter_infos.append(_ci)
        # 2026-10-29 改造词条「反撃の構え / 報復 / 不屈」：
        # 被命中且存活时按概率反击；報復低血必反；不屈触发后立刻反击。
        try:
            if not _emiss and int(rh[po]) > 0:
                _ptb = _eq_trait_bonus(conn, po)
                _gch = float(_ptb.get("guard_counter") or 0)
                _mxp = (conn.state.get("role_hp_max") or [])
                _mxp = int(_mxp[po]) if po < len(_mxp) and _mxp[po] else 0
                if _ptb.get("guard_retaliate") and _mxp > 0 \
                        and int(rh[po]) / float(_mxp) < 0.5:
                    _gch = 100.0
                if int(conn.state.get("eq_indomitable_force_counter", -1)) \
                        == int(po):
                    _gch = 100.0
                    conn.state.pop("eq_indomitable_force_counter", None)
                if _gch > 0 and _rd.random() * 100.0 < _gch:
                    _ci = player_counter_info(conn, po, order)
                    if _ci is not None:
                        _counter_infos.append(_ci)
                        _status_log(
                            conn, "> [改造词条] 反撃の構え：Order %s 反击"
                                  " Order %s（%.0f%%）" % (po, order, _gch))
        except Exception:
            pass
        _st_map = {}
        if _death_fx:
            _st_map.setdefault(po, []).append(_status_data(141, [0] * 6))
        if _special_boss and not _emiss:
            _monday_boss_try_petrify(conn, order, po, _st_map, resist_orders)
        # 2026-10-24 用户第 5 条：ゴールデンスターク「タイム」(24623) 有演出
        # 没效果——它没有 add，效果就在 `_kbDirection=5/_kbDistance=10`
        # （FromTargetToOpponent = 把目标拉向施法者）。敌方技能一直没算
        # kb_map，客户端只播动画、位置不动。|距离|>=5 才处理（普通攻击的
        # 3 格小击退不动，避免把全队每击都吸到 BOSS 身边）。
        _kb_map = None
        try:
            _kbn = _kb_distance_of(int(skill))
            _kbd = int((_battle_meta().get(str(int(skill)))
                        or [0, 0, 0, 0, 0, 0])[4] or 0)
            if _kbn and (_kbn < 0
                         or (abs(_kbn) >= 5 and _kbd in (4, 5))) and not _emiss:
                _nxt = _kb_destination(conn, order, po, _kbn, _kbd)
                _cur_pp = _order_pos(conn, po)
                if _nxt != _cur_pp:
                    _kb_map = {int(po): _nxt}
                    conn.state.setdefault("player_pos_by_order", {})[
                        str(int(po))] = _nxt
                    _status_log(
                        conn, "> [战斗] 敌方 %s 的 %s → Order %s 被%s到 (%s,%s)"
                        % (_battle_name(conn, order),
                           _battle_skill_name(skill), po,
                           "吸引" if _kbd == 5 or _kbn < 0 else "击退",
                           _nxt[0], _nxt[1]))
        except Exception:
            _kb_map = None
        # ③⁸⁵ 煽動：クラフト/アーツ使用後のディレイ +70%
        # 2026-10-24：敌方也要吃 status 的 1062-1065 DelayRate（ビーチの熱戦
        # 第 1 条「通常攻撃/クラフト/アーツ使用後のディレイ+30%」）。
        _tarry = _apply_skill_tarry(
            conn, order, skill, float(RA.skill_delay(skill)[0]))
        try:
            _dpct = float(_named_buff_agg(conn, order).get("delay_pct") or 0)
            if _dpct:
                _tarry = _tarry * (100.0 + _dpct) / 100.0
                _status_log(conn, "> [指挥] Order %s 行动后延迟+%s%%"
                            "（%.1f → %.1f）"
                            % (order, int(_dpct), float(
                                RA.skill_delay(skill)[0]), _tarry))
        except Exception:
            pass
        # 被打倒的我方若正在驱动アーツ：清咏唱账本 + 伤害包带 cancel_spell，
        # 客户端才会 RemoveSpellFx（旧版残留驱动光圈 → 用户实报"特效卡住"）
        _cancel_orders = []
        try:
            _rh_c = conn.state.get("role_hp") or []
            if (0 <= int(po) < len(_rh_c) and int(_rh_c[int(po)]) <= 0
                    and _spelling_del(conn, po)):
                _cancel_orders.append(int(po))
        except Exception:
            pass
        # 2026-11-02：敌方战技自带的「アーツ駆動解除」（status 550/case1059）
        try:
            _try_disrupt_spelling(conn, order, skill, [po],
                                  _miss_orders, _cancel_orders)
        except Exception:
            pass
        # ★ 2026-10-28 用户第 1/2/8 条：世界BOSS 的「自身行动结束」被动
        # （水曜回复/木曜层数/土曜清异常/日曜模式）以前只在 _push_end_turn
        # （待機/移动）结算——普攻/战技/アーツ走 push_action 完全没结算，
        # 所以水曜几乎不回血、木曜 B 层永不递减、日曜层数卡住。
        try:
            _wb_after_boss_action(conn, order)
        except Exception:
            pass
        push_action(conn, order, [po], skill,
                    move_to=near, target_point=pp,
                    damage=damage, kill=False, role_update=role_upd,
                    # AT 即死：被打倒的我方目标挂 status 141（fx5 光效）
                    status_map=_st_map or None,
                    cancel_orders=_cancel_orders or None,
                    crit_orders=crit_orders or None,
                    guard_orders=guard_orders or None,
                    weak_orders=weak_orders or None,
                    resist_orders=resist_orders or None,
                    miss_orders=_miss_orders or None,
                    kb_map=_kb_map,
                    post_infos=_counter_infos or None,
                    tarry=_tarry)
        if _craft:
            try:
                import game_server as _GD
                _GD.log("[战斗] 敌 Order %s 使用战技 %s（%s・CP %s→%s）"
                        % (order, _craft, skill_meta(_craft).get("name") or "",
                           _cp_before, _cp_get(conn, order)))
            except Exception:
                pass
        return True

    # 我方出手：**自动战斗（BattleAiMode）开着的独有路径**。
    # 手动模式下玩家的回合走 101（on_player_attack）；111 只有两种来源：
    #   ① AiMode = Simple/Complex（1/2）→ 客户端替玩家自动打；
    #   ② AiMode = None（0）但单位无法行动（NerfSituation：麻痹/睡眠等）
    #      → 客户端也会发 111，服务端必须回「待機」(207)，否则会变成
    #      无人控制的普攻（③⁹³ 用户第 4 条实报：莉夏在敌方回合后自己出手）。
    # ai_mode 由 handlers 从 111 的 s32[0] 传进来；缺省 0 按无法行动处理。
    try:
        _aim = int((ai_mode or [0])[0]) if isinstance(ai_mode, (list, tuple)) \
            else int(ai_mode or 0)
    except (TypeError, ValueError):
        _aim = 0
    if _aim not in (1, 2):
        try:
            import game_server as _GW
            _GW.log("> [战斗] Order %s 无法行动（AiMode=%s）→ 待機"
                    % (order, _aim))
            BLOG.action(conn, "%s（Order%d）无法行动（AiMode=%s：麻痹/睡眠等"
                        "状态）→ 待機"
                        % (_battle_name(conn, order), int(order), _aim))
        except Exception:
            pass
        # 注意：上面已经 _at_bonus_begin 过一次；不能再调 on_player_wait
        # （它内部会再调一次 → AT 奖励 CP/HP 回复双发）。
        conn.push(R.C_BATTLE, uint32=[[C2_WAIT], []], sint32=[[]],
                  strings=[[]])
        _push_end_turn(conn, order)
        return True

    # 自动战斗也受封技限制：普攻/战技/S技不可用。自动逻辑只会普攻 →
    # 直接待機（手动路径在 on_player_attack 里同样拦）。
    if _status_has_case(conn, order, 1024):
        try:
            BLOG.action(conn, "%s（Order%d）中了「封技」（status 104）→ "
                              "自动战斗本回合待機"
                        % (_battle_name(conn, order), int(order)))
        except Exception:
            pass
        conn.push(R.C_BATTLE, uint32=[[C2_WAIT], []], sint32=[[]],
                  strings=[[]])
        _push_end_turn(conn, order)
        return True

    # 2026-11-02 用户规则（简单版自动战斗）：
    #   STR > ATS：战技 100%，CP 不足普攻
    #   ATS > STR：战技 50% / 魔法 50%
    # AT 奖励已在上方结算；这里选招后走手动同一套执行函数（跳过重复 AT）。
    conn.state["battle_auto"] = True
    # AiMode=1（Simple/半自动）：客户端只自动普攻，战技/魔法仍由玩家手动。
    # AiMode=2（Complex/全自动）才启用下面的自动选招规则。
    _auto_kind, _auto_skill = "normal", 0
    if _aim == 2:
        try:
            _auto_kind, _auto_skill = _auto_choose_action(conn, order)
        except Exception as _auto_err:
            try:
                import game_server as _GE
                _GE.log("! [战斗] 自动选招失败，回退普攻：%s %s"
                        % (type(_auto_err).__name__, _auto_err))
            except Exception:
                pass
            _auto_kind, _auto_skill = "normal", 0
    if _auto_kind in ("craft", "art", "scraft") and _auto_skill:
        try:
            if _auto_kind == "scraft":
                _auto_targets, _auto_anchor = _auto_targets_for_scraft(
                    conn, order, _auto_skill)
            else:
                _auto_targets, _auto_anchor = _auto_targets_for_skill(
                    conn, order, _auto_skill)
        except Exception:
            _auto_targets, _auto_anchor = [], None
        if _auto_targets and _auto_anchor is not None:
            _auto_point = {"x": int(_auto_anchor[0]),
                           "y": int(_auto_anchor[1])}
            try:
                import game_server as _GA
                _GA.log(
                    "> [战斗] 自动选招：order=%s kind=%s skill=%s targets=%s"
                    % (order, _auto_kind, _auto_skill, _auto_targets))
            except Exception:
                pass
            if _auto_kind == "art":
                _ok = on_player_spell(
                    conn, [int(order) + 1, int(_auto_skill)],
                    [_json(_auto_point)], auto=True, skip_at_bonus=True)
                if _ok:
                    return True
            else:
                _auto_support = (int(_auto_targets[0])
                                 < enemy_first_order(conn))
                if _auto_kind == "scraft" and _auto_support:
                    # 回复/辅助 S技：不朝敌人走位，原地以友军为锚点发动。
                    _auto_tp = (int(_auto_anchor[0]), int(_auto_anchor[1]))
                    _auto_move = _order_pos(conn, order)
                    _auto_stop = 0
                    _auto_dist = 0
                else:
                    _auto_tp = _enemy_pos(conn, int(_auto_targets[0]))
                    _auto_move = _skill_move_to(
                        conn, order, _auto_targets, _auto_skill, _auto_tp)
                    _auto_stop = _auto_skill_stop(conn, order, _auto_skill)
                    _auto_dist = math.hypot(
                        int(_auto_move[0]) - int(_auto_tp[0]),
                        int(_auto_move[1]) - int(_auto_tp[1]))
                if _auto_dist > _auto_stop:
                    # 2026-11-02 用户口径：战技在射程外 → 切换普攻。
                    # 普攻通常也打不到，所以交给下面的普攻分支走位——
                    # 表现和半自动一样：朝目标前进，而不是原地结束回合。
                    try:
                        import game_server as _GF
                        _GF.log(
                            "> [战斗] 自动战技射程不足 → 切换普攻："
                            "order=%s skill=%s move=%s target=%s "
                            "dist=%s stop=%s"
                            % (order, _auto_skill, _auto_move, _auto_tp,
                               _auto_dist, _auto_stop))
                        BLOG.action(
                            conn, "%s（Order%d）自动战斗：战技射程不足 → "
                                  "切换普攻接近目标"
                                  % (_battle_name(conn, order), int(order)))
                    except Exception:
                        pass
                else:
                    _auto_fake = [
                        _json([int(order) + 1]),
                        _json([int(t) + 1 for t in _auto_targets]),
                        _json(int(_auto_skill)),
                        _json({"x": int(_auto_tp[0]), "y": int(_auto_tp[1])}),
                    ]
                    if _auto_kind == "scraft":
                        on_sbreak(conn)   # 210：告诉客户端这是 S技，不是抢S
                    _ok = on_player_attack(
                        conn, _auto_fake, auto=True, skip_at_bonus=True)
                    if _ok:
                        return True

    _ax, _ay, _ad = _ally_slot(conn, order)   # 自定义编成（266）优先
    pos = (_ax, _ay)
    # ⚠️ 2026-10-13：技能必须按"出手的这个角色"取 _commonAtk（客户端按
    # 每个角色自己的 CommonAtk 预载，用错系会 "doesn't preload" 卡演出）。
    _skill = 0
    _role = 0
    _starters = []
    try:
        _starters = player_starter_roles(conn)
        # 2026-11-02（媞妲实报）：Order→role 必须用本场动态映射
        # `battle_order_roles`（含替补/助っ人换上场、副本编成覆盖）。
        # 旧实现只查先发表 `_starters[order]`：替补/助っ人 order 越界时
        # 落到"第一个先发"的 CommonAtk——媞妲（8026，RNG5/Circle0）会
        # 按别人的近战招式走位/选范围，自动与手动不一致。
        _role = _auto_role_for_order(conn, order)
        if _role:
            _skill = int((role_battle_info().get(str(_role)) or {}).get("atk") or 0)
    except Exception:
        pass
    if not _skill:
        try:
            for _r in (_starters or player_starter_roles(conn)):
                _s = int((role_battle_info().get(str(int(_r))) or {}).get("atk") or 0)
                if _s:
                    _skill = _s
                    break
        except Exception:
            pass
    if not _skill:
        _skill = PLAYER_ATK_SKILL
    try:
        import game_server as _GS
        _GS.log("> [战斗] 自动出手：order %s role %s skill %s"
                "（AiMode=%s，正常伤害公式）" % (order, _role, _skill, _aim))
    except Exception:
        pass
    # ---- ③⁹³：自动战斗也走 player_damage，不再固定 9999/一击清场 ----
    mobs = _battle_mobs(conn)
    efo = enemy_first_order(conn)
    n = len(mobs["roles"])
    hps = conn.state.get("mob_hp")
    if hps is None:
        hps = _initial_mob_hps(conn, n)
        conn.state["mob_hp"] = hps
    # 自动/半自动：普通攻击只打**一个**目标（旧实现把所有存活敌人
    # 都塞进 targets → 一次普攻打全体），并优先选最近的一个。
    _alive_all = [t for t in enemy_orders(conn)
                  if 0 <= t - efo < n and int(hps[t - efo]) > 0]
    if not _alive_all:
        _alive_all = [efo] if n else []
    targets = []
    if _alive_all:
        _myp = _order_pos(conn, order)

        def _near_dist(t):
            _tp = _enemy_pos(conn, t)
            return math.hypot(int(_tp[0]) - int(_myp[0]),
                              int(_tp[1]) - int(_myp[1]))

        _anchor = min(_alive_all, key=_near_dist)
        targets = [_anchor]
        # 2026-11-01 用户第 6 条：自动/半自动的普攻也要按技能范围展开。
        # 旧实现一律只打一个 → 提欧（普攻 8058，area=2/Circle0）的范围普攻
        # 变成单体。area=1（Single）才保持单目标；其余用锚点解析范围。
        try:
            _ti6 = _skill_target_info(_skill)
            if int(_ti6.get("area") or 0) != 1:
                _ap6 = _enemy_pos(conn, _anchor)
                _tg6 = _resolve_skill_targets(conn, order, _skill, _ap6,
                                              given=None, anchor=_ap6)
                if _tg6:
                    targets = _tg6
                if len(targets) > 1:
                    # 2026-11-01 用户实报「自动普攻打到相隔很远的敌人」：
                    # 自动范围用服务器坐标判定，需要核对服务器坐标与客户端
                    # 画面是否一致（_enemy_pos 的已知过期风险）。
                    try:
                        import game_server as _GS6
                        _GS6.log(
                            "> [战斗] 自动范围选靶：order=%s cpos=%s anchor=%s "
                            "apos=%s area=%s targets=%s epos=%s"
                            % (order, _myp, _anchor, _ap6,
                               int(_ti6.get("area") or 0), targets,
                               {t: _enemy_pos(conn, t) for t in _alive_all}))
                    except Exception:
                        pass
        except Exception:
            pass
    # 走位：普通攻击射程 1 格；离得远就按 MOV 先走过去（同手动 101）。
    _tpoint = _enemy_pos(conn, targets[0]) if targets else enemy_slot0()
    _move = _skill_move_to(conn, order, targets, _skill, _tpoint)
    _stop = 1
    try:
        _row = _skill_range_table().get(str(int(_skill))) or []
        _rng = float(_row[0]) if _row else 1.0
        if len(_row) > 3 and int(_row[3] or 0):
            _rng += float(_hit_attr(conn, order, 14))
        _stop = max(1, int(round(_rng)))
    except Exception:
        _stop = 1
    if targets:
        _dist2 = math.hypot(int(_move[0]) - int(_tpoint[0]),
                            int(_move[1]) - int(_tpoint[1]))
        if _dist2 > _stop:
            _status_log(conn, "> [战斗] 自动攻击：Order %s 移动后仍超出射程"
                              "（%s > %s）→ 本回合只走位"
                        % (order, _dist2, _stop))
            # 2026-10-26（用户："半自动会原地空挥"）：只走位就**不能再发攻击**。
            # 旧实现只把 targets 清空，后面照样走 push_action(203+225+226)——
            # 客户端会播一次没有目标/没有伤害的普攻，看起来就是原地空挥。
            # 这里改成 206 Move + 226：单位只移动到射程外能到的最远格。
            # （与混乱的"只移动"分支同一通道；AI 模式下 RPCMove 会处理。）
            _move = (int(_move[0]), int(_move[1]))
            conn.state.setdefault("player_pos_by_order", {})[
                str(int(order))] = _move
            conn.state["player_pos"] = _move
            conn.push(R.C_BATTLE, uint32=[[C2_MOVE], []], sint32=[[]],
                      strings=[[_json({"x": _move[0], "y": _move[1]})]])
            try:
                BLOG.action(
                    conn, "%s（Order%d）自动战斗：射程不足 → 只移动到 (%d,%d)"
                          % (_battle_name(conn, order), int(order),
                             _move[0], _move[1]))
            except Exception:
                pass
            _push_end_turn(conn, order)
            return True
    if _move != _order_pos(conn, order):
        conn.state.setdefault("player_pos_by_order", {})[
            str(int(order))] = _move
        conn.state["player_pos"] = _move
    diffs = {}
    hp_after = {}
    role_upd = {}
    crit_orders = set()
    weak_orders = set()
    resist_orders = set()
    miss_orders = set()
    try:
        BLOG.action(
            conn, "%s（Order%d）自动战斗：使用「%s」（%s）→ 目标：%s"
            % (_battle_name(conn, order), int(order),
               _battle_skill_name(_skill), int(_skill),
               " / ".join(_battle_name(conn, t) for t in targets)))
    except Exception:
        pass
    for t in targets:
        i = t - efo
        _hit_ok, _hit_pct = roll_hit(conn, order, t, _skill)
        if not _hit_ok:
            miss_orders.add(t)
            old = int(hps[i])
            hp_after[t] = old
            diffs[t] = 0
            role_upd[t] = {"hp": old}
            continue
        d, _crit, _es = player_damage(conn, order, _skill, t)
        # 木曜 80% 物理闪避：按 MISS 演出（自动战斗也走同一规则）
        if int(d) <= 0 and int(t) in (
                conn.state.get("_wb_evade_orders") or set()):
            miss_orders.add(t)
            old = int(hps[i])
            hp_after[t] = old
            diffs[t] = 0
            role_upd[t] = {"hp": old}
            continue
        old = int(hps[i])
        _surv = False
        if old > 0 and int(d) >= old:
            _surv = _enemy_survive_take(conn, t)
        new = 1 if _surv else max(0, old - d)
        _applied = old - new
        hps[i] = new
        hp_after[t] = new
        # 击杀飘字用计算伤害（不受剩余 HP 限制）；存活/被回避挡下按实扣血。
        diffs[t] = -int(d) if (old > 0 and new <= 0) else -_applied
        if _applied > 0:
            _wake_sleep_on_damage(conn, t, _applied)
        role_upd[t] = {"hp": new}
        if _crit:
            crit_orders.add(t)
        if _es == 1:
            weak_orders.add(t)
        elif _es == -1:
            resist_orders.add(t)
        try:
            _flags = []
            if _surv:
                _flags.append("戦闘不能回避发动（HP 停 1）")
            if _crit:
                _flags.append("暴击×1.5")
            if _es == 1:
                _flags.append("弱点")
            elif _es == -1:
                _flags.append("抗性")
            BLOG.damage(
                conn, "%s → %s：造成 %d 伤害（HP %d → %d）%s"
                % (_battle_name(conn, order), _battle_name(conn, t),
                   _applied, old, new,
                   ("　[" + " / ".join(_flags) + "]") if _flags else ""))
        except Exception:
            pass
    conn.state["mob_hp"] = hps
    # 微笑系「造成伤害 → AT+15 / CP+30」（一次行动只算一次）
    _smile_cp = 0
    _smile_at = 0
    _sm = _smile_info(conn, order)
    # S技也属于战技 → 自动战斗的 S技同样触发微笑。
    if _sm and any(v < 0 for v in diffs.values()):
        _sid, _sdmg, _sat, _scp = _sm
        _smile_at = int(_sat)
        _smile_cp = int(_scp)
        try:
            import game_server as _GS2
            _GS2.log("> [状态] 微笑效果：Order %s 自动攻击造成伤害 → "
                     "AT+%s / CP+%s" % (order, _sat, _scp))
            BLOG.status(conn, "微笑效果：%s 的自动攻击造成伤害 → "
                              "AT+%s / CP+%s"
                        % (_battle_name(conn, order), _sat, _scp))
        except Exception:
            pass
    # 2026-10-22 全局规则：击中敌人 +10 CP（在此之后才结算微笑 +30）。
    # 自动战斗是普通攻击；真的造成伤害（非 Guard/打空）才加。
    if any(v < 0 for v in diffs.values()):
        # 2026-10-26 用户：普攻/战技命中 +10 CP 只更新 HUD，不跳字
        role_upd.setdefault(order, {})["cp"] = _cp_add(
            conn, order, CP_GAIN_ATTACK, show=False)
    if _smile_cp:
        role_upd.setdefault(order, {})["cp"] = _cp_add(conn, order, _smile_cp)
    # 说明文本「敵にダメージを与えると CP+N、AT+M」（163311/163348 系）
    _fxa = _fx_role(conn, order)
    _te_cp = int(_fxa.get("on_damage_cp") or 0)
    _te_at = int(_fxa.get("on_damage_at") or 0)
    _te_cp += int((_named_buff_agg(conn, order).get("on_damage_cp") or 0))
    if any(v < 0 for v in diffs.values()) and (_te_cp or _te_at):
        if _te_cp:
            role_upd.setdefault(order, {})["cp"] = _cp_add(
                conn, order, _te_cp)
        _smile_at += _te_at
        try:
            BLOG.status(conn, "说明文本效果：%s 造成伤害 → CP+%s / AT+%s"
                        % (_battle_name(conn, order), _te_cp, _te_at))
        except Exception:
            pass
        # 具名 buff：造成伤害/造成伤害或受伤
        try:
            _named_buff_trigger(conn, order, "on_damage", _skill)
            _named_buff_trigger(conn, order, "on_damage_or_hurt", _skill)
        except Exception:
            pass
    # 125541 系：与伤害时目标敌 CP-30、自身 AT+（一次行动只算一次 AT）
    # 2026-10-24：125541 系「味方全体」——队友身上也有一份（aura）。
    _fxa_pt = _fx_party_at(conn, order)
    _edc_cp = (int(_fxa.get("on_damage_enemy_cp") or 0)
               + int(_fxa_pt.get("on_damage_enemy_cp") or 0))
    _edc_at = (int(_fxa.get("on_damage_enemy_cp_at") or 0)
               + int(_fxa_pt.get("on_damage_enemy_cp_at") or 0))
    if (_edc_cp or _edc_at) and any(v < 0 for v in diffs.values()):
        _efo2 = enemy_first_order(conn)
        for t in targets:
            if t >= _efo2 and diffs.get(t, 0) < 0:
                _cp_add(conn, t, -_edc_cp, show="loss")
        _smile_at += _edc_at
        try:
            BLOG.status(conn, "说明文本效果：%s 造成伤害 → 敌CP-%s / AT+%s"
                        % (_battle_name(conn, order), _edc_cp, _edc_at))
        except Exception:
            pass
    for t in targets:
        if t not in miss_orders:
            role_upd[t]["cp"] = _cp_add(conn, t, CP_GAIN_HURT, show=False)
    dead_now = [t for t, h in hp_after.items() if int(h) <= 0]
    cancel_orders = []
    if dead_now:
        _apply_death(conn, dead_now)
        _park_dead_in_atb(conn, dead_now)
        try:
            import achv as _AK
            _AK.on_kills(conn, len(dead_now))
        except Exception:
            pass
        for _t in dead_now:
            if _spelling_del(conn, _t):
                cancel_orders.append(_t)
    # 金曜 doom：玩家自己行动结束也要结算（以前只在待機/移动里 -1）
    if not conn.state.get("battle_lost") \
            and not all(int(h) <= 0 for h in hps):
        try:
            _wb_after_player_action(conn, order)
        except Exception:
            pass
    # 202 EndBattle 必须先于动作包（客户端 TurnEnd 立刻读 IsBattleFinish）
    if all(int(h) <= 0 for h in hps) and not conn.state.get("battle_lost"):
        push_end_battle(conn, win=True)
    push_action(conn, order, targets, _skill,
                move_to=_move, target_point=_tpoint,
                damage=0, kill=False, role_update=role_upd, diffs=diffs,
                miss_orders=miss_orders or None,
                cancel_orders=cancel_orders or None,
                crit_orders=crit_orders or None,
                weak_orders=weak_orders or None,
                resist_orders=resist_orders or None,
                at_shift=_smile_at,
                tarry=RA.skill_delay(_skill)[0])
    return True


# ---- 玩家伤害计算（③⁶²，2026-10-16 凌晨：把测试用固定伤害改回"正常伤害"）----
# 2026-10-09～10-15：测试便利，我方全员伤害固定 9999（一击秒怪）。
# 用户要求恢复后改为按设计表实算（见 player_damage，逐目标）：
#     DMG = max(1, round(ATK × power/100 × 乱数 − DEF))
#       ATK  = str 或 ats（role_stats.json，基础 + 成长×(等级−1)，等级 = role_lv）
#       DEF  = 目标的 def 或 adf（同表，怪等级 = 该场 battle spec 的 lv）
#       power / atkType = design skill 表（battle_meta.json，全量 16040 行）
#       atkType 1（アーツ）= 魔法（ATS vs ADF）；0（普攻/クラフト/S技）= 物理
# ⚠️ 装备/回路/覚醒的加成**不在账上**（role_stats 是裸属性；客户端我方单位
#    血量含装备所以看着更大）——先按裸值算，手感偏弱再补参数表。
PLAYER_DMG_RANDOM = 0.05    # 伤害乱数 ±5%


def _crit_multiplier(crit_extra=0.0):
    """会心伤害倍率：基础 ×1.5；减益最多压到 ×1.0（= 普通命中）。

    断気（次の一手・EX 的 Command）是「クリティカルダメージ -300%」。
    旧实现 `1.5 + (-300)/100 = -1.5` → 伤害变负数 → `max(1, …)` 全部
    变成 1 伤害（2026-10-23 世界BOSS 实机：断気 1 回合内所有会心攻击
    都只有 1，玩家以为「没伤害」）。会心减益的语义是「抹掉会心加成」，
    不能低于普通命中，所以这里钳到 1.0。
    """
    return max(1.0, 1.5 + float(crit_extra or 0) / 100.0)
# ③⁹³（2026-10-22 用户第 5 条）：删除世界BOSS「×100」测试倍率。
# 之前为了序章 Lv10 也能打动 1000 万 HP，raid 战斗（battle_type=2）对敌伤害
# ×100；现在按正式伤害公式走，不再放大。挑战分数/血量本就按原始伤害记。


_BATTLE_META = None


def _battle_meta():
    """servers/battle_meta.json：skill id -> [power, atkType, formulaType]。

    build_battle_meta.py 从 design skill 表全量导出（2026-10-16）。
    缺项按普攻基准 [100, 0, 0] 处理。
    """
    global _BATTLE_META
    if _BATTLE_META is None:
        import json as _j3
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "battle_meta.json"), encoding="utf-8") as f:
                _BATTLE_META = _j3.load(f)
        except (OSError, ValueError):
            _BATTLE_META = {}
    return _BATTLE_META


_CRAFT_POWER_ONLINE = None


def _online_craft_power():
    """A/B 组原皮满级战技的在线增强表（skill_id -> 威力）。

    数据来自 rules_online.craft_power_override()；离线模式永远不加载。
    """
    global _CRAFT_POWER_ONLINE
    if _CRAFT_POWER_ONLINE is None:
        try:
            import rules_online as _RO
            _CRAFT_POWER_ONLINE = _RO.craft_power_override()
        except Exception:
            _CRAFT_POWER_ONLINE = {}
    return _CRAFT_POWER_ONLINE


def _online_craft_power_enabled():
    """在线规则下所有战斗启用 A/B 组增强；离线版永远关闭。

    2026-10-31 用户口径：不只是世界BOSS，在线版剧情/副本/训练/竞技场/
    讨伐/世界BOSS 全部使用增强值。离线版保持原 battle_meta。
    """
    try:
        import server_config as _SC
        return bool(_SC.ONLINE_RULES)
    except Exception:
        return False


def _skill_power(conn, skill_id):
    """技能威力：在线规则用增强值，离线一律 battle_meta 原值。"""
    try:
        row = _battle_meta().get(str(int(skill_id))) or [100.0, 0, 0]
        power = float(row[0]) if row else 100.0
    except (TypeError, ValueError, IndexError):
        power = 100.0
    if _online_craft_power_enabled():
        try:
            return float(_online_craft_power().get(int(skill_id), power))
        except Exception:
            pass
    return power


_SKILL_COST = None


def _skill_cost_table():
    """servers/skill_cost.json：skill id -> {cost, element, sub_type, ...}。

    design skill `_subType`：1/2 = クラフト/S技（type0），3/4 = アーツ
    （type1）。2026-10-26 quest 102 实机：客户端把アーツ的**命中结算**也用
    cmd 101 Attack 发上来（先 103 吟唱，后 101 落地），只按 `is_spell`
    判断会把 180（アーツ）误当成普攻/战技，被「普通攻撃が効かない」弹开。
    """
    global _SKILL_COST
    if _SKILL_COST is None:
        import json as _j4
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "skill_cost.json"), encoding="utf-8") as f:
                _SKILL_COST = _j4.load(f)
        except (OSError, ValueError):
            _SKILL_COST = {}
    return _SKILL_COST


def _is_arts_skill(skill_id):
    """该 skill 是否アーツ（design _subType 3/4）。"""
    try:
        row = _skill_cost_table().get(str(int(skill_id))) or {}
        return int(row.get("sub_type") or 0) in (3, 4)
    except (TypeError, ValueError):
        return False


_SKILL_RANGE = None


def _skill_range_table():
    """servers/skill_range.json：skill id -> [rng, self_only, kind, plusRng]。

    build_skill_range.py 从 design skill/skill_target/role_target 导出。
    rng=0 表示近战/自身圆心；self_only=1 表示 select 只有 Self|SelfDeath。
    plusRng=1 表示有效射程 = rng + 角色 RNG（2026-10-24）。
    """
    global _SKILL_RANGE
    if _SKILL_RANGE is None:
        import json as _jr
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "skill_range.json"), encoding="utf-8") as f:
                _SKILL_RANGE = _jr.load(f)
        except (OSError, ValueError):
            _SKILL_RANGE = {}
    return _SKILL_RANGE


_STATUS_RESIST = None


def _status_resist_data():
    """servers/status_resist.json：role 的 status_resist_on_view 组。

    design_6.status_group 的 `_groupParams[0]` = 抵抗概率%；role 的
    `_statusResistOnView` 指向组（0 = 空组）。客户端只用它画「耐性」图标，
    真正的抵抗 roll 由服务器做（本模块）。
    """
    global _STATUS_RESIST
    if _STATUS_RESIST is None:
        import json as _js
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "status_resist.json"), encoding="utf-8") as f:
                _STATUS_RESIST = _js.load(f)
        except (OSError, ValueError):
            _STATUS_RESIST = {"groups": {}, "roles": {}}
    return _STATUS_RESIST


def _status_resist_chance(conn, order, add_id, case):
    """该单位对某 status/case 的**抵抗概率**（0 = 无抗性）。

    ⚠️ 2026-10-25 用户第 1 条（情报卡「状態変化有効率」）：
    design `status_group` 的 `_groupParams[0]` 是**有効率**（100=必中、
    0=无效），不是抵抗率。旧版直接当抵抗率用 → 普通杂鱼（组 200101
    全 100）反而 100% 抵抗所有异常。这里把设计组换算成抵抗率：
        抵抗率 = 100 - 有効率
    GM `enemy_resist` 覆盖与月曜BOSS专用表本来就是抵抗率，保持原样。
    """
    try:
        order = int(order)
        if _monday_is_boss(conn, order):
            _ov = _monday_boss_resist(conn, order, add_id, case)
            if _ov is not None:
                return float(_ov)
        if order < enemy_first_order(conn):
            rid = order_role(conn, order)
        else:
            idx = order - enemy_first_order(conn)
            rid = int((_battle_mobs(conn).get("roles") or [])[idx])
        if rid is None:
            return 0.0
        data = _status_resist_data()
        gid = (data.get("roles") or {}).get(str(int(rid)), 0)
        rows = (data.get("groups") or {}).get(str(gid)) or []
        ai = int(add_id or 0)
        ca = int(case or 0)
        # 特殊映射：即死 141(case1056) → 200001；延迟 262/263 → 199999；
        # 能力低下系 → 200000
        want_ids = {ai} if ai else set()
        if ai == 141 or ca == 1056:
            want_ids.add(200001)
        if ca in (262, 263):
            want_ids.add(199999)
        if ca in (517, 519, 521, 523, 525, 527, 529, 531, 533, 535, 537,
                  539, 541, 673, 675, 677, 679, 681, 683, 685, 687, 689,
                  691, 693):
            want_ids.add(200000)
        # ③⁹¹：测试战斗工具的抗性勾选（enemy_resist）优先于角色设计组。
        # 勾选=100、取消=0 都是**绝对覆盖**，所以必须返回（包括 0）。
        try:
            if order >= enemy_first_order(conn):
                ov = (_battle_mobs(conn).get("resist") or {})
                if isinstance(ov, dict):
                    for k in want_ids:
                        if str(int(k)) in ov:
                            return float(ov[str(int(k))])
        except Exception:
            pass
        # 设计组 = 有効率（100=必中 / 0=无效）→ 抵抗率 = 100 - 有効率。
        # 同一 status 多条时取**最高有効率**（= 最低抵抗率）。
        best_eff = None
        for r in rows:
            rid2 = int(r.get("id") or 0)
            rcase = int(r.get("case") or 0)
            if (rid2 and rid2 in want_ids) or \
                    (not rid2 and rcase and rcase == ca):
                c = int(r.get("chance") or 0)
                best_eff = c if best_eff is None else max(best_eff, c)
        if best_eff is None:
            return 0.0
        return float(max(0, 100 - best_eff))
    except Exception:
        return 0.0


def _status_resisted(conn, order, add_id, case):
    """状态抵抗 roll；返回 True 表示这次状态被抵抗（应显示 resist）。"""
    chance = _status_resist_chance(conn, order, add_id, case)
    if chance <= 0:
        return False
    import random as _rr
    if _rr.random() * 100.0 < chance:
        _status_log(conn, "> [状态] Order %s 抵抗 %s（case %s，抗性 %.0f%%）"
                    % (order, add_id, case, chance))
        return True
    return False


def _skill_instakill_add(skill_id):
    """技能是否带即死 add（case1056 / status 141）→ (add_id, case, params)。"""
    try:
        for add_id, params, _r in (_skill_adds().get(str(int(skill_id))) or []):
            aid = int(add_id)
            case = int(_status_cases().get(str(aid)) or 0)
            if case == 1056 or aid == 141:
                return aid, case, [int(x) for x in (params or [])]
    except Exception:
        pass
    return None


_ELEMENT_DATA = None
_ELEM_KEYS = ("earth", "water", "fire", "wind", "time", "space", "mirage")


def _element_data():
    """servers/element_data.json：元素克制表 + role._element/_elementEffect。

    2026-10-21（用户第 2 条）：design_2.element_effect 是**真实存在的**
    元素倍率表（100=普通，>100=弱点，<100=耐性）；role._elementEffect
    指向行，skill._element 是攻击元素（1地 2水 3火 4风 5时 6空 7幻）。
    build_element_data.py 离线导出，战斗时只做查表。
    """
    global _ELEMENT_DATA
    if _ELEMENT_DATA is None:
        import json as _je
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "element_data.json"), encoding="utf-8") as f:
                _ELEMENT_DATA = _je.load(f)
        except (OSError, ValueError):
            _ELEMENT_DATA = {"effects": {}, "roles": {}}
    return _ELEMENT_DATA


def _push_enemy_element_rates(conn):
    """把敌人的属性有効率（RoleAttribute 51-57）推给客户端（224）。

    世界BOSS 用 world_boss.PROFILES 的元素表（周日在开战时随机生成）。
    其余敌人仍用 design_2.element_effect 原值（100 制）。
    """
    try:
        data = _element_data()
        roles = data.get("roles") or {}
        effects = data.get("effects") or {}
        mobs = _battle_mobs(conn)
        efo = enemy_first_order(conn)
        st = _wb_state(conn) or {}
        for idx, rid in enumerate(mobs.get("roles") or []):
            prof = WB.profile_for_role(rid)
            if prof:
                vals = [WB.element_value(prof, e, st) for e in range(1, 8)]
            else:
                info = roles.get(str(int(rid))) or {}
                eff = effects.get(str(int(info.get("effect") or 0))) or []
                if len(eff) < 7:
                    continue
                vals = [int(eff[e - 1]) for e in range(1, 8)]
            for e in range(1, 8):
                _push_attr(conn, efo + idx, 50 + e, int(vals[e - 1]))
    except Exception:
        pass


def _element_multiplier(role_id, element, conn=None):
    """该 role 受到某元素攻击时的倍率 + 显示标记（弱点/耐性）。

    世界BOSS 用 world_boss 数据；周日的随机表从 conn.state 读。
    """
    try:
        element = int(element or 0)
        if element < 1 or element > 7:
            return 1.0, False, False
        prof = WB.profile_for_role(role_id)
        if prof:
            st = (_wb_state(conn) if conn is not None else None) or {}
            val = WB.element_value(prof, element, st)
            mult = float(val) / 100.0
            return mult, mult > 1.0, mult < 1.0
        data = _element_data()
        info = (data.get("roles") or {}).get(str(int(role_id))) or {}
        eff = int(info.get("effect") or 0)
        row = (data.get("effects") or {}).get(str(eff))
        if not row or len(row) < 7:
            return 1.0, False, False
        mult = float(row[element - 1]) / 100.0
        return mult, mult > 1.0, mult < 1.0
    except Exception:
        return 1.0, False, False


def _role_element(conn, order):
    """该单位的属性（design role._element：1地 2水 3火 4风 5时 6空 7幻）。"""
    try:
        rid = _battle_role_of(conn, int(order))
        info = ((_element_data().get("roles") or {}).get(str(int(rid)))
                or {})
        return int(info.get("element") or 0)
    except Exception:
        return 0


def _is_normal_attack_for(conn, order, skill_id):
    """我方普攻/反击、以及敌方普攻（atk_list）判定。"""
    try:
        order = int(order)
        if _is_enemy(conn, order):
            return int(skill_id) == int(_normal_attack_skill(conn, order))
        return bool(_is_normal_attack_skill(conn, order, skill_id))
    except Exception:
        return False


def _attack_element(conn, caster, skill_id, element):
    """本手实际使用的属性。

    * アーツ/带 _element 的技能：用技能自己的属性（skill._element）。
    * **通常攻撃**：设计表 skill._element = 0（普攻行全部为 0），但官方
      说明「属性は攻撃系アーツやキャラクターの通常攻撃にも付与」→ 用
      攻击者 role._element（人物头像上方的属性图标）补齐。
    * 战技/非普攻且 _element=0：无属性（等倍）。
    """
    element = int(element or 0)
    if element <= 0 and _is_normal_attack_for(conn, caster, skill_id):
        element = _role_element(conn, caster)
    return element


def _skill_element(skill_id):
    """skill._element（battle_meta 第 7 位；旧数据没有 → 0）。"""
    row = _battle_meta().get(str(int(skill_id))) or []
    try:
        return int(row[6] or 0) if len(row) > 6 else 0
    except (TypeError, ValueError, IndexError):
        return 0


def _skill_select_map(skill_id):
    """该 skill 的 TargetInfo.SelectMap（design skill_target 表的 s_maps）。

    ③⁶³：推给客户端的 BattleCmd 里 target **二选一**按它来——
      SelectMap=1（s_maps）→ 只给 target_point（格子）；
      SelectMap=0          → 只给 target_battle_order（单位）。
    客户端两处都把 Target 硬转成对应类型（MapTile / BattleUnit），给错字段就
    `InvalidCastException` 卡死——2026-10-15 用户实报"敌方放魔法的回合卡住了"，
    现场 = ArtCastState.GetAreaFocusTile（アイスハンマー 1142 → skill_target
    103 → s_maps=0，我们却发了 target_point → Target 变 MapTile → 转 BattleUnit 炸）。
    battle_meta.json 行 = [power, atkType, formulaType, s_maps]（旧行没第 4 位 → 0）。
    """
    row = _battle_meta().get(str(int(skill_id))) or []
    return bool(row[3]) if len(row) > 3 else False


# ---------------------------------------------------------------------------
# ③⁶⁷ 局面状态（buff/debuff）——莉夏战技效果 + 战斗 BUFF 图标
# ---------------------------------------------------------------------------
# 数据（build_skill_adds.py，design skill 表全量导出）：
#   skill_adds.json   {skill: [[add_id, case_params6, replace], …]}（_add1..9）
#   status_cases.json {status_id: case}（= StatusCase 枚举，design_6 status 表）
# 客户端通道（反编译实证，2026-10-16）：
#   ① BattleAttackInfo.extra_status = {order: [StatusData]} → GetAttackData
#      → AddUpdateStatus(GetUnit(order)) → UpdateStatusPerformCmd → 状态池
#      （BUFF 图标/FX 由它驱动；attackees_info[].status 是"承伤侧"同名通道，
#      复活药 538 走的是那条——两条都进同一状态池）。
#   ② PlayerStatus RPC（S_STATUS=-1278837488）：513 Append（strargs[0] =
#      {"uid","status"} JSON）/ 514 Remove（intargs[0]=id, strargs[0]=uid）
#      ——uid = "role-local-<rid>"（role_uid_override 已含）。命令枚举见
#      反编译 StatusRpcClientCmd（512 Sync/513 Append/514 Remove/515 Tick…）。
# 服务器侧效果：
#   141 即死(1056) → 概率秒杀（INSTAKILL_CHANCE 常量）；501 隐身(1049) →
#   敌方 AI 不再选它（_pick_player_target）；522 SPD↑(524) / 709 暴伤↑(1080)
#   只挂图标 + 账本（AT/暴伤不进 mock 数值模型，注明待手感）。
#   回合：case_params[0]（1..20），缺省 STATUS_TURNS_DEFAULT；挂上那一手不扣，
#   之后该单位每动一次扣 1（push_action / _push_end_turn 尾），归零推 514。
_SKILL_ADDS = None
_STATUS_CASES = None
INSTAKILL_CHANCE = 0.5       # 爆雷符系即死**基础**发动率（LV1；数据无确率字段）。
                             # 2026-10-17 用户拍板：0.30 → 50%（此前为验证特效
                             # 临时设过 100%）。
                             # 2026-10-22 用户第 6 条：技能升级文本（如
                             # 763233「LV2：追加効果の発生確率+15%」）→ 每升
                             # 1 级 +15%，见 _instakill_chance。
INSTAKILL_LV_BONUS = 0.15
STATUS_TURNS_DEFAULT = 3
# 毒/炎傷/冻结的每回合伤害（2026-10-27 用户第 6 条）：
#   毒 8% / 炎伤 8% / 冻结 6%（冻结同时无法行动）。
STATUS_DOT_PCT = {1046: 8, 1047: 8, 1048: 6}
# 兼容旧引用（毒/炎伤曾是统一 10%）。
STATUS_DOT_PERCENT = 10
STATUS_BLIND_PENALTY = 30


def _skill_adds():
    global _SKILL_ADDS
    if _SKILL_ADDS is None:
        import json as _j
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "skill_adds.json"), encoding="utf-8") as f:
                _SKILL_ADDS = _j.load(f)
        except (OSError, ValueError):
            _SKILL_ADDS = {}
    return _SKILL_ADDS


def _observe_add(skill_id):
    """技能是否带「情報分析」（status 549 / StatusCase.Observe=1285）。

    2026-10-25 用户："情报分析这个导力魔法变成伤害技能了，应该解析出敌人的
    情报才对"。设计表 skill 360/1360（アナライズ，note1=補助：単体・敵の
    情報を解析）的 `_add1=549`，status 549 的 case 是 1285 Observe。
    这个技能**不造成伤害**，效果是让客户端弹出敌人情报卡。
    返回 (status_id, params) 或 None。
    """
    try:
        for add_id, params, _repl in \
                (_skill_adds().get(str(int(skill_id))) or []):
            if int(_status_cases().get(str(int(add_id))) or 0) == 1285:
                return int(add_id), [int(x) for x in (params or [])]
    except (TypeError, ValueError):
        pass
    return None


_SKILL_TARGETS = None


def _skill_targets():
    """servers/skill_targets.json：skill → [selectFlags, castFlags, area,
    sMaps, roleGroup]（build_skill_targets.py 导出）。"""
    global _SKILL_TARGETS
    if _SKILL_TARGETS is None:
        import json as _j
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "skill_targets.json"), encoding="utf-8") as f:
                _SKILL_TARGETS = _j.load(f)
        except (OSError, ValueError):
            _SKILL_TARGETS = {}
    return _SKILL_TARGETS


def _skill_target_info(skill_id):
    row = (_skill_targets().get(str(int(skill_id)))
           if skill_id else None) or []
    if len(row) < 5:
        return {"select": 64, "cast": 64, "area": 1, "smaps": 0, "group": 0}
    return {"select": int(row[0]), "cast": int(row[1]),
            "area": int(row[2]), "smaps": int(row[3]),
            "group": int(row[4])}


# SkillTarget 位掩码（客户端 Game.Battle.Skill.SkillTarget）
_TGT_ALLY = 1 | 2 | 4 | 8 | 16 | 32 | 256
_TGT_ENEMY = 64 | 128 | 512 | 1024


def _target_side(flags, smaps, cast=None):
    """技能**效果侧**：self / ally / enemy / both。

    2026-10-25：效果侧要看 `skill_target._cast`（cast flags），不是
    `_select`。例：ホーリーブレス 4090 [select=3, cast=7]
    = 以自己为锚点、实际给**我方**；グラールスフィア 2232 [3,7] 也是
    回复我方。旧实现只看 select=3 就判 self → 只治/只挂施法者。
    select 仍用于锚点判断（见 on_player_attack）。
    """
    f = int(cast or 0)
    if not f:
        f = int(flags or 0)
    if f in (1, 2, 3):
        return "self"
    has_a = bool(f & _TGT_ALLY)
    has_e = bool(f & _TGT_ENEMY)
    if has_e and not has_a:
        return "enemy"
    if has_a and not has_e:
        return "ally"
    if f == 0:
        # Map（select=1，flags=0）= 地点指定。攻击アーツ的点在图上是
        # 敌方区域；s_maps=0 的 0 旗标按我方处理（防御性）。
        return "enemy" if int(smaps or 0) else "ally"
    return "both"


def _alive_orders_for_side(conn, side):
    efo = enemy_first_order(conn)
    rh = conn.state.get("role_hp") or []
    hps = conn.state.get("mob_hp")
    if hps is None:
        try:
            hps = _mob_hp_ledger(conn)
        except Exception:
            hps = []
    # 2026-10-25 用户第 4 条：我方只算**场上单位**（0..先发数-1）。
    # 旧 `range(efo)` 把替补席（先发数..efo-1）也算成"存活友军"，
    # ラ・クレスト/アースグロウ 的范围解析会给替补挂 buff（实机 Order5）。
    n_field = len(player_starter_roles(conn))
    ally = [o for o in range(n_field)
            if 0 <= o < len(rh) and int(rh[o]) > 0]
    enemy = [o for o in enemy_orders(conn)
             if 0 <= o - efo < len(hps) and int(hps[o - efo]) > 0]
    if side == "ally":
        return ally
    if side == "enemy":
        return enemy
    return ally + enemy


def _area_radius(area):
    """EnArea → 圆形半径（与客户端 SkillAreaData.Size 一致）。

    客户端 EnArea：0 FullMap / 1 Single / 2 Circle0 … 8 Circle6 /
    9-16 Rectangle1-8。CircleN 的 Size = N+2（Circle0=2 … Circle6=8），
    判定用 `Point.Distance`（欧几里得）< Size + 0.5（HALF_TILE_SIZE）。
    旧服务器用 area-2 的切比雪夫半径（Circle0=1），会漏掉距离 2 的目标。
    """
    area = int(area or 0)
    if area <= 1:
        return 0
    if 2 <= area <= 8:
        return area
    if 9 <= area <= 16:
        return area - 8
    return 0


def _nearest_order(conn, orders, center):
    if not orders:
        return None
    if not center:
        return orders[0]
    try:
        cx, cy = int(center[0]), int(center[1])
    except (TypeError, ValueError, IndexError):
        return orders[0]
    return min(orders, key=lambda o: max(
        abs(_order_battle_pos(conn, o)[0] - cx),
        abs(_order_battle_pos(conn, o)[1] - cy)))


def _line_cells(cx, cy, tx, ty, n):
    """施法者→点击点直线上的前 n 格（矩形/直线范围近似）。"""
    cells = set()
    dx, dy = int(tx) - int(cx), int(ty) - int(cy)
    steps = max(abs(dx), abs(dy))
    if steps <= 0:
        return {(int(cx), int(cy))}
    for i in range(1, int(n) + 1):
        x = int(round(cx + dx * i / float(steps)))
        y = int(round(cy + dy * i / float(steps)))
        cells.add((x, y))
    return cells


def _pick_area(conn, orders, center, area, caster=None):
    if not orders:
        return []
    if not center:
        return list(orders)
    area = int(area or 0)
    if area == 0:                       # FullMap
        return list(orders)
    try:
        cx, cy = int(center[0]), int(center[1])
    except (TypeError, ValueError, IndexError):
        return list(orders)
    if area == 1:                       # Single（Circle0 见下方半径 1）
        n = _nearest_order(conn, orders, (cx, cy))
        return [n] if n is not None else []
    if 9 <= area <= 16:                 # RectangleN = 直线
        n = max(1, area - 8)
        if caster is not None:
            sx, sy = _order_battle_pos(conn, int(caster))
            cells = _line_cells(sx, sy, cx, cy, n)
        else:
            cells = {(cx, cy)}
        return [o for o in orders
                if _order_battle_pos(conn, o) in cells]
    r = _area_radius(area)
    # 客户端 MapCircleArea：欧几里得距离 < Radius + HALF_TILE_SIZE(0.5)
    thr = float(r) + 0.5
    return [o for o in orders
            if math.hypot(_order_battle_pos(conn, o)[0] - cx,
                          _order_battle_pos(conn, o)[1] - cy) < thr]


def _resolve_targets_on_side(conn, side, skill_id, point, given=None,
                             anchor=None, caster=None):
    """按目标侧（ally/enemy/both/self）解析技能目标。

    given 非空时以客户端给的目标为准（过滤掉不存在/死亡的）。
    given 为空（103 只带点、或支援技 101 的 attackees=[]）时按
    `skill_targets.area` + 点/锚点解析。
    """
    if side == "self":
        return [int(caster)] if caster is not None else []
    base = _alive_orders_for_side(conn, side)
    g = []
    for t in (given or []):
        try:
            t = int(t)
        except (TypeError, ValueError):
            continue
        if t in base and t not in g:
            g.append(t)
    if g:
        return g
    info = _skill_target_info(skill_id)
    center = anchor
    if center is None and point:
        # `_spelling_set` 存的是 (x, y) 元组，103 的 strs 是 {"x":..,"y":..}
        # 字典——两种都要接受。旧实现只认字典，101 发动辅助アーツ时
        # point 是元组 → center 被忽略、回落到施法者位置 → ブレス/
        # シルフィード 永远以队首为中心（用户实报"总挂到队首"）。
        try:
            if isinstance(point, dict):
                center = (int(point.get("x")), int(point.get("y")))
            elif isinstance(point, (list, tuple)) and len(point) >= 2:
                center = (int(point[0]), int(point[1]))
        except (TypeError, ValueError):
            center = None
    if center is None and caster is not None:
        center = _order_battle_pos(conn, int(caster))
    return _pick_area(conn, base, center, info["area"], caster=caster)


def _resolve_skill_targets(conn, caster, skill_id, point, given=None,
                           anchor=None):
    info = _skill_target_info(skill_id)
    side = _target_side(info["select"], info["smaps"], info["cast"])
    return _resolve_targets_on_side(conn, side, skill_id, point, given,
                                    anchor, caster=caster)


def _status_cases():
    global _STATUS_CASES
    if _STATUS_CASES is None:
        import json as _j
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "status_cases.json"), encoding="utf-8") as f:
                _STATUS_CASES = _j.load(f)
        except (OSError, ValueError):
            _STATUS_CASES = {}
    return _STATUS_CASES


_SKILL_CHAINS = None


def _skill_chain(sid):
    """skill_chains.json：技能同组升级链 {grp, lv, next}（build_skill_chains）。"""
    global _SKILL_CHAINS
    if _SKILL_CHAINS is None:
        import json as _j
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "skill_chains.json"), encoding="utf-8") as f:
                _SKILL_CHAINS = _j.load(f)
        except (OSError, ValueError):
            _SKILL_CHAINS = {}
    try:
        return _SKILL_CHAINS.get(str(int(sid or 0))) or {}
    except (TypeError, ValueError):
        return {}


def _instakill_chance(skill_id):
    """即死发动率 = 基础 50% + 每技能等级 +15%（LV1=50/LV2=65/LV3=80/LV4=95）。

    依据：爆雷符系列技能说明（text 763233/763234/763235 等「LVn：追加効果の
    発生確率+15%」）。数据表没有独立的概率字段，按等级链 skill_chains.lv。"""
    lv = int(_skill_chain(skill_id).get("lv") or 1)
    return min(1.0, INSTAKILL_CHANCE + INSTAKILL_LV_BONUS * max(0, lv - 1))


_STATUS_META = None


def _status_meta():
    """status_meta.json（build_status_meta.py）：add id → case/事件/计数上限。"""
    global _STATUS_META
    if _STATUS_META is None:
        import json as _j
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "status_meta.json"), encoding="utf-8") as f:
                _STATUS_META = _j.load(f)
        except (OSError, ValueError):
            _STATUS_META = {}
    return _STATUS_META


def _status_icon_id(sid):
    """status_meta.json 里的 _iconId（0 = 无图标）。"""
    try:
        m = _status_meta().get(str(int(sid))) or {}
        return int(m.get("iconId") or 0)
    except (TypeError, ValueError):
        return 0


_PASSIVE_TEXT_EFFECTS = None


def _passive_text_effects():
    """build_passive_text_effects.py：从说明文本提取的确定性数值效果。"""
    global _PASSIVE_TEXT_EFFECTS
    if _PASSIVE_TEXT_EFFECTS is None:
        import json as _j
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "passive_text_effects.json"),
                      encoding="utf-8") as f:
                _PASSIVE_TEXT_EFFECTS = _j.load(f)
        except (OSError, ValueError):
            _PASSIVE_TEXT_EFFECTS = {}
    return _PASSIVE_TEXT_EFFECTS


_PASSIVE_TEXTS = None


def _passive_texts():
    """skill_passive_texts.json 原文（判断“味方全体”作用域用）。"""
    global _PASSIVE_TEXTS
    if _PASSIVE_TEXTS is None:
        import json as _j
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "skill_passive_texts.json"),
                      encoding="utf-8") as f:
                _PASSIVE_TEXTS = _j.load(f)
        except (OSError, ValueError):
            _PASSIVE_TEXTS = {}
    return _PASSIVE_TEXTS


def _passive_party_scope(sid):
    """该被动/Command 是否标注“味方全体/戦場の味方全体”（全队生效）。"""
    try:
        typ = int((_skill_passives().get(str(int(sid))) or {})
                  .get("type") or 0)
        if typ not in (3, 4):
            return False
        t = ((_passive_texts().get(str(int(sid))) or {}).get("note1") or "")
        lines = t.split("\n")
        first = lines[0] if lines else ""
        head = first
        # wa216（用户第 7 条：把「戦闘中の味方」这类作用域一次性匹配全）：
        # 有些 Command 的首行只有「補助クラフト（Command）：」，作用域写在
        # 第 2 行（129953-5/1298161-3/1298231-3：「戦場の味方全体に…」）。
        if not first.strip() or first.strip().endswith(("：", ":")):
            head = first + "\n" + (lines[1] if len(lines) > 1 else "")
        # 作用域写法：味方全体 / 戦場の味方(全体) / 戦闘中の味方。
        return any(tok in head for tok in
                   ("味方全体", "戦場の味方", "戦闘中の味方"))
    except Exception:
        return False


_PASSIVE_DISPLAY_ICONS = None


def _passive_display_icon_map():
    """passive_icon_status.json：效果名 → 图标 status（190xxx）。

    2026-10-24：该表原来只给具名 buff 用；现在也作为**
    被动/Command 自身的常驻图标**来源（制圧準備 / 精度向上 等）。
    名字匹配用 `_skill_base_name`（去掉 ・改/EX/極/SP/Ⅱ… 与括号）。
    """
    global _PASSIVE_DISPLAY_ICONS
    if _PASSIVE_DISPLAY_ICONS is None:
        import json as _j
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "passive_icon_status.json"),
                      encoding="utf-8") as f:
                _PASSIVE_DISPLAY_ICONS = _j.load(f)
        except (OSError, ValueError):
            _PASSIVE_DISPLAY_ICONS = {}
    return _PASSIVE_DISPLAY_ICONS


def _skill_base_name(sid):
    """技能名去掉（Passive/Command）与 ・改/EX/極/SP/Ⅱ… 后的族名。"""
    try:
        nm = BLOG.skill_name(int(sid)) or ""
    except Exception:
        nm = ""
    import re as _re
    nm = _re.sub(r"[（(][^）)]*[）)]", "", nm)
    nm = _re.sub(r"\s+", "", nm)
    for _ in range(6):
        new = _re.sub(
            r"(?:・(?:改|EX|極|SP)|Ⅱ|Ⅲ|Ⅳ|改|極|EX|SP|甲|列)$", "", nm)
        if new == nm:
            break
        nm = new
    return nm


def _passive_display_icons(conn):
    """战斗开始给被动/Command 挂**自身常驻图标**（无 add 图标的技能）。

    只处理 passive_icon_status.json 里已有映射的族名；已有 add 图标、
    或属于具名 buff（由 _named_buff_apply 动态挂）的技能跳过，避免重复。
    """
    try:
        mapping = _passive_display_icon_map() or {}
        if not mapping:
            return
        pushed = conn.state.setdefault("passive_icon_display", [])
        n_pl = len(player_starter_roles(conn))
        field = battle_order_roles(conn)[:n_pl] \
            or list(player_starter_roles(conn))
        for order, rid in enumerate(field):
            for sid in _passive_skill_ids(conn, rid):
                base = _skill_base_name(sid)
                ent = mapping.get(base)
                if not ent:
                    continue
                # 具名 buff：获得时由 _named_buff_apply 挂图标，不在这里重复。
                # command_named_buffs.json 已合并进 passive_named_buffs。
                if base in (_passive_named_buffs() or {}):
                    continue
                # 技能 add 已经带图标（如 精度向上・烈 的 Noel1）→ 不重复
                if any(int(((_status_meta().get(str(a[0])) or {})
                            .get("iconId") or 0))
                       for a in (_skill_adds().get(str(sid)) or [])):
                    continue
                st = int(ent.get("status") or 0)
                if not st:
                    continue
                if int(sid) in _passive_enemy_debuff_ids():
                    _er = _battle_mobs(conn).get("roles") or []
                    _efo = enemy_first_order(conn)
                    _hps = _mob_hp_ledger(conn)
                    for _i in range(len(_er)):
                        if 0 <= _i < len(_hps) and int(_hps[_i]) <= 0:
                            continue
                        uid = _enemy_uid(conn, _efo + _i)
                        if uid and (uid, st) not in pushed:
                            _status_append(conn, uid, st, [0] * 6)
                            pushed.append((uid, st))
                    continue
                targets = list(range(n_pl)) \
                    if _passive_party_scope(sid) else [order]
                for to in targets:
                    uid = _unit_uid(conn, to)
                    if uid and (uid, st) not in pushed:
                        _status_append(conn, uid, st, [0] * 6)
                        pushed.append((uid, st))
                try:
                    BLOG.status(
                        conn, "%s 获得被动常驻图标 status %s（%s）"
                        % (BLOG.role_name(field[order]), st, base))
                except Exception:
                    pass
    except Exception:
        pass


_PASSIVE_NAMED_BUFFS = None
_NAMED_BUFF_BY_SKILL = None


def _passive_named_buffs():
    """build_passive_named_buffs.py：具名 buff 的数值内容/触发条件。"""
    global _PASSIVE_NAMED_BUFFS
    if _PASSIVE_NAMED_BUFFS is None:
        import json as _j
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "passive_named_buffs.json"),
                      encoding="utf-8") as f:
                _PASSIVE_NAMED_BUFFS = _j.load(f)
        except (OSError, ValueError):
            _PASSIVE_NAMED_BUFFS = {}
    return _PASSIVE_NAMED_BUFFS


def _named_buff_by_skill():
    """{skill_id(str): [buff_key, ...]}，用于只触发已装备技能授予的 buff。"""
    global _NAMED_BUFF_BY_SKILL
    if _NAMED_BUFF_BY_SKILL is None:
        out = {}
        for key, ent in (_passive_named_buffs() or {}).items():
            for sid in ent.get("sources") or []:
                out.setdefault(str(int(sid)), []).append(key)
        _NAMED_BUFF_BY_SKILL = out
    return _NAMED_BUFF_BY_SKILL


_PASSIVE_ENEMY_DEBUFFS = None


def _passive_enemy_debuff_ids():
    """build_passive_enemy_debuffs.py：敌对全体+战斗开始时的被动技能集合。"""
    global _PASSIVE_ENEMY_DEBUFFS
    if _PASSIVE_ENEMY_DEBUFFS is None:
        import json as _j
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "passive_enemy_debuffs.json"),
                      encoding="utf-8") as f:
                _PASSIVE_ENEMY_DEBUFFS = set(
                    int(k) for k in _j.load(f).keys())
        except (OSError, ValueError):
            _PASSIVE_ENEMY_DEBUFFS = set()
    return _PASSIVE_ENEMY_DEBUFFS


# status 表 `_context` → 是否在战斗里显示图标（StatusContextFlag.ShowOnBattle
# = 0x80）。context 1/2/6/7/8 含 ShowOnBattle；3/4/5 只带 AddOnBattle
# （0x200）——加到状态池会出 FX，但 UIStatusIconCtrl.UpdateStatus 用
# GetStatuses(..., ShowOnBattle) 过滤，**头顶不画图标**。
# 2026-10-22 用户实报"头上没有气绝/混乱图标了，但是特效还在"：技能/工具
# 里存在同一 case 的战斗外版本（如 1001/1011 気絶、1004），挂上去就是
# 这种"有 FX 无图标"。挂到战斗单位前统一换算成 battle-visible 的同 case 版本。
_BATTLE_STATUS_CONTEXTS = {1, 2, 6, 7, 8}
# 常见异常的标准战斗版（case → status id）。同名 case 有多个战斗外/内版本时
# 用这张表钉死，避免"最小 id"选到 5（同名空名测试状态）这类冷门行。
_BATTLE_STATUS_PREF = {
    1024: 104, 1025: 105, 1040: 108, 1042: 109, 1043: 106,
    1045: 107, 1046: 101, 1047: 102, 1048: 103,
}
_STATUS_BATTLE_SAFE = None


def _battle_status_id(sid):
    """把非战斗显示用的 status id 换成同 case 的战斗版（无则原样返回）。"""
    global _STATUS_BATTLE_SAFE
    try:
        sid = int(sid or 0)
    except (TypeError, ValueError):
        return 0
    meta = _status_meta().get(str(sid)) or {}
    ctx = int(meta.get("context") or 0)
    if not meta or ctx in _BATTLE_STATUS_CONTEXTS:
        return sid
    case = int(meta.get("case") or 0)
    if not case:
        return sid
    _pref = _BATTLE_STATUS_PREF.get(case)
    if _pref:
        return int(_pref)
    if _STATUS_BATTLE_SAFE is None:
        best = {}
        for _k, _m in _status_meta().items():
            try:
                _kid = int(_k)
                _case = int(_m.get("case") or 0)
                _ctx = int(_m.get("context") or 0)
                _icon = int(_m.get("iconId") or 0)
                _name = int(_m.get("name") or 0)
            except (TypeError, ValueError):
                continue
            if not _case or _ctx not in _BATTLE_STATUS_CONTEXTS:
                continue
            # 优先：有图标 → 有正式名字（不是 20000 空名）→ id 小
            _score = (0 if _icon > 0 else 1,
                      0 if _name and _name != 20000 else 1,
                      _kid)
            if _case not in best or _score < best[_case][0]:
                best[_case] = (_score, _kid)
        _STATUS_BATTLE_SAFE = {c: v[1] for c, v in best.items()}
    return int(_STATUS_BATTLE_SAFE.get(case, sid))


# ---------------------------------------------------------------------------
# ③⁷⁹g 被动/Command 数值实装
# ---------------------------------------------------------------------------
# 背景（用户 2026-10-17："莉夏这个人物的全被动都修好了吗，根据技能描述"）：
# passive_inject 此前**只挂图标**，数值效果一条都没进战斗公式（待办
# "被动技能进模型"）。这里按 status case（客户端 StatusCase 枚举）解析：
#   516 IncreaseStr            → STR%（params[1]==2 百分比）
#   678 IncreaseCriticalExtraRate → クリティカル率+%
#   1068 IncreaseTotalDamageBySkillType → ダメージ+%（params[3]）
#   1058 ImmuneDeath           → 戦闘不能回避回数（eventCounterCap）
#   772  ImmuneMagicalDamage   → 魔法攻撃無効回数/回合（params[0]）
#   8244（case Basic）          → 一撃での戦闘不能を無効化（即死無効）
# type 4（Command/Aura）= 戦場の味方全体（持有者存活时）；type 3 = 自身。
# 微笑系（12332/11171/13471）= 味方全体ダメージ buff，走 pstatus 账本。
# ⚠️③⁹³（2026-10-22 用户第 6 条）：**伤害值不要写死**。
#   技能 add 参数才是唯一来源：
#     1322201/2/3 御伽語り・改 Ⅰ/Ⅱ/Ⅲ → add 12332 params
#       [ターン, 0, 0, ダメージ%, ダメージ%, 0] = 100/300/500%
#     1322121.. 御伽語り → add 11171 = 230%（各等级相同）
#     1322281.. 御伽語り・EX → add 13471 = 100/350/600%
#   AT/CP 在每个 smile 家族内固定（技能文本 7182131/7182181/7182281 等）：
#     微笑 10/25、微笑Ⅱ 15/30、冷血 20/40。
#   旧实现把 12332 的伤害写死 300 → 升级到 Ⅲ（500%）后面板仍是 400（100 指挥
#   +300 旧值）。现在 `_passive_fx_build` 把 params[3] 存进 `smile_dmg`，
#   `_smile_apply` 原样下发并写进 pstatus，`_smile_info` 从 pstatus 读回。
_SMILE_ATCP = {
    # status id → (AT+, CP+)
    12332: (15, 30),     # 微笑Ⅱ（御伽語り・改 系）
    11171: (10, 25),     # 微笑（御伽語り 系）
    13471: (20, 40),     # 冷血（御伽語り・EX 系）
}
_SMILE_IDS = set(_SMILE_ATCP)

# ③⁸⁷ HP 阈值发动：鋼の聖女（132871/1328171）HP≥90% → 戦闘不能回避 6 回；
# 鋼の聖女・甲（132905）HP=100% → 1 回（何度でも再獲得）。
# add 里的 case1058 是无条件标记，必须从 _passive_fx_build 排除，改由
# _passive_hp_conditions 按当前 HP% 增删。
_HP_SURVIVE_SKILLS = {
    132871: (90.0, 6),
    1328171: (90.0, 6),
    132905: (100.0, 1),
}

# ③⁸⁷ 回避成功触发（文本解析，无对应 add 触发字段）
_EVADE_QA = {142511: 40, 142512: 60, 142513: 80, 142514: 100}
_EVADE_AT = {161732, 161733, 161734}          # 回避时解除异常 + AT+30
_EVADE_CLEANSE = {160756, 160757, 160758}     # 回避时全队净化 + 心眼・EX
_EVADE_BURN = {161756, 161757, 161758}        # 回避时敌全体バーンアウト
_EVADE_RENGEKI = {
    160551: (1, "旋風・EX", True), 160552: (2, "旋風・EX", True),
    160553: (3, "旋風・EX", True),
    1604161: (1, "旋風・極", False), 1604162: (2, "旋風・極", False),
    1604163: (3, "旋風・極", False),
    1604241: (1, "旋風・SP", False), 1604242: (2, "旋風・SP", False),
    1604243: (3, "旋風・SP", False),
    11455: (1, "旋風・EX", True),
}
_EVADE_FU = {163111: 5, 163112: 5, 163113: 5}  # 風の導き中回避 → 風の守護/5t

# ③⁸⁸ 狂気（142511-4）的「傀の領域」= 被动 event23 盾（case768）：
#   13089(3回)/13090(4回)/13091(5回)/13092(6回)。
# 回避成功时刷新；被魔法攻击挡下时再獲得 3/4/5/6 回。
_KYOKI_SHIELD_ADDS = {13089, 13090, 13091, 13092}
_KYOKI_IMMUNE_KEYS = {"AT DOWN", "撃取", "撃鉄", "撃鉄・改",
                      "執念", "執念・改", "サマーバケーション"}
_STEALTH_STATUS = 11163

# ③⁸⁰ 続8（2026-10-18 用户："莉夏的核心回路解锁了一条 ability，开场 ATS
# 上升 2 回合，这个肯定是有图标的"）：核心回路 ピクシィ（quartz 1601-1605）
# 的「戦闘開始時に ATS アップ」——text 504751/504752-504756 明写：
#   1601 rank1: 1 回合 ATS+10%
#   1602 rank2: 2 回合 ATS+15%   ← 用户当前 91252
#   1603 rank3: 2 回合 ATS+20%
#   1604 rank4: 3 回合 ATS+25%
#   1605 rank5: 3 回合 ATS+30%
# 用 status 2027（case 520 IncreaseAts、icon 1022 ATS up、ctx2
# ShowOnBattle、FxOnFloatingText=53）承载图标；case_params 由我们发
# [回合, 2(百分比), 数值]。pstatus 记 left=回合数，行动结束 _status_tick
# 递减，到期 514；_sync_status_attrs 会把 ATS 绝对值推给客户端，
# player_damage 的魔法公式也会吃到这 15%（_attr_mods case 520 → attr 8）。
_MQ_ATS_STATUS = 2027

# ③⁸⁰ 続10：核心回路「戦闘開始時 ATTR+X%」通用映射。
# quartz 文本由 build_mq_effects.py 解析成 mq_effects.json；这里把属性
# 名映射到**既有状态行**（case=576 系列的 buff 图标）：
#   STR → status 1 (case 516/icon 1014)
#   DEF → status 516 (case 518/icon 1018)
#   ATS → status 2027 (case 520/icon 1022，与原ピクシィ实现同款)
#   ADF → status 520 (case 522/icon 1026)
#   SPD → status 522 (case 524/icon 1042)
# 其余属性（MAXHP/命中/回避…）尚未接线，见 MQ_EFFECTS.md 的审计表。
_MQ_ATTR_STATUS = {
    "str": (1, 516),
    "def": (516, 518),
    "ats": (_MQ_ATS_STATUS, 520),
    "adf": (520, 522),
    "spd": (522, 524),
}


def _master_quartz_ats_params(conn, uid):
    """角色当前 M 石英的「戦闘開始時 ATS+X%」→ (params, turns, quartz_id)。

    保留给旧测试/调用；实际注入已改为 `passive_inject` 里走 mq_effects
    的通用 start-stat 循环。"""
    try:
        for eff in MQ.effects_of(conn, uid):
            if eff.get("trigger") != "start":
                continue
            turns = int(eff.get("turns") or 1)
            for comp in eff.get("components") or []:
                if comp.get("kind") != "stat":
                    continue
                pct = int((comp.get("mods") or {}).get("ats") or 0)
                if pct:
                    return ([turns, 2, pct, 0, 0, 0], turns,
                            MQ.quartz_id_of(conn, uid))
    except Exception:
        pass
    return None


def _p_int(params, i):
    try:
        return int((params or [])[i] or 0)
    except (IndexError, TypeError, ValueError):
        return 0


def _passive_effect_parse(tgt, case, params):
    """把非 RoleAttribute 系的被动 status 累加到 pers/aura 效果字典。

    RoleAttribute 系（512-515 / 516-541 / 542-557 / 672-675 / 680-697 /
    706-709）已经由 _ATTR_CASE_MAP → _attr_mods / aura.attr_* 处理，
    这里只做其余 case，避免重复。
    """
    val = float(_p_int(params, 2) or _p_int(params, 1))
    if case == 260:                       # GainCp（每回合/触发回复 CP）
        tgt["cp_per_turn"] += float(_p_int(params, 1))
    elif case in (704, 705):              # TotalDamagePoint
        tgt["dmg_point"] += val if case == 704 else -val
    elif case in (710, 711):              # ElementDamage（params[1]=元素）
        el = int(_p_int(params, 1) or 0)
        tgt["elem_dmg"][el] = (tgt["elem_dmg"].get(el, 0.0)
                               + (val if case == 710 else -val))
    elif case in (712, 713):              # ElementBeingDamaged
        el = int(_p_int(params, 1) or 0)
        tgt["elem_taken"][el] = (tgt["elem_taken"].get(el, 0.0)
                                 + (val if case == 712 else -val))
    elif case == 714:
        tgt["gain_hp"] += val
    elif case == 715:
        tgt["gain_hp"] -= val
    elif case in (1062, 1063):            # SkillTarry
        st = int(_p_int(params, 1) or 0)
        el = int(_p_int(params, 2) or 0)
        rate = float(_p_int(params, 3))
        tgt["tarry"][(st, el)] = (tgt["tarry"].get((st, el), 0.0)
                                  + (rate if case == 1062 else -rate))
    elif case in (1064, 1065):            # AllElementSkillTarry
        st = int(_p_int(params, 1) or 0)
        rate = float(_p_int(params, 2))
        tgt["tarry"][(st, 0)] = (tgt["tarry"].get((st, 0), 0.0)
                                 + (rate if case == 1064 else -rate))
    elif case in (1072, 1073):            # SpellingTarry
        el = int(_p_int(params, 1) or 0)
        rate = float(_p_int(params, 2))
        tgt["spell_tarry"][el] = (tgt["spell_tarry"].get(el, 0.0)
                                  + (rate if case == 1072 else -rate))
    elif case in (1074, 1075):            # AllElementSpellingTarry
        rate = float(_p_int(params, 1))
        tgt["spell_tarry"][0] = (tgt["spell_tarry"].get(0, 0.0)
                                 + (rate if case == 1074 else -rate))
    elif case == 1081:                    # HurtConvertToHp（**受到伤害**吸收）
        # 12274 清らかなる加護・改「被ダメージを10%吸収」：被击侧把
        # 实际受到伤害的 10% 转成 HP。旧实现加到 lifesteal（出手侧），
        # 变成“打人回血”，方向反了。
        tgt["hurt_convert"] += val
    elif case == 1082:                    # DamageConvertToHpPassive
        tgt["hp_convert"] += val
    elif case == 1083:                    # DamageConvertToEpPassive
        tgt["ep_convert"] += val
    elif case == 1084:                    # DamageConvertToCpPassive
        tgt["cp_convert"] += val
    elif case == 1090:                    # IgnoreShield（params[2]=概率）
        tgt["ignore_shield"] = max(tgt["ignore_shield"],
                                   float(_p_int(params, 2)))
    elif case == 1091:                    # ExtraCritical（params[3]=追加暴击）
        tgt["extra_crit"] += float(_p_int(params, 3))
    elif case == 1070:                    # 按损失 HP 增伤
        tgt["dmg_by_lost_hp"] += float(_p_int(params, 3))
    elif case == 1068 and not tgt.get("_is_smile"):
        tgt["dmg_by_skill_type"].append(
            [int(_p_int(params, 1)), int(_p_int(params, 2)),
             float(_p_int(params, 3)), float(_p_int(params, 4))])


# 「水の聖域・改」= 被ダメージ無効 3回/Nターン（wa215/wa216）。
# 1298221/2/3（マネージメントサービス・SP Ⅰ/Ⅱ/Ⅲ）的文本效果；设计 add
# 里没有带图标的 status（14790/14800 等只是 case1 占位）。用户给的图标
# 是「水盾」（swiki 水の聖域・改）＝ status 11953：case768 / event23 /
# eventCounterCap 3 / iconId 1261 `ui_icon_state_immune_water`。
# 图标用它；实际无效判定仍按文本「被ダメージを無効化」走 case 769 账本
# （fx["shields"]，_passive_shield_take 消耗：每次 -1 + 516；耗尽 514）。
_WATER_SANCTUARY_STATUS = 11953
_WATER_SANCTUARY_PARAMS = [0, 20002, 100, 0, 0, 0]
# skill_id → 戦闘開始時付与のターン数（Ⅰ=1 / Ⅱ=2 / Ⅲ=3）
_TEXT_WATER_SANCTUARY = {1298221: 1, 1298222: 2, 1298223: 3}


def _passive_fx_build(conn):
    """解析我方先发角色的被动/Command → {"roles": {order: fx}, "auras": [...]}。"""
    out = {"roles": {}, "auras": []}
    try:
        # wa216：按换人后的实际 Order→role 映射（battle_order_roles）取，
        # 后备上场后它的被动/Command 才会算进数值层。
        _n = len(player_starter_roles(conn))
        starters = battle_order_roles(conn)[:_n] \
            or list(player_starter_roles(conn))
    except Exception:
        return out
    # 2026-11-02 玩家反馈（怪盗B 被动放替补不生效）：替补也要参与
    # 「味方全体」aura 的构建；自身数值仍只落在先发角色上。
    try:
        bench = list(bench_roles(conn))
    except Exception:
        bench = []
    _scan = list(starters) + bench
    _n_field = len(starters)
    for order, rid in enumerate(_scan):
        pers = {
            "str_pct": 0.0, "crit": 0.0, "dmg_pct": 0.0, "crit_extra": 0.0,
            "dmg_point": 0.0,
            "elem_dmg": {}, "elem_taken": {},
            "tarry": {}, "spell_tarry": {},
            "gain_hp": 0.0, "lifesteal": 0.0,
            "hp_convert": 0.0, "ep_convert": 0.0, "cp_convert": 0.0,
            # 1081 HurtConvertToHp：**受到伤害**的 % 转为 HP（被击侧）
            "hurt_convert": 0.0, "hurt_point": 0.0,
            "cp_per_turn": 0.0, "cp_per_turn_below": [],
            "on_hurt_self_at": 0, "on_hurt_self_cp": 0,
            "extra_crit": 0.0,
            # 说明文本里的「カウンター発動時 会心率/会心伤害+N%」
            "counter_crit": 0.0, "counter_crit_extra": 0.0,
            # 说明文本的常驻数值/命中时 CP+AT（163311/163348 等）
            "text_attr_pct": {}, "on_damage_cp": 0, "on_damage_at": 0,
            # 125541 系：与伤害时目标敌 CP-/自身 AT；被伤害时敌全体 CP-/AT
            "on_damage_enemy_cp": 0, "on_damage_enemy_cp_at": 0,
            "on_hurt_enemy_cp": 0, "on_hurt_cp_at": 0,
            "action_end_cp": 0,
            "on_hurt_cleanse": 0,
            # 128541 使用クラフト净化 / 120180 解除敌方 survive /
            # 160756 味方全体状态异常解除
            "on_use_cleanse": 0,
            "on_hurt_enemy_survive_clear": {},
            "party_cleanse": {},
            # 「<技能名>」使用時に敵全体 CP-N（1286191/1286271 系）
            "on_use_enemy_cp": {},
            # 133591：瞬迅剣・改 30% 必暴击 / プリズムキャリバー AT
            "force_crit_turns": 0,
            "on_use_force_crit": {}, "on_use_self_at": {},
            # 142191：战技/魔法后 15% 行动结束 AT+15
            "text_at15_chance": 0, "text_at15_at": 0,
            "text_at15_pending": False,
            "ignore_shield": 0.0, "dmg_by_lost_hp": 0.0,
            "dmg_by_skill_type": [],
            "instant_death_immune": False,
            "survive_cap": 0, "survive_left": 0, "survive_reacquire": False,
            "survive_add": 0, "survive_params": [],
            # 说明文本的「行動終了時 戦闘不能回避N回/Mターン」独立计数
            "text_survive_left": 0, "text_survive_turns": 0,
            "text_action_count": 0,
            "magic_null_cap": 0, "magic_null_left": 0,
            "magic_null_turns": 0, "magic_null_add": 0,
            "magic_null_params": [],
            # event23 被动盾/反射（768 元素/769 全/770 物理/771 物理反射/
            # 773 魔法反射）：[{add, case, cap, left, params, element}]
            "shields": [],
            "smile_id": 0, "smile_turns": 0, "smile_dmg": 0.0,
            "smile_start": False, "smile_on_craft": False,
            "rengeki": False, "rengeki_chance": 0, "rengeki_hits": 0,
            "rengeki_mult": 0, "rengeki_cp": 0, "rengeki_src": 0,
        }
        aura = {"order": order, "str_pct": 0.0, "crit": 0.0,
                "dmg_pct": 0.0, "crit_extra": 0.0,
                "dmg_point": 0.0,
                "elem_dmg": {}, "elem_taken": {},
                "tarry": {}, "spell_tarry": {},
                "gain_hp": 0.0, "lifesteal": 0.0,
                "hp_convert": 0.0, "ep_convert": 0.0, "cp_convert": 0.0,
                "hurt_convert": 0.0, "hurt_point": 0.0,
                "cp_per_turn": 0.0, "cp_per_turn_below": [],
                "on_hurt_self_at": 0, "on_hurt_self_cp": 0,
                # 2026-10-24：125541 系「補助クラフト（Passive）：味方全体」
                # 的文本效果——全体共享，每个味方各自触发。
                "on_damage_enemy_cp": 0, "on_damage_enemy_cp_at": 0,
                "on_hurt_enemy_cp": 0, "on_hurt_cp_at": 0,
                "action_end_cp": 0,
                # 2026-10-24：case1058「戦闘不能回避」も味方全体へ複製
                "survive_cap": 0, "survive_left": 0,
                "survive_add": 0, "survive_params": [],
                # 2026-11-01 用户第 6 条：case772「魔法攻撃無効」同样按
                # 作用域——「味方全体」的被动（怪盗 デンジャラストリック）
                # 要把**各自独立**的回数复制给全队，不能只落在持有者身上。
                "magic_null_cap": 0, "magic_null_left": 0,
                "magic_null_turns": 0, "magic_null_add": 0,
                "magic_null_params": [],
                "extra_crit": 0.0,
                "ignore_shield": 0.0, "dmg_by_lost_hp": 0.0,
                "dmg_by_skill_type": [], "shields": [],
                # Command/Aura 的通用属性增减（DEF/ADF/SPD/DEX/AGL/HIT…）。
                # 个人被动 typ3 的属性已由 passive_status_params → _attr_mods
                # 结算，这里只补 typ4 对味方全体的部分，避免重复计算。
                "attr_flat": {}, "attr_pct": {}}
        try:
            sids = _passive_skill_ids(conn, rid)
        except Exception:
            sids = []
        for sid in sids:
            typ = int((_skill_passives().get(str(sid)) or {})
                      .get("type") or 0)
            # 敌对全体+战斗开始时的被动：add 是敌方 debuff，不能算到
            # 自己头上（120791 公女の輝き 的 ATS-25% 曾把玩家自己削弱）。
            if int(sid) in _passive_enemy_debuff_ids():
                continue
            # wa215：水の聖域・改（被ダメージ無効3回）——文本效果，设计里
            # 没有 event23 盾的 add，这里自己落 shields 账本（图标在
            # passive_inject 里挂 status 8035）。
            _ws_turns = _TEXT_WATER_SANCTUARY.get(int(sid))
            if _ws_turns and not any(
                    int(x.get("add") or 0) == _WATER_SANCTUARY_STATUS
                    for x in (pers.get("shields") or [])):
                pers["shields"].append({
                    "add": _WATER_SANCTUARY_STATUS, "case": 769,
                    "cap": 3, "left": 3, "turns": int(_ws_turns),
                    "params": list(_WATER_SANCTUARY_PARAMS),
                    "text": "水の聖域・改"})
            # 说明文本里可确定的效果（目前：カウンター発動時の会心/暴伤）
            _te = _passive_text_effects().get(str(int(sid))) or {}
            if _te.get("counter_crit"):
                pers["counter_crit"] += float(_te["counter_crit"])
            if _te.get("counter_crit_extra"):
                pers["counter_crit_extra"] += float(
                    _te["counter_crit_extra"])
            # 護るべき絆 Ⅱ/Ⅲ：效果 2「攻撃クラフト/カウンターで敵の
            # 戦闘不能回避を発動させた時、6回の連撃（STR×5固定・減伤无视・
            # 每次 CP-10）」。数据在 _note1 文本里，没有独立的 add 字段，
            # 以前只识别了事件 20 的 smile_on_craft，漏掉了連撃。
            try:
                _nm = BLOG.skill_name(sid)
            except Exception:
                _nm = ""
            if "護るべき絆" in _nm:
                _lv = 3 if "Ⅲ" in _nm else (2 if "Ⅱ" in _nm else 1)
                pers["rengeki"] = True
                pers["rengeki_chance"] = {1: 30, 2: 50, 3: 100}[_lv]
                pers["rengeki_hits"] = 6
                pers["rengeki_mult"] = 5
                pers["rengeki_cp"] = 10
                pers["rengeki_src"] = int(sid)
            # 文本版微笑（1322111/1322191/1322271 系）：add 只有 case1，
            # 数值全在说明文本里，走和 add 版相同的 _smile_apply 通道。
            _st = (_passive_text_effects().get(str(int(sid))) or {}
                   ).get("smile_text")
            if _st and typ != 4 and not pers.get("_add_smile"):
                pers["smile_id"] = int(_st.get("status") or 0)
                pers["smile_turns"] = int(_st.get("turns") or 3)
                pers["smile_dmg"] = float(_st.get("dmg") or 0)
                pers["_text_smile"] = True
            _te_all = _passive_text_effects().get(str(int(sid))) or {}
            # 说明文本「敵にダメージを与えると CP+N、AT+M」
            _od = _te_all.get("on_damage_cp_at") or {}
            if _od:
                pers["on_damage_cp"] += int(_od.get("cp") or 0)
                pers["on_damage_at"] += int(_od.get("at") or 0)
            _clean = _te_all.get("on_hurt_cleanse") or {}
            if _clean:
                pers["on_hurt_cleanse"] += int(_clean.get("chance") or 0)
            if _te_all.get("on_use_cleanse"):
                pers["on_use_cleanse"] = 1
            _esv = _te_all.get("on_hurt_enemy_survive_clear") or {}
            if _esv:
                pers["on_hurt_enemy_survive_clear"] = dict(_esv)
            _pc = _te_all.get("party_cleanse") or {}
            if _pc:
                pers["party_cleanse"] = dict(_pc)
            _ouc = _te_all.get("on_use_enemy_cp") or {}
            if _ouc:
                pers["on_use_enemy_cp"] = {
                    "skill": _ouc.get("skill"),
                    "enemy_cp": int(_ouc.get("enemy_cp") or 0)}
            _frc = _te_all.get("on_use_force_crit") or {}
            if _frc:
                pers["on_use_force_crit"] = dict(_frc)
            _sat = _te_all.get("on_use_self_at") or {}
            if _sat:
                pers["on_use_self_at"] = dict(_sat)
            _a15 = _te_all.get("action_end_at15") or {}
            if _a15:
                pers["text_at15_chance"] += int(_a15.get("chance") or 0)
                pers["text_at15_at"] = int(_a15.get("at") or 0)
            tgt = aura if typ == 4 else pers
            # wa244：type3 里标注「味方全体」的 Passive（サポートショット /
            # 清らかなる加護 / 鉄壁の守護者 …）和 Command 一样对全队生效。
            # 属性类 case（516-541）走 passive_status_params → _attr_mods 给
            # 全队（不能再写 aura，否则非持有者双计）；**非属性数值**
            # （会心 538/678、暴伤 676、伤害% 702、1068 …）以前只写 pers，
            # 队友只拿到图标、伤害不吃加成 → 计算器（按说明文本全队生效）
            # 与实战差一截（用户实报）。这里改记 aura，由 _fx_party 给全队。
            _scope_party = _passive_party_scope(sid)
            _num_tgt = aura if (typ == 4 or _scope_party) else pers
            # 2026-10-24：本轮新增的**文本效果**（毎ターンCP / 被伤害AT·CP）
            # 按作用域记账——Command/Aura 与标注「味方全体」的 Passive 记
            # aura（_fx_party 给全队），「自身」Passive 记 pers。
            # 老的 adds/属性通道仍用上面的 tgt，避免改变既有行为。
            _text_tgt = aura if (typ == 4 or _scope_party) else pers
            # 说明文本的常驻数值（163311/163348：会心伤害/攻击战技伤害/
            # 被伤害减少；12280/142511：攻击战技伤害）。wa226：会心伤害/
            # 攻击战技伤害按作用域记（味方全体 → aura，全队吃）；
            # text_attr_pct 仍记 pers——aura 的 attr_pct 对持有者会被
            # _fx_party(exclude) 跳过，改存会丢掉持有者自己的那份。
            _ts = _te_all.get("text_stats") or {}
            if _ts:
                if _ts.get("crit_extra"):
                    _text_tgt["crit_extra"] += float(_ts["crit_extra"])
                for _row in _ts.get("dmg_rows") or []:
                    try:
                        _text_tgt["dmg_by_skill_type"].append(
                            [int(_row[0]), int(_row[1]),
                             float(_row[2]), float(_row[3])])
                    except (TypeError, ValueError, IndexError):
                        pass
                for _k, _v in (_ts.get("attr_pct") or {}).items():
                    try:
                        _kk = int(_k)
                    except (TypeError, ValueError):
                        continue
                    pers["text_attr_pct"][_kk] = (
                        float(pers["text_attr_pct"].get(_kk) or 0)
                        + float(_v))
            # 2026-10-24：文本「毎ターンCP+N」（制圧準備 / バレットレイン系）。
            # 制圧準備 Ⅰ-Ⅲ 还有「行動開始時にCPがN未満」条件 → 记入 below 列表，
            # 由 _cp_turn_gain 按当前 CP 判断。
            _tcp = int(_te_all.get("turn_cp") or 0)
            if _tcp:
                _tcb = int(_te_all.get("turn_cp_below") or 0)
                if _tcb:
                    _text_tgt.setdefault("cp_per_turn_below", []).append(
                        [int(_tcb), int(_tcp)])
                else:
                    _text_tgt["cp_per_turn"] += float(_tcp)
            # 2026-10-24：文本「ダメージを受ける度にAT+N/CP+M」
            # （ノエル 精度向上 4 条）。被伤害时由 _apply_player_damage 结算。
            _ha = int(_te_all.get("on_hurt_self_at") or 0)
            _hc = int(_te_all.get("on_hurt_self_cp") or 0)
            if _ha:
                _text_tgt["on_hurt_self_at"] += _ha
            if _hc:
                _text_tgt["on_hurt_self_cp"] += _hc
            # 125541 系「泰斗流奥義皆伝」：与伤害时敌CP-/自身AT、
            # 被伤害时敌全体CP-/自身AT、行动结束自身CP+。
            # 原文首行是「補助クラフト（Passive）：味方全体」→
            # 全队共享，每个味方各自触发（2026-10-24 用户：
            # "第2条有实装到队友身上吗，怎么只见雾香一个人AT UP"）。
            _edc = _te_all.get("on_damage_enemy_cp") or {}
            if _edc:
                _text_tgt["on_damage_enemy_cp"] += int(
                    _edc.get("enemy_cp") or 0)
                _text_tgt["on_damage_enemy_cp_at"] += int(
                    _edc.get("at") or 0)
            _ehc = _te_all.get("on_hurt_enemy_cp") or {}
            if _ehc:
                _text_tgt["on_hurt_enemy_cp"] += int(
                    _ehc.get("enemy_cp") or 0)
                _text_tgt["on_hurt_cp_at"] += int(_ehc.get("at") or 0)
            _aecp = _te_all.get("action_end_cp") or {}
            if _aecp:
                _text_tgt["action_end_cp"] += int(_aecp.get("cp") or 0)
            adds = _skill_adds().get(str(sid)) or []
            has_ev20 = False
            for add_id, params, _r in adds:
                aid = int(add_id)
                meta = _status_meta().get(str(aid)) or {}
                case = int(meta.get("case")
                           or _status_cases().get(str(aid)) or 0)
                _ev = int(meta.get("event") or 0)
                if _ev == 20:
                    has_ev20 = True
                if case == 516:
                    tgt["str_pct"] += float(_p_int(params, 2))
                elif case in (538, 678):
                    # 538 IncreaseCritical（被动常用）/ 678 ExtraRate
                    _num_tgt["crit"] += float(_p_int(params, 2)
                                              or _p_int(params, 1))
                elif case in (539, 679):
                    _num_tgt["crit"] -= float(_p_int(params, 2)
                                              or _p_int(params, 1))
                elif case in (676, 677):
                    # クリティカルダメージ（会心ダメ）+/-
                    _v = float(_p_int(params, 2) or _p_int(params, 1))
                    _num_tgt["crit_extra"] += _v if case == 676 else -_v
                elif case == 702:
                    # 与ダメージ +%（TotalDamageRate）
                    _num_tgt["dmg_pct"] += float(_p_int(params, 2)
                                                or _p_int(params, 1))
                elif case == 1068:
                    if aid in _SMILE_IDS:
                        if typ != 4:
                            pers["smile_id"] = aid
                            pers["_add_smile"] = True
                            pers["smile_turns"] = (_p_int(params, 0) or 3)
                            # ③⁹³：伤害值来自技能 add 参数（100/300/500…）
                            pers["smile_dmg"] = float(
                                _p_int(params, 3) or _p_int(params, 4))
                            # wa244：微笑 add 本身也是 case1068；「味方全体」
                            # 的非属性通道已改记 _num_tgt(aura)，标记也要
                            # 跟着走，否则 _passive_effect_parse 会把微笑
                            # 的 100% 当成普通伤害行再计一次。
                            _num_tgt["_is_smile"] = True
                    # 非微笑系 1068：[_伤害类型, _技能类型, min, max]
                    # 交给 _passive_effect_parse 按技能类型条件结算。
                elif case == 1058:
                    # ③⁸⁷ 鋼の聖女系是 HP 阈值发动，add 里的 1058 只是
                    # 标记；不能在战斗开始无条件获得。交由
                    # _passive_hp_conditions 按当前 HP% 增删。
                    if int(sid) in _HP_SURVIVE_SKILLS:
                        continue
                    # 回数来源：eventCounterCap 优先；没有时用 params[0]
                    # （1202151 绝対戒滅刃：status 13083 cap=0、params[0]=3）。
                    cap = int(meta.get("eventCounterCap") or 0)
                    if not cap:
                        cap = int(_p_int(params, 0) or 1)
                    _text_tgt["survive_cap"] = max(
                        _text_tgt["survive_cap"], cap)
                    _text_tgt["survive_left"] = max(
                        _text_tgt["survive_left"], cap)
                    _text_tgt["survive_add"] = aid
                    _text_tgt["survive_params"] = [
                        int(x) for x in (params or [])]
                elif case == 772:
                    # 2026-11-01 用户第 6 条：按作用域记账——「味方全体」
                    # 被动/Command 记 aura，构建期再复制给每个上场味方
                    # （各自独立回数）；「自身」被动仍记 pers。
                    cap = int(meta.get("eventCounterCap") or 1)
                    _t772 = _num_tgt
                    _t772["magic_null_cap"] = max(
                        _t772["magic_null_cap"], cap)
                    _t772["magic_null_left"] = max(
                        _t772["magic_null_left"], cap)
                    _t772["magic_null_turns"] = max(
                        _t772["magic_null_turns"], _p_int(params, 0))
                    _t772["magic_null_add"] = aid
                    _t772["magic_null_params"] = [int(x) for x in
                                                  (params or [])]
                elif _ev == 23 and case in (768, 769, 770, 771, 773):
                    # 被伤害时发动的被动盾/反射。回数 = eventCounterCap，
                    # 没有时用 params[0]；768 的 params[1] = 20000+元素
                    # （20059 表示全元素）。
                    _cap = int(meta.get("eventCounterCap") or 0)
                    if not _cap:
                        _cap = int(_p_int(params, 0) or 1)
                    if not any(s.get("add") == aid
                               for s in _num_tgt["shields"]):
                        _num_tgt["shields"].append({
                            "add": aid, "case": case, "cap": _cap,
                            "left": _cap,
                            "element": (_p_int(params, 1) if case == 768
                                        else 0),
                            "params": [int(x) for x in (params or [])],
                        })
                elif typ == 4 and case in _ATTR_CASE_MAP:
                    # Command/Aura 的通用属性效果：给场上有该 aura 的
                    # 味方全体加 flat/pct（`_fx_party` 合并，个人 typ3
                    # 不在此重复——它已经走 passive_status_params）。
                    _attr, _sign = _ATTR_CASE_MAP[case]
                    _vt = _p_int(params, 1)
                    _val = _p_int(params, 2)
                    if _val:
                        _v = float(_sign * _val)
                        if _attr in _RATE_ATTRS or _vt == 2:
                            aura["attr_pct"][_attr] = (
                                aura["attr_pct"].get(_attr, 0.0) + _v)
                        else:
                            aura["attr_flat"][_attr] = (
                                aura["attr_flat"].get(_attr, 0.0) + _v)
                if case == 1080:
                    # クリティカルダメージ（被动/Command 也）。wa226：
                    # 按作用域——「味方全体」Passive 记 aura（全队吃），
                    # 「自身」仍记 pers。
                    _text_tgt["crit_extra"] += float(_p_int(params, 2)
                                                     or _p_int(params, 1))
                _passive_effect_parse(_num_tgt, case, params)
                if aid == 8244:          # 一撃での戦闘不能を無効化
                    pers["instant_death_immune"] = True
                if aid in (12342, 12345, 12313, 13507, 13508):
                    pers["survive_reacquire"] = True
            if has_ev20 and typ != 4:
                # 護るべき絆系：使用クラフト时给味方全体刷微笑
                pers["smile_on_craft"] = True
        if pers["smile_id"]:
            if pers.get("_text_smile"):
                # 文本版微笑原文是「クラフトを使用すると…付与」
                pers["smile_on_craft"] = True
            # add 版（御伽語り系）仍是战斗开始发动；同一角色两套都有时
            #（莉夏 62112 = 1322193 護るべき絆 + 1322203 御伽語り）两者并存。
            if not pers.get("_text_smile") or pers.get("_add_smile"):
                pers["smile_start"] = True
        if order < _n_field and any(
                v for k, v in pers.items()
                if k not in ("survive_add", "survive_params",
                             "magic_null_add", "magic_null_params",
                             "smile_id", "smile_turns")):
            out["roles"][str(order)] = pers
        # Aura 的“是否有内容”必须覆盖全部效果字段——只写 str/crit/dmg
        # 会漏掉只带 1068（62006 殺戮の狂気・極）、ignore_shield / 盾
        # （99998 無限への挑戦）的 Command，整条 aura 被丢弃。
        if order < _n_field:
            if any(aura.get(k) for k in (
                    "str_pct", "crit", "dmg_pct", "crit_extra", "dmg_point",
                    "gain_hp", "lifesteal", "cp_per_turn",
                    "cp_per_turn_below",
                    "on_hurt_self_at", "on_hurt_self_cp", "extra_crit",
                    "on_damage_enemy_cp", "on_damage_enemy_cp_at",
                    "on_hurt_enemy_cp", "on_hurt_cp_at", "action_end_cp",
                    "survive_cap", "survive_left", "magic_null_cap",
                    "ignore_shield", "dmg_by_lost_hp", "hp_convert",
                    "ep_convert", "cp_convert", "hurt_convert",
                    "hurt_point", "dmg_by_skill_type", "shields",
                    "attr_flat", "attr_pct")):
                out["auras"].append(aura)
        else:
            # 2026-11-02：替补只贡献**防御型**「味方全体」效果（怪盗B
            # デンジャラストリック 魔法无效 3 次 / 戦闘不能回避 / 盾）。
            # 属性与伤害光环（crit/STR%/1068）仍只由先发生效——否则
            # 后排会改面板数值和伤害公式（damage_calc_parity G3）。
            _baura = {"order": order}
            for _k in ("magic_null_cap", "magic_null_left",
                       "magic_null_turns", "magic_null_add",
                       "magic_null_params", "survive_cap",
                       "survive_left", "survive_add", "survive_params"):
                if aura.get(_k):
                    _baura[_k] = aura[_k]
            if aura.get("shields"):
                _baura["shields"] = list(aura["shields"])
            if any(_baura.get(k) for k in (
                    "magic_null_cap", "survive_cap", "shields")):
                out["auras"].append(_baura)
    # 2026-10-24：case1058「戦闘不能回避」按 aura 复制给全队（各自独立次数）。
    # 125541「泰斗流奥義皆伝」= 補助クラフト（Passive）：味方全体，
    # passive_inject 本来就把图标挂到全队，但计数此前只落在持有者身上。
    for _a in out.get("auras") or []:
        _cap = int(_a.get("survive_cap") or 0)
        if not _cap:
            continue
        _add = int(_a.get("survive_add") or 0)
        _prm = [int(x) for x in (_a.get("survive_params") or [])]
        for _o in range(_n_field):
            _p = out["roles"].setdefault(str(_o), {})
            _p["survive_cap"] = max(int(_p.get("survive_cap") or 0),
                                    _cap)
            _p["survive_left"] = max(int(_p.get("survive_left") or 0),
                                     _cap)
            if _add and not int(_p.get("survive_add") or 0):
                _p["survive_add"] = _add
                _p["survive_params"] = _prm
    # 2026-11-01 用户第 6 条：case772「魔法攻撃無効」按 aura 复制给全队
    # （怪盗 デンジャラストリック「味方全体・3回まで無効化」此前只有持有者
    # 吃到，队友只有图标）。各自独立回数，与 UI 的 EventCounter 一致。
    for _a in out.get("auras") or []:
        _cap = int(_a.get("magic_null_cap") or 0)
        if not _cap:
            continue
        _add = int(_a.get("magic_null_add") or 0)
        _prm = [int(x) for x in (_a.get("magic_null_params") or [])]
        _turns = int(_a.get("magic_null_turns") or 0)
        for _o in range(_n_field):
            _p = out["roles"].setdefault(str(_o), {})
            _p["magic_null_cap"] = max(
                int(_p.get("magic_null_cap") or 0), _cap)
            _p["magic_null_left"] = max(
                int(_p.get("magic_null_left") or 0), _cap)
            _p["magic_null_turns"] = max(
                int(_p.get("magic_null_turns") or 0), _turns)
            if _add and not int(_p.get("magic_null_add") or 0):
                _p["magic_null_add"] = _add
                _p["magic_null_params"] = _prm
    # Command/Aura 的 event23 盾：复制给每个上场味方（各自独立次数）。
    # `_fx_party` 不转发 shields，所以必须在构建期落到每个 role 的 fx。
    for _a in out.get("auras") or []:
        _sh = _a.get("shields") or []
        if not _sh:
            continue
        for _o in range(_n_field):
            _pers = out["roles"].setdefault(str(_o), {"shields": []})
            _pers.setdefault("shields", [])
            for _s in _sh:
                if not any(int(x.get("add") or 0) == int(_s.get("add") or 0)
                           for x in _pers["shields"]):
                    _pers["shields"].append(dict(_s))
    # 说明文本的「戦闘開始時に1回だけ致死耐え」（survive_passive）。
    # 不进状态图标，纯文本计数，由 _apply_player_damage 消费。
    for _o, _rid in enumerate(starters):
        try:
            _sids = _passive_skill_ids(conn, _rid)
        except Exception:
            continue
        for _sid in _sids:
            _ent = _passive_text_effects().get(str(int(_sid))) or {}
            for _ef in _ent.get("survive_passive") or []:
                if (_ef.get("target") or "self") == "party":
                    _tgts = list(range(len(starters)))
                else:
                    _tgts = [_o]
                for _t_o in _tgts:
                    _p = out["roles"].setdefault(str(_t_o), {})
                    _tt = max(0, int(_ef.get("turns") or 0))
                    _old_left = int(_p.get("text_survive_left") or 0)
                    if _old_left <= 0:
                        # 首次授予（默认 0 不能被当成“永续”）
                        _p["text_survive_left"] = int(
                            _ef.get("count") or 1)
                        _p["text_survive_turns"] = _tt
                    else:
                        _p["text_survive_left"] = max(
                            _old_left, int(_ef.get("count") or 1))
                        _ot = int(_p.get("text_survive_turns") or 0)
                        _p["text_survive_turns"] = (
                            0 if (_ot == 0 or _tt == 0)
                            else max(_ot, _tt))
    return out


def _fx_role(conn, order):
    """该 Order 的个人被动数值（未构建/无被动 → {}）。"""
    return (((conn.state.get("passive_fx") or {}).get("roles") or {})
            .get(str(int(order))) or {})


def _fx_mut(conn, order):
    """取得/创建该 Order 的可写被动账本（用于文本效果授予的临时计数）。"""
    pfx = conn.state.setdefault("passive_fx", {})
    roles = pfx.setdefault("roles", {})
    return roles.setdefault(str(int(order)), {})


def _grant_text_survive(conn, order, count, turns):
    """说明文本的「戦闘不能回避N回/Mターン」：计入独立文本计数器。"""
    fx = _fx_mut(conn, int(order))
    count = max(0, int(count or 0))
    turns = max(0, int(turns or 0))     # 0 = 永续计数（无 /Mターン）
    old = int(fx.get("text_survive_left") or 0)
    if old <= 0:
        # 已到期/已耗尽 → 按本次授予重置回合，别继承旧的长回合数
        fx["text_survive_left"] = count
        fx["text_survive_turns"] = turns
    else:
        fx["text_survive_left"] = max(old, count)
        _ot = int(fx.get("text_survive_turns") or 0)
        # 任一边为永续（0）→ 合并后仍永续
        if _ot == 0 or turns == 0:
            fx["text_survive_turns"] = 0
        else:
            fx["text_survive_turns"] = max(_ot, turns)
    _status_log(conn, "> [被动] Order %s 获得 戦闘不能回避 %s回/%s"
                "（说明文本效果，剩余 %s）"
                % (order, count,
                   ("%s回合" % turns) if turns > 0 else "永续",
                   fx["text_survive_left"]))


def _grant_text_shield(conn, order, uses, turns, name):
    """说明文本的具名护盾（アリス/ブロッサム/ステラ/トゥインクル/フォース）。

    以事件23 的 case 769（全伤害无效）承载，add=0（没有状态图标），
    同名护盾刷新次数/回合。
    """
    fx = _fx_mut(conn, int(order))
    shs = fx.setdefault("shields", [])
    uses = max(1, int(uses or 1))
    turns = max(1, int(turns or 1))
    for sh in shs:
        if sh.get("text") == name:
            sh["left"] = max(int(sh.get("left") or 0), uses)
            sh["cap"] = max(int(sh.get("cap") or 0), uses)
            sh["turns"] = max(int(sh.get("turns") or 0), turns)
            break
    else:
        shs.append({"add": 0, "case": 769, "cap": uses, "left": uses,
                    "turns": turns, "element": 0, "text": name})
    _status_log(conn, "> [被动] Order %s 获得「%s」%s回/%s回合"
                "（说明文本护盾）" % (order, name, uses, turns))


def _text_on_use_enemy_cp(conn, order, skill_id):
    """「<技能名>」を使用する時、敵全体 CP-N（1286191/1286271 系）。"""
    fx = _fx_role(conn, order)
    eff = fx.get("on_use_enemy_cp") or {}
    if not eff:
        return 0
    try:
        nm = _battle_skill_name(skill_id)
    except Exception:
        return 0
    if nm != eff.get("skill"):
        return 0
    n = int(eff.get("enemy_cp") or 0)
    if n <= 0:
        return 0
    efo = enemy_first_order(conn)
    hps = _mob_hp_ledger(conn)
    for o in enemy_orders(conn):
        idx = o - efo
        if 0 <= idx < len(hps) and float(hps[idx] or 0) > 0:
            _cp_add(conn, o, -n, show="loss")
    _status_log(conn, "> [被动] Order %s 使用「%s」 → 敌全体 CP-%s"
                % (order, nm, n))
    return n


def _named_order_alive(conn, order):
    """该 Order 是否存活（我方 role_hp / 敌方 mob_hp）。"""
    try:
        order = int(order)
        if _is_enemy(conn, order):
            idx = order - enemy_first_order(conn)
            hps = conn.state.get("mob_hp") or []
            return 0 <= idx < len(hps) and int(hps[idx] or 0) > 0
        rh = conn.state.get("role_hp") or []
        return 0 <= order < len(rh) and int(rh[order] or 0) > 0
    except Exception:
        return False


def _named_uid(conn, order):
    """具名 buff 图标用的 uid：我方 role-local / 敌方 enemy_roles.uid。"""
    return _unit_uid(conn, int(order)) or _enemy_uid(conn, int(order))


def _named_buff_remove(conn, order, key):
    """从该 Order 移除一个具名 buff（含图标 514）。"""
    fx = _fx_role(conn, int(order))
    lst = fx.get("named_buffs") or []
    keep, removed = [], None
    for b in lst:
        if b.get("key") == key:
            removed = b
        else:
            keep.append(b)
    if removed is None:
        return False
    fx["named_buffs"] = keep
    icon_sid = int(((_passive_named_buffs() or {}).get(key) or {})
                   .get("icon_status") or 0)
    if icon_sid and removed.get("icon_pushed"):
        uid = _named_uid(conn, int(order))
        if uid:
            _status_remove(conn, uid, icon_sid)
            track = conn.state.get("named_icon_status") or []
            conn.state["named_icon_status"] = [
                x for x in track if x != (uid, icon_sid)]
            try:
                conn.state.setdefault("pending_status_remove", []).append(
                    (int(order), icon_sid, [0, 0, 0, 0, 0, 0]))
            except Exception:
                pass
    return True


def _kyoki_domain_active(conn, order):
    """該 Order 的傀の領域（event23 盾 13089-13092）是否仍有效。"""
    try:
        fx = _fx_role(conn, int(order)) or {}
        for sh in fx.get("shields") or []:
            if int(sh.get("add") or 0) in _KYOKI_SHIELD_ADDS \
                    and int(sh.get("left") or 0) > 0:
                return True
    except Exception:
        pass
    return False


def _kyoki_refresh_domain(conn, order, skill_id=None):
    """刷新傀の領域：按技能版本 3/4/5/6 回・3 ターン。"""
    try:
        fx = _fx_mut(conn, int(order))
        cap = {142511: 3, 142512: 4, 142513: 5, 142514: 6}.get(
            int(skill_id or 0), 6)
        add = {3: 13089, 4: 13090, 5: 13091, 6: 13092}[cap]
        found = False
        for sh in fx.get("shields") or []:
            if int(sh.get("add") or 0) in _KYOKI_SHIELD_ADDS:
                sh["left"] = int(sh.get("cap") or cap)
                sh["cap"] = max(int(sh.get("cap") or cap), cap)
                sh["turns"] = 3
                found = True
        if not found:
            fx.setdefault("shields", []).append({
                "add": add, "case": 768, "cap": cap, "left": cap,
                "turns": 3, "element": 20059})
        # G：解除 AT DOWN/撃取/撃鉄/執念/サマーバケーション
        for _k in list(_KYOKI_IMMUNE_KEYS):
            _named_buff_remove(conn, int(order), _k)
        _status_log(conn, "> [被动] Order %s 刷新傀の領域 %s 回/3t"
                    % (order, cap))
    except Exception:
        pass


def _apply_stealth(conn, order):
    """③⁸⁸ ステルス：case1049 status 11163（敌 AI 选靶会跳过）。"""
    try:
        order = int(order)
        if _is_enemy(conn, order):
            return
        uid = _unit_uid(conn, order)
        if not uid:
            return
        seq = (conn.state.setdefault("pstatus", {})
               .setdefault(str(order), []))
        for it in seq:
            if int(it.get("id") or 0) == _STEALTH_STATUS:
                it["left"] = max(int(it.get("left") or 0), 3)
                it["fresh"] = True
                return
        seq.append({"id": _STEALTH_STATUS, "case": 1049,
                    "params": [3, 0, 0, 0, 0, 0], "left": 3})
        _status_append(conn, uid, _STEALTH_STATUS,
                       [3, 0, 0, 0, 0, 0])
        _status_log(conn, "> [状态] Order %s 获得ステルス（case1049）"
                    % order)
    except Exception:
        pass


def _remove_stealth(conn, order):
    try:
        order = int(order)
        seq = ((conn.state.get("pstatus") or {}).get(str(order)) or [])
        keep = [it for it in seq
                if int(it.get("id") or 0) != _STEALTH_STATUS]
        if len(keep) == len(seq):
            return
        pstat = conn.state.setdefault("pstatus", {})
        if keep:
            pstat[str(order)] = keep
        else:
            pstat.pop(str(order), None)
        uid = _unit_uid(conn, order)
        if uid:
            _status_remove(conn, uid, _STEALTH_STATUS)
        _status_log(conn, "> [状态] Order %s 的ステルス解除" % order)
    except Exception:
        pass


def _named_buff_apply_one(conn, order, key, ent, eff, turns, src_skill=None):
    """给单个 Order 授予/刷新具名 buff（我方或敌方共用）。"""
    o = int(order)
    if not _named_order_alive(conn, o):
        return 0
    # ③⁸⁸ 傀の領域 G：AT DOWN/撃取/撃鉄/執念/サマーバケーション 无效
    if key in _KYOKI_IMMUNE_KEYS and _kyoki_domain_active(conn, o):
        _status_log(conn, "> [被动] Order %s 的傀の領域 无效化「%s」"
                    % (o, key))
        return 0
    fx = _fx_mut(conn, o)
    lst = fx.setdefault("named_buffs", [])
    icon_sid = int(ent.get("icon_status") or 0)
    icon_spid = int(ent.get("icon_sprite_id") or 0)
    b = None
    for _b in lst:
        if _b.get("key") == key:
            _b["turns"] = max(int(_b.get("turns") or 0), int(turns))
            _b["effects"] = eff
            b = _b
            break
    if b is None:
        b = {"key": key, "name": ent.get("name") or key,
             "turns": int(turns), "effects": eff,
             "icon_pushed": False, "icon_sprite_id": icon_spid}
        lst.append(b)
        # ③⁸⁴ 新获得：推图标 status（513）。刷新时不重推。
        # ⚠️ 不能按“同图标”去重：不同 buff 可以共用同一张图
        # （如時之領域A/B），功能不同、必须各显示一个图标。
        # 只有同一个 buff key 才算重复（上面的刷新分支）。
        if icon_sid:
            uid = _named_uid(conn, o)
            if uid:
                _status_append(conn, uid, icon_sid, [0, 0, 0, 0, 0, 0])
                b["icon_pushed"] = True
                _track = conn.state.setdefault("named_icon_status", [])
                if (uid, icon_sid) not in _track:
                    _track.append((uid, icon_sid))
    # survive / shield 立即落到现有账本（目前均为我方）
    sv = eff.get("survive")
    if sv:
        _grant_text_survive(conn, o, sv.get("count") or 1,
                            sv.get("turns") or 0)
    sh = eff.get("shield")
    if sh:
        _grant_text_shield(conn, o, sh.get("uses") or 1,
                           sh.get("turns") or 1,
                           (ent.get("name") or key) + "シールド")
    # 撃鉄/シークレットコード：解除目标的戦闘不能回避
    if eff.get("survive_clear") and ent.get("command") \
            and _is_enemy(conn, o):
        _enemy_survive_clear_one(conn, o)
    # 断気：解除指定具名 buff
    for _rk in eff.get("remove_keys") or []:
        _named_buff_remove(conn, o, _rk)
    # 领域/回避/多段/EP 等尚未建模的条款：只记日志，避免静默丢失
    for _uk in ("domain_remove", "evade_clear"):
        if eff.get(_uk):
            _status_log(conn, "> [指挥] 「%s」的 %s=%s 尚未建模（仅记录）"
                        % (ent.get("name") or key, _uk, eff.get(_uk)))
    if eff.get("multi_down"):
        _status_log(conn, "> [指挥] 「%s」多段-或連撃- 尚未建模（%s）"
                    % (ent.get("name") or key, eff.get("multi_down")))
    if eff.get("art_ep_pct"):
        _status_log(conn, "> [指挥] 「%s」アーツEP消耗+%s%% 尚未建模"
                          "（敌方 EP 不记账）"
                    % (ent.get("name") or key, eff.get("art_ep_pct")))
    return 1


def _named_buff_grant(conn, order, key, src_skill=None, effects=None):
    """授予一个具名 buff（傀儡の守護/白銀の守護 等）。

    effects 非 None 时只授予这批数值（battle_start 型与 add 对账后的差值）。
    """
    ent = (_passive_named_buffs() or {}).get(key) or {}
    if not ent:
        return 0
    turns = max(1, int(ent.get("turns") or 1))
    eff = effects if effects is not None else (ent.get("effects") or {})
    if (ent.get("target") or "self") == "party":
        targets = list(range(len(player_starter_roles(conn))))
    else:
        targets = [int(order)]
    n = 0
    for o in targets:
        n += _named_buff_apply_one(conn, o, key, ent, eff, turns, src_skill)
    if n:
        _status_log(conn, "> [被动] 获得具名 buff「%s」%s 回合（%s 人，"
                          "来源技能 %s）"
                    % (ent.get("name") or key, turns, n, src_skill or "-"))
    return n


def _named_buff_grant_to(conn, order, key, src_skill=None, effects=None,
                         turns=None):
    """指定单个 Order（可为敌方）授予具名 buff。"""
    ent = (_passive_named_buffs() or {}).get(key) or {}
    if not ent:
        return 0
    t = max(1, int(turns if turns is not None
                   else (ent.get("turns") or 1)))
    eff = effects if effects is not None else (ent.get("effects") or {})
    n = _named_buff_apply_one(conn, order, key, ent, eff, t, src_skill)
    if n:
        _status_log(conn, "> [指挥] 对 %s 施加「%s」%s 回合（来源技能 %s）"
                    % (_battle_name(conn, int(order)),
                       ent.get("name") or key, t, src_skill or "-"))
    return n


def _named_buff_tick(conn, order):
    """具名 buff 按持有者行动结束回卷。

    ③⁸⁵：敌方 Command debuff 也走同一账本（_fx_mut 以 order 为键）；
    图标 uid 必须回落到 _enemy_uid，否则 514/515 会挂到不存在的单位。
    refresh 型（ヘビースノー/プレッシャー/サンシャインクラッド）在持有者
    每次行动结束时把回合数刷回定义值。
    """
    fx = _fx_role(conn, order)
    lst = fx.get("named_buffs") or []
    if not lst:
        return
    ent_all = _passive_named_buffs() or {}
    keep = []
    for b in lst:
        ent = ent_all.get(b.get("key")) or {}
        b["turns"] = int(b.get("turns") or 0) - 1
        if b["turns"] > 0:
            if (b.get("effects") or {}).get("refresh") \
                    and _named_order_alive(conn, int(order)):
                b["turns"] = max(int(b["turns"]),
                                 max(1, int(ent.get("turns") or 1)))
            keep.append(b)
            icon_sid = int(ent.get("icon_status") or 0)
            if icon_sid and b.get("icon_pushed"):
                uid = _named_uid(conn, int(order))
                if uid:
                    _status_tick_push(conn, uid, icon_sid)
        else:
            _status_log(conn, "> [被动] Order %s 的具名 buff「%s」到期"
                        % (order, b.get("name") or b.get("key")))
            # ③⁸⁸ 狂気 到期 → ステルス解除
            if b.get("key") == "狂気":
                _remove_stealth(conn, int(order))
            # ③⁸⁴ 到期：撤掉图标 status（514；随下个攻击包清头顶 FX）
            icon_sid = int(ent.get("icon_status") or 0)
            if icon_sid and b.get("icon_pushed"):
                uid = _named_uid(conn, int(order))
                if uid:
                    _status_remove(conn, uid, icon_sid)
                    track = conn.state.get("named_icon_status") or []
                    conn.state["named_icon_status"] = [
                        x for x in track if x != (uid, icon_sid)]
                    try:
                        conn.state.setdefault(
                            "pending_status_remove", []).append(
                                (int(order), icon_sid,
                                 [0, 0, 0, 0, 0, 0]))
                    except Exception:
                        pass
    fx["named_buffs"] = keep


def _named_buff_agg(conn, order):
    """聚合当前生效的具名 buff 数值（我方 buff + 敌方 Command debuff）。"""
    out = {"attr_pct": {}, "attr_flat": {},
           "crit": 0.0, "crit_extra": 0.0, "crit_extra_taken": 0.0,
           "dmg_pct": 0.0, "dmg_rows": [], "on_damage_cp": 0,
           "on_hurt_cp": 0, "action_end_cp": 0,
           "dmg_reduce_ignore": 0.0, "dmg_reduce_ignore_arts": 0.0,
           "domain_pierce": 0.0,
           "pursuit": [],
           "gain_hp": 0.0, "force_crit_taken": False,
           "stun": False, "cp_reduce_block": False, "cp_gain_block": False,
           "block_craft": False, "block_arts": False,
           "art_cast_pct": 0.0, "art_ep_pct": 0.0, "art_delay_pct": 0.0,
           "delay_pct": 0.0,
           "multi_down": 0, "rengeki_down": 0, "refresh": False}
    fx = _fx_role(conn, order)
    for b in fx.get("named_buffs") or []:
        eff = b.get("effects") or {}
        for _key in ("attr_pct", "attr_flat"):
            for k, v in (eff.get(_key) or {}).items():
                try:
                    kk = int(k)
                except (TypeError, ValueError):
                    continue
                out[_key][kk] = out[_key].get(kk, 0.0) + float(v)
        out["crit"] += float(eff.get("crit") or 0)
        out["crit_extra"] += float(eff.get("crit_extra") or 0)
        out["crit_extra_taken"] += float(eff.get("crit_extra_taken") or 0)
        out["dmg_pct"] += float(eff.get("dmg_pct") or 0)
        for row in eff.get("dmg_rows") or []:
            try:
                out["dmg_rows"].append([int(row[0]), int(row[1]),
                                        float(row[2]), float(row[3])])
            except (TypeError, ValueError, IndexError):
                pass
        out["on_damage_cp"] += int(eff.get("on_damage_cp") or 0)
        out["on_hurt_cp"] += int(eff.get("on_hurt_cp") or 0)
        out["action_end_cp"] += int(eff.get("action_end_cp") or 0)
        out["dmg_reduce_ignore"] = max(
            out["dmg_reduce_ignore"],
            float(eff.get("dmg_reduce_ignore") or 0))
        out["dmg_reduce_ignore_arts"] = max(
            out["dmg_reduce_ignore_arts"],
            float(eff.get("dmg_reduce_ignore_arts") or 0))
        out["domain_pierce"] = max(
            out["domain_pierce"], float(eff.get("domain_pierce") or 0))
        out["gain_hp"] += float(eff.get("gain_hp") or 0)
        out["force_crit_taken"] = bool(
            out["force_crit_taken"] or eff.get("force_crit_taken"))
        out["stun"] = bool(out["stun"] or eff.get("stun"))
        out["cp_reduce_block"] = bool(
            out["cp_reduce_block"] or eff.get("cp_reduce_block"))
        out["cp_gain_block"] = bool(
            out["cp_gain_block"] or eff.get("cp_gain_block"))
        out["block_craft"] = bool(
            out["block_craft"] or eff.get("block_craft"))
        out["block_arts"] = bool(
            out["block_arts"] or eff.get("block_arts"))
        out["art_cast_pct"] = max(
            out["art_cast_pct"], float(eff.get("art_cast_pct") or 0))
        out["art_ep_pct"] = max(
            out["art_ep_pct"], float(eff.get("art_ep_pct") or 0))
        out["art_delay_pct"] = max(
            out["art_delay_pct"], float(eff.get("art_delay_pct") or 0))
        out["delay_pct"] = max(
            out["delay_pct"], float(eff.get("delay_pct") or 0))
        out["multi_down"] = max(
            out["multi_down"], int(eff.get("multi_down") or 0))
        out["rengeki_down"] = max(
            out["rengeki_down"], int(eff.get("rengeki_down") or 0))
        out["refresh"] = bool(out["refresh"] or eff.get("refresh"))
        if eff.get("pursuit"):
            out["pursuit"].append(dict(eff["pursuit"]))
    return out


def _named_buff_trigger(conn, order, trigger, skill_id=None):
    """按 trigger 类型检查已装备技能授予的具名 buff。"""
    try:
        rid = order_role(conn, int(order))
        if rid is None:
            return
        sids = _passive_skill_ids(conn, rid)
    except Exception:
        return
    import random as _rn
    for sid in sids:
        for key in _named_buff_by_skill().get(str(int(sid)), []):
            ent = (_passive_named_buffs() or {}).get(key) or {}
            if (ent.get("trigger") or "") != trigger:
                continue
            want = ent.get("skill")
            if want:
                try:
                    nm = _battle_skill_name(skill_id)
                except Exception:
                    nm = ""
                if nm != want:
                    continue
            chance = int(ent.get("chance") or 100)
            if chance < 100 and _rn.random() * 100.0 >= chance:
                continue
            _named_buff_grant(conn, order, key, src_skill=sid)


def _named_flag(conn, order, key):
    """具名 buff 的布尔旗标（stun/block_craft/cp_gain_block…）。"""
    try:
        return bool(_named_buff_agg(conn, int(order)).get(key))
    except Exception:
        return False


def _command_entries(conn, owner_order=None):
    """当前生效的 Command 具名 buff 条目 [(skill_id, key, ent)]。

    owner_order 非 None 时只取该单位自己的 Command（断気的行动结束触发）。
    """
    out, seen = [], set()
    if owner_order is None:
        rids = list(player_starter_roles(conn))
    else:
        rid = order_role(conn, int(owner_order))
        rids = [rid] if rid is not None else []
    for rid in rids:
        try:
            sids = _passive_skill_ids(conn, rid)
        except Exception:
            continue
        for sid in sids:
            for key in _named_buff_by_skill().get(str(int(sid)), []):
                ent = (_passive_named_buffs() or {}).get(key) or {}
                if not ent.get("command"):
                    continue
                if key in seen:
                    continue
                seen.add(key)
                out.append((int(sid), key, ent))
    return out


def _command_party_flags(conn):
    """Command 常驻的队伍旗标（目前：スプリングショット・改/シークレット
    コード 的「確定クリティカル」）。每场战斗缓存一次。"""
    cached = conn.state.get("_cmd_party_flags")
    if cached is not None:
        return cached
    out = {}
    for _sid, _key, ent in _command_entries(conn):
        for k, v in (ent.get("party_flags") or {}).items():
            if v:
                out[k] = True
    conn.state["_cmd_party_flags"] = out
    return out


def _command_named_signal(conn, caster, skill_id, hit_orders=None,
                          guard_orders=None, event=None, owner_only=False):
    """玩家出手后结算 Command 具名 buff（煽動/撃鉄/断気 等）。

    hit_orders = 本次实际造成伤害的敌方 Order；
    guard_orders = 本次被 Guard 的敌方 Order（部分 Command 也吃防御成功）。
    owner_only=True 时只用出手者自己的 Command（断気的行动结束）。
    """
    try:
        st = _skill_type_of(int(skill_id)) if skill_id else 0
    except Exception:
        st = 0
    # 只对敌方生效：支援技的目标是我方，不能把 煽動/撃鉄 挂到自己人头上。
    hits = [int(t) for t in (hit_orders or [])
            if _is_enemy(conn, int(t)) and _named_order_alive(conn, t)]
    guards = [int(t) for t in (guard_orders or [])
              if _is_enemy(conn, int(t)) and _named_order_alive(conn, t)]
    entries = _command_entries(conn, int(caster) if owner_only else None)
    import random as _rn
    for sid, key, ent in entries:
        trig = ent.get("trigger") or ""
        if trig == "cmd_on_attack":
            ok = st in (1, 2, 3)
        elif trig == "cmd_on_craft":
            ok = st == 2
        elif trig == "cmd_on_arts":
            ok = st == 3
        elif trig == "cmd_on_craft_or_arts":
            ok = st in (2, 3)
        elif trig == "cmd_on_arts_self":
            ok = st == 3 and not _is_enemy(conn, int(caster))
        elif trig == "cmd_on_action_end":
            ok = event == "action_end"
        else:
            ok = False
        if not ok:
            continue
        # 命中/防御成功即扣 CP（ヘビースノー/プレッシャー/サンシャイン
        # クラッド），与具名 buff 的概率判定分开结算。
        _cph = int(ent.get("enemy_cp_on_hit") or 0)
        if _cph:
            _tg = list(hits)
            if ent.get("on_guard"):
                _tg += [t for t in guards if t not in _tg]
            for t in _tg:
                _cp_add(conn, t, -_cph, show="loss")
            if _tg:
                _status_log(conn, "> [指挥] 「%s」命中 → 敌 CP-%s（%s）"
                            % (ent.get("name") or key, _cph, _tg))
        # 目标选择
        if trig == "cmd_on_arts_self":
            targs = [int(caster)]
        elif (ent.get("target") or "") == "enemy_all":
            targs = [o for o in enemy_orders(conn)
                     if _named_order_alive(conn, o)]
        else:
            targs = list(hits)
            if ent.get("on_guard"):
                targs += [t for t in guards if t not in targs]
        if not targs:
            continue
        chance = int(ent.get("chance") or 100)
        roll = _rn.random() * 100.0
        if chance < 100 and roll >= chance:
            _status_log(conn, "> [指挥] 「%s」发动判定：未发动"
                              "（掷骰 %.1f ≥ %d%%）"
                        % (ent.get("name") or key, roll, chance))
            continue
        for t in targs:
            if trig == "cmd_on_arts_self":
                _named_buff_grant_to(conn, t, key, src_skill=sid,
                                     effects=ent.get("effects") or {},
                                     turns=ent.get("turns") or 1)
            else:
                _named_buff_grant_to(conn, t, key, src_skill=sid,
                                     effects=ent.get("effects") or {},
                                     turns=ent.get("turns") or 1)
                _acp = int(ent.get("apply_cp") or 0)
                if _acp:
                    _cp_add(conn, t, _acp)
                    _status_log(conn, "> [指挥] 「%s」→ 敌 CP%+d"
                                % (ent.get("name") or key, _acp))


def _named_buff_battle_start(conn):
    """战斗开始：只发放与 add 对账后的差值（battle_start_effects）。

    整份 effects 不直接发——多数 battle_start buff 的数值已在源技能 add
    状态里（天声/蒼刃/氷の加護 等），重复发会双计（wa199 审计实锤）。
    """
    try:
        starters = list(player_starter_roles(conn))
    except Exception:
        return
    for o, rid in enumerate(starters):
        try:
            sids = _passive_skill_ids(conn, rid)
        except Exception:
            continue
        for sid in sids:
            for key in _named_buff_by_skill().get(str(int(sid)), []):
                ent = (_passive_named_buffs() or {}).get(key) or {}
                if (ent.get("trigger") or "") != "battle_start":
                    continue
                eff = ((ent.get("source_effects") or {}).get(str(int(sid)))
                       or ent.get("battle_start_effects"))
                if not eff:
                    continue
                _named_buff_grant(conn, o, key, src_skill=sid, effects=eff)
    # ③⁸⁵ Command「導力遮断 III」：战斗开始时解除/无效化同名 debuff。
    # 本服尚未把導力遮断做成敌方 debuff，故通常为 no-op；保留接口。
    try:
        for _sid, _key, ent in _command_entries(conn):
            _clean = ent.get("battle_start_cleanse") or []
            if not _clean:
                continue
            for _o in range(len(starters)):
                for _ck in _clean:
                    if _named_buff_remove(conn, _o, _ck):
                        _status_log(conn, "> [指挥] 战斗开始解除 "
                                          "「%s」（Order %s）" % (_ck, _o))
    except Exception:
        pass


def _text_on_use_pre(conn, order, skill_id):
    """出招前：133591「瞬迅剣・改」30% 概率本次伤害必暴击。"""
    fx = _fx_role(conn, order)
    eff = fx.get("on_use_force_crit") or {}
    if not eff:
        return
    try:
        nm = _battle_skill_name(skill_id)
    except Exception:
        return
    if nm != eff.get("skill"):
        return
    import random as _rr
    chance = int(eff.get("chance") or 0)
    roll = _rr.random() * 100.0
    if roll >= chance:
        _status_log(conn, "> [被动] 必暴击判定：%.1f ≥ %d%%（未发动）"
                    % (roll, chance))
        return
    turns = max(1, int(eff.get("turns") or 1))
    fx["force_crit_turns"] = max(int(fx.get("force_crit_turns") or 0),
                                 turns)
    _status_log(conn, "> [被动] %s 发动：本次伤害必暴击（%d 回合）"
                % (nm, turns))


def _text_on_use_post(conn, order, skill_id, did_damage):
    """出招后：133591 プリズムキャリバー AT / 142191 战技魔法后 AT15 标记。"""
    fx = _fx_role(conn, order)
    eff = fx.get("on_use_self_at") or {}
    if eff and did_damage:
        try:
            nm = _battle_skill_name(skill_id)
        except Exception:
            nm = ""
        if nm == eff.get("skill"):
            at = int(eff.get("at") or 0)
            _atb_shift(conn, order, -at)
            _status_log(conn, "> [被动] %s 造成伤害 → 自身 AT+%s"
                        % (nm, at))
    try:
        st = _skill_type_of(skill_id)
    except Exception:
        st = 0
    if int(fx.get("text_at15_chance") or 0) > 0 and st in (2, 3):
        fx["text_at15_pending"] = True
    # 具名 buff：战技/魔法使用触发（白銀の守護/狂気 等）
    try:
        if st == 2:
            _named_buff_trigger(conn, order, "on_craft", skill_id)
        elif st == 3:
            _named_buff_trigger(conn, order, "on_arts", skill_id)
    except Exception:
        pass
    # ③⁸⁸ 狂気 E：狂気中クラフト/アーツ使用 → 自身「狂気」/2ターン刷新
    try:
        if st in (2, 3):
            for _b in (fx.get("named_buffs") or []):
                if _b.get("key") == "狂気":
                    _b["turns"] = max(int(_b.get("turns") or 0), 2)
                    _status_log(conn, "> [状态] Order %s 使用%s → "
                                      "狂気 刷新到 2 回合"
                                % (order, "クラフト" if st == 2 else "アーツ"))
                    break
    except Exception:
        pass
    # ③⁸⁸ 狂気 B：攻撃クラフト时贯通地/水/火/風/時/空领域。
    # 本服没有领域系统 → 每场战斗每角色只记一次日志；实际生效的
    # 「无视被ダメージ减少 N%」由 C（dmg_reduce_ignore）在伤害公式执行。
    try:
        if st == 2:
            _dp = float(_named_buff_agg(conn, order).get("domain_pierce") or 0)
            _fxm = _fx_mut(conn, order)
            if _dp > 0 and not _fxm.get("domain_pierce_logged"):
                _fxm["domain_pierce_logged"] = True
                _status_log(conn, "> [被动] Order %s 攻击クラフト 领域贯通"
                                  " %.0f%%（地/水/火/風/時/空；本服无领域"
                                  "系统，仅记录）" % (order, _dp))
    except Exception:
        pass
    # ③⁸⁸ 狂気 5：「ブレードメイデン」使用時 40/60/80/100% →
    # 戦場の味方全体「狂気」/2ターン（142511-4 自身被动； evade 之外的另一条路）
    try:
        if st == 2 and _battle_skill_name(skill_id).startswith("ブレードメイデン"):
            _KCH = {142511: 40, 142512: 60, 142513: 80, 142514: 100}
            _rid = order_role(conn, order)
            _sids = (_passive_skill_ids(conn, _rid)
                     if _rid is not None else [])
            import random as _rk
            for _sid in _sids:
                _ch = _KCH.get(int(_sid))
                if not _ch:
                    continue
                _roll = _rk.random() * 100.0
                if _roll >= _ch:
                    _status_log(conn, "> [被动] ブレードメイデン → 狂気"
                                      "判定未发动（%.1f ≥ %d%%）"
                                % (_roll, _ch))
                    continue
                _ent = (_passive_named_buffs() or {}).get("狂気") or {}
                _eff = ((_ent.get("source_effects") or {})
                        .get(str(int(_sid))) or _ent.get("effects") or {})
                for _o in range(len(player_starter_roles(conn))):
                    _named_buff_grant_to(conn, _o, "狂気", src_skill=_sid,
                                         effects=_eff)
                _status_log(conn, "> [被动] ブレードメイデン → 全队"
                                  "「狂気」/2ターン（%d%% 发动，技能 %s）"
                            % (_ch, _sid))
    except Exception:
        pass
    # 128541：使用クラフト时解除自身状态异常
    try:
        if st == 2 and int(fx.get("on_use_cleanse") or 0):
            _clear_debuff_statuses(conn, order, reason="使用クラフト")
    except Exception:
        pass
    # 160756 系：通常攻撃/クラフト使用时解除全队状态异常
    try:
        _pc = fx.get("party_cleanse") or {}
        if _pc.get("on_attack") and st in (1, 2):
            _clear_party_statuses(conn, reason="通常攻撃/クラフト使用")
    except Exception:
        pass


def _text_shield_tick(conn, order):
    """文本护盾按持有者行动结束回卷；到期 left=0。"""
    fx = _fx_role(conn, order)
    for sh in list(fx.get("shields") or []):
        if not sh.get("text"):
            continue
        turns = int(sh.get("turns") or 0)
        if turns <= 0:
            continue
        turns -= 1
        sh["turns"] = turns
        if turns <= 0:
            _left_before = int(sh.get("left") or 0)
            sh["left"] = 0
            _status_log(conn, "> [被动] Order %s 的「%s」到期解除"
                        % (order, sh.get("text")))
            # wa215：带图标 status 的文本盾（水の聖域・改 status 8035）
            # 到期要撤图标；次数已用尽时 _passive_shield_take 已经撤过。
            _add = int(sh.get("add") or 0)
            if _add and _left_before > 0:
                uid = _unit_uid(conn, int(order))
                if uid:
                    _status_remove(conn, uid, _add)


def _text_survive_tick(conn, order):
    """文本 survive 的回合回卷（每次该单位行动结束 -1，归零解除）。"""
    fx = _fx_role(conn, order)
    if not fx or int(fx.get("text_survive_left") or 0) <= 0:
        return
    turns = int(fx.get("text_survive_turns") or 0)
    if turns <= 0:
        return
    turns -= 1
    fx["text_survive_turns"] = turns
    if turns <= 0:
        fx["text_survive_left"] = 0
        _status_log(conn, "> [被动] Order %s 的文本 戦闘不能回避 到期解除"
                    % order)


def _passive_timed_tick(conn, order):
    """③⁸⁶ 限时被动状态（属性类 case，params[0]=N）。

    「戦闘開始時から2ターンの間、HP+40%」这类 add status 以前在
    _attr_mods 里永久生效。现在按持有者行动结束 -1，到期：
      * 该来源从 passive_status_sources 删除 → 合并值重算；
      * 仍有其他来源 → 514+513 刷新为剩余合并值；
      * 一个来源都不剩 → 514 撤图标、账本删除、属性回落。
    ③⁸⁸：同一 status id 可由多个角色（owner）叠加，所以限时账本
    按「来源」逐条计时，不能整条删除。
    """
    lst = conn.state.get("passive_timed") or []
    if not lst:
        return
    order = int(order)
    keep, expired, ticked = [], [], set()
    for it in lst:
        if int(it.get("order", -1)) != order:
            keep.append(it)
            continue
        it["left"] = int(it.get("left") or 0) - 1
        _key = (str(it.get("uid") or ""), int(it.get("add") or 0))
        if it["left"] > 0:
            keep.append(it)
            _src = (_passive_src_map(conn).get(_key) or {}).get(
                str(it.get("owner")))
            if _src is not None:
                _src["left"] = it["left"]
            ticked.add(_key)
        else:
            expired.append(it)
    conn.state["passive_timed"] = keep
    pm = conn.state.setdefault("passive_status_params", {})
    _need_sync = False
    for it in expired:
        _key = (str(it.get("uid") or ""), int(it.get("add") or 0))
        _uid, _add = _key
        _srcs = _passive_src_map(conn).get(_key) or {}
        _srcs.pop(str(it.get("owner")), None)
        merged = _passive_recompute(conn, _uid, _add, pm)
        _need_sync = True
        if merged is None:
            ps = conn.state.get("passive_status") or []
            conn.state["passive_status"] = [x for x in ps if x != _key]
            try:
                _status_remove(conn, _uid, _add)
            except Exception:
                pass
            try:
                conn.state.setdefault("pending_status_remove", []).append(
                    (order, _add, [int(x) for x in (it.get("params") or [])]))
            except Exception:
                pass
            _status_log(conn, "> [被动] Order %s 的限时被动 status %s"
                              "（case %s）到期，属性回落"
                        % (order, _add, it.get("case")))
        else:
            # 还有其他来源（另一角色的同款/永久版本）→ 刷新合并值
            try:
                _status_remove(conn, _uid, _add)
                _status_append(conn, _uid, _add, merged)
            except Exception:
                pass
            _status_log(conn, "> [被动] Order %s 的限时被动 status %s"
                              "（case %s）一个来源到期，合并值重算 %s"
                        % (order, _add, it.get("case"), merged))
            if _p_int(merged, 0) > 0:
                ticked.add(_key)
    for _key in ticked:
        _uid, _add = _key
        merged = pm.get(_key) or []
        if not merged or _p_int(merged, 0) <= 0:
            continue
        try:
            _status_tick_push(conn, _uid, _add)
        except Exception:
            pass
    if _need_sync:
        try:
            _sync_status_attrs(conn, order)
        except Exception:
            pass


def _passive_hp_conditions(conn, order):
    """③⁸⁷ HP 阈值被动：鋼の聖女 HP≥90% / 鋼の聖女・甲 HP=100%。

    每场按当前 HP% 维护「戦闘不能回避」次数：
      * 达标 → 获得 6 回（甲 1 回）；不达标 → 清零；
      * 回到阈值 → 重新获得（何度でも発動）。
    只在伤害/治疗/行动结束/开战时调用，避免每帧轮询。
    """
    order = int(order)
    if _is_enemy(conn, order):
        return
    try:
        rid = order_role(conn, order)
        if rid is None:
            return
        rh = conn.state.get("role_hp") or []
        rm = conn.state.get("role_hp_max") or []
        if not (0 <= order < len(rh)) or int(rh[order] or 0) <= 0:
            return
        mx = int(rm[order]) if order < len(rm) and rm[order] else \
            int(rh[order])
        if mx <= 0:
            return
        pct = int(rh[order]) * 100.0 / mx
        fx = _fx_mut(conn, order)
        active = []
        for sid in _passive_skill_ids(conn, rid):
            cfg = _HP_SURVIVE_SKILLS.get(int(sid))
            if not cfg:
                continue
            need, cnt = cfg
            if pct + 1e-9 >= need:
                active.append((int(sid), int(cnt)))
        prev = [int(x) for x in (fx.get("hp_survive_active") or [])]
        now = [x[0] for x in active]
        if now == prev:
            return
        fx["hp_survive_active"] = now
        if active:
            best = max(x[1] for x in active)
            fx["text_survive_left"] = best
            fx["text_survive_turns"] = 0
            _status_log(conn, "> [被动] Order %s HP %.0f%% ≥ 阈值 → "
                              "戦闘不能回避 %s 回（%s）"
                        % (order, pct, best, now))
        else:
            fx["text_survive_left"] = 0
            fx["text_survive_turns"] = 0
            _status_log(conn, "> [被动] Order %s HP %.0f%% 低于阈值 → "
                              "戦闘不能回避解除" % (order, pct))
    except Exception:
        pass


def _passive_on_evade(conn, order, attacker=None):
    """③⁸⁷ 回避成功触发。我方 Order 闪避敌方攻击时调用。

    覆盖：
      * 142511-4：40/60/80/100% → 自身傀の領域 6回/3t、全队狂気/2t、stealth；
      * 161732-4：解除自身异常 + AT+30；
      * 160756-8：全队净化 + 心眼・EX/4t（心眼・EX 尚无数据 → 只净化）；
      * 160551-3 / 1604161-3 / 1604241-3 / 11455：全队旋風・EX/極/SP
        + 戦闘不能回避 6回/Nt（+ 風の領域 3回/Nt）；
      * 163111-3：風の導き 中 → 自身 風の守護/5t；
      * 161756-8：敌全体バーンアウト/3t（尚无数据 → 只记日志）。
    """
    order = int(order)
    if _is_enemy(conn, order):
        return
    try:
        rid = order_role(conn, order)
        if rid is None:
            return
        sids = [int(x) for x in _passive_skill_ids(conn, rid)]
    except Exception:
        return
    party = list(range(len(player_starter_roles(conn))))
    import random as _re
    for sid in sids:
        if sid in _EVADE_QA:
            chance = _EVADE_QA[sid]
            roll = _re.random() * 100.0
            if roll >= chance:
                _status_log(conn, "> [被动] Order %s 回避成功 → "
                                  "「傀の領域/狂気」判定未发动（%.1f ≥ %d%%）"
                            % (order, roll, chance))
                continue
            ent = (_passive_named_buffs() or {}).get("狂気") or {}
            eff = ((ent.get("source_effects") or {}).get(str(sid))
                   or ent.get("effects") or {})
            for o in party:
                _named_buff_grant_to(conn, o, "狂気", src_skill=sid,
                                     effects=eff)
            # 傀の領域：刷新被动 event23 盾（按 142511-4 版本 3/4/5/6 回）
            _kyoki_refresh_domain(conn, order, sid)
            _status_log(conn, "> [被动] Order %s 回避成功 → 全队狂気、"
                              "自身傀の領域刷新（stealth 由行动结束赋予）"
                        % order)
        elif sid in _EVADE_AT:
            try:
                _clear_debuff_statuses(conn, order, reason="回避成功")
            except Exception:
                pass
            _atb_shift(conn, order, -30)
            _status_log(conn, "> [被动] Order %s 回避成功 → 解除异常 + AT+30"
                        % order)
        elif sid in _EVADE_CLEANSE:
            try:
                _clear_party_statuses(conn, reason="回避成功")
            except Exception:
                pass
            _status_log(conn, "> [被动] Order %s 回避成功 → 全队净化"
                              "（心眼・EX/4t 尚未建模）" % order)
        elif sid in _EVADE_RENGEKI:
            turns, buff_key, domain = _EVADE_RENGEKI[sid]
            eff = {"attr_pct": {"18": 25}, "crit_extra": 100,
                   "survive": {"count": 6, "turns": turns}}
            for o in party:
                _named_buff_grant_to(conn, o, buff_key, src_skill=sid,
                                     effects=eff, turns=turns)
                if domain:
                    _grant_text_shield(conn, o, 3, turns, "風の領域")
            _status_log(conn, "> [被动] Order %s 回避成功 → 全队「%s」"
                              "%s回合 + 戦闘不能回避6回%s"
                        % (order, buff_key, turns,
                           " + 風の領域3回" if domain else ""))
        elif sid in _EVADE_FU:
            turns = _EVADE_FU[sid]
            _named_buff_grant_to(conn, order, "風の守護",
                                 src_skill=sid, turns=turns)
            _status_log(conn, "> [被动] Order %s 回避成功 → 風の守護/%s回合"
                        % (order, turns))
        elif sid in _EVADE_BURN:
            _status_log(conn, "> [被动] Order %s 回避成功 → 敌全体"
                              "バーンアウト/3t（尚未建模）" % order)


def _passive_text_action_end(conn, order):
    """行动结束触发文本 survive 效果（含概率/全队/前N回合窗口）。"""
    try:
        rh = conn.state.get("role_hp") or []
        if not (0 <= int(order) < len(rh)) or int(rh[int(order)] or 0) <= 0:
            return
        # 只处理我方先发（敌方 Order 的编号可能落进 bench 区间）
        if int(order) >= len(player_starter_roles(conn)):
            return
        rid = order_role(conn, int(order))
        if rid is None:
            return
        fx = _fx_mut(conn, int(order))
        cnt = int(fx.get("text_action_count") or 0) + 1
        fx["text_action_count"] = cnt
        import random as _rd
        # 142191：本回合用过战技/魔法 → 行动结束 15-35% 概率 AT+15
        if fx.get("text_at15_pending"):
            fx["text_at15_pending"] = False
            _ch15 = int(fx.get("text_at15_chance") or 0)
            if _ch15 > 0 and _rd.random() * 100.0 < _ch15:
                _at15 = int(fx.get("text_at15_at") or 0)
                _atb_shift(conn, int(order), -_at15)
                _status_log(conn, "> [被动] Order %s 行动结束 AT+%s"
                                  "（%s%% 发动）" % (order, _at15, _ch15))
        # 具名 buff：行动结束触发（逢魔時/威風 等，目前只收可数值化的）
        try:
            _named_buff_trigger(conn, int(order), "action_end")
        except Exception:
            pass
        # ③⁸⁸ 狂気 A：行动结束时战场味方全体获得ステルス
        try:
            if any((b.get("key") == "狂気")
                   for b in (fx.get("named_buffs") or [])):
                for _o in range(len(player_starter_roles(conn))):
                    if _named_order_alive(conn, _o):
                        _apply_stealth(conn, _o)
                _status_log(conn, "> [状态] 狂気 行动结束 → 全队ステルス")
        except Exception:
            pass
        # ③⁸⁵ Command 断気：行动结束 → 战场敌全体「断気」1回合
        try:
            _command_named_signal(conn, int(order), 0,
                                  event="action_end", owner_only=True)
        except Exception:
            pass
        # 行動終了時 CP+N（125541/161129/163379/1606161 等）。
        # 2026-10-24：125541「泰斗流奥義皆伝」= 補助クラフト（Passive）：
        # 味方全体——每个味方行动结束都该 +10/+20/+30。pers（自身）
        # 与 aura（味方全体）各算一份，一次行动只结算一次。
        try:
            _ecp_fx = (int(_fx_role(conn, int(order)).get("action_end_cp")
                           or 0)
                       + int(_fx_party_at(conn, int(order))
                             .get("action_end_cp") or 0))
            if _ecp_fx:
                _v = _cp_add(conn, int(order), _ecp_fx)
                conn.push(R.C_BATTLE, uint32=[[224]],
                          sint32=[[int(order), 5, _v]], strings=[[]])
                _status_log(conn, "> [被动] Order %s 行动结束 CP+%s"
                            % (order, _ecp_fx))
        except Exception:
            pass
        for sid in _passive_skill_ids(conn, rid):
            ent = _passive_text_effects().get(str(int(sid))) or {}
            # 行動終了時：味方全体 CP+N、敵全体 CP-N（165531/541/570 系）
            _ct = ent.get("action_end_cp_trade")
            if _ct:
                try:
                    _n = len(player_starter_roles(conn))
                    for _o in range(_n):
                        if 0 <= _o < len(rh) and int(rh[_o] or 0) > 0:
                            _v = _cp_add(conn, _o, int(_ct.get("party") or 0))
                            conn.push(R.C_BATTLE, uint32=[[224]],
                                      sint32=[[_o, 5, _v]], strings=[[]])
                    _hps = _mob_hp_ledger(conn)
                    _efo = enemy_first_order(conn)
                    for _o in enemy_orders(conn):
                        _idx = _o - _efo
                        if (0 <= _idx < len(_hps)
                                and float(_hps[_idx] or 0) > 0):
                            _cp_add(conn, _o,
                                    -int(_ct.get("enemy") or 0),
                                    show="loss")
                    _status_log(
                        conn, "> [被动] Order %s 行动结束 CP 交换："
                              "味方 +%s / 敌 -%s"
                        % (order, _ct.get("party"), _ct.get("enemy")))
                except Exception:
                    pass
            # 毎ターン行動終了時、CP 低于阈值 → CP+M（163311/163348 系）
            _ecl = ent.get("action_end_cp_low")
            if _ecl:
                try:
                    _below = int(_ecl.get("below") or 0)
                    if _cp_get(conn, int(order)) < _below:
                        _v = _cp_add(conn, int(order),
                                     int(_ecl.get("cp") or 0))
                        conn.push(R.C_BATTLE, uint32=[[224]],
                                  sint32=[[int(order), 5, _v]],
                                  strings=[[]])
                        _status_log(
                            conn, "> [被动] Order %s 行动结束 CP<%s → "
                                  "CP+%s（%s）"
                            % (order, _below, _ecl.get("cp"), _v))
                except Exception:
                    pass
            # 行動終了時 具名护盾（161110/161137/1610181 等）
            _esh = ent.get("action_end_shield")
            if _esh:
                try:
                    _ch = int(_esh.get("chance") or 100)
                    if _ch >= 100 or _rd.random() * 100.0 < _ch:
                        if (_esh.get("target") or "self") == "party":
                            _tg = list(range(
                                len(player_starter_roles(conn))))
                        else:
                            _tg = [int(order)]
                        for _o in _tg:
                            if (0 <= _o < len(rh)
                                    and int(rh[_o] or 0) > 0):
                                _grant_text_shield(
                                    conn, _o, _esh.get("uses") or 1,
                                    _esh.get("turns") or 1,
                                    _esh.get("name") or "シールド")
                except Exception:
                    pass
            for ef in ent.get("survive_action_end") or []:
                win = int(ef.get("window") or 0)
                if win and cnt > win:
                    continue
                chance = int(ef.get("chance") or 100)
                if chance < 100 and _rd.random() * 100.0 >= chance:
                    continue
                if (ef.get("target") or "self") == "party":
                    targets = list(range(len(player_starter_roles(conn))))
                else:
                    targets = [int(order)]
                for o in targets:
                    if 0 <= o < len(rh) and int(rh[o] or 0) > 0:
                        _grant_text_survive(
                            conn, o, ef.get("count") or 1,
                            int(ef.get("turns") or 0))
        # 具名 buff 的行动结束 CP（傀儡の守護 等）——必须在 for sid 循环外，
        # 否则有几个被动技能就结算几次（PR #23 复审）。
        try:
            _ecp_nb = int(_named_buff_agg(conn, int(order)).get(
                "action_end_cp") or 0)
            if _ecp_nb:
                _v = _cp_add(conn, int(order), _ecp_nb)
                conn.push(R.C_BATTLE, uint32=[[224]],
                          sint32=[[int(order), 5, _v]], strings=[[]])
                _status_log(conn, "> [被动] Order %s 行动结束 CP+%s"
                                  "（具名 buff）" % (order, _ecp_nb))
        except Exception:
            pass
    except Exception:
        pass


def _fx_party(conn, exclude_order=None):
    """Command/Aura 的味方全体系加成（只在持有者存活时计入）。

    `exclude_order`：排除该角色自己持有的 aura。因为 `_attr_mods`
    （passive_status_params）已经把 aura 的属性算回持有者自身，若不排除会
    对持有者双重计算（实机测试：Command STR+50% 变成 +100%）。
    """
    out = {"str_pct": 0.0, "crit": 0.0, "dmg_pct": 0.0, "crit_extra": 0.0,
           "dmg_point": 0.0, "gain_hp": 0.0, "lifesteal": 0.0,
           "cp_per_turn": 0.0, "cp_per_turn_below": [],
           "on_hurt_self_at": 0.0, "on_hurt_self_cp": 0.0,
           "on_damage_enemy_cp": 0.0, "on_damage_enemy_cp_at": 0.0,
           "on_hurt_enemy_cp": 0.0, "on_hurt_cp_at": 0.0,
           "action_end_cp": 0.0,
           "extra_crit": 0.0,
           "ignore_shield": 0.0, "dmg_by_lost_hp": 0.0,
           "hp_convert": 0.0, "ep_convert": 0.0, "cp_convert": 0.0,
           "hurt_convert": 0.0, "hurt_point": 0.0,
           "attr_flat": {}, "attr_pct": {},
           "elem_dmg": {}, "elem_taken": {}, "tarry": {}, "spell_tarry": {},
           "dmg_by_skill_type": []}
    fx = conn.state.get("passive_fx") or {}
    rh = conn.state.get("role_hp") or []
    for a in fx.get("auras") or []:
        o = int(a.get("order") or 0)
        _skip_attr = exclude_order is not None and o == int(exclude_order)
        alive = True
        if rh:
            alive = 0 <= o < len(rh) and int(rh[o] or 0) > 0
        if not alive:
            continue
        for k in ("str_pct", "crit", "dmg_pct", "crit_extra", "dmg_point",
                  "gain_hp", "lifesteal", "cp_per_turn",
                  "on_hurt_self_at", "on_hurt_self_cp", "extra_crit",
                  "on_damage_enemy_cp", "on_damage_enemy_cp_at",
                  "on_hurt_enemy_cp", "on_hurt_cp_at", "action_end_cp",
                  "ignore_shield", "dmg_by_lost_hp", "hp_convert",
                  "ep_convert", "cp_convert", "hurt_convert", "hurt_point"):
            # 持有者自己的属性系（516 STR%）已由 _attr_mods 结算；其余
            # 非属性效果（678 暴击 / 702 伤害 / 1068 …）仍要算给本人。
            if _skip_attr and k == "str_pct":
                continue
            out[k] += float(a.get(k) or 0)
        for d in ("attr_flat", "attr_pct", "elem_dmg", "elem_taken",
                  "tarry", "spell_tarry"):
            if _skip_attr and d in ("attr_flat", "attr_pct"):
                continue
            src = a.get(d) or {}
            dst = out[d]
            for k, v in src.items():
                dst[k] = dst.get(k, 0.0) + float(v)
        out["dmg_by_skill_type"].extend(a.get("dmg_by_skill_type") or [])
        out["cp_per_turn_below"].extend(a.get("cp_per_turn_below") or [])
    return out


def _fx_party_at(conn, order):
    """兼容旧测试里 monkeypatch 的 `_fx_party(conn)`（无第二参数）。"""
    try:
        return _fx_party(conn, int(order))
    except TypeError:
        return _fx_party(conn)


def _smile_info(conn, order):
    """该角色当前带有的微笑系 buff → (id, dmg%, AT+, CP+)；无则 None。

    ③⁹³：dmg 从 pstatus 条目里读（_smile_apply 写入当时技能的实际值），
    不再用按 status id 写死的表——同一个 12332 在 Ⅰ/Ⅱ/Ⅲ 分别是
    100/300/500%。"""
    for it in ((conn.state.get("pstatus") or {}).get(str(int(order))) or []):
        sid = int(it.get("id") or 0)
        if sid in _SMILE_ATCP:
            at, cp = _SMILE_ATCP[sid]
            return sid, int(it.get("dmg") or 0), at, cp
    return None


def _smile_apply(conn, source_order, reason="战斗开始被动（御伽語り系）",
                 during_action=False):
    """把 source 角色的微笑系 buff 刷新给味方全体（3 回合）。

    御伽語り系 = 战斗开始自动发动；護るべき絆系 = 该角色使用クラフト时。
    同一时间只保留一种微笑（上書き语义：先删同族再挂）。返回挂的人数。

    `during_action`：只有**出手者自己**在本次行动结束时才跳过第一跳
    （fresh=True）；队友不是这次行动的单位，必须下一次自己行动就 -1。
    """
    fx = _fx_role(conn, source_order)
    sid = int(fx.get("smile_id") or 0)
    if sid not in _SMILE_ATCP:
        return 0
    dmg = int(fx.get("smile_dmg") or 0)
    at, cp = _SMILE_ATCP[sid]
    turns = int(fx.get("smile_turns") or 3)
    try:
        n_pl = len(player_starter_roles(conn))
    except Exception:
        n_pl = 0
    pstat = conn.state.setdefault("pstatus", {})
    n = 0
    for o in range(n_pl):
        seq = pstat.setdefault(str(o), [])
        seq[:] = [it for it in seq if int(it.get("id") or 0) not in _SMILE_IDS]
        seq.append({"id": sid, "case": 1068, "left": turns,
                    "fresh": bool(during_action and int(o) == int(source_order)),
                    "dmg": dmg})
        uid = _unit_uid(conn, o)
        if uid:
            # ③⁷⁹n：刷新时**重挂**——客户端 Append 对已存在的 id 是 no-op，
            # 不先 Remove 的话 TickCounter 不会归零，图标上的回合数会不重置。
            _status_remove(conn, uid, sid)
            _status_append(conn, uid, sid, [turns, 0, 0, dmg, dmg, 0])
        n += 1
    _sname = ("微笑Ⅱ" if sid == 12332 else
              ("冷血" if sid == 13471 else "微笑"))
    _targets = " / ".join(_battle_name(conn, o) for o in range(n_pl))
    _status_log(conn, "> [状态] 微笑%s 发动：味方全体 %d 人（%s 回合，"
                      "ダメージ+%s%%，AT+%s/CP+%s）"
                % ("Ⅱ" if sid == 12332 else ("（冷血）" if sid == 13471
                                             else ""),
                   n, turns, dmg, at, cp))
    try:
        BLOG.status(
            conn,
            "%s 发动「%s」：我方全体（%d 人：%s）获得「%s」%d 回合"
            "（伤害+%s%%，AT+%s/CP+%s）　来源：%s"
            % (_battle_name(conn, source_order), _sname, n, _targets,
               _sname, turns, dmg, at, cp, reason))
        # 御伽語り（微笑）本身没有連撃；連撃在另一个被动「護るべき絆」
        # （1322191-1322193）的效果 2，条件=敌戦闘不能回避发动。
        BLOG.status(conn, "追加效果「連撃」：该「微笑」被动本身不带連撃；"
                          "連撃属于「護るべき絆」效果 2（条件：攻击战技/"
                          "反击让敌方的戦闘不能回避发动）")
    except Exception:
        pass
    return n


def _atb_shift(conn, order, delta):
    """给某单位的时间轴 delay 加减（负=提前）——微笑系 AT+15 用。"""
    for u in (conn.state.get("atb") or []):
        if int(u[0]) == int(order):
            u[2] = max(0, int(u[2]) + int(delta))
            return True
    return False


_DEBUFF_CASES = set(
    [517, 519, 521, 523, 525, 527, 529, 531, 533, 535, 537, 539, 541,
     673, 675, 677, 679, 681, 683, 685, 687, 689, 691, 693,
     1040, 1041, 1042, 1043, 1044, 1045, 1046, 1047, 1048])


def _clear_debuff_statuses(conn, order, reason="魔法攻撃無効盾触发戦闘不能回避"):
    """解除该 Order 的状态异常/能力低下（不死蝶被动第 3 条等）。"""
    pstat = conn.state.get("pstatus") or {}
    seq = pstat.get(str(int(order))) or []
    if not seq:
        return 0
    uid = _unit_uid(conn, int(order))
    keep, removed = [], 0
    for it in seq:
        if int(it.get("case") or 0) in _DEBUFF_CASES:
            if uid:
                _status_remove(conn, uid, int(it.get("id") or 0))
            removed += 1
        else:
            keep.append(it)
    if keep:
        pstat[str(int(order))] = keep
    else:
        pstat.pop(str(int(order)), None)
    if removed:
        _status_log(conn, "> [状态] Order %s 的%s：解除 %s 个状态异常/能力低下"
                    % (order, reason, removed))
        try:
            _sync_status_attrs(conn, int(order))
            _sync_observe_stats(conn)
        except Exception:
            pass
    return removed


def _clear_party_statuses(conn, reason="说明文本"):
    """解除全队的状态异常/能力低下（160756 等）。"""
    n = 0
    rh = conn.state.get("role_hp") or []
    for o in range(len(player_starter_roles(conn))):
        if 0 <= o < len(rh) and int(rh[o] or 0) > 0:
            n += _clear_debuff_statuses(conn, o, reason=reason)
    if n:
        _status_log(conn, "> [被动] 全队解除状态异常/能力低下：%s 个" % n)
    return n


def _enemy_survive_clear_one(conn, order):
    """解除单个敌方的戦闘不能回避（撃鉄/シークレットコード）。"""
    try:
        rec = _enemy_survive_state(conn, int(order))
        if int(rec.get("left") or 0) <= 0:
            return 0
        rec["left"] = 0
        add = int(rec.get("add") or 0)
        uid = _enemy_uid(conn, int(order))
        if add and uid:
            _status_remove(conn, uid, add)
        _status_log(conn, "> [指挥] 解除 %s 的戦闘不能回避"
                    % _battle_name(conn, int(order)))
        return 1
    except Exception:
        return 0


def _text_enemy_survive_clear(conn, chance, cp):
    """120180：被伤害时概率解除敌方全体戦闘不能回避 + 敌 CP-N。"""
    import random as _r
    if chance < 100 and _r.random() * 100.0 >= chance:
        return 0
    rh = conn.state.get("mob_hp") or []
    efo = enemy_first_order(conn)
    n = 0
    for o in enemy_orders(conn):
        idx = o - efo
        if not (0 <= idx < len(rh)) or int(rh[idx] or 0) <= 0:
            continue
        rec = _enemy_survive_state(conn, o)
        if int(rec.get("left") or 0) <= 0:
            continue
        rec["left"] = 0
        add = int(rec.get("add") or 0)
        uid = _enemy_uid(conn, o)
        if add and uid:
            _status_remove(conn, uid, add)
        if cp:
            _cp_add(conn, o, -int(cp), show="loss")
        n += 1
    if n:
        _status_log(conn, "> [被动] 被伤害 → 解除敌方戦闘不能回避 %s 体，"
                          "敌 CP-%s" % (n, cp))
    return n


def _passive_shield_take(conn, order, magic=False, element=0):
    """event23 被动盾/反射：被伤害时消耗 1 次，返回 True = 本次伤害被挡下。

    数据：status case 768 元素无效 / 769 全伤害无效 / 770 物理无效 /
    771 物理反射 / 773 魔法反射。params[1]（仅 768）= 20000+元素，
    20059 表示全元素。回数 = eventCounterCap 或 params[0]。
    """
    fx = _fx_role(conn, int(order)) or {}
    for sh in fx.get("shields") or []:
        if int(sh.get("left") or 0) <= 0:
            continue
        case = int(sh.get("case") or 0)
        hit = False
        if case == 769:
            hit = True
        elif case in (770, 771):
            hit = not magic
        elif case == 773:
            hit = magic
        elif case == 768:
            el = int(sh.get("element") or 0)
            # 傀の領域（13089-13092）的数据是 params[1]=20032，而文本写
            # 「被ダメージを無効化」——按全伤害处理（否则永远不对元素生效）。
            hit = (el == 20059
                   or int(sh.get("add") or 0) in _KYOKI_SHIELD_ADDS
                   or (element and el == 20000 + int(element)))
        if not hit:
            continue
        sh["left"] = int(sh["left"]) - 1
        add = int(sh.get("add") or 0)
        uid = _unit_uid(conn, int(order))
        if add and uid:
            if int(sh["left"]) <= 0:
                _status_remove(conn, uid, add)
            else:
                _status_event_push(conn, uid, add)
        # ③⁸⁸ 狂気 H：傀の領域 对魔法攻击防御成功 → 再獲得全回数/3t
        if magic and add in _KYOKI_SHIELD_ADDS:
            sh["left"] = int(sh.get("cap") or 1)
            sh["turns"] = 3
            if uid:
                _status_remove(conn, uid, add)
                _status_append(conn, uid, add,
                               [0, 20032, 100, 0, 0, 0])
            _status_log(conn, "> [被动] Order %s 的傀の領域 挡下魔法攻击"
                              " → 再獲得 %s 回/3t"
                        % (order, sh["left"]))
        try:
            _label = sh.get("text") or ("status %s" % add)
            _status_log(conn, "> [状态] Order %s 的被动盾 %s 发动"
                              "（case %s，剩余 %s 次）"
                        % (order, _label, case, sh["left"]))
        except Exception:
            pass
        return True
    return False


def _apply_player_damage(conn, order, d, magic=False, reacquire=True):
    """把伤害落到我方 Order 的血账本，并结算不死蝶系被动。

    ③⁷⁹g：
      * 魔法攻撃無効（case 772）：剩余次数 >0 且未过 7 回合 → 这一发 0 伤害；
      * 戦闘不能回避（case 1058）：致死伤害 → HP 停在 1，次数 -1；
        被通常攻撃/攻撃クラフト（reacquire=True）触发时重新获得全部次数
        （「発動させた時、戦闘不能回避/4回を再獲得する」）。
    返回 (实际伤害, 是否发动了戦闘不能回避)。"""
    rh = conn.state.get("role_hp") or []
    order = int(order)
    if not (0 <= order < len(rh)):
        return int(d), False
    if d <= 0:
        return int(d), False
    # 2026-10-29 改造词条「鉄壁」：受到伤害 -10%。
    _eq_tb = _eq_trait_bonus(conn, order)
    if _eq_tb.get("guard_wall"):
        d = max(1, int(round(float(d) * (
            100.0 - float(_eq_tb["guard_wall"])) / 100.0)))
    fx = _fx_role(conn, order)
    if magic:
        if (int(fx.get("magic_null_left") or 0) > 0
                and int(fx.get("magic_null_turns") or 0) > 0):
            fx["magic_null_left"] = int(fx["magic_null_left"]) - 1
            _status_log(conn, "> [状态] Order %s 的魔法攻撃無効 发动（剩余 %s 次）"
                        % (order, fx["magic_null_left"]))
            add = int(fx.get("magic_null_add") or 0)
            uid = _unit_uid(conn, order)
            if add and uid:
                if fx["magic_null_left"] <= 0:
                    _status_remove(conn, uid, add)
                else:
                    # ③⁷⁹n：图标显示剩余次数（EventCounterCap − EventCounter）
                    _status_event_push(conn, uid, add)
            return 0, False
    # event23 被动盾/反射（768/769/770/771/773）：被伤害时消耗 1 次。
    if _passive_shield_take(conn, order, magic):
        return 0, False
    # GM 护盾（769/770/771/772/773/768）。被动魔法盾已在上面的 _fx
    # 分支处理，走到这里说明没有被动盾，按 pstatus 里的工具护盾结算。
    if _shield_take(conn, order, magic):
        return 0, False
    # 受到实际伤害 → 睡眠解除（case 1045）。
    _wake_sleep_on_damage(conn, order, d)
    old = int(rh[order])
    new = old - int(d)
    procd = False
    if new <= 0 and int(fx.get("survive_left") or 0) > 0:
        new = 1
        cap = int(fx.get("survive_cap") or 1)
        add = int(fx.get("survive_add") or 0)
        uid = _unit_uid(conn, order)
        if reacquire and fx.get("survive_reacquire"):
            fx["survive_left"] = cap
            if add and uid:
                # ③⁷⁹n：再獲得 = 图标层数也回满（客户端 EventCounter 只能 +，
                # 没有复位命令 → 514+513 重挂一次，EventCounter 归 0）
                _status_remove(conn, uid, add)
                _status_append(conn, uid, add,
                               fx.get("survive_params") or [])
        else:
            fx["survive_left"] = max(0, int(fx["survive_left"]) - 1)
            if add and uid:
                # 图标显示剩余次数（EventCounterCap − EventCounter），发动一次推 516
                if int(fx["survive_left"]) <= 0:
                    _status_remove(conn, uid, add)
                else:
                    _status_event_push(conn, uid, add)
        procd = True
        # ③⁸⁸：不死蝶被动原文第 3 条——魔法攻撃無効シールド展开中发动
        # 戦闘不能回避时，解除状态异常/能力低下。
        if (int(fx.get("magic_null_turns") or 0) > 0
                and int(fx.get("magic_null_left") or 0) > 0):
            try:
                _clear_debuff_statuses(conn, order)
            except Exception:
                pass
        _status_log(conn, "> [状态] Order %s 的戦闘不能回避 发动！HP 停在 1"
                          "（剩余 %s 次%s）"
                    % (order, fx["survive_left"],
                       "，已再獲得" if (reacquire
                                        and fx.get("survive_reacquire"))
                       else ""))
    elif new <= 0 and int(fx.get("text_survive_left") or 0) > 0:
        # 说明文本授予的「戦闘不能回避N回/Mターン」（例：1204171/121749）。
        # 没有对应的状态图标，纯数值计数。
        new = 1
        fx["text_survive_left"] = max(
            0, int(fx["text_survive_left"]) - 1)
        procd = True
        _status_log(conn, "> [被动] Order %s 的文本 戦闘不能回避 发动！"
                          "HP 停在 1（剩余 %s 次）"
                    % (order, fx["text_survive_left"]))
    elif new <= 0 and _eq_tb.get("guard_indomitable"):
        # 改造词条「不屈」：每场战斗 1 次，致命伤保留 1 HP。
        _used = conn.state.setdefault("eq_indomitable_used", {})
        if not _used.get(str(order)):
            _used[str(order)] = True
            new = 1
            procd = True
            conn.state["eq_indomitable_force_counter"] = int(order)
            _status_log(conn, "> [改造词条] 不屈：Order %s 致命伤 → HP 停在 1"
                              "（本场 1 次）" % order)
    rh[order] = max(0, new)
    if rh[order] <= 0:
        # ③⁸⁸ Command 持有者战斗不能 → 撤掉全队身上的 aura 图标
        try:
            _aura_display_refresh(conn)
        except Exception:
            pass
    dealt = old - rh[order]
    # 2026-10-24：说明文本「ダメージを受ける度にAT+N/CP+M」
    # （ノエル 精度向上 4 条）——每实际受到一次伤害结算一次。
    if dealt > 0:
        try:
            _hpt = _fx_party_at(conn, order)
            _hcm = _combat_status_mods(conn, order)
            _hat = (int(fx.get("on_hurt_self_at") or 0)
                    + int(_hpt.get("on_hurt_self_at") or 0)
                    + int(_hcm.get("on_hurt_self_at") or 0))
            _hcp = (int(fx.get("on_hurt_self_cp") or 0)
                    + int(_hpt.get("on_hurt_self_cp") or 0)
                    + int(_hcm.get("on_hurt_self_cp") or 0))
            if _hat:
                _atb_shift(conn, order, -_hat)
                # AT UP 演出（8057，与微笑 AT+15 同款）；CP 飘字由
                # _cp_add → cp_float_q → 本手 225 tick 演出。
                _queue_hurt_at_up(conn, order, _hat)
            if _hcp:
                _cp_add(conn, order, _hcp)
            if _hat or _hcp:
                _status_log(
                    conn, "> [被动] Order %s 受到伤害 → AT+%s / CP+%s"
                    % (order, _hat, _hcp))
        except Exception:
            pass
    # 1081 HurtConvertToHp：**受到伤害**的 % 转成 HP（被击侧）。
    # 例：12274 清らかなる加護・改「被ダメージを10%吸収」。
    try:
        _pt = _fx_party_at(conn, order)
        _cm = _combat_status_mods(conn, order)
        _hc = (float(fx.get("hurt_convert") or 0)
               + float(_pt.get("hurt_convert") or 0)
               + float(_cm.get("hurt_convert") or 0))
        _hp_add = (float(fx.get("hurt_point") or 0)
                   + float(_pt.get("hurt_point") or 0)
                   + float(_cm.get("hurt_point") or 0))
        _heal = int(round(dealt * _hc / 100.0)) + int(round(_hp_add))
    except Exception:
        _heal = 0
    if _heal > 0 and rh[order] > 0:
        _mh = conn.state.get("role_hp_max") or []
        _cap = int(_mh[order]) if 0 <= order < len(_mh) else 0
        _before = rh[order]
        rh[order] = _before + _heal
        if _cap > 0:
            rh[order] = min(_cap, rh[order])
        _status_log(conn, "> [状态] Order %s 的伤害吸收发动：受到 %s，"
                          "回复 %s HP（%s → %s）"
                    % (order, dealt, rh[order] - _before,
                       _before, rh[order]))
    # 125541 系：被伤害时敌全体 CP-30、自身 AT+（每次受击结算一次）。
    # 2026-10-24：味方全体 → 队友被打也触发（aura）。
    try:
        _ehc_pt = _fx_party_at(conn, order)
        _ehc_cp = (int(fx.get("on_hurt_enemy_cp") or 0)
                   + int(_ehc_pt.get("on_hurt_enemy_cp") or 0))
        _ehc_at = (int(fx.get("on_hurt_cp_at") or 0)
                   + int(_ehc_pt.get("on_hurt_cp_at") or 0))
        if dealt > 0 and (_ehc_cp or _ehc_at):
            _efo_h = enemy_first_order(conn)
            _hps_h = _mob_hp_ledger(conn)
            for _o in enemy_orders(conn):
                _idx = _o - _efo_h
                if (0 <= _idx < len(_hps_h)
                        and float(_hps_h[_idx] or 0) > 0):
                    _cp_add(conn, _o, -_ehc_cp, show="loss")
            if _ehc_at:
                _atb_shift(conn, order, -_ehc_at)
                _queue_hurt_at_up(conn, order, _ehc_at)
            _status_log(conn, "> [被动] Order %s 被伤害 → 敌全体CP-%s / "
                              "自身AT+%s" % (order, _ehc_cp, _ehc_at))
    except Exception:
        pass
    # 具名 buff「受到伤害时 CP+N」（傀儡の守護 等）
    try:
        _nb_h = _named_buff_agg(conn, order)
        _hurt_cp = int(_nb_h.get("on_hurt_cp") or 0)
        if dealt > 0 and _hurt_cp:
            _cp_add(conn, order, _hurt_cp)
            _status_log(conn, "> [被动] Order %s 被伤害 → CP+%s（具名 buff）"
                        % (order, _hurt_cp))
    except Exception:
        pass
    # 说明文本：被伤害后 N% 概率解除自身状态异常/能力低下
    try:
        _cl = int(fx.get("on_hurt_cleanse") or 0)
        if dealt > 0 and _cl > 0:
            import random as _rc
            if _rc.random() * 100.0 < _cl:
                _clear_debuff_statuses(conn, order, reason="被伤害被动")
                _status_log(conn, "> [被动] Order %s 被伤害 → 解除状态异常"
                                  "/能力低下（%s%%）" % (order, _cl))
    except Exception:
        pass
    # 具名 buff：被伤害 / 造成伤害或受伤
    try:
        if dealt > 0:
            _named_buff_trigger(conn, order, "on_hurt")
            _named_buff_trigger(conn, order, "on_damage_or_hurt")
    except Exception:
        pass
    # 120180：被伤害时解除敌方戦闘不能回避 + 敌 CP-N
    try:
        _esv = fx.get("on_hurt_enemy_survive_clear") or {}
        if dealt > 0 and _esv:
            _text_enemy_survive_clear(
                conn, int(_esv.get("chance") or 100),
                int(_esv.get("cp") or 0))
    except Exception:
        pass
    # 160756 系：被伤害时解除全队状态异常
    try:
        _pc = fx.get("party_cleanse") or {}
        if dealt > 0 and _pc.get("on_hurt"):
            _clear_party_statuses(conn, reason="被伤害")
    except Exception:
        pass
    conn.state["role_hp"] = rh
    # ③⁸⁷ HP 阈值被动（鋼の聖女）随 HP 变化增减
    try:
        _passive_hp_conditions(conn, order)
    except Exception:
        pass
    return dealt, procd


def _unit_uid(conn, order):
    """我方 Order → 状态池 uid（role-local-…，含覚醒变身覆写）。敌方 None。"""
    rid = order_role(conn, order)
    if rid is None:
        return None
    try:
        import player_data as PD
        return PD.base_uid_of(conn, rid)
    except Exception:
        return None


def _enemy_uid(conn, order):
    """敌方 Order → 状态池 uid。

    2026-10-22（用户实报"测试战斗敌方头上看不见被动图标"）：
    `enemy_roles` 直传时，客户端单位的 UId 是 RoleData.uid
    （如 test-enemy-62112），**不是** battle_mobs["uids"] 里的 gmt-…；
    旧实现只读 uids → 513/514/515/516 全挂到不存在的 uid，客户端状态池
    永远收不到，图标/计数器都不显示。有 enemy_roles 时优先用它的 uid。
    """
    try:
        idx = int(order) - enemy_first_order(conn)
        mobs = _battle_mobs(conn)
        ers = mobs.get("enemy_roles") or []
        if 0 <= idx < len(ers) and isinstance(ers[idx], dict):
            uid = ers[idx].get("uid")
            if uid:
                return str(uid)
        uids = mobs.get("uids") or []
        if 0 <= idx < len(uids):
            return str(uids[idx])
    except Exception:
        pass
    return None


def _enemy_survive_state(conn, order):
    """敌方 戦闘不能回避 账本（craft_learning 组里的 case 1058 被动）。

    以前只给我方建 survive；敌方角色（含活动 BOSS）也有 12311 等
    「戦闘不能回避」被动，导致護るべき絆的連撃条件永远不会出现。
    这里按 role 的 craftGroup → craft_learning 技能 → skill_adds case 1058
    解析一次，缓存到 conn.state["enemy_survive"][order]。
    """
    book = conn.state.setdefault("enemy_survive", {})
    key = str(int(order))
    if key in book:
        return book[key]
    rec = {"cap": 0, "left": 0, "add": 0}
    # 2026-10-22：优先用该单位**实际挂上的状态**（战斗工具 enemy_passives /
    # enemy_statuses 展开进 pstatus 的 case1058）。以前只看 role 的
    # craft_learning，会选到不同等级的 status（例：1322183Ⅲ 的实际图标是
    # 12311 cap6，而 craft_learning 里的 1322181 是 12309 cap4），
    # 账本层数与玩家看到的图标数字对不上。
    try:
        for it in ((conn.state.get("pstatus") or {})
                   .get(str(int(order))) or []):
            sid = int(it.get("id") or 0)
            meta = _status_meta().get(str(sid)) or {}
            if int(meta.get("case") or 0) != 1058:
                continue
            cap = int(meta.get("eventCounterCap") or 0)
            if cap > rec["cap"]:
                rec = {"cap": cap, "left": cap, "add": sid}
    except Exception:
        pass
    if int(rec["cap"]) > 0:
        book[key] = rec
        return rec
    try:
        idx = int(order) - enemy_first_order(conn)
        rid = int((_battle_mobs(conn).get("roles") or [])[idx])
        info = role_battle_info().get(str(rid)) or {}
        group = int(info.get("group") or 0)
        if group:
            for row in _craft_learning().get(str(group)) or []:
                try:
                    sid = int(row[0])
                except (TypeError, IndexError, ValueError):
                    continue
                for add_id, _params, _r in (_skill_adds().get(str(sid)) or []):
                    meta = _status_meta().get(str(int(add_id))) or {}
                    if int(meta.get("case") or 0) != 1058:
                        continue
                    cap = int(meta.get("eventCounterCap") or 0)
                    if cap > rec["cap"]:
                        rec = {"cap": cap, "left": cap, "add": int(add_id)}
    except Exception:
        pass
    book[key] = rec
    return rec


def _enemy_survive_take(conn, order):
    """敌人受到致命伤时调用：有戦闘不能回避 → HP 停 1、次数 -1。

    2026-10-22 用户第 3 条：以前只改服务器账本，**从不推 516**，所以敌方
    头顶的「戦闘不能回避」图标数字整场不变，玩家看不到层数被消耗。
    这里对该单位已挂上的 status（pstatus 里有记录才推）补 516 Event；
    归零时推 514 Remove。
    """
    rec = _enemy_survive_state(conn, order)
    if int(rec.get("left") or 0) <= 0:
        return False
    rec["left"] = int(rec["left"]) - 1
    sid = int(rec.get("add") or 0)
    uid = _enemy_uid(conn, order)
    # 2026-10-22 演出拆分：on_player_attack 手动出招期间把回避事件记进
    # _survive_ui_events，由各段攻击包（主攻击/連撃第1轮/第2轮/总结）
    # 的 attackees_info.status 在**各自动画结束**时更新图标，避免所有
    # 516 在动画开始前一次性推完。其他路径（自动战斗等）仍即时推。
    _defer = conn.state.get("_survive_ui_events")
    if isinstance(_defer, list):
        _defer.append({"order": int(order), "sid": sid,
                       "left": int(rec["left"]),
                       "cap": int(rec.get("cap") or 0)})
        try:
            BLOG.status(
                conn, "%s（Order%d）的戦闘不能回避 发动！HP 停在 1"
                "（剩余 %d 次，status %s）[演出已排队]"
                % (_battle_name(conn, order), int(order), rec["left"],
                   rec.get("add") or "?"))
        except Exception:
            pass
        return True
    try:
        seq = ((conn.state.get("pstatus") or {}).get(str(int(order))) or [])
        _has_icon = any(int(it.get("id") or 0) == sid for it in seq)
    except Exception:
        _has_icon = False
    if uid and sid and _has_icon:
        try:
            _status_event_push(conn, uid, sid)
            if int(rec["left"]) <= 0:
                _status_remove(conn, uid, sid)
        except Exception:
            pass
    try:
        BLOG.status(
            conn, "%s（Order%d）的戦闘不能回避 发动！HP 停在 1"
            "（剩余 %d 次，status %s）"
            % (_battle_name(conn, order), int(order), rec["left"],
               rec.get("add") or "?"))
    except Exception:
        pass
    return True


def _enemy_scope_proc_info(conn, caster):
    """敌方全体被动（ビーチの熱戦/潜入捜査）的第 2 条触发参数。"""
    try:
        for sid in _passive_skill_ids(conn, caster):
            ent = _passive_text_effects().get(str(int(sid))) or {}
            proc = ent.get("enemy_proc")
            if proc:
                return proc
    except Exception:
        pass
    return None


def _apply_enemy_scope_proc(conn, caster, proc, role_upd=None):
    """クラフト伤害/目标回避时：概率解除**敌方**戦闘不能回避 + 敌CP-N。

    用户 2026-10-24 第 4 条特别确认：文本的「敵全体」= 玩家的敌方（怪物），
    绝不能挂到玩家自己身上。这里只遍历 enemy_orders。
    """
    try:
        import random as _rb
        chance = int(proc.get("chance") or 0)
        cp = int(proc.get("cp") or 0)
        if chance <= 0:
            return False
        roll = _rb.random() * 100.0
        if roll >= chance:
            _status_log(
                conn, "> [被动] Order %s 的ビーチの熱戦判定：未发动"
                "（掷骰 %.1f ≥ %d%%）" % (int(caster), roll, chance))
            return False
        efo = enemy_first_order(conn)
        hps = _mob_hp_ledger(conn)
        roles = _battle_mobs(conn).get("roles") or []
        pstat = conn.state.setdefault("pstatus", {})
        n = 0
        for i in range(len(roles)):
            o = efo + i
            if 0 <= i < len(hps) and int(hps[i]) <= 0:
                continue
            rec = _enemy_survive_state(conn, o)
            if int(rec.get("cap") or 0) or int(rec.get("left") or 0):
                sid = int(rec.get("add") or 0)
                rec["cap"] = 0
                rec["left"] = 0
                if sid:
                    pstat[str(o)] = [
                        it for it in (pstat.get(str(o)) or [])
                        if int(it.get("id") or 0) != sid]
                    uid = _enemy_uid(conn, o)
                    if uid:
                        _status_remove(conn, uid, sid)
            new = _cp_add(conn, o, -cp, show="loss")
            if role_upd is not None:
                role_upd.setdefault(o, {})["cp"] = int(new)
            n += 1
        _status_log(
            conn, "> [被动] Order %s 的ビーチの熱戦发动（掷骰 %.1f < %d%%）："
                  "敌全体解除戦闘不能回避 + CP-%d（%d 只）"
            % (int(caster), roll, chance, cp, n))
        return True
    except Exception:
        return False


def _survive_status_entry(conn, order, sid, left):
    """「戦闘不能回避」的 AttackeeInfo.status 条目（演出用）。

    status_change=3(Update)：客户端 HandleStatus 会 Remove+Add，图标文字
    按新的 EventCounter 刷新（显示 Cap−Counter）；left<=0 用 Remove(2)
    让图标消失。params 从该单位 pstatus 里取，保持原样。
    """
    try:
        sid = int(sid)
    except (TypeError, ValueError):
        return None
    if sid <= 0:
        return None
    rec = _enemy_survive_state(conn, int(order))
    cap = int(rec.get("cap") or 0)
    params = []
    found = False
    try:
        for it in ((conn.state.get("pstatus") or {})
                   .get(str(int(order))) or []):
            if int(it.get("id") or 0) == sid:
                params = [int(x) for x in (it.get("params") or [])]
                found = True
                break
    except Exception:
        pass
    if not found:
        return None      # 该单位没有这条图标（普通怪）→ 不凭空加状态
    if int(left) <= 0:
        return {"status_change": 2,
                "status": {"id": sid, "case_params": params,
                           "tick_counter": 0, "event_counter": cap}}
    return {"status_change": 3,
            "status": {"id": sid, "case_params": params,
                       "tick_counter": 0,
                       "event_counter": max(0, cap - int(left))}}


def _status_data(add_id, params, tick=0, event=0):
    """StatusData JSON（客户端 Game.Player.Status.Status 同构）。

    ⚠️ 计数初值必须是 **0**（2026-10-18 用户实机报图标数字不变/偏大）：
    客户端 UIStatusIcon.SetText 显示的是 Countdown = Cap − Counter；
    以前这里发 -1 → 6 回合的 buff 显示成 7，而且服务器从不推 Tick(515)/
    Event(516)，数字整场不变、到期才被 514 一下清掉。"""
    return {"status_change": 1, "status": {
        "id": int(add_id), "case_params": [int(x) for x in (params or [])],
        "tick_counter": int(tick), "event_counter": int(event)}}


def _status_append(conn, uid, sid, params):
    """S_STATUS Append(513)：{"uid":…,"status":{…}}。"""
    import json as _j
    body = _j.dumps({"uid": str(uid),
                     "status": _status_data(sid, params)["status"]},
                    ensure_ascii=False)
    conn.push(R.C_STATUS, uint32=[[513], []], strings=[[body]])


def gm_apply_status(conn, sid, turns=3, extra=None, orders=None,
                    side=None):
    """GM 实时给指定单位挂一个状态（S_STATUS 513 + pstatus）。

    `orders` 不给时按 `side` 选：enemy=所有存活敌人 / ally=所有存活我方 /
    all=双方；`side` 也不给时默认 enemy（兼容旧 estatus）。
    `turns` 是显示回合数，`extra` 是 params[1..]（如 DEF DOWN 用 [2,20]）。
    """
    try:
        sid = int(sid)
        # 非战斗显示版（context 3/4/5）→ 同 case 的战斗版，否则有 FX 没图标
        sid = _battle_status_id(sid)
        meta = _status_meta().get(str(sid)) or {}
        case = int(meta.get("case") or 0)
        if not case:
            return []
        try:
            base = [int(x) for x in (meta.get("caseParams") or [])]
        except (TypeError, ValueError):
            base = [0, 0, 0, 0, 0, 0]
        if extra is None:
            extra = base[1:]
        params = [max(1, int(turns))] + [int(x) for x in extra]
        params += [0] * (6 - len(params))
        params = params[:6]
        pstat = conn.state.setdefault("pstatus", {})
        efo = enemy_first_order(conn)
        rh = conn.state.get("role_hp") or []
        hps = conn.state.get("mob_hp") or []

        def _alive(o):
            o = int(o)
            if _is_enemy(conn, o):
                i = o - efo
                return 0 <= i < len(hps) and int(hps[i]) > 0
            return 0 <= o < len(rh) and int(rh[o]) > 0

        if orders is None:
            side = (side or "enemy").lower()
            cand = []
            if side in ("enemy", "mob", "enemies", "敌", "敌方"):
                cand = list(enemy_orders(conn))
            elif side in ("ally", "player", "party", "我", "我方"):
                cand = list(range(efo))
            else:
                cand = list(range(efo)) + list(enemy_orders(conn))
        else:
            cand = [int(x) for x in orders]
        out = []
        for o in cand:
            o = int(o)
            if not _alive(o):
                continue
            uid = (_enemy_uid(conn, o) if _is_enemy(conn, o)
                   else _unit_uid(conn, o))
            seq = pstat.setdefault(str(o), [])
            old = [it for it in seq if int(it.get("id") or 0) == sid]
            if old:
                seq[:] = [it for it in seq
                          if int(it.get("id") or 0) != sid]
                if uid:
                    _status_remove(conn, uid, sid)
            # GM 下发不是"该单位本次行动"挂上的，第一次行动就要 -1；
            # 不能置 fresh（否则图标多显示 1 回合）。
            seq.append({"id": sid, "case": case, "left": int(turns),
                        "params": params, "src": 0, "fresh": False})
            if uid:
                _status_append(conn, uid, sid, params)
            _sync_role_flags(conn, o)
            try:
                _sync_status_attrs(conn, o)
            except Exception:
                pass
            out.append(o)
        return out
    except Exception:
        return []


def gm_apply_enemy_status(conn, sid, turns=3, extra=None):
    """兼容旧 estatus：给所有存活敌人挂状态。"""
    return gm_apply_status(conn, sid, turns, extra, side="enemy")


def _live_attrs(conn, order):
    """该单位当前的最终属性（基础 + 状态/被动修正），给 GM 实时查看用。

    RoleAttribute 键：1 当前HP / 2 MaxHP / 3 EP / 4 MaxEP / 5 CP /
    6 STR / 7 DEF / 8 ATS / 9 ADF / 10 SPD / 11 MOV / 12 DEX / 13 AGL / 14 RNG。
    HP/EP/CP 由账本单独给，这里只算基础属性；SPD 以 battle_spd 为基。
    """
    try:
        order = int(order)
        if _is_enemy(conn, order):
            base = dict(_enemy_base_attrs(conn, order) or {})
        else:
            rid = order_role(conn, order)
            if rid is None:
                return {}
            import player_data as _PD
            base = dict(RA.player_attrs(
                conn, int(rid), _PD.base_uid_of(conn, rid)) or {})
        _spd = int((conn.state.get("battle_spd") or {}).get(order) or 0)
        if _spd > 0:
            base[10] = _spd
        flat, pct = _attr_mods(conn, order)
        out = {}
        for k, v in base.items():
            try:
                k = int(k)
                v = float(v)
            except (TypeError, ValueError):
                continue
            if k not in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14):
                continue
            val = v * (100.0 + float(pct.get(k, 0))) / 100.0 \
                + float(flat.get(k, 0))
            if k == 5:
                val = min(float(CP_MAX), val)
            out[str(k)] = int(round(max(0.0, val)))
        return out
    except Exception:
        return {}


def gm_battle_targets(conn):
    """当前战斗的敌我名单（独立状态工具 `gwho` / 战斗工具实时属性用）。

    返回 {in_battle, efo, targets:[{order, side, role, name, hp, max_hp,
    alive, cp, attrs, statuses}]}。Order 与客户端 BattleRoles 下标一致：
    我方先发+替补在前，敌人从 efo 开始。attrs 是**当前最终值**
    （基础 + 状态/被动修正，含 DEF/DEX 下降等实时效果）。
    """
    out = {"in_battle": bool(conn.state.get("in_battle")),
           "efo": 0, "targets": []}
    try:
        efo = int(enemy_first_order(conn))
        out["efo"] = efo
        rh = conn.state.get("role_hp") or []
        rhm = conn.state.get("role_hp_max") or []

        def _statuses(o):
            seq = ((conn.state.get("pstatus") or {}).get(str(int(o))) or [])
            return [{"id": int(it.get("id") or 0),
                     "case": int(it.get("case") or 0),
                     "left": int(it.get("left") or 0)}
                    for it in seq]

        for o in range(efo):
            hp = int(rh[o]) if o < len(rh) else 0
            mx = int(rhm[o]) if o < len(rhm) else hp
            out["targets"].append({
                "order": o, "side": "ally", "role": order_role(conn, o) or 0,
                "name": _battle_name(conn, o), "hp": hp, "max_hp": mx,
                "alive": hp > 0, "cp": int(_cp_get(conn, o)),
                "attrs": _live_attrs(conn, o),
                "statuses": _statuses(o)})
        mobs = _battle_mobs(conn)
        mh = conn.state.get("mob_hp") or []
        hps = list(mobs.get("hps") or [])
        roles = list(mobs.get("roles") or [])
        for i, rid in enumerate(roles):
            o = efo + i
            hp = int(mh[i]) if i < len(mh) else 0
            mx = int((_enemy_base_attrs(conn, o) or {}).get(2) or 0)
            if mx <= 0:
                mx = int(float(hps[i])) if i < len(hps) else hp
            mx = max(hp, mx)
            out["targets"].append({
                "order": o, "side": "enemy", "role": int(rid),
                "name": _battle_name(conn, o), "hp": hp, "max_hp": mx,
                "alive": hp > 0, "cp": int(_cp_get(conn, o)),
                "attrs": _live_attrs(conn, o),
                "statuses": _statuses(o)})
    except Exception:
        pass
    return out


def _status_remove(conn, uid, sid):
    """S_STATUS Remove(514)：intargs[0]=id / strargs[0]=uid。"""
    conn.push(R.C_STATUS, uint32=[[514], [int(sid)]], strings=[[str(uid)]])


def _status_tick_push(conn, uid, sid):
    """S_STATUS Tick(515)：intargs[0]=id / strargs[0]=uid → TickCounter++。

    客户端 UIStatusIcon.SetText 显示 TickCountdown = TickCounterCap − TickCounter，
    所以单位每行动一次（且该状态不是刚挂上的 fresh）就推一次，数字才会 -1。"""
    conn.push(R.C_STATUS, uint32=[[515], [int(sid)]], strings=[[str(uid)]])


def _status_event_push(conn, uid, sid):
    """S_STATUS Event(516)：intargs[0]=id / strargs[0]=uid → EventCounter++。

    带 event 的状态（如 1058 戦闘不能回避 4 次、772 魔法攻撃無効 5 次）在
    「发动一次」时推，图标上显示的是 EventCounterCap − EventCounter。"""
    conn.push(R.C_STATUS, uint32=[[516], [int(sid)]], strings=[[str(uid)]])


def _regen_tick(conn, order, it):
    """case 1 持续回复（行动结束 +1 跳）。

    数据（碧の軌跡 wiki 同款）：
      * アースグロウ status 10302/10303（icon 1051）= 每回合 HP 10% 回复；
      * メルティライズ status 10301（icon 1052） = 每回合 CP +10。
    5 回合由 pstatus.left 控制（status caseParams[0]=5）。
    """
    icon = _status_icon_id(it.get("id"))
    o = int(order)
    if icon == 1051:
        if _is_enemy(conn, o):
            return
        rh = conn.state.get("role_hp") or []
        rmx = conn.state.get("role_hp_max") or []
        if not (0 <= o < len(rh)) or int(rh[o] or 0) <= 0:
            return
        cur = int(rh[o])
        mx = int(rmx[o]) if 0 <= o < len(rmx) and int(rmx[o] or 0) > 0 else 0
        if mx <= 0:
            mx = int((_player_max_hp(conn) or {}).get(o) or cur)
        heal = max(1, int(round(mx * 0.10)))
        new = min(mx, cur + heal) if mx > 0 else cur + heal
        if new <= cur:
            return
        rh[o] = new
        conn.state["role_hp"] = rh
        _push_attr(conn, o, 1, new)
        # 2026-10-25 用户第 2 条：持续回复要有可见演出。224 只改 RoleData，
        # 队伍血条要等下一个攻击包的 UIBattleInfo.Refresh 才会动；这里把
        # 回复量排进 225 battleTickInfo（与 CP 飘字同通道），动作收尾时
        # 立刻飘绿字并刷新血条。
        try:
            if conn.state.get("in_battle"):
                conn.state.setdefault("regen_float_q", []).append(
                    [int(o), int(new - cur)])
        except Exception:
            pass
        _status_log(conn, "> [状态] Order %s 的持续回复（status %s）："
                          "HP +%s（→%s/%s）" % (o, it.get("id"),
                                                new - cur, new, mx))
        try:
            BLOG.status(conn, "%s 的持续回复（status %s）：HP +%s（→%s/%s）"
                        % (_battle_name(conn, o), it.get("id"),
                           new - cur, new, mx))
        except Exception:
            pass
    elif icon == 1052:
        cur = _cp_get(conn, o)
        # 2026-10-25 用户第 1 条：メルティライズ（status 10301）是**每回合
        # CP+30**，不是 +10。其他 icon 1052 的持续回复状态设计数据里没有
        # 明确数值，保持旧值 +10。
        gain = 30 if int(it.get("id") or 0) == 10301 else 10
        # show 默认（正增长入飘字队列）→ 动作收尾的 225 tick 演出 CP；
        # 满 CP 时 delta=0，_cp_float_pop 会跳过，不飘 0。
        new = _cp_add(conn, o, gain)
        if new != cur:
            _push_attr(conn, o, 5, new)
        _status_log(conn, "> [状态] Order %s 的持续回复（status %s）："
                          "CP +%s（→%s）" % (o, it.get("id"),
                                             new - cur, new))


# 状态 case → (RoleAttribute, 符号)。RoleAttribute：6 STR / 7 DEF / 8 ATS /
# 9 ADF / 10 SPD / 11 MOV / 12 DEX / 13 AGL / 14 RNG / 15 HIT / 17 MISS /
# 19 CRIT / 32 LUCK（客户端 StatusCase 枚举 516-541）。
_ATTR_CASE_MAP = {
    516: (6, 1), 517: (6, -1),
    518: (7, 1), 519: (7, -1),
    520: (8, 1), 521: (8, -1),
    522: (9, 1), 523: (9, -1),
    524: (10, 1), 525: (10, -1),
    526: (11, 1), 527: (11, -1),
    528: (12, 1), 529: (12, -1),
    530: (13, 1), 531: (13, -1),
    532: (14, 1), 533: (14, -1),
    534: (15, 1), 535: (15, -1),
    536: (17, 1), 537: (17, -1),
    538: (19, 1), 539: (19, -1),
    540: (32, 1), 541: (32, -1),
    # 命中率/回避率补正（StatusCase 672-675）
    672: (16, 1), 673: (16, -1),
    674: (18, 1), 675: (18, -1),
    # 最大 HP / EP（RoleAttribute 2 / 4）
    512: (2, 1), 513: (2, -1),
    514: (4, 1), 515: (4, -1),
    # 元素追加（RoleAttribute 51-57；参数[2]=值，元素由 case 决定）
    542: (51, 1), 543: (51, -1),
    544: (52, 1), 545: (52, -1),
    546: (53, 1), 547: (53, -1),
    548: (54, 1), 549: (54, -1),
    550: (55, 1), 551: (55, -1),
    552: (56, 1), 553: (56, -1),
    554: (57, 1), 555: (57, -1),
    # 全元素追加（无独立 RoleAttribute → 用 58 作哨兵，元素计算时全适用）
    556: (58, 1), 557: (58, -1),
    # EP 消耗率（RoleAttribute 41-47，基准 100）
    680: (41, 1), 681: (41, -1),
    682: (42, 1), 683: (42, -1),
    684: (43, 1), 685: (43, -1),
    686: (44, 1), 687: (44, -1),
    688: (45, 1), 689: (45, -1),
    690: (46, 1), 691: (46, -1),
    692: (47, 1), 693: (47, -1),
    # 全属性 EP 消耗率（无独立 RoleAttribute → 用 59 作哨兵）
    1060: (59, 1), 1061: (59, -1),
    # 战技 CP 消耗率 / 固定值（RoleAttribute 48 / 49）
    694: (48, 1), 695: (48, -1),
    696: (49, 1), 697: (49, -1),
    # 最终伤害减免率 / 固定值（RoleAttribute 26 / 27）
    706: (26, 1), 707: (26, -1),
    708: (27, 1), 709: (27, -1),
}

# 这些 RoleAttribute 的值语义固定是百分比/固定值（不吃 ValueType）。
_RATE_ATTRS = set(range(41, 49)) | {26, 59}
_POINT_ATTRS = {49, 27} | set(range(51, 59))

# ---- 2026-10-25 用户第 1 条：+属性% アーツ叠层（最多 1 次）----
# クレスト / ラ・クレスト（DEF+25）、フォルテ / ラ・フォルテ（STR+25）、
# クロノドライブ（SPD+25）、フォルトゥナ（ATS+25 / ADF+25）、
# セイント（STR+25 / DEF+25）在效果未到期前再放一次 = **叠一层**：
#   * 数值 25+25 = 50（客户端 StatusDefine.ATTR_CAP_PERCENT：STR/DEF/ATS/
#     ADF/SPD 的百分比上限 = 50）；
#   * 回合数立刻回到新一次的满值（不看剩余回合）；
#   * 客户端 IncreaseOrDecreaseAttr.CapReached（Value>=50）→ 自动改用
#     status 行的 `_iconIdOnCap`（红色版图标）。
# 旧实现同 id 再获得只刷新回合、数值不叠（③⁸⁰ 的通用规则），这几支除外。
_STACKABLE_BUFF_SKILLS = {
    121, 122, 200, 201, 281, 320, 361,            # 基础 7 支
    1121, 1122, 1200, 1201, 1281, 1320, 1361,     # 强化版（同效果）
    3018, 3218, 4091, 4094, 24132, 24400, 24401,  # 其他同名单体/敌方版
}
_STACKABLE_ATTR_CAP = {6: 50, 7: 50, 8: 50, 9: 50, 10: 50}
# RoleAttribute 6 STR / 7 DEF / 8 ATS / 9 ADF / 10 SPD


def _stack_buff_params(skill_id, case, old, params):
    """可叠层 BUFF 的第二次施加 → 合并后的 params（不满足返回 None）。

    old = pstatus 里的旧条目（含 params / src_skill）。要求两层都来自
    可叠层技能，避免和被动/其他来源的同属性状态混在一起。
    """
    try:
        if int(skill_id) not in _STACKABLE_BUFF_SKILLS:
            return None
        ent = _ATTR_CASE_MAP.get(int(case or 0))
        if not ent or int(ent[1]) != 1:
            return None
        cap = _STACKABLE_ATTR_CAP.get(int(ent[0]))
        if not cap:
            return None
        if int((old or {}).get("src_skill") or 0) not in _STACKABLE_BUFF_SKILLS:
            return None
        p = [int(x) for x in (params or [])]
        op = [int(x) for x in ((old or {}).get("params") or [])]
        if len(p) < 3 or len(op) < 3 or int(p[1]) != 2 or int(op[1]) != 2:
            return None
        p[2] = min(cap, max(0, int(op[2])) + max(0, int(p[2])))
        return p
    except (TypeError, ValueError, IndexError):
        return None



def _add_attr_mod(flat, pct, case, params):
    ent = _ATTR_CASE_MAP.get(int(case or 0))
    if not ent:
        return
    attr, sign = ent
    vt = _p_int(params, 1)
    val = _p_int(params, 2)
    if not val:
        return
    v = sign * val
    if attr in _RATE_ATTRS or vt == 2:  # 百分比
        pct[attr] = pct.get(attr, 0) + v
    elif attr in _POINT_ATTRS or vt != 2:  # 固定值
        flat[attr] = flat.get(attr, 0) + v


def _attr_mods(conn, order, include_passive=True):
    """该 Order 当前所有生效状态带来的属性修正 → (flat, pct)。"""
    flat, pct = {}, {}
    for it in ((conn.state.get("pstatus") or {}).get(str(int(order))) or []):
        _add_attr_mod(flat, pct, it.get("case"), it.get("params"))
    if include_passive:
        uid = _unit_uid(conn, int(order))
        for (u, sid), params in ((conn.state.get("passive_status_params") or {})
                                 .items()):
            if u != uid:
                continue
            case = int(_status_cases().get(str(sid)) or 0)
            _add_attr_mod(flat, pct, case, params)
        # 说明文本的常驻属性（text_stats.attr_pct；26=最终伤害减免率）
        try:
            _tf = _fx_role(conn, int(order))
            for _k, _v in (_tf.get("text_attr_pct") or {}).items():
                pct[int(_k)] = pct.get(int(_k), 0.0) + float(_v)
        except Exception:
            pass
        try:
            _nb = _named_buff_agg(conn, int(order))
            for _k, _v in (_nb.get("attr_pct") or {}).items():
                pct[int(_k)] = pct.get(int(_k), 0.0) + float(_v)
            for _k, _v in (_nb.get("attr_flat") or {}).items():
                flat[int(_k)] = flat.get(int(_k), 0.0) + float(_v)
        except Exception:
            pass
    # 计算器测试阵容：受击减伤%（26）/固定减伤（27）
    try:
        _e = _test_lineup_entry(conn, order)
        if _e:
            _rp = float(_e.get("receive_pct") or 0)
            if _rp:
                pct[26] = pct.get(26, 0.0) + _rp
            _rq = float(_e.get("receive_point") or 0)
            if _rq:
                flat[27] = flat.get(27, 0.0) + _rq
    except Exception:
        pass
    return flat, pct


def _enemy_base_attrs(conn, order):
    """敌方单位的客户端基础属性（_mob_attrs + spec 覆盖）。"""
    try:
        mobs = _battle_mobs(conn)
        idx = int(order) - enemy_first_order(conn)
        roles = mobs.get("roles") or []
        if not (0 <= idx < len(roles)):
            return {}
        role = int(roles[idx])
        lv = max(1, int(mobs.get("lv") or 1))
        base = dict(RA._mob_attrs(role, lv) or {})
        # 测试战斗 / 世界BOSS走 enemy_roles：RoleData.attribute 才是客户端
        # 实际属性（含 MaxHp/STR/DEF…），_mob_attrs 查不到这些定制行。
        ers = mobs.get("enemy_roles") or []
        if 0 <= idx < len(ers):
            for _k, _v in (ers[idx].get("attribute") or {}).items():
                try:
                    base[int(_k)] = float(_v)
                except (TypeError, ValueError):
                    continue
        for _key, _attr in (("strs", 6), ("atss", 8), ("defs", 7),
                            ("adfs", 9), ("spds", 10), ("movs", 11),
                            ("dexs", 12), ("agls", 13), ("rngs", 14)):
            arr = mobs.get(_key)
            if arr and 0 <= idx < len(arr) and arr[idx] is not None:
                base[_attr] = float(arr[idx])
        # 属性有効率（51-57）基准 = element_effect 行原值（100 制）。
        # 状态 542-557 在它上面加减，_sync_status_attrs 用这里当基准。
        try:
            _info = ((_element_data().get("roles") or {})
                     .get(str(int(role))) or {})
            _eff = ((_element_data().get("effects") or {})
                    .get(str(int(_info.get("effect") or 0))) or [])
            for _e in range(1, 8):
                if len(_eff) >= 7:
                    base[50 + _e] = float(_eff[_e - 1])
        except Exception:
            pass
        return base
    except Exception:
        return {}


def _sync_status_attrs(conn, order):
    """把「基础属性 + 当前状态修正」用 224 AttrUpdate 推给客户端。

    客户端 RoleData 属性是服务器下发的绝对值（状态池只负责图标/FX），
    所以观察面板要看得到 buff，必须服务器自己算好再推。
    基础值 = RA.player_attrs（复刻 RoleData.ConstructRole，含装备/衣装/潜在力）；
    敌方 = `_enemy_base_attrs`（_mob_attrs + 测试 spec 覆盖）。
    SPD 特殊：客户端已被公会设施 224 改过（battle_spd），在其基础上乘状态%。"""
    order = int(order)
    if order >= enemy_first_order(conn):
        base = _enemy_base_attrs(conn, order)
        if not base:
            return
    else:
        rid = order_role(conn, order)
        if rid is None:
            return
        try:
            import player_data as PD
            uid = PD.base_uid_of(conn, rid)
            base = RA.player_attrs(conn, int(rid), uid) or {}
        except Exception:
            return
    flat, pct = _attr_mods(conn, order)
    # Command/Aura 的属性由 _fx_party 统一结算（持有者存活时对全队生效），
    # 但 _attr_mods 只读状态账本。观察面板/224 同步也要把 aura 算进去，
    # 否则非持有者看不到指挥技的属性加成。
    if not _is_enemy(conn, order):
        try:
            _pt = _fx_party_at(conn, order)
            for _k, _v in (_pt.get("attr_pct") or {}).items():
                pct[int(_k)] = pct.get(int(_k), 0.0) + float(_v)
            for _k, _v in (_pt.get("attr_flat") or {}).items():
                flat[int(_k)] = flat.get(int(_k), 0.0) + float(_v)
            if _pt.get("str_pct"):
                pct[6] = pct.get(6, 0.0) + float(_pt["str_pct"])
        except Exception:
            pass
    applied = conn.state.setdefault("attr_display", {})
    prev = applied.setdefault(str(order), {})
    for attr in sorted(set(list(flat) + list(pct) + list(prev))):
        # wa215（用户第 3 条：被动/Command 的 CP 消耗增减要显示在战技面板）：
        # 客户端 SkillInfo.ComputeCost 读 RoleAttribute.CpCostRate(48，基准
        # 100) / CpCostPoint(49)。角色基础属性表里没有这两项（base=0），
        # 不能走下面的 b<=0 跳过；也没有「绝对值」语义——直接推
        # 100+百分比补正 / 固定值补正。
        if attr in (48, 49):
            if attr == 48:
                v = max(1, int(round(100.0 + float(pct.get(48, 0)))))
            else:
                v = int(round(float(flat.get(49, 0))))
            if prev.get(attr) != v:
                _push_attr(conn, order, attr, v)
                prev[attr] = v
            continue
        if attr == 10:   # Spd：含公会设施后的现值 × 状态%
            b = int((conn.state.get("battle_spd") or {}).get(order)
                    or _client_base_spd(conn, order))
        else:
            b = int(base.get(attr) or 0)
        if b <= 0:
            continue
        # ③⁸⁶ MaxHp：以 115 的原始上限（role_hp_base_max）为基数，
        # 公会 HP% 与被动/Command HP% **相加**（与伤害属性的百分比口径
        # 一致），不能再拿 RA.player_attrs 覆盖掉公会加成。
        if attr == 2:
            _bhm = conn.state.get("role_hp_base_max") or []
            if 0 <= order < len(_bhm) and int(_bhm[order] or 0) > 0:
                _gp = float((conn.state.get("guild_bonus") or {})
                            .get("hp_pct") or 0)
                v = int(round(int(_bhm[order])
                              * (100.0 + _gp + float(pct.get(2, 0)))
                              / 100.0 + float(flat.get(2, 0))))
            else:
                v = int(round(b * (100.0 + float(pct.get(attr, 0)))
                              / 100.0 + float(flat.get(attr, 0))))
        elif attr == 4 and not _is_enemy(conn, order):
            # MaxEp 用 _max_ep（含装备/被动/Command/guild ep_flat），
            # 保证与服务器实际施法上限一致。
            try:
                _mx_ep = _max_ep(conn, order)
            except Exception:
                _mx_ep = 0
            v = _mx_ep if _mx_ep > 0 else int(round(
                b * (100.0 + float(pct.get(attr, 0))) / 100.0
                + float(flat.get(attr, 0))))
        else:
            v = int(round(b * (100.0 + float(pct.get(attr, 0))) / 100.0
                          + float(flat.get(attr, 0))))
        v = max(1, v)
        if prev.get(attr) == v:
            continue
        _push_attr(conn, order, attr, v)
        prev[attr] = v
        if attr == 2 and conn.state.get("in_battle"):
            # 512/513 MaxHp：账本同步。
            # ③⁸⁶：战斗开始第一次落地（115 之后、apply_guild_battle_bonus
            # 统一重推）时，HP 直接回满到新上限——味方全体 HP% 被动
            # 开局应当看到满血；进入战斗后的 buff/到期只夹紧不超过上限。
            _rhm = conn.state.get("role_hp_max") or []
            _rhp = conn.state.get("role_hp") or []
            _start = not conn.state.get("battle_start_attr_done")
            if order < len(_rhm):
                _rhm[order] = v
            if order < len(_rhp):
                if _start:
                    _rhp[order] = v
                    try:
                        _push_attr(conn, order, 1, v)     # Hp
                    except Exception:
                        pass
                else:
                    _rhp[order] = min(int(_rhp[order] or 0), v)
            conn.state["role_hp_max"] = _rhm
            conn.state["role_hp"] = _rhp
        if attr == 4 and conn.state.get("in_battle"):
            # 514/515 MaxEp：战斗开始回满；之后不超过新上限。
            # 玩家用 _max_ep（含装备/被动/Command/guild ep_flat）保证与
            # 服务器实际施法扣 EP 的上限一致；敌方仍用基础值。
            if not _is_enemy(conn, order):
                try:
                    _mx_ep = _max_ep(conn, order)
                    if _mx_ep > 0:
                        v = _mx_ep
                except Exception:
                    pass
            _ep = conn.state.setdefault("role_ep", {})
            _start_ep = not conn.state.get("battle_start_attr_done")
            if _start_ep:
                _ep[order] = v
                try:
                    _push_attr(conn, order, 3, v)         # Ep
                except Exception:
                    pass
            elif int(_ep.get(order) or 0) > v:
                _ep[order] = v
        if attr == 10:
            # Spd：服务器 ATB 的 delay 公式必须用同一个整数（客户端已收到 224）
            for u in (conn.state.get("atb") or []):
                if int(u[0]) == order:
                    u[1] = v
                    break
        _status_log(conn, "> [状态] Order %s 属性同步：attr %s -> %s"
                    "（flat %s / pct %s%%）"
                    % (order, attr, v, flat.get(attr, 0), pct.get(attr, 0)))


def _delayed_hp_push(conn, order, hp, delay=0.8):
    """延迟 224 HP 写回（戦闘不能回避的 538 复活演出用）。

    攻击包先写 HP=0 让客户端 `AttackPerformCmd.OnDataUpdate` 记 IsDeath；
    如果同帧立刻 224 写回 1，OnDataUpdate 可能看到 HP=1 → 不记死亡，
    `DamageArgs.IsResurrect` 就不成立。延迟到演出开始后再写回。
    """
    import threading

    def _go():
        try:
            _push_attr(conn, int(order), 1, int(hp))
        except Exception:
            pass

    try:
        threading.Timer(float(delay), _go).start()
    except Exception:
        _go()


def _status_at_shift(conn, order, case, params):
    """状态 case 262/263：行动延迟 +/−（GainDelay / LoseDelay）。

    params[0] = 延迟量（设计表样例：143/20、539/500）。263 = 提前。
    状态本身不一定进 pstatus（context=1 的即时型），所以挂状态时顺手结算。
    """
    if int(case or 0) not in (262, 263):
        return 0
    val = int(_p_int(params, 0))
    if not val:
        return 0
    delta = val if int(case) == 262 else -val
    if _atb_shift(conn, int(order), delta):
        _status_log(conn, "> [状态] Order %s 行动延迟 %+d（case %s）"
                    % (order, delta, case))
        return delta
    return 0


def _status_log(conn, msg):
    try:
        import game_server as GS
        GS.log(msg)
    except Exception:
        pass
    # wa148：同一条也进「战斗日志」文件（工具页签实时显示）
    try:
        BLOG.status(conn, str(msg).lstrip("> ").strip())
    except Exception:
        pass


# BUFF 客户端通知时机（2026-10-17 客户端反编译定案，③⁶⁷续12）：
#   doll fx 只由攻击包驱动（extra_status 的 UpdateStatusPerformCmd + 每包队尾的
#   池全量重建），S_STATUS 513 在战斗里没有任何监听者 —— 关键只是"513 进池
#   必须早于该攻击包队尾的全量重建（读池清 fx）"，即随出招同瞬推。曾试的
#   4s 延迟版（等演出结束再推）反而让重建先把 fx 清掉，光圈要等下个攻击包。
#   → 现有实现：BUFF 分支即推 513+213（见 on_player_attack），**不要**再加延迟。


def _status_tick(conn, order):
    """该单位一次行动结束：buff 回合回卷；到期推 514 + 出场。

    ③⁷⁹n（2026-10-18 用户实报"257 这些图标的数字不变，到该结束的回合
    一下子消失"）：图标上的数字是客户端自己算的 TickCountdown =
    caseParams[0] − TickCounter；服务器以前**从不推 515 Tick**，所以
    数字永远停在初始值。现在每次 left -1 且状态还活着就推一次 515。"""
    # 说明文本「行動終了時」效果（含文本 戦闘不能回避）与到期回卷：
    # 即使该单位没有任何状态，也必须走这一步。
    try:
        _fcr = _fx_role(conn, int(order))
        if int(_fcr.get("force_crit_turns") or 0) > 0:
            _fcr["force_crit_turns"] = max(
                0, int(_fcr["force_crit_turns"]) - 1)
        # ③⁸⁵ 敌方 Command debuff「行動終了時 CP-N」（スプリングショット・改/
        # シークレットコード/執念）。必须在 _named_buff_tick 之前结算——
        # 否则本回合到期的 buff 会被先移除。
        if _is_enemy(conn, int(order)):
            _nb_end = _named_buff_agg(conn, int(order))
            _ecp = int(_nb_end.get("action_end_cp") or 0)
            if _ecp:
                _v = _cp_add(conn, int(order), _ecp)
                conn.push(R.C_BATTLE, uint32=[[224]],
                          sint32=[[int(order), 5, _v]], strings=[[]])
                _status_log(conn, "> [指挥] Order %s 行动结束 CP%+d → %s"
                            % (order, _ecp, _v))
        _named_buff_tick(conn, int(order))
        _text_shield_tick(conn, int(order))
        _text_survive_tick(conn, int(order))
        _passive_timed_tick(conn, int(order))
        _passive_hp_conditions(conn, int(order))
        _passive_text_action_end(conn, int(order))
    except Exception:
        pass
    pstat = conn.state.get("pstatus") or {}
    seq = pstat.get(str(int(order)))
    if not seq:
        return
    # 毒/炎伤/冻结：在该单位**行动结束**时结算（2026-10-22 用户修正）。
    # 必须放在回合数 -1 之前：状态本回合到期也照常吃这一跳。
    _dot_end_turn(conn, order)
    uid = _unit_uid(conn, order) or _enemy_uid(conn, order)
    keep, out = [], []
    for it in seq:
        if it.get("no_tick"):
            # 次数型盾（8041/8043 物理無効 3/5 次）：只在被击时由
            # _shield_take 减次数，不随行动回合减少。
            keep.append(it)
            continue
        if it.pop("fresh", False):
            keep.append(it)          # 挂上那一手不扣
            continue
        # 2026-10-25 用户第 3 条：アースグロウ/メルティライズ 的持续回复
        # 在行动结束时结算（本回合到期也照常吃这一跳）。
        if int(it.get("case") or 0) == 1 \
                and _status_icon_id(it.get("id")) in (1051, 1052):
            try:
                _regen_tick(conn, order, it)
            except Exception:
                pass
        it["left"] = int(it.get("left") or 0) - 1
        if it["left"] > 0:
            keep.append(it)
            if uid:
                _status_tick_push(conn, uid, it["id"])
            try:
                BLOG.status(conn, "%s 的 status %s 剩余 %d 回合"
                            "（本回合结束 -1，case %s）"
                            % (_battle_name(conn, order), it["id"],
                               int(it["left"]), it.get("case")))
            except Exception:
                pass
        else:
            out.append(it)
    if out:
        for it in out:
            # 514 只更新状态池；客户端头顶的**图标/FX**要等下一个攻击包的
            # 全量重建（UpdateStatusPerformCmd(null)）才会清。移动/待機包
            # 没有重建 → "图标没了特效还在"（用户 2026-10-22 实报）。
            # 记进 pending，随**下一个攻击包**的 extra_status 发 Remove，
            # 让 UpdateStatusPerformCmd 直接 RemoveStatusFx（同 514 的
            # status_change=2 语义）。
            try:
                conn.state.setdefault("pending_status_remove", []).append(
                    (int(order), int(it["id"]),
                     [int(x) for x in (it.get("params") or [])]))
            except Exception:
                pass
            if uid:
                _status_remove(conn, uid, it["id"])
            _status_log(conn, "> [状态] Order %s 的 %s（case %s）到期解除"
                        % (order, it["id"], it.get("case")))
    if keep:
        pstat[str(int(order))] = keep
    else:
        pstat.pop(str(int(order)), None)
    # ③⁷⁹g 不死蝶・極的魔法攻撃無効：按该角色自己的回合数递减（7 回合）
    try:
        fx = _fx_role(conn, order)
        if fx and int(fx.get("magic_null_turns") or 0) > 0:
            fx["magic_null_turns"] = int(fx["magic_null_turns"]) - 1
            if fx["magic_null_turns"] <= 0:
                add = int(fx.get("magic_null_add") or 0)
                uid = _unit_uid(conn, int(order))
                if add and uid:
                    _status_remove(conn, uid, add)
                _status_log(conn, "> [状态] Order %s 的魔法攻撃無効 到期"
                                  "（7 回合）" % order)
    except Exception:
        pass
    # 到期可能清掉隐身等 → 旗标 213 同步
    _sync_role_flags(conn, int(order))
    # ③⁷⁹n：到期/回卷后属性面板也要跟着回去（224 绝对值）
    try:
        _sync_status_attrs(conn, int(order))
    except Exception:
        pass
    # ③⁸⁸：会心/伤害%/暴伤 buff 到期后观察面板同样要回落（月光蝶 1080）
    try:
        _sync_observe_stats(conn)
    except Exception:
        pass


def _status_clear_all(conn):
    """战斗结束：账上还挂着的 buff 全部推 514 清掉（客户端 ClearOnBattleEnded
    也会兜底，双保险；幂等）。"""
    # 记下这一场清过的 (uid,status)：撤退时客户端可能已离开战斗 UI 收不到
    # 514，下一场 StartBattle 前补发（见 push_start_battle）。
    _stale = conn.state.setdefault("status_stale", [])

    def _rec(uid, sid):
        try:
            key = [str(uid), int(sid)]
        except (TypeError, ValueError):
            return
        if key not in _stale:
            _stale.append(key)

    pstat = conn.state.pop("pstatus", None) or {}
    for o_s, seq in pstat.items():
        # ③⁸⁷：敌方 debuff 也记在 pstatus（order >= enemy_first_order），
        # 清场时 uid 必须走 _enemy_uid，否则图标留在敌方头上。
        uid = _unit_uid(conn, int(o_s)) or _enemy_uid(conn, int(o_s))
        if not uid:
            continue
        for it in seq:
            _rec(uid, it["id"])
            _status_remove(conn, uid, it["id"])
    # ③⁶⁷续：被动注入的图标同样清（passive_status = [(uid, add_id)…]）。
    for uid, sid in (conn.state.pop("passive_status", None) or []):
        _rec(uid, sid)
        _status_remove(conn, uid, sid)
    conn.state.pop("passive_timed", None)
    # ③⁸⁴ 具名 buff 的图标 status（190001-190070）同样一场一清。
    for uid, sid in (conn.state.pop("named_icon_status", None) or []):
        _rec(uid, sid)
        _status_remove(conn, uid, sid)
    # 2026-10-24：被动/Command 常驻图标（190088+）同样清场。
    for uid, sid in (conn.state.pop("passive_icon_display", None) or []):
        _rec(uid, sid)
        _status_remove(conn, uid, sid)
    # ③⁷⁹n：被动属性的参数账本/属性面板快照同样一场一清
    conn.state.pop("passive_status_params", None)
    conn.state.pop("passive_status_sources", None)
    conn.state.pop("aura_display", None)
    conn.state.pop("attr_display", None)
    # ③⁷⁹g：被动数值账本也是一场一算（下一场 passive_inject 重建）
    conn.state.pop("passive_fx", None)
    # 到期状态的"随下个攻击包 RemoveStatusFx"队列同样一场一清
    conn.state.pop("pending_status_remove", None)
    conn.state.pop("_dot_float_infos", None)
    # 2026-10-17：公会低減系挂在敌方身上的 status（117/119/121/123）。
    _guild_proc_clear(conn)
    # ③⁶⁷续2：旗标 213 清场（只对有非零旗标的 order 推全 0 字典）。
    sent = conn.state.pop("role_flags", None) or {}
    zero = {k: 0 for k in _ROLE_FLAG_KEYS}
    import json as _jf
    for o_s, d in sent.items():
        if any(v for v in (d or {}).values()):
            conn.push(R.C_BATTLE, uint32=[[213]], sint32=[[int(o_s)]],
                      strings=[[_jf.dumps(zero, ensure_ascii=False)]])


_SKILL_PASSIVES = None


def _skill_passives():
    """skill_passives.json（build_skill_passives.py 离线导出）：battle_battlestart
    技能 → {type, next}。服务器没有 design skill 表（design.table 不含它），
    同 skill_adds/status_cases 的做法。"""
    global _SKILL_PASSIVES
    if _SKILL_PASSIVES is None:
        import json as _j
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "skill_passives.json"), encoding="utf-8") as f:
                _SKILL_PASSIVES = _j.load(f)
        except (OSError, ValueError):
            _SKILL_PASSIVES = {}
    return _SKILL_PASSIVES


_CRAFT_LEARNING = None


def _craft_learning():
    """craft_learning.json：{craftGroup: [[skill, …, 卡组, …], …]}。
    "卡组"列（第 5~7 列之一）= 学这个技能的卡（62112 → 62101…）。"""
    global _CRAFT_LEARNING
    if _CRAFT_LEARNING is None:
        import json as _j
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "craft_learning.json"), encoding="utf-8") as f:
                _CRAFT_LEARNING = _j.load(f)
        except (OSError, ValueError):
            _CRAFT_LEARNING = {}
    return _CRAFT_LEARNING


def _passive_skill_ids(conn, rid):
    """角色被动/常驻技能 id（battle_battlestart 且 _type ∈ {3 Passive, 4 Aura}）。

    ⚠️ 2026-10-17 修：**必须按"卡组"过滤**——craftGroup 表是全家桶（同一角色
    多张卡共用，43 条），不过滤会把别的卡的被动也挂上（实机：62 头上一坨
    51 条乱图标）。学籍行 = craft_learning[craftGroup] 中"卡组列 ==
    rid//100*100+1"的行（62112 → 62101；302 → 301 同式）。craft_swap 换当前版。

    ⚠️ 2026-10-16 深夜续（用户："莉夏的 command 技能没见有图标，是不是没生效"）：
    **（Command）技能 = _type 4 = EnType.Aura**（Passive=3；客户端
    Skill.IsHideInBattle：Passive/Aura 都不进战斗菜单，靠常驻挂）。
    此前只收 type==3，莉夏 62112 的「月光の凶刃・EX Ⅱ」(1322172, type=4,
    8109=Def+15% / 8432=暴击+8 / 12308=魔法伤害系) 整条被排除 → 无图标、
    无效果。Aura 与 Passive 同属"战斗开始常驻"，一律随 passive_inject 挂。"""
    try:
        import player_data as PD
        rj = PD._role_json()
        g = ((rj.get("roles") or {}).get(str(rid)) or {}).get("craftGroup")
        if not g:
            return []
        # ★ 2026-10-21（用户第 12 条）：被动/指挥技必须先过
        # craft_learning 的**解锁条件**（复刻客户端 Craft.CheckCraftLearning）：
        #   cond1=Rarity(1)  rarity >= param      —— 低星角色不能吃高星专属被动
        #   cond2=Avatar(4)  avatar_id == param   —— 装扮专属（艾莉等）
        #   cond3=Aura(3)    技能组在当前战技列表里
        #   cond4=Equipment(5) 装备组（本服无数据 → 保守不启用该行）
        # 旧实现只看 row[4:7] 里是否出现 rid//100*100+1，结果把
        # [..,1,6,3,0,4,4701] 这种「Rarity6 + Avatar4701」行也挂给了
        # 1★ 艾莉（实机：被动/指挥技未解锁却有 ATS 增益图标）。
        adv = (PD._adv_json().get("roles") or {}).get(str(int(rid))) or {}
        rarity = int(adv.get("rarity") or 0)
        avatar = int(adv.get("avatar_id") or 0)
        server_crafts = [int(x) for x in
                         ((PD.craft_data(conn).get(str(g)) or {})
                          .get("crafts") or [])]
        # 没有战技列表数据时（离线自测/未拥有角色）不启用 Aura 条件，
        # 否则会把原本可用的 Command 被动全部锁死。真实账号一定有该组数据。
        _enforce_aura = bool(server_crafts)
        try:
            import rewards as _RW
            _chains = _RW._skill_chains()
        except Exception:
            _chains = {}

        def _grp(s):
            return int((_chains.get(str(s)) or {}).get("grp") or s)

        def _contains(lst, sk):
            gs = _grp(sk)
            return any(_grp(x) == gs for x in lst)

        roots = []
        for row in (_craft_learning().get(str(g)) or []):
            if not isinstance(row, list) or not row:
                continue
            try:
                sk = int(row[0])
                conds = [(int(row[i * 2 - 1]), int(row[i * 2]))
                         for i in (1, 2, 3)]
            except (IndexError, TypeError, ValueError):
                continue
            ok = True
            for c, p in conds:
                if c == 1 and rarity < p:
                    ok = False
                elif c == 3 and _enforce_aura \
                        and not _contains(server_crafts, sk):
                    ok = False
                elif c == 4 and avatar != p:
                    ok = False
                elif c == 5:
                    # 装备组条件的行（如 228411）本服无装备组表 → 不启用
                    ok = False
                if not ok:
                    break
            if ok:
                roots.append(sk)
        if not roots:
            return []
        swap = (conn.state.get("craft_swap") or {}).get(str(g)) or {}
        tab = _skill_passives()
        # wa244：测试阵容把战技列表拉到满级，但 `craft_swap` 仍只有真实
        # 账号的升级账 → 被动/Command 一直按**根 id（Lv1）**取值。
        # 实机对比：月光の凶刃 root=STR3/暴击5，满级 132292=STR5/暴击8；
        # 次の一手 root=暴击10/暴伤10，满级 125472=15/15 → 实战伤害
        # 比计算器（按满级算）低一截。测试阵容激活时走到链末端。
        _tl = conn.state.get("test_lineup") or {}
        _test_max = bool(
            _tl.get("active")
            and str(int(rid)) in (_tl.get("members") or {}))
        out = set()
        for root in roots:
            s = int(swap.get(str(root), root))
            if _test_max:
                cur = int(root)
                _seen = set()
                while cur and cur not in _seen:
                    _seen.add(cur)
                    _nxt = int((_chains.get(str(cur)) or {}).get("next") or 0)
                    if not _nxt or _nxt in _seen:
                        break
                    cur = _nxt
                s = int(cur)
            if int((tab.get(str(s)) or {}).get("type") or 0) in (3, 4):
                out.add(s)
        return sorted(out)
    except Exception:
        return []


def _guild_active_skills(conn):
    """已発動设施当前等级的 skillID 列表（guild_level._skillID）。

    公会本部 key=1 的 skillID 是**成员上限**（客户端
    m_MemberAmount = BuildMap[1][lv].skillID，反编译 251085），不是战斗技能，
    跳过。其余设施的等级行 skillID ∈ 560xx/563xx/566xx。
    """
    g = conn.state.get("guild")
    if not g:
        return []
    try:
        import guild as G
        builds = G._builds(conn, g)
        tab = G._guild_level()
        out = []
        for k, it in builds.items():
            if int(k) == 1 or not it.get("active"):
                continue
            lv = max(1, int(it.get("lv") or 0))
            row = (tab.get(str(k)) or {}).get(str(lv)) or {}
            sid = int(row.get("skillID") or 0)
            if sid > 0:
                out.append(sid)
        return sorted(set(out))
    except Exception:
        return []


def _guild_battle_skill_ids(conn):
    """已発動设施里**直接属性强化**的技能（56001-56066 → status 41501+）。"""
    return [s for s in _guild_active_skills(conn) if 56001 <= s <= 56066]


# 公会属性 status case → 加成字段（数值都在 skill_adds 的 params 里）
_GUILD_CASE_FIELDS = {
    512: "hp_pct",     # IncreaseHpMax（params[1]=1固定/2百分比, params[2]=值）
    514: "ep_flat",    # IncreaseEpMax
    516: "str_pct",    # IncreaseStr
    518: "def_pct",    # IncreaseDef
    520: "ats_pct",    # IncreaseAts
    522: "adf_pct",    # IncreaseAdf
    524: "spd_pct",    # IncreaseSpd
    526: "mov_flat",   # IncreaseMov
    528: "dex_pct",    # IncreaseDex
    530: "agl_pct",    # IncreaseAgl
}

# 低減系（563xx）：敌方 STR/DEF/ATS/ADF -N% proc（status 117/119/121/123，
# case 517/519/521/523，params=[3回合, 2%, 25]）。
_GUILD_DEBUFF_CASES = {517: "str", 519: "def", 521: "ats", 523: "adf"}
# セピス技術（566xx）：50% 概率「敵を倒した時、全セピスを N 個獲得」。
# 数值在技能 note 里，status 41806 的 params 是全 0 —— 只能按技能 id 映射。
_GUILD_SEPITH_SKILLS = {56606: 1, 56607: 2, 56608: 3, 56609: 4, 56610: 5,
                        56618: 6, 56619: 7}


def _guild_battle_bonus(conn):
    """公会设施加成汇总（2026-10-17，用户："工会属性效果发动实战没效果"）。

    数据链：guild_level 当前等级行 `_skillID` → skill_adds → status：
      * case 512-530 → 直接属性（HP/EP/STR/DEF/ATS/ADF/SPD/MOV/DEX/AGL）；
      * case 700（IncreaseExpExtraRate）→ 战斗经验 +N%（5660x/56616-17）；
      * 技能 56606-56610/56618-19 → 击破敌人时 50% 获得全セピス N 个；
      * case 517/519/521/523 → 低減系 proc 配置（存 guild_proc_cfg）。
    只统计 **active=true** 的设施；多设施同类取和。
    """
    out = {"hp_pct": 0.0, "ep_flat": 0.0, "str_pct": 0.0, "def_pct": 0.0,
           "ats_pct": 0.0, "adf_pct": 0.0, "spd_pct": 0.0, "mov_flat": 0.0,
           "dex_pct": 0.0, "agl_pct": 0.0,
           "exp_pct": 0.0, "sepith_chance": 0.0, "sepith_amount": 0,
           "start_cp": 0}
    proc = {}
    try:
        cases = _status_cases()
        adds = _skill_adds()
        for sid in _guild_active_skills(conn):
            amount = _GUILD_SEPITH_SKILLS.get(int(sid))
            if amount:
                out["sepith_chance"] = 0.5
                out["sepith_amount"] = max(int(out["sepith_amount"]), amount)
            for add_id, params, _r in (adds.get(str(sid)) or []):
                case = int(cases.get(str(int(add_id))) or 0)
                field = _GUILD_CASE_FIELDS.get(case)
                if field and params and len(params) >= 3:
                    out[field] += float(params[2])
                elif case == 700 and params and len(params) >= 3:
                    out["exp_pct"] += float(params[2])       # 战斗经验 +%
                elif case in _GUILD_DEBUFF_CASES \
                        and params and len(params) >= 3:
                    field = _GUILD_DEBUFF_CASES[case]
                    proc[field] = {
                        "chance": float(params[1]) / 100.0,
                        "value": float(params[2]),
                        "status": int(add_id),
                        "params": [int(x) for x in params],
                    }
    except Exception:
        pass
    # 2026-11-02 用户：HPの開発追加效果——战斗开始时我方全员初始 CP+10，
    # 每升 1 级 +1（LV1=10, LV2=11 … LV7=16）。原 HP% 効果保持不变。
    # 只在该设施 active=true 时生效；含先发+替补（enemy_first_order）。
    try:
        _g = conn.state.get("guild") or {}
        if _g:
            import guild as _G
            _b2 = _G._builds(conn, _g).get("2") or {}
            if _b2.get("active"):
                _lv = max(1, int(_b2.get("lv") or 1))
                out["start_cp"] = 9 + _lv
    except Exception:
        pass
    conn.state["guild_proc_cfg"] = proc
    return out


def _gb(conn, key):
    """读本场公会加成（passthrough 小工具，伤害公式用）。"""
    try:
        return float((conn.state.get("guild_bonus") or {}).get(key) or 0)
    except (TypeError, ValueError):
        return 0.0


def _guild_atk_mult(conn, magic=False):
    """我方出手的攻击倍率：STR%（物理）/ ATS%（魔法）。"""
    return 1.0 + _gb(conn, "ats_pct" if magic else "str_pct") / 100.0


def _guild_mitigate(conn, damage, magic=False):
    """敌方伤害减免：DEF%（物理）/ ADF%（魔法）。+10% → ×100/110。"""
    pct = _gb(conn, "adf_pct" if magic else "def_pct")
    if pct <= 0:
        return max(0, int(damage))
    return max(0, int(round(int(damage) * 100.0 / (100.0 + pct))))


def _guild_debuff(conn, field):
    """当前生效的敌方弱体%（低減系 proc；没有 = 0）。"""
    try:
        return float((conn.state.get("guild_debuff") or {}).get(field) or 0)
    except (TypeError, ValueError):
        return 0.0


def _guild_enemy_out_mult(conn, magic=False):
    """敌方出手的伤害倍率：被低減 STR/ATS 时打折。"""
    pct = _guild_debuff(conn, "ats" if magic else "str")
    return max(0.0, 1.0 - pct / 100.0)


def _enemy_status_uids(conn):
    """敌方单位的 uid（状态池用）：enemy_roles 优先，否则 mob uids。"""
    mobs = _battle_mobs(conn)
    er = mobs.get("enemy_roles") or []
    uids = [str((r or {}).get("uid") or "") for r in er]
    uids = [u for u in uids if u]
    if not uids:
        uids = [str(u) for u in
                (mobs.get("client_mob_uids") or mobs.get("uids") or [])]
    n = len(mobs.get("roles") or [])
    while len(uids) < n:
        uids.append("mob-local-%d" % (len(uids) + 1))
    return uids[:n]


def _guild_proc_clear(conn):
    """清掉低減系挂在敌方身上的 status（514）。"""
    for uid, sid in (conn.state.pop("guild_proc_status", None) or []):
        _status_remove(conn, uid, int(sid))


def guild_proc_tick(conn):
    """低減系（563xx）発動判定：战斗开始后的 3 回合内，每回合每设施 2% 概率
    给全体敌方挂 STR/DEF/ATS/ADF -25%（status 117/119/121/123，3 回合）。

    回合口径 = 每个单位动作前调用一次（on_player_attack / on_action_request）。
    数值影响：STR/ATS → 敌方伤害 ×0.75；DEF/ADF → 我方伤害少减防（见
    player_damage / _guild_enemy_out_mult）。
    """
    import random as _rd
    deb = conn.state.get("guild_debuff")
    if deb:
        deb["turns"] = int(deb.get("turns") or 0) - 1
        if deb["turns"] <= 0:
            conn.state.pop("guild_debuff", None)
            _guild_proc_clear(conn)
    win = conn.state.get("guild_proc_window")
    if win is None:
        win = 3
    if win <= 0:
        return []
    conn.state["guild_proc_window"] = win - 1
    cfg = conn.state.get("guild_proc_cfg") or {}
    fired = []
    for field, rec in cfg.items():
        if _rd.random() >= float(rec.get("chance") or 0):
            continue
        deb = conn.state.setdefault("guild_debuff", {})
        deb[field] = max(float(deb.get(field) or 0), float(rec.get("value") or 0))
        deb["turns"] = 3
        fired.append("%s-%d%%" % (field, int(rec.get("value") or 0)))
        for uid in _enemy_status_uids(conn):
            _status_append(conn, uid, int(rec.get("status") or 0),
                           rec.get("params"))
            conn.state.setdefault("guild_proc_status", []).append(
                (uid, int(rec.get("status") or 0)))
    if fired:
        _status_log(conn, "> [公会] 低減系発動：敌方 %s（持续 3 回合）"
                    % ", ".join(fired))
    return fired


def _apply_guild_start_cp(conn, amount):
    """HPの開発追加效果：给每个我方 Order（先发+替补）开场 CP +amount。

    只改服务器 `cp` 账本并用 224 AttrUpdate（RoleAttribute.Cp=5）同步客户端，
    上限 CP_MAX。装备词条的开场 CP（cp_start）已在调用点先结算，这里叠在其后。
    """
    amount = int(amount or 0)
    if amount <= 0:
        return 0
    n = enemy_first_order(conn)
    cp = conn.state.setdefault("cp", {})
    for o in range(n):
        v = min(CP_MAX, int(cp.get(o, CP_INIT)) + amount)
        cp[o] = v
        _push_attr(conn, o, 5, v)
    return n


def apply_guild_battle_bonus(conn):
    """开战 115（客户端开场满血行）之后落地公会设施属性强化。

    ⚠️ 客户端属性是**服务器下发的绝对值**（反编译 BattleRoleProperty 直接
    读 RoleData；status 池只负责图标/FX，不会重算数值）。所以客户端能精确
    更新的只有：
      * MaxHp：开场 115 = 含装备/石英的真实上限 → ×(1+HP%)，用 224
        AttrUpdate 把 MaxHp + Hp 改成新值；
      * MaxEp：服务器算得出（_max_ep：设计值 + 回路槽 EP，已内含 ep_flat）
        → 224 更新 MaxEp + Ep。
    STR/ATS/DEF/ADF/SPD 没有可靠的"含装备绝对值"，乱发会把装备加成冲掉；
    它们的数值加成由服务器战斗公式用 `guild_bonus` 计算（伤害/减伤/ATB）。
    """
    bonus = _guild_battle_bonus(conn)
    conn.state["guild_bonus"] = bonus
    hp_pct = float(bonus.get("hp_pct") or 0)
    ep_flat = float(bonus.get("ep_flat") or 0)
    rh = conn.state.get("role_hp") or []
    mx = conn.state.get("role_hp_max") or []
    # ③⁸⁶：115 的 MaxHp（含装备/衣装，未叠公会/被动 HP%）留作基数；
    # _sync_status_attrs 用它 + 公会HP% + 被动HP% 重算，避免互相覆盖。
    if not conn.state.get("role_hp_base_max") and mx:
        conn.state["role_hp_base_max"] = [int(x or 0) for x in mx]
    n = enemy_first_order(conn)
    changed = []
    for o in range(n):
        if o >= len(rh) or int(rh[o] or 0) <= 0:
            continue
        base = int(mx[o]) if o < len(mx) and int(mx[o] or 0) > 0 else int(rh[o])
        if base <= 0:
            continue
        if hp_pct > 0:
            new_max = int(round(base * (100.0 + hp_pct) / 100.0))
            if o >= len(mx):
                mx.extend([0] * (o + 1 - len(mx)))
            mx[o] = new_max
            rh[o] = new_max
            conn.push(R.C_BATTLE, uint32=[[C2_ATTR_UPDATE], []],
                      sint32=[[o, 2, new_max]], strings=[[]])   # MaxHp
            conn.push(R.C_BATTLE, uint32=[[C2_ATTR_UPDATE], []],
                      sint32=[[o, 1, new_max]], strings=[[]])   # Hp
        if ep_flat > 0:
            new_ep = _max_ep(conn, o)      # _max_ep 已加 ep_flat
            if new_ep > 0:
                _ep_set(conn, o, new_ep)
                conn.push(R.C_BATTLE, uint32=[[C2_ATTR_UPDATE], []],
                          sint32=[[o, 4, new_ep]], strings=[[]])  # MaxEp
                conn.push(R.C_BATTLE, uint32=[[C2_ATTR_UPDATE], []],
                          sint32=[[o, 3, new_ep]], strings=[[]])  # Ep
        changed.append((o, int(round(hp_pct)), int(ep_flat)))
    conn.state["role_hp"] = rh
    conn.state["role_hp_max"] = mx
    # SPD%（AT 时间轴）：客户端 Spd 也是服务器下发的绝对值——必须用 224
    # 把同一个整数推过去，否则服务器 ATB 用 buff 后 Spd、客户端 Preview 仍用
    # 原 Spd，CalcDelay 又不一致（2026-10-17）。
    spd_pct = float(bonus.get("spd_pct") or 0)
    if spd_pct > 0:
        atb = conn.state.get("atb") or []
        spdmap = conn.state.setdefault("battle_spd", {})
        for u in atb:
            o = int(u[0])
            if o < 0 or o >= n:
                continue
            new_spd = max(1, int(round(_client_base_spd(conn, o)
                                       * (100.0 + spd_pct) / 100.0)))
            u[1] = new_spd
            spdmap[o] = new_spd
            _push_attr(conn, o, 10, new_spd)     # RoleAttribute.Spd
    if hp_pct > 0 or ep_flat > 0 or spd_pct > 0:
        _status_log(conn, "> [公会] 设施属性生效：HP+%s%% / EP+%s / SPD+%s%%"
                    "（技能 %s，%d 人）"
                    % (int(round(hp_pct)), int(ep_flat), int(round(spd_pct)),
                       _guild_battle_skill_ids(conn), len(changed)))
    # ③⁷⁹n：被动/状态属性同步。115 是「客户端战斗单位已就绪」的最早可靠点
    # （passive_inject 在 StartBattle 后立刻发的 224 可能早于 BattleRoles 构建），
    # 所以先清快照再整体重推一遍（_sync_status_attrs 只在值变化时才发）。
    conn.state.pop("attr_display", None)
    for o in range(n):
        try:
            _sync_status_attrs(conn, o)
        except Exception:
            pass
    # 2026-10-29 改造词条：疾風 SPD（服务端 ATB 与客户端 224 同值）、
    # 錬気共鸣 I 开场 CP+30。
    _spdmap0 = conn.state.setdefault("battle_spd", {})
    for o in range(n):
        try:
            _tb0 = _eq_trait_bonus(conn, o)
            if _tb0.get("wind_spd"):
                _ns = _atb_spd(conn, o)
                for _u0 in (conn.state.get("atb") or []):
                    if int(_u0[0]) == int(o):
                        _u0[1] = _ns
                        break
                _spdmap0[o] = _ns
                _push_attr(conn, o, 10, _ns)
            if _tb0.get("cp_start"):
                _cpbook = conn.state.setdefault("cp", {})
                _cpv0 = min(CP_MAX, int(_cpbook.get(o, CP_INIT))
                            + int(_tb0["cp_start"]))
                _cpbook[o] = _cpv0
                _push_attr(conn, o, 5, _cpv0)
        except Exception:
            pass
    # 2026-11-02 HPの開発追加效果：开场全员 CP+10/级（先发+替补）。
    # 放在装备 cp_start 之后叠加；_push_attr 走 224 RoleAttribute.Cp=5。
    _gcp = int(bonus.get("start_cp") or 0)
    if _gcp > 0:
        _ncp = _apply_guild_start_cp(conn, _gcp)
        _status_log(conn, "> [公会] HP开发追加：开场全员 CP+%d（%d 人）"
                    % (_gcp, _ncp))
    # ③⁸⁶：开局属性/HP/EP 已全部落地；此后的状态变化只 clamp 不回满。
    conn.state["battle_start_attr_done"] = True
    # ③⁸⁷：开战 HP 已满 → 结算 HP 阈值被动（鋼の聖女 等）
    for o in range(n):
        try:
            _passive_hp_conditions(conn, o)
        except Exception:
            pass
    return bonus


def apply_first_battle_hp(conn):
    """序章第一战：把敌方客户端血条也压到 30（224 Hp/MaxHp）。

    只在 spec 带 `first_battle_hp` 时生效（trigger 60004 且 101 未完成）。
    115 是客户端战斗单位已经建好的最早可靠点；在这里改客户端属性，
    同时把服务器账本（role_hp / role_hp_max / mob_hp）对齐，避免
    “界面 30、服务器按设计值算”或反过来。
    """
    mobs = _battle_mobs(conn)
    try:
        hp = int(float(mobs.get("first_battle_hp") or 0))
    except (TypeError, ValueError):
        hp = 0
    if hp <= 0 or conn.state.get("first_battle_hp_applied"):
        return False
    n = len(mobs.get("roles") or [])
    if n <= 0:
        return False
    efo = enemy_first_order(conn)
    rh = list(conn.state.get("role_hp") or [])
    mx = list(conn.state.get("role_hp_max") or [])
    init = list(conn.state.get("role_hp_initial") or [])
    for i in range(n):
        o = efo + i
        for arr in (rh, mx, init):
            while len(arr) <= o:
                arr.append(0)
            arr[o] = hp
        _push_attr(conn, o, 2, hp)       # MaxHp
        _push_attr(conn, o, 1, hp)       # Hp
    conn.state["role_hp"] = rh
    conn.state["role_hp_max"] = mx
    conn.state["role_hp_initial"] = init
    conn.state["mob_hp"] = [float(hp)] * n
    conn.state["first_battle_hp_applied"] = True
    try:
        import game_server as GS
        GS.log("> [序章] 新手第一战敌方 HP 压到 %d（224 Hp/MaxHp ×%d）"
               % (hp, n))
    except Exception:
        pass
    return True


def apply_prologue_training_hp(conn):
    """战斗训练序章：把敌方客户端血条和服务器账本改成 spec 的减半 HP。

    training_tuning.apply 对 book0 chapter0 的 trigger（70001-70210）把
    hps 乘 0.5 并记 `train_prologue_hp=True`。115 是客户端战斗单位已经
    建好的最早可靠点——在这里推 224 MaxHp/Hp，同时对齐 role_hp /
    role_hp_max / role_hp_initial / role_hp_base_max / mob_hp，
    避免"界面显示一半、服务器按设计值算"或反过来。
    """
    mobs = _battle_mobs(conn)
    if not mobs.get("train_prologue_hp"):
        return False
    if conn.state.get("prologue_training_hp_applied"):
        return False
    n = len(mobs.get("roles") or [])
    hps = list(mobs.get("hps") or [])
    rh0 = conn.state.get("role_hp")
    if n <= 0 or len(hps) < n or not rh0:
        return False
    efo = enemy_first_order(conn)
    rh = list(rh0)
    mx = list(conn.state.get("role_hp_max") or rh)
    init = list(conn.state.get("role_hp_initial") or rh)
    vals = []
    for i in range(n):
        hp = max(1, int(round(float(hps[i] or 1))))
        vals.append(hp)
        o = efo + i
        for arr in (rh, mx, init):
            while len(arr) <= o:
                arr.append(0)
            arr[o] = hp
        _push_attr(conn, o, 2, hp)     # MaxHp
        _push_attr(conn, o, 1, hp)     # Hp
    conn.state["role_hp"] = rh
    conn.state["role_hp_max"] = mx
    conn.state["role_hp_initial"] = init
    # role_hp_base_max 是 115 原始上限（HP% 被动/公会的重算基数）。
    # 有账本时同步敌人项；没有时用刚对齐过的 mx 建一份（玩家项保持 115 原值）。
    base = conn.state.get("role_hp_base_max")
    if isinstance(base, list) and base:
        base = list(base)
        for i in range(n):
            o = efo + i
            while len(base) <= o:
                base.append(0)
            base[o] = vals[i]
        conn.state["role_hp_base_max"] = base
    else:
        conn.state["role_hp_base_max"] = list(mx)
    conn.state["mob_hp"] = [float(v) for v in vals]
    conn.state["prologue_training_hp_applied"] = True
    try:
        import game_server as GS
        GS.log("> [训练] 序章敌人 HP 减半：%s（224 Hp/MaxHp ×%d）"
               % (vals, n))
    except Exception:
        pass
    return True


def _passive_src_map(conn):
    """被动 status 的来源账本：{(uid, add): {owner_order: 来源}}。

    ③⁸⁸：同一个 status id 常被多个角色的「味方全体」被动共用
    （如 8001 = STR%）。客户端状态池按 id 去重，只能挂一份图标；
    数值上**不同角色各自贡献叠加**（同一角色只取一条，避免技能等级
    重复）。来源账本让合并值和限时到期都能精确重算。
    """
    return conn.state.setdefault("passive_status_sources", {})


def _passive_recompute(conn, uid, aid, params_map=None):
    """按来源账本重算 (uid, aid) 的合并 params；无来源返回 None。

    属性类 case（_ATTR_CASE_MAP）：不同 owner 的数值相加；
    其他 case（次数/盾/固定伤害等）：取第一个来源，不能相加。
    回合数：有任一永久来源（left=0）→ 0；否则取剩余回合最大值。
    """
    key = (str(uid), int(aid))
    if params_map is None:
        params_map = conn.state.setdefault("passive_status_params", {})
    src = _passive_src_map(conn).get(key) or {}
    if not src:
        _passive_src_map(conn).pop(key, None)
        params_map.pop(key, None)
        return None
    items = list(src.values())
    case = int(items[0].get("case") or 0)
    merged = [int(x) for x in (items[0].get("params") or [])]
    if case in _ATTR_CASE_MAP and len(merged) >= 3:
        merged[2] = sum(_p_int(it.get("params"), 2) for it in items)
        lefts = [int(it.get("left") or 0) for it in items]
        if any(l <= 0 for l in lefts):
            merged[0] = 0
        else:
            merged[0] = max(lefts)
    params_map[key] = merged
    return merged


def _passive_src_add(conn, uid, owner, aid, case, params, left=0,
                     params_map=None):
    """登记一个来源（owner = 授予该被动的角色 Order）。

    同一 owner 对同一 status id 只保留一条：属性类取绝对值较大的
    （技能等级差异），其他类保留第一条。不同 owner 的贡献由
    _passive_recompute 相加。
    返回 (merged, changed)。
    """
    key = (str(uid), int(aid))
    src = _passive_src_map(conn).setdefault(key, {})
    slot = str(int(owner))
    new = {"params": [int(x) for x in (params or [])],
           "case": int(case), "left": int(left or 0)}
    prev = src.get(slot)
    if prev is not None:
        if int(case) in _ATTR_CASE_MAP:
            if abs(_p_int(new["params"], 2)) <= abs(
                    _p_int(prev.get("params"), 2)):
                return _passive_recompute(conn, uid, aid, params_map), False
        else:
            return _passive_recompute(conn, uid, aid, params_map), False
    src[slot] = new
    return _passive_recompute(conn, uid, aid, params_map), True


def _aura_display_refresh(conn):
    """Command/Aura 图标在友军身上的存活同步。

    Aura 数值由 _fx_party 统一结算（持有者存活时才对全队生效），
    但图标是逐个友军挂的。持有者战斗不能后要撤掉这些图标，
    并让观察面板属性回落。
    """
    lst = conn.state.get("aura_display") or []
    if not lst:
        return
    pm = conn.state.get("passive_status_params") or {}
    keep, changed = [], False
    for ent in lst:
        try:
            uid, aid, owner, to = (str(ent[0]), int(ent[1]),
                                   int(ent[2]), int(ent[3]))
        except (TypeError, ValueError, IndexError):
            changed = True
            continue
        if _named_order_alive(conn, owner):
            keep.append(ent)
            continue
        changed = True
        # 目标自己有同名 status（自身被动）时，图标不是 aura 推的，不能撤
        if (uid, aid) in pm:
            continue
        try:
            _status_remove(conn, uid, aid)
        except Exception:
            pass
        ps = conn.state.get("passive_status") or []
        conn.state["passive_status"] = [x for x in ps if x != (uid, aid)]
    conn.state["aura_display"] = keep
    if changed:
        for o in range(len(player_starter_roles(conn))):
            try:
                _sync_status_attrs(conn, o)
            except Exception:
                pass


def passive_inject(conn, preserve_timed=False):
    """③⁶⁷续 2026-10-16：战斗开始给我方场上角色挂被动（battle_battlestart）
    → S_STATUS 513 → **人物头上的被动图标**（实机报"没有显示被动图标"）。

    与战技 buff 不同：不记 pstatus 回合账（整场持续），清场走 passive_status
    名单推 514。效果数值本身由服务器战斗公式计算（见 guild_bonus / passive
    待办）；本注入=状态池/图标层。
    2026-10-17：追加公会已発動设施的属性强化 status（41501-41559）。

    ★ 2026-10-31：`preserve_timed=True` 用于**战斗中换人**（on_change）。
    换人时 passive_inject 会重建当前场上单位的被动，但不能清掉仍在倒数的
    `passive_timed` / `passive_status_sources`——旧实现每次调用都重置，
    换人后限时被动（case512-515）的到期计时和来源账本丢失，效果会一直留到
    战斗结束。战斗开始仍用默认 False（全量重置）。"""
    pushed = []
    if preserve_timed:
        # 换人：保留仍有效的计时/来源记录，只重建当前场上单位的图标/数值。
        conn.state.setdefault("passive_timed", [])
        conn.state.setdefault("passive_status_sources", {})
    else:
        # ③⁸⁶ 限时被动状态账本（case512-515，params[0]=N）；战斗开始重建
        conn.state["passive_timed"] = []
        # ③⁸⁸ 同款 status 的来源账本（不同角色叠加；战斗开始重建）
        conn.state["passive_status_sources"] = {}
    # Command/Aura 挂到非持有者身上的图标（持有者死亡时撤掉）
    conn.state["aura_display"] = []
    # ③⁷⁹n：(uid, add_id) → case_params —— 属性面板同步/伤害公式要读参数
    pushed_params = {}
    try:
        conn.state["guild_bonus"] = _guild_battle_bonus(conn)
    except Exception:
        conn.state["guild_bonus"] = {}
    # ③⁷⁹g：被动/Command 的**数值**（不只是图标）。见 _passive_fx_build 注释。
    try:
        conn.state["passive_fx"] = _passive_fx_build(conn)
    except Exception:
        conn.state["passive_fx"] = {}
    # 護るべき絆：把「連撃」条件/数值写进日志（以前只写微笑，漏了效果 2）。
    try:
        for _o, _fx in ((conn.state.get("passive_fx") or {})
                        .get("roles") or {}).items():
            if _fx.get("rengeki"):
                _nm = BLOG.skill_name(_fx.get("rengeki_src") or 0)
                BLOG.status(
                    conn,
                    "%s 获得被动「%s」：連撃 %d Hit × STR×%d（无视减伤，"
                    "每次 CP-%d）；发动条件=攻击战技/反击让敌方的"
                    "戦闘不能回避发动；发动率 %d%%"
                    % (_battle_name(conn, int(_o)), _nm,
                       int(_fx.get("rengeki_hits") or 6),
                       int(_fx.get("rengeki_mult") or 5),
                       int(_fx.get("rengeki_cp") or 10),
                       int(_fx.get("rengeki_chance") or 0)))
    except Exception:
        pass
    try:
        _party_n = len(player_starter_roles(conn))
        # wa216：换人后按实际 Order→role 映射注入（后备上场也能拿到图标）
        _field_roles = battle_order_roles(conn)[:_party_n] \
            or list(player_starter_roles(conn))
        _timed = conn.state.setdefault("passive_timed", [])
        for order, rid in enumerate(_field_roles):
            uid = _unit_uid(conn, order)
            if not uid:
                continue
            for sid in _passive_skill_ids(conn, rid):
                if int(sid) in _passive_enemy_debuff_ids():
                    continue        # 敌对全体被动 → 下面的敌人循环处理
                _scope_all = _passive_party_scope(sid)
                _typ = int((_skill_passives().get(str(int(sid))) or {})
                           .get("type") or 0)
                for add_id, params, _r in (_skill_adds().get(str(sid)) or []):
                    _aid = int(add_id)
                    _params = [int(x) for x in (params or [])]
                    _meta = _status_meta().get(str(_aid)) or {}
                    _case = int(_meta.get("case")
                                or _status_cases().get(str(_aid)) or 0)
                    # 作用域：type3「味方全体」→ 全队数值；type4 Command
                    # 「味方全体」→ 图标挂全队，数值仍由 _fx_party 统一
                    # 结算（非持有者不写状态账本，避免与 aura 双计）。
                    _targets = [order]
                    if _scope_all:
                        if _typ in (3, 4):
                            _targets = list(range(_party_n))
                    for _to in _targets:
                        _uid = _unit_uid(conn, _to)
                        if not _uid:
                            continue
                        key = (_uid, _aid)
                        _turns = _p_int(_params, 0)
                        _timed_ok = (_case in _ATTR_CASE_MAP
                                     and 0 < _turns <= 20)
                        # Command/Aura 的非持有者：只挂图标，数值由
                        # _fx_party 给全队（_sync_status_attrs 同步面板）。
                        if _typ == 4 and _scope_all and _to != order:
                            if key in pushed:
                                continue
                            _own = any(
                                int(it.get("id") or 0) == _aid
                                for it in ((conn.state.get("pstatus") or {})
                                           .get(str(_to)) or []))
                            if _own:
                                continue
                            pushed.append(key)
                            _status_append(conn, _uid, _aid, _params)
                            conn.state.setdefault(
                                "aura_display", []).append(
                                    [_uid, _aid, int(order), int(_to)])
                            try:
                                BLOG.status(
                                    conn,
                                    "%s 获得指挥效果 status %s（params %s）"
                                    "　来源：%s（%s，类型 %s，味方全体）"
                                    % (BLOG.role_name(
                                        _field_roles[_to]),
                                       _aid, _params,
                                       BLOG.skill_name(sid), int(sid),
                                       int(_skill_chain(sid).get("lv") or 1)))
                            except Exception:
                                pass
                            continue
                        # 数值账本：同一 status id 不同角色（owner）叠加；
                        # 同一角色只保留一条（属性取较大值）。
                        _prev = pushed_params.get(key)
                        _merged, _changed = _passive_src_add(
                            conn, _uid, order, _aid, _case, _params,
                            left=(_turns if _timed_ok else 0),
                            params_map=pushed_params)
                        if _merged is None or not _changed:
                            continue
                        if key not in pushed:
                            pushed.append(key)
                            _status_append(conn, _uid, _aid, _merged)
                        elif _prev != _merged:
                            # 已有图标（另一角色的同款 status）→ 数值变了，
                            # 514+513 刷新为合并值（图标仍只一份）。
                            _status_remove(conn, _uid, _aid)
                            _status_append(conn, _uid, _aid, _merged)
                        if _timed_ok:
                            # 换人重建时同一 (uid, add, owner) 可能已经在
                            # passive_timed 里；保留原 left，不刷新成满回合。
                            _old = None
                            for _it in _timed:
                                if (str(_it.get("uid")) == str(_uid)
                                        and int(_it.get("add") or 0) == _aid
                                        and int(_it.get("owner", -1))
                                        == int(order)):
                                    _old = _it
                                    break
                            if _old is not None:
                                _old["params"] = list(_params)
                                _old["case"] = _case
                                _src = (_passive_src_map(conn)
                                        .get((str(_uid), _aid)) or {}).get(
                                            str(int(order)))
                                if _src is not None:
                                    _src["left"] = int(_old.get("left") or 0)
                            else:
                                _timed.append({
                                    "uid": _uid, "order": int(_to),
                                    "add": _aid, "case": _case,
                                    "params": list(_params),
                                    "left": int(_turns),
                                    "owner": int(order)})
                        try:
                            BLOG.status(
                                conn,
                                "%s 获得被动效果 status %s（params %s）"
                                "　来源：被动技能「%s」（%s，类型 %s%s）"
                                % (BLOG.role_name(
                                    _field_roles[_to]),
                                   _aid, _merged,
                                   BLOG.skill_name(sid), int(sid),
                                   int(_skill_chain(sid).get("lv") or 1),
                                   "，味方全体" if (_scope_all and
                                                   len(_targets) > 1) else ""))
                        except Exception:
                            pass
                # wa215（用户：米蕾优「水の聖域」没有图标）：1298221-3
                # （マネージメントサービス・SP 系）文本给自身「水の聖域・改」
                # 3回/1-3ターン（被ダメージ無効）。设计 add 只有 case1 占位
                # → 客户端没有图标。用真实 status 8035（case769/event23/
                # cap3/icon 1013 ui_icon_state_immunedmg）挂图标；次数由
                # _passive_fx_build 的 shields 账本 + _passive_shield_take 消耗。
                if int(sid) in _TEXT_WATER_SANCTUARY:
                    _ws_uid = _unit_uid(conn, order)
                    _ws_key = (_ws_uid, _WATER_SANCTUARY_STATUS)
                    if _ws_uid and _ws_key not in pushed:
                        pushed.append(_ws_key)
                        _status_append(conn, _ws_uid,
                                       _WATER_SANCTUARY_STATUS,
                                       list(_WATER_SANCTUARY_PARAMS))
                        try:
                            BLOG.status(
                                conn,
                                "%s 获得「水の聖域・改」图标 status %s"
                                "（被ダメージ無効 3回/%sターン）"
                                % (BLOG.role_name(
                                    _field_roles[order]),
                                   _WATER_SANCTUARY_STATUS,
                                   _TEXT_WATER_SANCTUARY[int(sid)]))
                        except Exception:
                            pass
        # 2026-11-02 玩家反馈（怪盗B 放替补时「被动不生效」）：替补的
        # 「味方全体」防御型被动（魔法攻撃無効 / 戦闘不能回避 / 被伤害盾）
        # 数值已经由 _passive_fx_build 复制给上场队员，但**图标**以前只扫
        # 上场 4 人（上面的 _field_roles 循环）→ 替补时队友头上没有 1054
        # 等图标，看着像完全没生效。这里把这些 status 也挂到每个上场队员。
        # 只处理我们从替补真正生效的三类 case，避免给未生效的属性光环发图标。
        try:
            _bench_ids = list(bench_roles(conn))
            for _bi, _brid in enumerate(_bench_ids):
                if not _brid:
                    continue
                for _bsid in _passive_skill_ids(conn, int(_brid)):
                    if not _passive_party_scope(_bsid):
                        continue
                    for _badd, _bparams, _br in (
                            _skill_adds().get(str(int(_bsid))) or []):
                        _baid = int(_badd)
                        _bmeta = _status_meta().get(str(_baid)) or {}
                        _bcase = int(_bmeta.get("case")
                                     or _status_cases().get(str(_baid)) or 0)
                        _bev = int(_bmeta.get("event") or 0)
                        if _bcase == 1058:
                            pass
                        elif _bcase == 772:
                            pass
                        elif _bev == 23 and _bcase in (768, 769, 770, 771, 773):
                            pass
                        else:
                            continue
                        _bpp = [int(x) for x in (_bparams or [])]
                        for _to in range(_party_n):
                            _tuid = _unit_uid(conn, _to)
                            if not _tuid or (_tuid, _baid) in pushed:
                                continue
                            _own = any(
                                int(it.get("id") or 0) == _baid
                                for it in ((conn.state.get("pstatus") or {})
                                           .get(str(_to)) or []))
                            if _own:
                                continue
                            pushed.append((_tuid, _baid))
                            _status_append(conn, _tuid, _baid, _bpp)
                            try:
                                BLOG.status(
                                    conn,
                                    "%s 获得替补被动效果 status %s"
                                    "（params %s）　来源：%s（%s，味方全体）"
                                    % (BLOG.role_name(
                                        player_starter_roles(conn)[_to]),
                                       _baid, _bpp,
                                       BLOG.skill_name(int(_bsid)),
                                       int(_bsid)))
                            except Exception:
                                pass
        except Exception:
            pass
        # 敌对全体+战斗开始时的被动：add 是敌方 debuff，挂到每只敌人。
        # 数值走 pstatus → _attr_mods/_combat_status_mods（敌方伤害计算
        # 已经读这两张表）；图标推给敌方 uid。
        try:
            _mobs = _battle_mobs(conn)
            _er = _mobs.get("roles") or []
            _efo = enemy_first_order(conn)
            _ecollect = {}   # (enemy_order, add) → {case, params, owners}
            for _order, _rid in enumerate(player_starter_roles(conn)):
                for _sid in _passive_skill_ids(conn, _rid):
                    if int(_sid) not in _passive_enemy_debuff_ids():
                        continue
                    for _row in (_skill_adds().get(str(_sid)) or []):
                        if not _row:
                            continue
                        _aid = int(_row[0])
                        _pm = _row[1] if len(_row) > 1 else []
                        _meta = _status_meta().get(str(_aid)) or {}
                        _case = int(_meta.get("case") or 0)
                        # 敌方 debuff 覆盖 _attr_mods（512-709）与
                        # _combat_status_mods（702-715/1062-1068/1080/
                        # 1090/1091）。资源增减/即死/复活不往敌人身上挂。
                        if _case in (0, 1, 256, 257, 258, 259, 260, 261,
                                     1056, 1057):
                            continue
                        _params = [int(x) for x in (_pm or [])]
                        _turns = _p_int(_params, 0)
                        if _turns <= 0 or _turns > 20:
                            _turns = 99
                        for _i in range(len(_er)):
                            _eo = _efo + _i
                            _ent = _ecollect.setdefault(
                                (_eo, _aid),
                                {"case": _case, "params": list(_params),
                                 "turns": int(_turns), "owners": {}})
                            # 同一角色对同一 status 只算一次；不同角色叠加
                            _ow = str(int(_order))
                            if _ow in _ent["owners"]:
                                continue
                            _ent["owners"][_ow] = list(_params)
            # 同一 status id：不同角色（owner）的属性数值相加；
            # 非属性 case 只取第一条（次数/机制不能相加）。
            for (_eo, _aid), _ent in _ecollect.items():
                _case = int(_ent["case"])
                _params = list(_ent["params"])
                _owners = list(_ent["owners"].values())
                if _case in _ATTR_CASE_MAP and len(_params) >= 3 \
                        and len(_owners) > 1:
                    _params[2] = sum(_p_int(p, 2) for p in _owners)
                _seq = (conn.state.setdefault("pstatus", {})
                        .setdefault(str(_eo), []))
                if any(int(it.get("id") or 0) == _aid for it in _seq):
                    continue        # 已有同 id 状态（其他系统）→ 不覆盖
                _seq.append({"id": _aid, "case": _case,
                             "params": _params,
                             "left": int(_ent["turns"])})
                _eu = _enemy_uid(conn, _eo)
                if _eu:
                    _status_append(conn, _eu, _aid, _params)
            _seen_log = set()
            for (_eo, _aid), _ent in _ecollect.items():
                if _aid in _seen_log:
                    continue
                _seen_log.add(_aid)
                try:
                    BLOG.status(
                        conn, "敌方全体获得被动状态 %s"
                              "（来源 %s 个角色，%s 回合）"
                        % (_aid, len(_ent["owners"]), _ent["turns"]))
                except Exception:
                    pass
        except Exception:
            pass
        # 2026-10-24：被动/Command 自身常驻图标（passive_icon_status
        # 里已映射、但设计 add 没有 iconId 的技能，如制圧準備/精度向上）。
        _passive_display_icons(conn)
        # 公会设施（active）→ 全员常驻属性 status
        guild_adds = []
        for sid in _guild_battle_skill_ids(conn):
            guild_adds.extend(_skill_adds().get(str(sid)) or [])
        if guild_adds:
            for order in range(len(player_starter_roles(conn))):
                uid = _unit_uid(conn, order)
                if not uid:
                    continue
                for add_id, params, _r in guild_adds:
                    key = (uid, int(add_id))
                    if key in pushed:
                        continue
                    pushed.append(key)
                    _status_append(conn, uid, add_id, params)
                    try:
                        BLOG.status(
                            conn, "%s 获得公会设施效果 status %s"
                            "（来源：公会已发动设施）"
                            % (BLOG.role_name(
                                player_starter_roles(conn)[order]),
                               int(add_id)))
                    except Exception:
                        pass
    except Exception:
        pass
    # ③⁸⁰ 続8/続10：核心回路「戦闘開始時」属性 Buff 统一驱动。
    # 数据来源 = mq_effects.json（build_mq_effects.py 从 quartz 的
    # `_statusDescsOnTitle/Content` 解析；design 层没有 skill/status 连线，
    # 原版是服务器代码按 quartz id 实现）。本批只接 start+stat：
    #   STR/DEF/ATS/ADF/SPD（status 1/516/2027/520/522）。
    # MAXHP/回复/轻减/睡眠等族在审计表 MQ_EFFECTS.md 里，后续批次接。
    try:
        pstat = conn.state.setdefault("pstatus", {})
        for order, _rid in enumerate(player_starter_roles(conn)):
            uid = _unit_uid(conn, order)
            if not uid:
                continue
            qid = MQ.quartz_id_of(conn, uid)
            for eff in MQ.effects_of(conn, uid):
                if eff.get("trigger") != "start":
                    continue
                turns = int(eff.get("turns") or 1)
                for comp in eff.get("components") or []:
                    if comp.get("kind") != "stat":
                        continue
                    for attr, pct in (comp.get("mods") or {}).items():
                        ent = _MQ_ATTR_STATUS.get(str(attr))
                        if not ent:
                            continue      # maxhp 等留给后续批次
                        sid, case = ent
                        seq = pstat.setdefault(str(int(order)), [])
                        if any(int(it.get("id") or 0) == int(sid)
                               for it in seq):
                            continue      # 同一场已挂过（continue 重入）
                        params = [turns, 2, int(pct), 0, 0, 0]
                        seq.append({"id": int(sid), "case": int(case),
                                    "params": params, "left": turns})
                        _status_append(conn, uid, sid, params)
                        _status_log(
                            conn, "> [核心回路] Order %s M石英 quartz %s："
                                  "战斗开始 %s+%s%%/%s回合（status %s）"
                            % (order, qid, str(attr).upper(), pct, turns, sid))
    except Exception:
        pass
    # ③⁷⁹g 御伽語り系：战斗开始给味方全体挂微笑（数值+图标都走 pstatus/513）。
    try:
        for o_s, fx in ((conn.state.get("passive_fx") or {})
                        .get("roles") or {}).items():
            if fx.get("smile_start"):
                _smile_apply(conn, int(o_s),
                             reason="战斗开始自动发动（御伽語り系 Passive）")
    except Exception:
        pass
    conn.state["passive_status"] = pushed
    conn.state["passive_status_params"] = pushed_params
    # 具名 buff 的 battle_start 型：只发放与 add 对账后的差值
    # （battle_start_effects；wa201）。刻意放在所有 add/MQ/公会状态之后，
    # 图标 status 排在状态池尾（只影响头顶图标的显示顺序；UIStatusBar
    # 本身不限数量，UITable 会自动排多行）。
    try:
        _named_buff_battle_start(conn)
    except Exception:
        pass
    # ③⁷⁹n：把被动里"属性系"（如 8109 STR+5%）同步到客户端属性面板。
    # 必须在 513 推送之后：客户端状态池/角色数据此时已就绪。
    try:
        for _o in range(len(player_starter_roles(conn))):
            _sync_status_attrs(conn, _o)
    except Exception:
        pass
    if pushed:
        by = {}
        for _u, _s in pushed:
            by[_u] = by.get(_u, 0) + 1
        _status_log(conn, "> [状态] 战斗开始挂被动：%s"
                    % ", ".join("%s×%d" % (u, n)
                                for u, n in sorted(by.items())))
    return pushed


# ---------------------------------------------------------------------------
# 战斗工具：敌方全场状态 / 敌方被动（2026-10-21，用户第 7/8 条）
# ---------------------------------------------------------------------------
def _normalize_status_spec(raw):
    """工具写的一条状态 → {"id", "params", "turns"}；无效返回 None。

    接受三种写法：
      * 数字 / 数字字符串：status 表 id，params 取 status_meta 的设计值；
      * [id, p0, p1, …]：显式 params；
      * {"id":…, "params":[…], "turns":n}：完整写法。
    """
    if raw is None:
        return None
    turns = 0
    if isinstance(raw, dict):
        sid = int(raw.get("id") or raw.get("status") or 0)
        params = list(raw.get("params") or [])
        turns = int(raw.get("turns") or 0)
    elif isinstance(raw, (list, tuple)):
        if not raw:
            return None
        sid = int(raw[0] or 0)
        params = [int(x) for x in raw[1:]]
    else:
        try:
            sid = int(raw)
        except (TypeError, ValueError):
            return None
        params = []
    if sid <= 0:
        return None
    meta = _status_meta().get(str(sid)) or {}
    if not params:
        params = [int(x) for x in (meta.get("caseParams") or [])]
    params = (params + [0, 0, 0, 0, 0, 0])[:6]
    if not turns:
        turns = int(params[0]) if int(params[0] or 0) > 0 else 99
    return {"id": sid, "params": params, "turns": max(1, int(turns)),
            "case": int(meta.get("case") or 0)}


def _enemy_status_specs(conn):
    """本场要挂给敌人的状态（全场 + 每只 + 被动展开）。"""
    mobs = _battle_mobs(conn)
    specs = []
    for raw in (mobs.get("enemy_statuses") or []):
        sp = _normalize_status_spec(raw)
        if sp:
            specs.append(sp)
    adds = _skill_adds()
    for sid in (mobs.get("enemy_passives") or []):
        try:
            sid = int(sid)
        except (TypeError, ValueError):
            continue
        for add_id, params, _rate in (adds.get(str(sid)) or []):
            sp = _normalize_status_spec(
                {"id": int(add_id),
                 "params": [int(x) for x in (params or [])]})
            if sp:
                sp["from_passive"] = sid
                specs.append(sp)
    # 同一 id + params 去重
    seen, out = set(), []
    for sp in specs:
        key = (sp["id"], tuple(sp["params"]))
        if key in seen:
            continue
        seen.add(key)
        out.append(sp)
    return out


def _apply_enemy_config(conn):
    """StartBattle 后：把战斗工具配置的状态挂到每个敌方单位。

    * 图标：S_STATUS 513（客户端状态池 → 敌方头顶/状态栏图标）；
    * 回合：记进 pstatus（order 键），每次该敌行动由 _status_tick 推 515，
      到期推 514（_status_tick 已把敌方 uid 解析到 battle_mobs.uids）。
    """
    specs = _enemy_status_specs(conn)
    if not specs:
        return 0
    pstat = conn.state.setdefault("pstatus", {})
    n = 0
    for order in enemy_orders(conn):
        uid = _enemy_uid(conn, order)
        if not uid:
            continue
        seq = pstat.setdefault(str(int(order)), [])
        for sp in specs:
            _status_append(conn, uid, sp["id"], sp["params"])
            seq.append({"id": sp["id"], "case": sp["case"],
                        "params": list(sp["params"]),
                        "left": int(sp["turns"]), "fresh": False})
            n += 1
    if n:
        names = ", ".join("%s(%s)" % (sp["id"], sp.get("from_passive") or "工具")
                          for sp in specs[:12])
        _status_log(conn, "> [战斗工具] 敌方全场状态：%s（%d 个敌人 × %d 条）"
                    % (names, len(enemy_orders(conn)), len(specs)))
    return n


# ---------------------------------------------------------------------------
# 观察面板扩展：ダメージ+% / 会心率 / 会心ダメージ+%（2026-10-21 用户第 5 条）
# ---------------------------------------------------------------------------
def _test_lineup_entry(conn, order):
    """计算器「发送测试阵容」条目（只对我方生效；纯临时状态）。

    键 = role id；不写 role_lv / 设计表，关闭 test_lineup 即恢复。
    """
    try:
        if _is_enemy(conn, int(order)):
            return {}
        tl = conn.state.get("test_lineup") or {}
        if not tl.get("active"):
            return {}
        rid = order_role(conn, int(order))
        if rid is None:
            return {}
        return (tl.get("members") or {}).get(str(int(rid))) or {}
    except Exception:
        return {}


def _combat_status_mods(conn, order):
    """当前状态（pstatus）对战斗数值的修正。

    2026-10-21（用户第 2 条「还没建模的机制都做上去」）：按客户端
    StatusCase 枚举把常用 case 汇总成一张表，伤害/会心/元素计算共用。
    只读 pstatus（被动/Command 已由 _passive_fx_build 处理，避免重复）。
    """
    out = {
        "dmg_rate": 0.0, "dmg_point": 0.0,
        "crit_rate": 0.0, "crit_extra": 0.0,
        # 受击侧最终减伤（706-709）
        "receive_rate": 0.0, "receive_point": 0.0,
        # 元素补正（710-713；542-557 走 _attr_mods 的 RoleAttribute）
        "elem_dmg": {}, "elem_taken": {},
        # CP/EP 消耗、技能/咏唱延迟、回复、吸血等
        "cp_cost_rate": 0.0, "cp_cost_point": 0.0,
        "ep_cost_rate": {},
        "tarry": {}, "spell_tarry": {},
        "gain_hp": 0.0, "lifesteal": 0.0, "heal_point": 0.0,
        "hurt_convert": 0.0, "hurt_point": 0.0,
        "ep_convert": 0.0, "ep_convert_point": 0.0,
        "cp_convert": 0.0, "cp_convert_point": 0.0,
        "cp_per_turn": 0.0, "extra_crit": 0.0,
        "ignore_shield": 0.0, "dmg_by_lost_hp": 0.0,
        "dmg_by_skill_type": [],
    }
    seq = ((conn.state.get("pstatus") or {}).get(str(int(order))) or [])
    for it in seq:
        case = int(it.get("case") or 0)
        params = it.get("params") or []
        val = float(_p_int(params, 2) or _p_int(params, 1))
        if case == 260:                 # GainCp（每回合/触发时回复 CP）
            out["cp_per_turn"] += float(_p_int(params, 1))
        elif case == 702:               # IncreaseTotalDamageRate
            out["dmg_rate"] += val
        elif case == 703:               # DecreaseTotalDamageRate
            out["dmg_rate"] -= val
        elif case == 704:               # IncreaseTotalDamagePoint
            out["dmg_point"] += val
        elif case == 705:               # DecreaseTotalDamagePoint
            out["dmg_point"] -= val
        elif case in (538, 678):        # IncreaseCritical / ExtraRate
            # 538 = StatusCase.IncreaseCritical（被动如 8435「クリティカル率
            # +5%」直接用这个 case）；旧实现只认 678，导致大量被动会心率
            # 注入了却不进伤害计算（wa183 被动审计实锤）。
            out["crit_rate"] += val
        elif case in (539, 679):        # DecreaseCritical / ExtraRate
            out["crit_rate"] -= val
        elif case in (676, 1080):       # IncreaseCriticalExtra / IncreaseCriticalDamage
            out["crit_extra"] += val
        elif case == 677:               # DecreaseCriticalExtra
            out["crit_extra"] -= val
        # 706-709（最终伤害减免率/固定值）**不在这里结算**：
        # `_attr_mods` 已通过 `_ATTR_CASE_MAP` 映射到 RoleAttribute 26/27，
        # 而三条伤害路径都同时读 `_combat_status_mods.receive_*` 和
        # `_attr_mods` 的 pct[26]/flat[27]——两处都算会双重计数
        # （wa185 实锤：敌方 707 -100% 被算成 -200%，伤害 ×3 而非 ×2）。
        elif case == 710:               # IncreaseElementDamage（params[1]=元素）
            el = int(_p_int(params, 1) or 0)
            out["elem_dmg"][el] = out["elem_dmg"].get(el, 0.0) + val
        elif case == 711:               # DecreaseElementDamage
            el = int(_p_int(params, 1) or 0)
            out["elem_dmg"][el] = out["elem_dmg"].get(el, 0.0) - val
        elif case == 712:               # IncreaseElementBeingDamaged
            el = int(_p_int(params, 1) or 0)
            out["elem_taken"][el] = out["elem_taken"].get(el, 0.0) + val
        elif case == 713:               # DecreaseElementBeingDamaged
            el = int(_p_int(params, 1) or 0)
            out["elem_taken"][el] = out["elem_taken"].get(el, 0.0) - val
        elif case == 714:               # IncreaseGainHp
            out["gain_hp"] += val
        elif case == 715:               # DecreaseGainHp
            out["gain_hp"] -= val
        elif case in (1062, 1063):      # SkillTarry（params[1]=SkillType, [2]=element, [3]=rate）
            st = int(_p_int(params, 1) or 0)
            el = int(_p_int(params, 2) or 0)
            rate = float(_p_int(params, 3))
            sign = 1.0 if case == 1062 else -1.0
            out["tarry"][(st, el)] = out["tarry"].get((st, el), 0.0) + sign * rate
        elif case in (1064, 1065):      # AllElementSkillTarry（params[1]=SkillType, [2]=rate）
            st = int(_p_int(params, 1) or 0)
            rate = float(_p_int(params, 2))
            sign = 1.0 if case == 1064 else -1.0
            out["tarry"][(st, 0)] = out["tarry"].get((st, 0), 0.0) + sign * rate
        elif case in (1072, 1073):      # SpellingTarry（params[1]=element, [2]=rate）
            el = int(_p_int(params, 1) or 0)
            rate = float(_p_int(params, 2))
            sign = 1.0 if case == 1072 else -1.0
            out["spell_tarry"][el] = out["spell_tarry"].get(el, 0.0) + sign * rate
        elif case in (1074, 1075):      # AllElementSpellingTarry（params[1]=rate）
            rate = float(_p_int(params, 1))
            sign = 1.0 if case == 1074 else -1.0
            out["spell_tarry"][0] = out["spell_tarry"].get(0, 0.0) + sign * rate
        elif case in (1081, 1082, 1083, 1084, 1085, 1086, 1087):
            # 造成伤害 → 回复 HP/EP/CP。参数布局分两族：
            #   1081 HurtConvertToHp        / 1082 DamageConvertToHpPassive
            #   1083 ...EpPassive / 1084 ...CpPassive
            #       params[1]=ValueType, params[2]=Value
            #   1085 DamageConvertToHp / 1086 ...Ep / 1087 ...Cp
            #       params[0]=ValueType, params[1]=Value
            # ValueType：1=Point（固定值） / 2=Percent（伤害的%）/
            #             3=ToPoint / 4=ToPercent（按百分比处理）。
            if case >= 1085:
                vt = _p_int(params, 0)
                cval = float(_p_int(params, 1))
            else:
                vt = _p_int(params, 1)
                cval = float(_p_int(params, 2))
            if vt in (2, 4):
                if case == 1081:          # 受到伤害吸收（被击侧）
                    out["hurt_convert"] += cval
                elif case in (1082, 1085):  # 造成伤害回复（出手侧）
                    out["lifesteal"] += cval
                elif case in (1083, 1086):
                    out["ep_convert"] += cval
                else:
                    out["cp_convert"] += cval
            else:
                if case == 1081:
                    out["hurt_point"] += cval
                elif case in (1082, 1085):
                    out["heal_point"] += cval
                elif case in (1083, 1086):
                    out["ep_convert_point"] += cval
                else:
                    out["cp_convert_point"] += cval
        elif case == 1090:              # IgnoreShield（params[1]=SkillType, [2]=概率）
            out["ignore_shield"] = max(out["ignore_shield"],
                                       float(_p_int(params, 2)))
        elif case == 1091:              # ExtraCritical（params[3]=追加暴击率）
            out["extra_crit"] += float(_p_int(params, 3))
        elif case == 1070:              # IncreaseTotalDamageByDecreaseHp
            out["dmg_by_lost_hp"] += float(_p_int(params, 3))
        elif case == 1068:
            # [伤害类型, 技能类型, min, max]；按技能类型条件在伤害函数里取。
            # 微笑系 pstatus 条目没有 params，只带 "dmg" 字段（_smile_apply）；
            # 玩家侧由 _smile_info 单独加，这里只给敌方等无 _smile_info 的路径。
            if params:
                out["dmg_by_skill_type"].append(
                    [int(_p_int(params, 1)), int(_p_int(params, 2)),
                     float(_p_int(params, 3)), float(_p_int(params, 4))])
            elif int(it.get("id") or 0) not in _SMILE_IDS:
                out["dmg_rate"] += float(it.get("dmg") or 0)
    # 计算器测试阵容：会心/暴伤/增伤（只覆盖本次测试）
    try:
        _e = _test_lineup_entry(conn, order)
        if _e:
            out["crit_rate"] += float(_e.get("crit") or 0)
            out["crit_extra"] += float(_e.get("crit_extra") or 0)
            out["dmg_rate"] += float(_e.get("dmg_pct") or 0)
    except Exception:
        pass
    return out


def _skill_type_of(skill_id):
    """普通攻击=1 / 战技=2 / アーツ=3（客户端 SkillType）。"""
    try:
        _, sc = _ep_data()
        exp = int((sc.get(str(int(skill_id))) or {}).get("expend") or 0)
        if exp == 2:
            return 3
        if exp == 1:
            return 2
    except Exception:
        pass
    return 1


def _skill_type_bonus(source, skill_id, magic):
    """把 1068 的 [伤害类型, 技能类型, min, max] 按本手技能筛选后取 max。"""
    kind = _skill_type_of(skill_id)
    dtype = 2 if magic else 1
    total = 0.0
    for row in (source or {}).get("dmg_by_skill_type") or []:
        try:
            dt, st, mn, mx = int(row[0]), int(row[1]), float(row[2]), float(row[3])
        except (TypeError, ValueError, IndexError):
            continue
        if dt not in (0, dtype):
            continue
        if st not in (0, kind):
            continue
        total += mx if mx else mn
    return total


def _tarry_rate(conn, order, skill_id, spell=False):
    """技能/咏唱延迟率（100 = 原值）。1062-1065 / 1072-1075。

    客户端 ComputeTarry/ComputeSpellingTarry 的语义是 floor(base × rate/100)；
    status 的 DelayRate 是相对 100 的增减（如 -10 → 90%）。
    """
    order = int(order)
    kind = _skill_type_of(skill_id)
    el = int(_skill_element(skill_id) or 0)
    mods = _combat_status_mods(conn, order)
    srcs = [mods]
    if not _is_enemy(conn, order):
        srcs.append(_fx_role(conn, order) or {})
        srcs.append(_fx_party_at(conn, order))
    rate = 100.0
    if spell:
        for src in srcs:
            for key, delta in (src.get("spell_tarry") or {}).items():
                key = int(key)
                if key in (0, el):
                    rate += float(delta)
    else:
        for src in srcs:
            for key, delta in (src.get("tarry") or {}).items():
                st, se = key
                if not _skill_kind_match(int(st), kind):
                    continue
                if int(se) not in (0, el):
                    continue
                rate += float(delta)
    return max(1.0, rate)


def _skill_kind_match(st, kind):
    """SkillType（0 Any / 1 Attack / 2 Craft / 3 Art / 4-6 组合）。"""
    if int(st) == 0:
        return True
    if int(st) == 1:
        return kind == 1
    if int(st) == 2:
        return kind == 2
    if int(st) == 3:
        return kind == 3
    if int(st) == 4:
        return kind in (1, 2)
    if int(st) == 5:
        return kind in (1, 3)
    if int(st) == 6:
        return kind in (2, 3)
    return False


def _apply_skill_tarry(conn, order, skill_id, base, spell=False):
    try:
        return float(base) * _tarry_rate(conn, order, skill_id, spell) / 100.0
    except Exception:
        return float(base)


def _tarry_types(st):
    """status 的 SkillType → 实际技能类型（1 普攻 / 2 战技 / 3 アーツ）。"""
    st = int(st)
    if st == 0:
        return (1, 2, 3)
    if st == 4:
        return (1, 2)
    if st == 5:
        return (1, 3)
    if st == 6:
        return (2, 3)
    return (st,) if st in (1, 2, 3) else ()


def _tarry_desired_map(conn, order):
    """该单位当前应下发给客户端的 219/220 延迟率。

    客户端 SkillInfo.ComputeTarry 用 `floor(base × rate/100)`，
    rate 字典按 (SkillType*10+Element) / Element 精确查；AllElement 类
    status 必须展开成每个元素，否则客户端查不到。
    """
    order = int(order)
    srcs = [_combat_status_mods(conn, order)]
    if not _is_enemy(conn, order):
        srcs.append(_fx_role(conn, order) or {})
        srcs.append(_fx_party_at(conn, order))
    skill = {}
    spell = {}
    for src in srcs:
        for key, delta in (src.get("tarry") or {}).items():
            try:
                st, se = key
                st, se = int(st), int(se)
            except (TypeError, ValueError):
                continue
            els = range(0, 8) if se == 0 else (se,)
            for typ in _tarry_types(st):
                for el in els:
                    k = typ * 10 + el
                    skill[k] = skill.get(k, 100.0) + float(delta)
        for key, delta in (src.get("spell_tarry") or {}).items():
            try:
                el = int(key)
            except (TypeError, ValueError):
                continue
            for e in (range(0, 8) if el == 0 else (el,)):
                spell[e] = spell.get(e, 100.0) + float(delta)
    return skill, spell


def _push_tarry_changes(conn):
    """把当前生效的 SkillTarry/SpellingTarry 率同步给客户端（219/220）。

    客户端预览/演出用 RoleData.SkillTarryChange；只靠服务器时间轴会让
    「-delay 被动」在预览上仍显示 base tarry（例如 SPD130 时 20→15）。
    只在值变化时发包，过期/解除时补 100 复位。
    """
    try:
        efo = enemy_first_order(conn)
        atb = conn.state.get("atb") or []
        orders = sorted({int(u[0]) for u in atb if int(u[0]) < efo})
        if not orders:
            return
        desired = {}
        for order in orders:
            skill, spell = _tarry_desired_map(conn, order)
            for key, rate in skill.items():
                v = int(round(max(0.0, rate)))
                if v != 100:
                    desired[(order, 1, int(key))] = v
            for key, rate in spell.items():
                v = int(round(max(0.0, rate)))
                if v != 100:
                    desired[(order, 2, int(key))] = v
        sent = conn.state.setdefault("tarry_sent", {})
        for dest, value in list(desired.items()):
            if int(sent.get(dest, 100)) == int(value):
                continue
            order, kind, key = dest
            cmd = 219 if kind == 1 else 220
            conn.push(R.C_BATTLE, uint32=[[cmd]],
                      sint32=[[int(order), int(key), int(value)]],
                      strings=[[]])
            sent[dest] = int(value)
        for dest in list(sent.keys()):
            if dest in desired:
                continue
            order, kind, key = dest
            cmd = 219 if kind == 1 else 220
            conn.push(R.C_BATTLE, uint32=[[cmd]],
                      sint32=[[int(order), int(key), 100]],
                      strings=[[]])
            sent.pop(dest, None)
    except Exception:
        pass


def _lost_hp_bonus(conn, order, source):
    """1070：目标/自身损失 HP 比例 × DamageRate%。"""
    pct = float((source or {}).get("dmg_by_lost_hp") or 0)
    if pct <= 0:
        return 0.0
    try:
        rh = conn.state.get("role_hp") or []
        mx = conn.state.get("role_hp_max") or []
        o = int(order)
        cur = float(rh[o]) if 0 <= o < len(rh) else 0.0
        top = float(mx[o]) if 0 <= o < len(mx) else cur
        if top <= 0:
            return 0.0
        return max(0.0, min(100.0, (1.0 - cur / top) * 100.0)) * pct / 100.0
    except Exception:
        return 0.0


def _element_total_mult(conn, attacker_order, defender_order, element):
    """元素总倍率（弱点表 + 攻方元素增伤 + 守方元素承伤）。"""
    try:
        if int(defender_order) < enemy_first_order(conn):
            drid = order_role(conn, int(defender_order))
        else:
            idx = int(defender_order) - enemy_first_order(conn)
            drid = int((_battle_mobs(conn).get("roles") or [])[idx])
    except Exception:
        drid = 0
    base, weak, resist = _element_multiplier(drid, element, conn)
    if element <= 0:
        return 1.0, False, False
    am = _combat_status_mods(conn, attacker_order)
    dm = _combat_status_mods(conn, defender_order)
    afx = _fx_role(conn, attacker_order) or {}
    # wa245：RoleAttribute 51-57（earth/water/... Add）+ 58（全元素）是
    # **守方的「属性有効率」**（受该属性伤害的倍率），不是攻方增伤——
    # 设计表把它放在 role._elementEffect 行（100=普通/150=弱点/50=耐性），
    # 状态 542-557「IncreaseEarthAdd」等也是加减这个值（例：風の信仰
    # 風-30）。以前误读成攻方 ×(1+add/100)：自己打风反而降伤、挨风却不减，
    # 方向反了。这里改成在**守方**行值上直接加减（100 制）。
    _dflat, _dpct = _attr_mods(conn, defender_order)
    _dadd = float(_dflat.get(50 + int(element), 0)
                  + _dflat.get(58, 0))
    if not _is_enemy(conn, int(defender_order)):
        dpt = _fx_party_at(conn, defender_order)
        _dadd += float((dpt.get("attr_flat") or {}).get(50 + int(element), 0)
                       + (dpt.get("attr_flat") or {}).get(58, 0))
    if _dadd:
        base = max(0.0, base + _dadd / 100.0)
    # 攻方 710-713「元素伤害 +%」：这是技能/状态的增伤，保留在攻方。
    add = float(am["elem_dmg"].get(element, 0)
                + am["elem_dmg"].get(0, 0)
                + (afx.get("elem_dmg") or {}).get(element, 0)
                + (afx.get("elem_dmg") or {}).get(0, 0))
    if not _is_enemy(conn, int(attacker_order)):
        pt = _fx_party_at(conn, attacker_order)
        add += float((pt.get("elem_dmg") or {}).get(element, 0)
                     + (pt.get("elem_dmg") or {}).get(0, 0))
    dfx = _fx_role(conn, defender_order) or {}
    take = float(dm["elem_taken"].get(element, 0)
                 + dm["elem_taken"].get(0, 0)
                 + (dfx.get("elem_taken") or {}).get(element, 0)
                 + (dfx.get("elem_taken") or {}).get(0, 0))
    if not _is_enemy(conn, int(defender_order)):
        _dpt2 = _fx_party_at(conn, defender_order)
        take += float((_dpt2.get("elem_taken") or {}).get(element, 0)
                      + (_dpt2.get("elem_taken") or {}).get(0, 0))
    mult = base * (1.0 + add / 100.0) * (1.0 + take / 100.0)
    return mult, (mult > 1.0), (mult < 1.0)


# ---- 命中系统（2026-10-22 用户第 3 条）----
# 客户端没有命中公式（只有 RoleAttribute.Hit/Miss 与状态补正），原服务器
# 的精确系数也无从取证；这里按游戏内文本的定义重建：
#   命中值 = AGL（文本 900054「後援-AGL（命中値）」）+ HIT(15)
#            + AGL × HitExtraRate%(16)
#   回避值 = DEX（文本 900055「後援-DEX（回避値）」）+ MISS(17)
#            + DEX × MissExtraRate%(18)
#   命中率 = clamp(10%, 100%, 100% + (命中值 − 回避值) × 0.5)
# 即双方数值相同时 100% 命中；每 2 点 AGL/DEX 差改变 1%。
HIT_COEF = 0.5
HIT_MIN = 10.0
HIT_MAX = 100.0


def _hit_attr(conn, order, attr):
    """命中/回避/射程计算用的最终属性（敌我通用）。

    ⚠️ 不能直接用 `_enemy_combat_attr`：它只按 STR/ATS 两套取 spec 覆盖
    （atss/strs），传入 DEX/AGL/RNG 时会错误地返回 STR。这里敌人走
    RoleData.attribute / RA._mob_attrs 的对应键。
    """
    try:
        order = int(order)
        if _is_enemy(conn, order):
            mobs = _battle_mobs(conn)
            idx = order - enemy_first_order(conn)
            base = None
            ers = mobs.get("enemy_roles") or []
            if 0 <= idx < len(ers):
                raw = (ers[idx].get("attribute") or {})
                if str(int(attr)) in raw:
                    base = float(raw[str(int(attr))])
            # 测试战斗工具覆盖：AGL/DEX/RNG/MOV（12/13/14/11）
            _arr = {12: "dexs", 13: "agls", 14: "rngs", 11: "movs"}.get(
                int(attr))
            _ov = mobs.get(_arr) if _arr else None
            if base is None and _ov and 0 <= idx < len(_ov) \
                    and _ov[idx] is not None:
                base = float(_ov[idx])
            if base is None:
                role = int((mobs.get("roles") or [])[idx])
                lv = max(1, int(mobs.get("lv") or 1))
                base = float((RA._mob_attrs(role, lv) or {}).get(int(attr)) or 0)
            flat, pct = _attr_mods(conn, order)
            return max(0.0, base * (100.0 + float(pct.get(int(attr), 0)))
                       / 100.0 + float(flat.get(int(attr), 0)))
        return float(_player_combat_attr(conn, order, attr))
    except Exception:
        return 0.0


def hit_chance_percent(conn, attacker, defender, skill_id=0):
    """返回 0-100 的命中率（%）。

    2026-10-22 用户裁定：**DEX = 命中值，AGL = 回避值**（此前接反了）。
    所以攻击方取 DEX(12)+HIT(15)+DEX×命中率补正(16)，
    防守方取 AGL(13)+MISS(17)+AGL×回避率补正(18)。
    """
    a_dex = _hit_attr(conn, attacker, 12)
    a_hit = _hit_attr(conn, attacker, 15)
    a_hr = _hit_attr(conn, attacker, 16)
    d_agl = _hit_attr(conn, defender, 13)
    d_miss = _hit_attr(conn, defender, 17)
    d_mr = _hit_attr(conn, defender, 18)
    hitv = a_dex + a_hit + a_dex * a_hr / 100.0
    evdv = d_agl + d_miss + d_agl * d_mr / 100.0
    chance = 100.0 + (hitv - evdv) * HIT_COEF
    # 暗闇（case 1043）：设计 params[1]=30（技能 add 里 342 等），
    # 按"命中率 -30 个百分点"处理；缺失时也用 30。
    _blind = _status_param(conn, attacker, 1043, 1, STATUS_BLIND_PENALTY)
    if _blind:
        chance -= float(_blind)
    return max(HIT_MIN, min(HIT_MAX, chance))


def roll_hit(conn, attacker, defender, skill_id=0):
    """掷命中。返回 (是否命中, 命中率)。未命中时写战斗日志。

    离线自测的 FakeConn（addr 为空/"test"）默认必中，避免几百个旧用例
    因随机 MISS 变成 flaky；真实连接（127.0.0.1:…）走命中判定。
    """
    if getattr(conn, "addr", "") in ("", "test"):
        return True, 100.0
    # 2026-11-02 玩家反馈：冰冻/石化/气绝/睡眠中的单位不应还能闪避。
    # 无法行动 = 不闪避；直接按必中处理（仍走客户端 is_hit=true 演出）。
    try:
        if _action_block_status(conn, int(defender)):
            return True, 100.0
    except Exception:
        pass
    chance = hit_chance_percent(conn, attacker, defender, skill_id)
    import random as _rh
    roll = _rh.random() * 100.0
    ok = roll < chance
    if not ok:
        try:
            BLOG.damage(
                conn, "%s → %s：MISS（命中率 %.0f%%，掷 %.1f；DEX/AGL 差）"
                % (_battle_name(conn, attacker), _battle_name(conn, defender),
                   chance, roll))
        except Exception:
            pass
    return ok, chance


def _order_battle_pos(conn, order):
    if _is_enemy(conn, int(order)):
        return _enemy_pos(conn, int(order))
    return _order_pos(conn, int(order))


def in_normal_attack_range(conn, attacker, defender):
    """攻击方是否在防御方普攻射程内（曼哈顿距离 <= 有效射程）。

    2026-10-24：普攻射程 = `_commonAtk._rng + 角色 RNG`（_plusRoleRng=1），
    不再只看角色 RNG。枪角色的 commonAtk 自带 _rng=3，比纯 RNG 更远。
    """
    try:
        _atk = _common_atk_skill(conn, defender)
        _row = _skill_range_table().get(str(int(_atk or 0))) or []
        if _row:
            rng = float(_row[0]) + (
                float(_hit_attr(conn, defender, 14))
                if (len(_row) > 3 and int(_row[3] or 0)) else 0.0)
        else:
            rng = float(_hit_attr(conn, defender, 14))
        rng = max(1, int(round(rng)))
        ax, ay = _order_battle_pos(conn, attacker)
        dx, dy = _order_battle_pos(conn, defender)
        return _in_attack_range((ax, ay), (dx, dy), rng)
    except Exception:
        return True


def _player_combat_attr(conn, order, attr):
    """玩家某属性的「客户端最终值 + 当前状态修正」（DEF/ADF 等）。"""
    try:
        rid = order_role(conn, int(order))
        if rid is None:
            return 0.0
        import player_data as _PD
        uid = _PD.base_uid_of(conn, rid)
        base = float((RA.player_attrs(conn, int(rid), uid) or {}).get(attr) or 0)
        flat, pct = _attr_mods(conn, int(order))
        pt = _fx_party_at(conn, order)
        pct = dict(pct)
        flat = dict(flat)
        _pt_pct = float((pt.get("attr_pct") or {}).get(attr, 0))
        # Command 的 STR%（516）存在 aura["str_pct"]，不是 attr_pct[6]；
        # 混伤/连击/观察面板走这里时也要算上（与个人 STR% 相加）。
        if int(attr) == 6:
            _pt_pct += float(pt.get("str_pct") or 0)
        pct[attr] = float(pct.get(attr, 0)) + _pt_pct
        flat[attr] = float(flat.get(attr, 0)) + float(
            (pt.get("attr_flat") or {}).get(attr, 0))
        return max(0.0, base * (100.0 + float(pct.get(attr, 0))) / 100.0
                   + float(flat.get(attr, 0)))
    except Exception:
        return 0.0


def _enemy_combat_attr(conn, caster, attr, magic=False):
    """敌方某属性（enemy_roles 属性 / spec 覆盖，再叠状态修正）。

    wa179b：以前只读 `_mob_attrs`/`strs`/`atss`，测试战斗的 enemy_roles
    （如 800672）实际 DEF/STR 在 RoleData.attribute 里 → 读不到，DEF DOWN
    自然测不出伤害变化。现在统一走 `_enemy_base_attrs`（含 enemy_roles）。
    """
    try:
        base = float((_enemy_base_attrs(conn, int(caster)) or {})
                     .get(int(attr)) or 0)
        flat, pct = _attr_mods(conn, int(caster))
        return max(0.0, base * (100.0 + float(pct.get(int(attr), 0))) / 100.0
                   + float(flat.get(int(attr), 0)))
    except Exception:
        return 0.0


def _enemy_attack_damage(conn, caster, skill_id, target, magic=None):
    """敌方一次普攻/战技/アーツ/抢S 对我方单体的属性伤害。

    与 player_damage 同一骨架：
        DMG = max(1, round(敌 STR/ATS × power/100 × 元素倍率 × 乱数 − 我方 DEF/ADF))
    再接公会弱体/减伤、状态伤害%、会心、AT 奖励。返回
    (damage, magic, weak, resist, crit)。
    """
    import random as _rd
    try:
        row = _battle_meta().get(str(int(skill_id))) or [100.0, 0, 0]
        power = float(row[0]) if row else 100.0
        if magic is None:
            magic = bool(row[1]) if len(row) > 1 else False
        magic = bool(magic)
        element = int(row[6] or 0) if len(row) > 6 else 0
        element = _attack_element(conn, caster, skill_id, element)
        atk = _enemy_combat_attr(conn, caster, 8 if magic else 6, magic)
        if atk <= 0:
            return max(1, int(PLAYER_HURT_DAMAGE)), magic, False, False, False
        dfn = _player_combat_attr(conn, target, 9 if magic else 7)
        emult, weak, resist = _element_total_mult(
            conn, caster, target, element)
        cmods = _combat_status_mods(conn, int(caster))
        # 敌方也可以带微笑系（case1068）——_combat_status_mods 已按
        # [伤害类型, 技能类型, min, max] 收录，下面统一计算，别重复加。
        _dmg_rate = (float(cmods["dmg_rate"])
                     + _skill_type_bonus(cmods, skill_id, magic)
                     + _lost_hp_bonus(conn, caster, cmods))
        dmg = atk * power / 100.0 * emult * \
            _rd.uniform(1 - PLAYER_DMG_RANDOM, 1 + PLAYER_DMG_RANDOM) - dfn
        dmg *= 1.0 + _dmg_rate / 100.0
        dmg += float(cmods["dmg_point"])
        dmg *= _guild_enemy_out_mult(conn, magic)
        dmg = max(1.0, _guild_mitigate(conn, int(round(dmg)), magic))
        crit_rate = (float(cmods["crit_rate"])
                     + float(cmods["extra_crit"]))
        crit = bool(crit_rate > 0 and _rd.random() * 100.0 < crit_rate)
        if crit:
            # 断気等「クリティカルダメージ-N%」是**被挂者自己出手时**的
            # 暴击伤害修正（2026-10-23 用户指正）——挂在敌方身上就在敌方
            # 攻击这里扣，不能扣我方打它的暴击。
            _ace = float(cmods["crit_extra"])
            try:
                _ace += float(_named_buff_agg(conn, int(caster))
                              .get("crit_extra_taken") or 0)
            except Exception:
                pass
            dmg *= _crit_multiplier(_ace)
        # 受击侧最终减伤（玩家被动/Command/状态 706-709）
        _tmods = _combat_status_mods(conn, int(target))
        _tflat, _tpct = _attr_mods(conn, int(target))
        _rr = float(_tmods["receive_rate"]) + float(_tpct.get(26, 0))
        _rp = float(_tmods["receive_point"]) + float(_tflat.get(27, 0))
        if not _is_enemy(conn, int(target)):
            _tpt = _fx_party_at(conn, target)
            _rr += float((_tpt.get("attr_pct") or {}).get(26, 0))
            _rp += float((_tpt.get("attr_flat") or {}).get(27, 0))
            # P0-1：装备/套装的被ダメージ减少（RoleAttribute 26/27）
            try:
                _trid = order_role(conn, int(target))
                if _trid:
                    _tf = RA.player_attrs(
                        conn, int(_trid),
                        PD.base_uid_of(conn, int(_trid))) or {}
                    _rr += float(_tf.get(26, 0) or 0)
                    _rp += float(_tf.get(27, 0) or 0)
            except Exception:
                pass
        if _rr or _rp:
            dmg = dmg * max(0.0, 100.0 - _rr) / 100.0 - _rp
        _mm = _monday_damage_mult(conn, caster, target)
        if _mm != 1.0:
            dmg *= _mm
        return max(1, int(round(dmg))), magic, weak, resist, crit
    except Exception:
        try:
            import game_server as _GD
            _GD.log("! [战斗] 敌方伤害计算异常（caster=%s skill=%s tgt=%s），"
                    "兜底 1" % (caster, skill_id, target))
        except Exception:
            pass
        return 1, bool(magic), False, False, False


def _observe_values(conn, order):
    """该 Order 的 24=TotalDamageRate / 19=Critical / 21=CriticalExtraRate。

    数值 = 被动/Command（_passive_fx_build）+ 当前 buff（pstatus 的
    case 702 / 678 / 676）+ 微笑系（case 1068，按 id 表）。
    会心基础伤害原来就是 ×1.5 → 21 以 +50 为基准。
    """
    fx = _fx_role(conn, order)
    pt = _fx_party_at(conn, order)
    mods = _combat_status_mods(conn, int(order))
    nb = _named_buff_agg(conn, int(order))
    dmg = float(fx.get("dmg_pct") or 0) + float(pt.get("dmg_pct") or 0) \
        + float(mods["dmg_rate"]) + float(nb.get("dmg_pct") or 0)
    # 1068 现在按 [伤害类型, 技能类型, min, max] 存；观察面板取各条 max。
    for _src in (fx, pt, nb):
        for _row in (_src.get("dmg_by_skill_type") or
                     _src.get("dmg_rows") or []):
            try:
                dmg += max(float(_row[2]), float(_row[3]))
            except (TypeError, ValueError, IndexError):
                pass
    crit = float(fx.get("crit") or 0) + float(pt.get("crit") or 0) \
        + float(mods["crit_rate"]) + float(nb.get("crit") or 0)
    ce = 50.0 + float(fx.get("crit_extra") or 0) \
        + float(pt.get("crit_extra") or 0) + float(mods["crit_extra"]) \
        + float(nb.get("crit_extra") or 0)
    try:
        sm = _smile_info(conn, int(order))
        if sm:
            dmg += float(sm[1])
    except Exception:
        pass
    return {"dmg": int(round(dmg)), "crit": int(round(crit)),
            "crit_extra": int(round(ce))}


def _live_rarity(rid):
    try:
        import json as _j
        import os as _o
        p = _o.path.join(_o.path.dirname(_o.path.abspath(__file__)),
                         "role_names.json")
        if not hasattr(_live_rarity, "_cache"):
            with open(p, encoding="utf-8") as _f:
                _live_rarity._cache = (_j.load(_f).get("roles") or {})
        return int((_live_rarity._cache.get(str(int(rid))) or {})
                   .get("rarity") or 0)
    except Exception:
        return 0


def _live_resist(conn, order):
    """该单位的设计组基础异常抗性 {statusId: chance}。"""
    try:
        rid = order_role(conn, int(order)) if not _is_enemy(conn, int(order)) \
            else _battle_role_of(conn, int(order))
        data = _status_resist_data()
        gid = (data.get("roles") or {}).get(str(int(rid)), 0)
        out = {}
        for r in (data.get("groups") or {}).get(str(gid)) or []:
            out[int(r.get("id") or 0)] = int(r.get("chance") or 0)
        return out
    except Exception:
        return {}


def build_live_stats(conn):
    """战场实时属性快照（「读取当前属性」用；不在战斗时退回存档面板值）。

    数据源全部是**当前 conn.state 的实时账本**：
      * 属性 = RA.player_attrs（装备/回路/星盘）+ _attr_mods（pstatus/passive）
      * HP/EP/CP = role_hp / role_ep / _cp_get 账本
      * AT = 服务器 ATB 的 delay（队首=0）
      * 状态 = pstatus（含回合/参数）
    由 GM 指令 `livestats <req>` 写 servers/live_stats.json。
    """
    import time as _t
    inb = bool(conn.state.get("in_battle"))
    mobs = _battle_mobs(conn)
    starters = list(player_starter_roles(conn))
    bench = list(bench_roles(conn))
    rh = conn.state.get("role_hp") or []
    rhm = conn.state.get("role_hp_max") or []
    atb = {int(u[0]): int(u[2]) for u in (conn.state.get("atb") or [])}
    pstat = conn.state.get("pstatus") or {}
    out = {
        "ts": int(_t.time() * 1000),
        "in_battle": inb,
        "player": conn.state.get("player_name") or "",
        "battle_type": int(conn.state.get("battle_type") or 0),
        "scene": int(mobs.get("scene") or BATTLE_SCENE_ID),
        "group": int(mobs.get("group", MOB_GROUP_ID)),
        "party": [],
        "enemies": [],
    }
    _team = [(i, rid, False) for i, rid in enumerate(starters)]
    _team += [(len(starters) + j, rid, True)
              for j, rid in enumerate(bench)]
    for order, rid, is_bench in _team:
        attrs = {}
        for a in (2, 4, 6, 7, 8, 9, 10, 11, 12, 13, 14):
            attrs[a] = int(round(_player_combat_attr(conn, order, a)))
        hp_max = attrs.get(2) or 0
        if not hp_max:
            try:
                hp_max = int((RA.player_attrs(
                    conn, rid, PD.base_uid_of(conn, rid)) or {}).get(2) or 0)
            except Exception:
                hp_max = 0
        hp = int(rh[order]) if inb and order < len(rh) else hp_max
        # 客户端 115 上报的 max 是这一场战斗的真实上限（可能含 HP buff）。
        # **只在战斗内**采用；战斗外 role_hp_max 是历史战斗峰值（可能带
        # 月光蝶等 buff），拿它当面板上限会显示 24333/30173 这种假值。
        if inb and order < len(rhm) and rhm[order]:
            hp_max = max(hp_max, int(rhm[order]))
        if not inb:
            hp = hp_max
        try:
            rates = _observe_values(conn, order)
        except Exception:
            rates = {"dmg": 0, "crit": 0, "crit_extra": 50}
        fx = _fx_role(conn, order) or {}
        pass_lbl = []
        if fx.get("instant_death_immune"):
            pass_lbl.append("即死无效")
        if int(fx.get("survive_cap") or 0) > 0:
            pass_lbl.append("戦闘不能回避×%d" % int(fx.get("survive_cap")))
        if int(fx.get("magic_null_cap") or 0) > 0:
            pass_lbl.append("魔法攻撃無効×%d" % int(fx.get("magic_null_cap")))
        if fx.get("smile_id"):
            pass_lbl.append("微笑被动")
        if fx.get("crit") or fx.get("str_pct") or fx.get("dmg_pct"):
            pass_lbl.append("被动数值加成")
        st = [{"id": int(it.get("id") or 0),
               "case": int(it.get("case") or 0),
               "left": int(it.get("left") or 0),
               "params": [int(x) for x in (it.get("params") or [])],
               "dmg": int(it.get("dmg") or 0)} for it in
              (pstat.get(str(order)) or [])]
        out["party"].append({
            "order": order, "rid": int(rid), "name": BLOG.role_name(rid),
            "bench": is_bench, "alive": hp > 0,
            "lv": 0, "rarity": _live_rarity(rid),
            "power": int((attrs.get(2, 0) * 4 + attrs.get(6, 0) * 10
                          + attrs.get(8, 0) * 10 + attrs.get(7, 0) * 5
                          + attrs.get(9, 0) * 5) * attrs.get(10, 0) / 200.0)
            if attrs.get(10) else 0,
            "hp": hp, "hp_max": hp_max,
            "ep": int(_ep_get(conn, order)) if inb else _max_ep(conn, order),
            "ep_max": _max_ep(conn, order),
            "cp": int(_cp_get(conn, order)) if inb else None,
            "str": attrs.get(6, 0), "ats": attrs.get(8, 0),
            "def": attrs.get(7, 0), "adf": attrs.get(9, 0),
            "spd": attrs.get(10, 0), "dex": attrs.get(12, 0),
            "agl": attrs.get(13, 0), "mov": attrs.get(11, 0),
            "rng": attrs.get(14, 0),
            "dmg_rate": int(rates.get("dmg") or 0),
            "crit_rate": int(rates.get("crit") or 0),
            "crit_extra": int(rates.get("crit_extra") or 0),
            "at": atb.get(order) if inb else None,
            "resist": _live_resist(conn, order),
            "passive": pass_lbl,
            "statuses": st,
        })
    # 等级/星级（与存档面板一致）
    try:
        import rewards as _RW
        for rec in out["party"]:
            rec["lv"] = int(_RW.role_level(conn, rec["rid"])[0])
    except Exception:
        pass
    efo = enemy_first_order(conn)
    ehps = list(conn.state.get("mob_hp") or [])
    if not ehps:
        ehps = [int(x) for x in (mobs.get("hps") or [])]
    for k, rid in enumerate(mobs.get("roles") or []):
        order = efo + k
        hp = int(ehps[k]) if k < len(ehps) else 0
        mx = int((mobs.get("hps") or [0] * (k + 1))[k]) if k < len(
            mobs.get("hps") or []) else 0
        if inb and order < len(rh) and not ehps:
            hp = int(rh[order])
        out["enemies"].append({
            "order": order, "rid": int(rid),
            "name": BLOG.role_name(rid), "hp": hp, "hp_max": mx,
            "alive": hp > 0, "at": atb.get(order),
        })
    return out


def _sync_observe_stats(conn):
    """把 24/19/21 三个属性用 224 推给客户端（观察面板显示用）。"""
    out = {}
    try:
        n = enemy_first_order(conn)
    except Exception:
        return out
    for order in range(int(n)):
        if order_role(conn, order) is None:
            continue
        vals = _observe_values(conn, order)
        out[str(order)] = vals
        _push_attr(conn, order, 24, vals["dmg"])
        _push_attr(conn, order, 19, vals["crit"])
        _push_attr(conn, order, 21, vals["crit_extra"])
    conn.state["observe_stats"] = out
    if out:
        _status_log(conn, "> [观察面板] 伤害+/会心/会心伤害：%s"
                    % ", ".join("O%s=%s" % (k, v) for k, v in out.items()))
    return out


def _grow_stat(row, base_key, grow_key, lv):
    """设计属性 = 基础 + 成长×(等级−1)（与 achv._team_power / _player_max_hp 同口径）。"""
    row = row or {}
    return float(row.get(base_key) or 0) + \
        float(row.get(grow_key) or 0) * (max(1, int(lv)) - 1)


def _fixed_damage_mode(conn):
    """固定伤害模式（③⁸⁷）：{"self": X, "enemy": Y}；未设置为空 dict。

    GM `fixmode self 1000` / `fixmode enemy 500` 写入，直到 `fixmode off`。
    """
    d = conn.state.get("fixed_damage")
    return d if isinstance(d, dict) else {}


def _enemy_pstatus_has(conn, order, sid):
    """敌方 pstatus 里是否有某个 status id（不检查剩余次数）。"""
    for it in ((conn.state.get("pstatus") or {})
               .get(str(int(order))) or []):
        if int(it.get("id") or 0) == int(sid):
            return True
    return False


def _status_entry(conn, order, case):
    """该 Order 当前生效的某个 StatusCase 条目（left>0）→ dict / None。

    ⚠️ 只看 pstatus（战斗中实际挂上的临时状态），**不看 passive_status_params**：
    常驻被动里也有 case 1042（如旅服ヨシュア「諜報」status 11902，icon=0），
    那是被动内部标记，不是"混乱"；当成控制状态会让角色每次出手都被强制
    随机行动（2026-10-22 实机日志实锤）。
    """
    for it in ((conn.state.get("pstatus") or {})
               .get(str(int(order))) or []):
        if int(it.get("case") or 0) == int(case) \
                and int(it.get("left") or 0) > 0:
            return it
    return None


def _status_has_case(conn, order, *cases):
    """该 Order 是否有任一指定 StatusCase（只查 pstatus，left>0）。

    `icon_only`（世界BOSS 的纯图标载体，如土曜 jail=case1024）不参与：
    否则土曜 BOSS 会被自己的图标判成「封技」，AI 不再用战技。
    """
    want = {int(c) for c in cases}
    for it in ((conn.state.get("pstatus") or {})
               .get(str(int(order))) or []):
        if it.get("icon_only"):
            continue
        if int(it.get("case") or 0) in want \
                and int(it.get("left") or 0) > 0:
            return True
    return False


def _status_param(conn, order, case, idx, default=0):
    """取该 Order 某状态 caseParams[idx]。

    没有该状态 → 0（默认值只在该状态存在但参数缺失时使用）。
    """
    it = _status_entry(conn, order, case)
    if not it:
        return 0
    params = it.get("params") or []
    return int(params[idx]) if 0 <= idx < len(params) else int(default)


def _remove_status_case(conn, order, *cases):
    """按 StatusCase 移除该 Order 的状态（同时推 514 + 重算旗标/属性）。"""
    want = {int(c) for c in cases}
    pstat = conn.state.get("pstatus") or {}
    key = str(int(order))
    seq = pstat.get(key) or []
    if not seq:
        return 0
    uid = (_enemy_uid(conn, int(order)) if _is_enemy(conn, int(order))
           else _unit_uid(conn, int(order)))
    keep, removed = [], 0
    for it in seq:
        if int(it.get("case") or 0) in want:
            if uid:
                _status_remove(conn, uid, int(it.get("id") or 0))
            removed += 1
        else:
            keep.append(it)
    if keep:
        pstat[key] = keep
    else:
        pstat.pop(key, None)
    if removed:
        try:
            _sync_role_flags(conn, int(order))
            _sync_status_attrs(conn, int(order))
        except Exception:
            pass
    return removed


def _wake_sleep_on_damage(conn, order, damage):
    """受到实际伤害时解除睡眠（case 1045）。"""
    if int(damage or 0) <= 0:
        return 0
    n = _remove_status_case(conn, order, 1045)
    if n:
        _status_log(conn, "> [状态] Order %s 受到伤害 → 睡眠解除"
                    % int(order))
    return n


def _shield_take(conn, order, magic=False, element=0):
    """检查该单位 pstatus 的**基础护盾**并消耗一次。

    覆盖：769 全伤害无效 / 770 物理无效 / 771 物理反射（暂按无效）/
    772/773 魔法无效·反射 / 768 元素无效（params[1]=20000+element）。
    返回 True = 本次伤害被挡下。
    """
    try:
        seq = ((conn.state.get("pstatus") or {}).get(str(int(order))) or [])
        for it in seq:
            case = int(it.get("case") or 0)
            if int(it.get("left") or 0) <= 0:
                continue
            hit = False
            if case == 769:
                hit = True
            elif case in (770, 771) and not magic:
                hit = True
            elif case in (772, 773) and magic:
                hit = True
            elif case == 768 and element:
                params = [int(x) for x in (it.get("params") or [])]
                hit = len(params) > 1 and params[1] == 20000 + int(element)
            if not hit:
                continue
            it["left"] = int(it.get("left") or 0) - 1
            sid = int(it.get("id") or 0)
            uid = (_enemy_uid(conn, int(order))
                   if _is_enemy(conn, int(order))
                   else _unit_uid(conn, int(order)))
            if it["left"] <= 0:
                seq[:] = [x for x in seq
                          if int(x.get("id") or 0) != sid]
            if uid:
                try:
                    if it["left"] <= 0:
                        _status_remove(conn, uid, sid)
                    else:
                        _status_event_push(conn, uid, sid)
                except Exception:
                    pass
            try:
                BLOG.status(
                    conn, "%s 的护盾 status %s 发动：挡下一次%s伤害"
                    "（剩余 %d）"
                    % (_battle_name(conn, int(order)), sid,
                       "魔法" if magic else "物理", int(it["left"])))
            except Exception:
                pass
            return True
    except Exception:
        pass
    return False


def _enemy_magic_null_take(conn, order):
    """敌方「魔法攻撃無効」（case772，12312/12313）发动一次。

    测试战斗给莉夏挂全被动时，12312（魔法攻撃無効 5 次/7 回合）也在
    pstatus 里；玩家用アーツ打她时要被无效。返回 True = 本次魔法被无效。
    left 暂按次数递减（回合结束 _status_tick 也会减，测试够用）。
    """
    seq = ((conn.state.get("pstatus") or {}).get(str(int(order))) or [])
    for it in seq:
        if int(it.get("case") or 0) != 772:
            continue
        left = int(it.get("left") or 0)
        if left <= 0:
            continue
        it["left"] = left - 1
        sid = int(it.get("id") or 0)
        uid = _enemy_uid(conn, int(order))
        if uid:
            try:
                _status_event_push(conn, uid, sid)
                if it["left"] <= 0:
                    _status_remove(conn, uid, sid)
            except Exception:
                pass
        try:
            BLOG.status(
                conn, "%s 的「魔法攻撃無効」发动：吸收一次魔法攻击"
                "（剩余 %d 次）" % (_battle_name(conn, int(order)),
                                     int(it["left"])))
        except Exception:
            pass
        return True
    return False


def enemy_counter_info(conn, enemy_order, attacker_order):
    """我方攻击 MISS → 敌人在普攻射程内时用普攻反击（必中）。

    返回一条 BattleAttackInfo（post_infos 用），不在射程/无法反击时 None。
    """
    try:
        # 2026-11-02 玩家反馈：被冻结/石化/气绝/睡眠的敌人不应反击。
        if _action_block_status(conn, int(enemy_order)):
            return None
        efo = enemy_first_order(conn)
        idx = int(enemy_order) - efo
        hps = conn.state.get("mob_hp") or []
        if not (0 <= idx < len(hps)) or int(hps[idx]) <= 0:
            return None
        if not in_normal_attack_range(conn, attacker_order, enemy_order):
            return None
        # 敌方反击也用设计里的 role._counter（OrderMobs 预载 CommonAtk /
        # Counter；以前用普攻 9301 会绕过每个怪自己的反击动作）。
        mobs = _battle_mobs(conn)
        role = int((mobs.get("roles") or [])[idx])
        atk = int((role_battle_info().get(str(role)) or {}).get("counter")
                  or 0) or _common_atk_skill(conn, enemy_order) \
            or int(MOB_ATK_SKILL)
        d, magic, weak, resist, crit = _enemy_attack_damage(
            conn, enemy_order, atk, attacker_order)
        applied, _procd = _apply_player_damage(
            conn, attacker_order, d, magic=magic, reacquire=False)
        rh = conn.state.get("role_hp") or []
        if not (0 <= int(attacker_order) < len(rh)):
            return None
        role_upd = {int(attacker_order): {"hp": int(rh[int(attacker_order)])}}
        role_upd.setdefault(int(enemy_order), {})["cp"] = _cp_add(
            conn, int(enemy_order), CP_GAIN_ATTACK)
        role_upd.setdefault(int(attacker_order), {})["cp"] = _cp_add(
            conn, int(attacker_order), CP_GAIN_HURT, show=False)
        _cancel_orders = None
        if applied > 0:
            _after_player_damage(conn)
            try:
                _rh_c = conn.state.get("role_hp") or []
                if (0 <= int(attacker_order) < len(_rh_c)
                        and int(_rh_c[int(attacker_order)]) <= 0
                        and _spelling_del(conn, attacker_order)):
                    _cancel_orders = [int(attacker_order)]
            except Exception:
                _cancel_orders = None
        try:
            BLOG.action(
                conn, "%s（Order%d）被 %s（Order%d）MISS 后反击（必中，"
                "普攻 %s）→ 造成 %d 伤害"
                % (_battle_name(conn, enemy_order), int(enemy_order),
                   _battle_name(conn, attacker_order), int(attacker_order),
                   _battle_skill_name(atk), int(applied)))
        except Exception:
            pass
        # 2026-10-24：反击是独立 attack_info（post_info），被伤害者的
        # 8057 AT UP 并进这条才会演出。
        _atup_map = _merge_pending_at_up(
            conn, None, [int(attacker_order)])
        return attack_info(
            int(enemy_order), int(atk), [int(attacker_order)],
            _order_battle_pos(conn, int(enemy_order)), 0, kill=False,
            role_update=role_upd, diffs={int(attacker_order): -int(applied)},
            cancel_orders=_cancel_orders,
            status_map=_atup_map, main_skill=False,
            crit_orders={int(attacker_order)} if crit else None,
            weak_orders={int(attacker_order)} if weak else None,
            resist_orders={int(attacker_order)} if resist else None,
            challenge_total=_raid_score(conn))
    except Exception:
        return None


# 制服莉夏（role 62101-62112，modelInfo 62101）的反击范围为全图：
# 用户 2026-10-22 指定。其他角色仍按普攻射程判定。
FULL_MAP_COUNTER_ROLES = set(range(62101, 62113))


def _counter_player_damage(conn, player_order, attacker_order, atk):
    """反击伤害：临时叠加「カウンター発動時 会心/暴伤」后调用 player_damage。

    说明文本里的 12278/123241-3「報復」没有对应 add status，按文本规则
    只在**反击**这一击生效，不影响普通攻击/观察面板。
    """
    fx = _fx_role(conn, int(player_order))
    cc = float(fx.get("counter_crit") or 0)
    ce = float(fx.get("counter_crit_extra") or 0)
    if cc:
        fx["crit"] = float(fx.get("crit") or 0) + cc
    if ce:
        fx["crit_extra"] = float(fx.get("crit_extra") or 0) + ce
    try:
        return player_damage(conn, player_order, atk, attacker_order)
    finally:
        if cc:
            fx["crit"] = float(fx.get("crit") or 0) - cc
        if ce:
            fx["crit_extra"] = float(fx.get("crit_extra") or 0) - ce


def player_counter_info(conn, player_order, attacker_order):
    """敌方攻击 MISS → 我方在普攻射程内时用普攻反击（必中）。

    制服莉夏（role 62101-62112）不检查射程，全图反击。
    """
    try:
        # 2026-11-02：被冻结/石化/气绝/睡眠的我方也不能反击。
        if _action_block_status(conn, int(player_order)):
            return None
        rid = order_role(conn, int(player_order))
        if rid is None:
            return None
        if int(rid) not in FULL_MAP_COUNTER_ROLES \
                and not in_normal_attack_range(conn, attacker_order,
                                               player_order):
            return None
        tab = role_battle_info().get(str(int(rid))) or {}
        # 2026-10-22 用户第 3 条：莉夏的反击要用设计里的 counter 技能，
        # 不是普攻。role_battle_info[62112]["counter"] = 8496「反撃
        # 攻撃クラフト：単体・高確率で戦闘不能」（爆雷符同款效果）。
        # 其它角色也各自有 counter（4405=8254 / 201=8212 …）。
        atk = int(tab.get("counter") or tab.get("atk") or PLAYER_ATK_SKILL)
        d, crit, elem = _counter_player_damage(
            conn, int(player_order), int(attacker_order), atk)
        # 改造词条「報復」：反击伤害 +100%。
        if _eq_has_trait(conn, int(player_order), "guard_retaliate"):
            d = int(round(float(d) * 2.0))
        efo = enemy_first_order(conn)
        idx = int(attacker_order) - efo
        hps = conn.state.get("mob_hp") or []
        if not (0 <= idx < len(hps)) or int(hps[idx]) <= 0:
            return None
        before = int(hps[idx])
        after = max(0, before - int(d))
        hps[idx] = after
        conn.state["mob_hp"] = hps
        applied = before - after
        if applied > 0:
            _wake_sleep_on_damage(conn, attacker_order, applied)
        status_map = None
        _resist_extra = False
        # 反击技能自带即死（8496 的 add1 = status 141 / case 1056）：
        # 与爆雷符本体相同的「高確率で戦闘不能」判定。
        _ik = _skill_instakill_add(atk)
        if _ik and after > 0:
            _ik_id, _ik_case, _ik_p = _ik
            if _enemy_pstatus_has(conn, attacker_order, 8244):
                _resist_extra = True
                _status_log(conn, "> [反击] Order %s 的「一撃での戦闘不能"
                                  "を無効化」发动：即死被无效"
                            % int(attacker_order))
            elif _status_resisted(conn, attacker_order, _ik_id, _ik_case):
                _resist_extra = True
            else:
                import random as _rk
                _ch = _instakill_chance(atk)
                _roll = _rk.random()
                _status_log(
                    conn, "> [反击] %s 即死判定：%.0f%%（掷 %.2f）→ Order %s"
                    % (_battle_skill_name(atk), _ch * 100, _roll,
                       int(attacker_order)))
                if _roll < _ch:
                    # 先让敌方的「戦闘不能回避」结算；被回避时 HP 不归零。
                    _surv = _instakill_survive(
                        conn, int(attacker_order), hps, {}, {}, None)
                    if not _surv:
                        # 即死实际击杀：伤害数字显示剩余 HP 全清 + 挂
                        # status 141（与爆雷符本体的即死光效同款）。
                        applied = before
                        after = 0
                        hps[idx] = 0
                        conn.state["mob_hp"] = hps
                        status_map = {int(attacker_order): [
                            _status_data(141, [0, 0, 0, 0, 0, 0])]}
                        _status_log(
                            conn, "> [反击] %s 的即死发动：Order %s 被秒杀"
                            % (_battle_skill_name(atk),
                               int(attacker_order)))
        # 反击击杀：主攻击已 MISS，敌人死亡只能在这里记账——滞留 ATB
        # （不能删）、成就击杀数、全灭立刻推 EndBattle(true)（必须先于
        # 主攻击动作包 226，客户端 TurnEnd 会立刻读 IsBattleFinish）。
        if after <= 0 and before > 0:
            _park_dead_in_atb(conn, [int(attacker_order)])
            try:
                import achv as _AK
                _AK.on_kills(conn, 1)
            except Exception:
                pass
            if (all(int(h) <= 0 for h in hps)
                    and not conn.state.get("battle_lost")):
                push_end_battle(conn, win=True)
        role_upd = {int(attacker_order): {"hp": after}}
        role_upd.setdefault(int(player_order), {})["cp"] = _cp_add(
            conn, int(player_order), CP_GAIN_ATTACK)
        role_upd.setdefault(int(attacker_order), {})["cp"] = _cp_add(
            conn, int(attacker_order), CP_GAIN_HURT, show=False)
        try:
            BLOG.action(
                conn, "%s（Order%d）被 %s（Order%d）MISS 后反击（必中，"
                "反击技 %s）→ 造成 %d 伤害%s"
                % (_battle_name(conn, player_order), int(player_order),
                   _battle_name(conn, attacker_order), int(attacker_order),
                   _battle_skill_name(atk), int(applied),
                   "（即死）" if status_map else ""))
        except Exception:
            pass
        return attack_info(
            int(player_order), int(atk), [int(attacker_order)],
            _order_battle_pos(conn, int(player_order)), 0, kill=False,
            role_update=role_upd, diffs={int(attacker_order): -int(applied)},
            status_map=status_map, main_skill=False,
            crit_orders={int(attacker_order)} if crit else None,
            weak_orders={int(attacker_order)} if elem > 0 else None,
            resist_orders={int(attacker_order)}
            if (elem < 0 or _resist_extra) else None,
            challenge_total=_raid_score(conn))
    except Exception:
        return None


def player_damage(conn, caster, skill_id, target_order):
    """我方一次攻击/アーツ对**单个**敌目标的正常伤害（公式见上方区块注释）。

    caster / target_order = 战斗 Order：
      攻击方角色 = 先发 + 替补的下标（role_stats 查 str/ats）；
      目标怪 = battle_mobs["roles"] 的下标（查 def/adf，等级用 spec 的 lv）。
    数据缺失时按安全侧兜底（ATK 100 / DEF 0），并留一行日志。

    返回 (damage, was_crit, element_state)；element_state：
      1 = 弱点（is_overcoming）、-1 = 耐性（is_resistant）、0 = 普通。
    """
    import random as _rd
    try:
        import achv as A
        stats = A._role_stats()
        row = _battle_meta().get(str(int(skill_id))) or [100.0, 0, 0]
        # 2026-10-31：在线规则使用 A/B 组增强威力（离线版不变）。
        power = _skill_power(conn, skill_id)
        magic = bool(row[1]) if len(row) > 1 else False
        element = int(row[6] or 0) if len(row) > 6 else 0
        element = _attack_element(conn, caster, skill_id, element)
        # 世界BOSS 的免疫/闪避/模式限制（土曜魔法免疫、日曜 A/B、
        # 木曜物理闪避、月曜アダマスガード 5 次）。
        if float(power or 0) > 0 \
                and _wb_damage_block(conn, caster, target_order, skill_id,
                                     magic):
            return 0, False, 0
        # 敌方「魔法攻撃無効」（被动 不死蝶）：魔法伤害直接归 0。
        if magic and float(power or 0) > 0 \
                and _enemy_magic_null_take(conn, target_order):
            return 0, False, 0
        # GM 护盾（769 全伤害 / 770 物理 / 771 物理反射 / 768 元素）。
        # 1090 IgnoreShield：按概率无视护盾（个人被动/Command/状态）。
        _ign = 0.0
        try:
            _ifx = _fx_role(conn, int(caster)) or {}
            _ipt = _fx_party_at(conn, caster)
            _icm = _combat_status_mods(conn, int(caster))
            _ign = max(float(_ifx.get("ignore_shield") or 0),
                       float(_ipt.get("ignore_shield") or 0),
                       float(_icm.get("ignore_shield") or 0))
        except Exception:
            _ign = 0.0
        _ign_ok = bool(_ign > 0 and _rd.random() * 100.0 < _ign)
        if float(power or 0) > 0 and not _ign_ok \
                and _shield_take(conn, target_order, magic, element):
            return 0, False, 0
        # ③⁸⁷：我方固定伤害模式——所有有威力的技能/普攻直接返回 X
        _fd_self = _fixed_damage_mode(conn).get("self")
        if _fd_self is not None and power > 0:
            return max(1, int(_fd_self)), False, 0
        # ---- 攻击方 ----
        roles = list(player_starter_roles(conn)) + list(bench_roles(conn))
        caster = int(caster)
        rid = int(roles[caster]) if 0 <= caster < len(roles) else 0
        rs = stats.get(str(rid)) or {}
        lv = max(1, A._role_lv(conn, rid))
        # ③⁸⁷（2026-10-21 用户："装备回路和觉醒明明有增加显示的属性"）：
        # 攻击力改用 **客户端同款最终属性**（role_attrs.player_attrs =
        # SetRoleFormula：基础/等级成长 + 衣装 + 潜在力 + 装备实例 + 石英
        # + 星盘星石）。以前这里只读 role_stats 裸值，导致面板 STR 5531
        # 实际按 4867 算。取不到再退回裸值。
        atk = 0.0
        _full = {}
        try:
            _uid = PD.base_uid_of(conn, rid)
            _full = RA.player_attrs(conn, rid, _uid) or {}
            atk = float(_full.get(8 if magic else 6) or 0)
        except Exception:
            atk = 0.0
        # 2026-10-29 装备改造特殊词条（会心の刃/会心強化/必殺の目）
        _tb = _eq_trait_bonus(conn, caster)
        if atk <= 0:
            atk = _grow_stat(rs, "ats", "atsr", lv) if magic \
                else _grow_stat(rs, "str", "strr", lv)
        # 公会设施 STR%/ATS%（2026-10-17，用户报"工会属性效果实战没效果"）
        atk *= _guild_atk_mult(conn, magic)
        # ③⁷⁹g 被动/Command：STR/ATS%。个人被动在 _attr_mods（passive
        # params），Command/Aura 在 _fx_party_at（str_pct / attr_pct）。
        # **同属性百分比必须相加**：旧实现先乘 Command STR、再乘个人 STR，
        # 10%+15% 变成 ×1.265 而不是 ×1.25（wa186 叠加测试实锤）。
        _fx = _fx_role(conn, caster)
        _pt = _fx_party_at(conn, caster)
        _cmods = _combat_status_mods(conn, caster)
        _nb = _named_buff_agg(conn, caster)
        _bf, _bp = _attr_mods(conn, caster)
        _akey = 8 if magic else 6
        _party_pct = float((_pt.get("attr_pct") or {}).get(_akey, 0))
        if not magic:
            # Command 的 516 走 aura["str_pct"]，不是 attr_pct[6]。
            _party_pct += float(_pt.get("str_pct") or 0)
        _party_flat = float((_pt.get("attr_flat") or {}).get(_akey, 0))
        if _bp.get(_akey) or _bf.get(_akey) or _party_pct or _party_flat:
            atk = (atk
                   * (100.0 + float(_bp.get(_akey, 0)) + _party_pct)
                   / 100.0
                   + float(_bf.get(_akey, 0)) + _party_flat)
        if atk <= 0:
            atk = 100.0
            try:
                import game_server as _GA
                _GA.log("! [战斗] role %s 无属性数据（caster=%s skill=%s），"
                        "ATK 按兜底 %.0f" % (rid, caster, skill_id, atk))
            except Exception:
                pass
        # ---- 目标 ----
        mobs = _battle_mobs(conn)
        i = int(target_order) - enemy_first_order(conn)
        mrole = int(mobs["roles"][i]) if 0 <= i < len(mobs["roles"]) else 0
        ms = stats.get(str(mrole)) or {}
        mlv = max(1, int(mobs.get("lv") or 1))
        # ★ 2026-10-20 战斗设置工具：mob_overrides 可给每只怪写死 DEF/ADF
        # （spec["defs"]/["adfs"]，与 roles 同下标）。不写就走 role_stats 公式。
        _ovk = "adfs" if magic else "defs"
        _ovarr = mobs.get(_ovk)
        if _ovarr and 0 <= i < len(_ovarr) and _ovarr[i] is not None:
            dfn = float(_ovarr[i])
        else:
            # ③⁸⁷：敌方防御也改用客户端怪物公式（_mob_attrs =
            # SetMobRole/SetMobGrow），不再用线性 base+growth。
            # 例 100286 Lv1：客户端 DEF 6 / ADF 93；线性会算成 0 / 93.6。
            dfn = 0.0
            try:
                _mob_a = RA._mob_attrs(mrole, mlv) or {}
                dfn = float(_mob_a.get(9 if magic else 7) or 0)
            except Exception:
                dfn = 0.0
            if dfn <= 0:
                dfn = _grow_stat(ms, "adf", "adfr", mlv) if magic \
                    else _grow_stat(ms, "def", "defr", mlv)
        # 公会低減系（DEF/ADF -25% proc）→ 敌方减防效果打折
        dfn *= 1.0 - _guild_debuff(conn, "adf" if magic else "def") / 100.0
        # 敌方身上的属性 buff（测试战斗给莉夏挂 M 效果/DEF 强化等）：
        # _attr_mods 读 pstatus 的 case 516-541，按目标 DEF/ADF 结算。
        try:
            _tf, _tp = _attr_mods(conn, int(target_order))
            _dk = 9 if magic else 7
            if _tf.get(_dk) or _tp.get(_dk):
                dfn = dfn * (100.0 + float(_tp.get(_dk, 0))) / 100.0 \
                    + float(_tf.get(_dk, 0))
        except Exception:
            pass
        # ③⁸⁸ 元素克制：守方 role._elementEffect + 攻方元素增伤 + 守方元素承伤
        _emult, _weak, _resist = _element_total_mult(
            conn, caster, target_order, element)
        dmg = atk * power / 100.0 * _emult * \
            _rd.uniform(1 - PLAYER_DMG_RANDOM, 1 + PLAYER_DMG_RANDOM) - dfn
        # ③⁷⁹g ダメージ+%（个人 + Command + 微笑系 + 状态）
        _sm = _smile_info(conn, caster)
        _dmg_pct = (float(_fx.get("dmg_pct") or 0)
                    + float(_pt.get("dmg_pct") or 0)
                    + float(_cmods["dmg_rate"])
                    + (float(_sm[1]) if _sm else 0.0)
                    + _skill_type_bonus(_fx, skill_id, magic)
                    + _skill_type_bonus(_pt, skill_id, magic)
                    + _skill_type_bonus(_cmods, skill_id, magic)
                    + _skill_type_bonus(_nb, skill_id, magic)
                    + float(_nb.get("dmg_pct") or 0)
                    + _lost_hp_bonus(conn, caster, _fx)
                    + _lost_hp_bonus(conn, caster, _pt))
        # P0-1：装备/套装的 TotalDamageRate（RoleAttribute 24，默认 100）
        _dmg_pct += max(0.0, float(_full.get(24, 100) or 100) - 100.0)
        if _dmg_pct:
            dmg *= 1.0 + _dmg_pct / 100.0
        dmg += (float(_cmods["dmg_point"])
                + float(_fx.get("dmg_point") or 0)
                + float(_pt.get("dmg_point") or 0))
        # 2026-10-29 改造词条「追風」：本回合比所有敌人先行动时伤害 +15%。
        if _tb.get("wind_chase"):
            try:
                _ao = _atb_order(conn)
                if _ao and int(_ao[0]) == int(caster):
                    dmg *= 1.15
                    _status_log(conn, "> [改造词条] 追風：Order %s 先手"
                                      " → 伤害 +15%%" % caster)
            except Exception:
                pass
        # 2026-10-29 改造词条「奔流」：S 技伤害 +25%。
        if _tb.get("cp_flow") and _is_scraft_skill(skill_id):
            dmg *= 1.25
            _status_log(conn, "> [改造词条] 奔流：Order %s 的 S 技伤害 +25%%"
                        % caster)
        # ③⁷⁹g クリティカル率（个人 + Command + 状态 + 1091 追加暴击）
        _crit_rate = (float(_fx.get("crit") or 0)
                      + float(_pt.get("crit") or 0)
                      + float(_cmods["crit_rate"])
                      + float(_fx.get("extra_crit") or 0)
                      + float(_pt.get("extra_crit") or 0)
                      + float(_cmods["extra_crit"])
                      + float(_nb.get("crit") or 0)
                      + float(_full.get(19, 0) or 0)
                      + float(_tb.get("crit_rate") or 0))
        # 说明文本「与ダメージが必ずクリティカル」（133591 瞬迅剣・改）
        # ③⁸⁵ Command：スプリングショット・改/シークレットコード 的
        # 「確定クリティカル」→ 队伍全体攻击必暴击。
        _tnb = _named_buff_agg(conn, int(target_order))
        _force_crit = bool(int(_fx.get("force_crit_turns") or 0) > 0
                           or _command_party_flags(conn).get("force_crit"))
        # 撃鉄：被ダメージはクリティカルダメージになる（目标侧强制暴击）
        if _tnb.get("force_crit_taken"):
            _force_crit = True
        _was_crit = bool(_force_crit
                         or (_crit_rate > 0
                             and _rd.random() * 100.0 < _crit_rate))
        if _was_crit:
            # 会心基础 ×1.5；状态 1080（月光蝶 +600%）叠加在会心伤害上
            # ⚠️ 受击侧（_tnb）的 crit_extra_taken 不能算在这里：断気的
            # 「クリティカルダメージ-300%」是**被挂者自己出手时**的暴击
            # 伤害，不是「被暴击时受到的伤害」（2026-10-23 用户指正）。
            # 它只在 _enemy_attack_damage 的**攻击者侧**结算。
            _ce = (float(_fx.get("crit_extra") or 0)
                   + float(_pt.get("crit_extra") or 0)
                   + float(_cmods["crit_extra"])
                   + float(_nb.get("crit_extra") or 0)
                   + float(_full.get(21, 0) or 0)
                   + float(_tb.get("crit_dmg") or 0))
            dmg *= _crit_multiplier(_ce)
        # 必殺の目：低血暴击增伤 / 高暴击率斩杀（每次战斗 1 次）。
        if _tb.get("crit_exec") and _was_crit and int(dmg) > 0 \
                and int(conn.state.get("battle_type") or 0) != 2:
            try:
                _hps_x = _mob_hp_ledger(conn)
                _ix = int(target_order) - enemy_first_order(conn)
                _hp_x = int(_hps_x[_ix]) if 0 <= _ix < len(_hps_x) else 0
                _mx_x = int((_enemy_base_attrs(conn, target_order)
                             or {}).get(2) or 0)
                if _mx_x <= 0:
                    _mx_x = _hp_x
                if _hp_x > 0 and _mx_x > 0:
                    _ratio = float(_hp_x) / float(_mx_x)
                    if _ratio < 0.30:
                        dmg *= 1.4
                        _status_log(
                            conn, "> [改造词条] 必殺の目：Order %s HP %.0f%%"
                                  " → 暴击伤害 +40%%"
                                  % (target_order, _ratio * 100))
                    if _crit_rate >= 50.0 and _ratio < 0.12 \
                            and not conn.state.get("eq_exec_used"):
                        dmg = max(float(dmg), float(_hp_x))
                        conn.state["eq_exec_used"] = True
                        _status_log(
                            conn, "> [改造词条] 必殺の目：Order %s HP %.0f%%"
                                  " → 斩杀" % (target_order, _ratio * 100))
            except Exception:
                pass
        # 受击侧 FinalAtkReduce（706-709，被动/Command/状态）
        _tmods = _combat_status_mods(conn, int(target_order))
        _tflat, _tpct = _attr_mods(conn, int(target_order))
        _rr = (float(_tmods["receive_rate"])
               + float(_tpct.get(26, 0)))
        _rp = (float(_tmods["receive_point"])
               + float(_tflat.get(27, 0)))
        if not _is_enemy(conn, int(target_order)):
            _tpt = _fx_party_at(conn, target_order)
            _rr += float((_tpt.get("attr_pct") or {}).get(26, 0))
            _rp += float((_tpt.get("attr_flat") or {}).get(27, 0))
        # 狂気：「攻撃クラフトの被ダメージ減少効果 N% 分を無視」
        # ③⁸⁵ ブラックハロウィン：アーツ时无视目标减伤 150%。
        _st_ign = _skill_type_of(skill_id)
        _ign = 0.0
        if _st_ign == 2:
            _ign = float(_nb.get("dmg_reduce_ignore") or 0)
        elif _st_ign == 3:
            _ign = float(_nb.get("dmg_reduce_ignore_arts") or 0)
        if _ign:
            _rr *= max(0.0, 100.0 - _ign) / 100.0
        if _rr or _rp:
            dmg = dmg * max(0.0, 100.0 - _rr) / 100.0 - _rp
        _es = 1 if (_weak and dmg > 0) else (-1 if _resist else 0)
        return max(1, int(round(dmg))), _was_crit, _es
    except Exception:
        try:
            import game_server as _GD
            _GD.log("! [战斗] 伤害计算异常（caster=%s skill=%s tgt=%s），兜底 1"
                    % (caster, skill_id, target_order))
        except Exception:
            pass
        return 1, False, 0

# ---- CP（战技点数）账本 ----
#   RoleUpdate.cp 和 hp 一样是"设置最终值"（SetToRoleData 直接赋值），
#   所以服务器自己记一份账，每次动作把新值发下去。
#   2026-10-27 用户第 3 条：取消"每场战斗开局 100CP"的测试设定，还原原版：
#   dgn_section_info 的 _defalutCP=25 起步（全 799 行都是 25）；上限 =
#   system_define id3=200。CP_INIT 同时作为 _cp_get 的兜底值。
CP_INIT = 25
CP_MAX = 200
CP_GAIN_ATTACK = 10     # 出手 +10（玩家和怪都算）
CP_GAIN_HURT = 5        # 挨打 +5
# 敌人打玩家的伤害（现在是**真扣血**；之前只飘字不改血）
# 2026-10-11：默认值只剩"拿不到血量账本"时的兜底；正常按目标最大血的
# PLAYER_HURT_PERCENT 算（固定 7 点在大血条上看不见，用户实机报"血条还是满的"）。
PLAYER_HURT_DAMAGE = 7
PLAYER_HURT_PERCENT = 0.04
# 玩家血量下限：2026-10-17 败北流程实装后**允许被打到 0**（原来钳在 1
# 是为了绕开未实现的 GameLoseState，用户报"为什么卡在1血不死"）。
PLAYER_MIN_HP = 0


def _battle_player_rids(conn):
    """本场 Order -> role id（先发+替补；battle_order_roles 由 start_battle 写）。"""
    roles = list(conn.state.get("battle_order_roles") or [])
    if roles:
        return roles
    try:
        return list(player_starter_roles(conn)) + list(bench_roles(conn))
    except Exception:
        return []


def _battle_cp_keys(conn):
    """与 `_battle_player_rids` 对齐的 CP 继承键。

    2026-11-01 实机（用户：媞妲的 CP 总是不被继承）：探索地里自己的
    媞妲（Order2，实例 `role-local-1605#684`）和助っ人媞妲（Order7）
    **role id 相同**。旧账本按 role id 记账，Order7 的助っ人最后写入，
    把自己的媞妲 CP 40 覆盖成助っ人的 25 → 下一场两人都被恢复成 25。
    现在改用**实例 uid**；助っ人单独加 `helper:` 前缀（助っ人不是
    玩家编成里的实例，`base_uid_of` 会回退到本体 uid，和本体同角色
    时仍会撞车）。
    """
    roles = _battle_player_rids(conn)
    keys = []
    helper_pos = -1
    try:
        import player_data as _PD
        rid_h = int(conn.state.get("helper_rid") or 0)
        if rid_h and conn.state.get("dungeon_instance") is not None:
            _dt = conn.state.get("dungeon_team_order") or {}
            _own_st = [int(r) for r in (
                (_dt.get("starters") if _dt.get("starters") else None)
                or _PD.deploy_ids(conn))]
            if len(_own_st) < 4:
                helper_pos = len(_own_st)
            else:
                _own_sub = [int(r) for r in (
                    (_dt.get("subs") if _dt.get("subs") is not None else None)
                    or (conn.state.get("team_sub") or []))]
                helper_pos = len(player_starter_roles(conn)) + len(_own_sub)
    except Exception:
        helper_pos = -1
    for _i, _rid in enumerate(roles):
        try:
            _rid = int(_rid)
        except (TypeError, ValueError):
            keys.append("order:%d" % _i)
            continue
        if _i == helper_pos:
            keys.append("helper:%d" % _rid)
            continue
        try:
            import player_data as _PD2
            _uid = _PD2.base_uid_of(conn, _rid) or ""
        except Exception:
            _uid = ""
        keys.append(_uid or ("rid:%d" % _rid))
    return keys


def remember_dungeon_cp(conn):
    """战斗结束：把当前 CP 按**实例 uid** 记进 dungeon_cp（供同副本下一场恢复）。

    只在探索地/副本内（dungeon_instance 存在）记账；城镇战斗不保留。
    """
    if not conn.state.get("dungeon_instance"):
        return
    try:
        n = int(enemy_first_order(conn))
    except Exception:
        return
    roles = _battle_player_rids(conn)
    keys = _battle_cp_keys(conn)
    book = {}
    for order in range(min(n, len(roles), len(keys))):
        book[str(keys[order])] = _cp_get(conn, order)
    if book:
        conn.state["dungeon_cp"] = book


def _restore_dungeon_cp(conn):
    """战斗开始：把 dungeon_cp 按**实例 uid** 恢复到本场 Order 账本。

    旧存档的书是 role id 键（"1605"）：本体/非助っ人单位仍按旧键兜底
    读一次，助っ人不再用旧键（否则又会把自己的同角色 CP 覆盖掉）。
    """
    if not conn.state.get("dungeon_instance"):
        return
    book = conn.state.get("dungeon_cp") or {}
    if not book:
        return
    try:
        n = int(enemy_first_order(conn))
    except Exception:
        return
    roles = _battle_player_rids(conn)
    keys = _battle_cp_keys(conn)
    cp = conn.state.setdefault("cp", {})
    for order in range(min(n, len(roles), len(keys))):
        k = str(keys[order])
        val = book.get(k)
        if val is None and not k.startswith("helper:"):
            try:
                val = book.get(str(int(roles[order])))
            except (TypeError, ValueError):
                val = None
        if val is None:
            continue
        try:
            cp[order] = max(0, min(CP_MAX, int(val)))
        except (TypeError, ValueError):
            continue


def _cp_get(conn, order):
    cp = conn.state.setdefault("cp", {})
    return int(cp.get(order, CP_INIT))


def _cp_add(conn, order, gain, show=None):
    """CP 账本增减。

    `show`（wa215，2026-10-23 用户第 1 条「任何形式的获取 CP 都要跳字」）：
      * None   —— 默认：**正增长**进飘字队列（战技/S技/アーツ消耗是负数，
                  默认不飘；用户只要求被动/指挥的扣减也飘）；
      * "loss" —— 负数也进队列（被动/Command 扣减，客户端 LostCP 深绿色）；
      * False  —— 不进队列（该变化已经由攻击包的 diffs_cp 或别的演出飘了，
                  避免同一个数字飘两次）。
    队列在动作收尾的 225 tick / 211 StartTurn 里统一演出（skill 100000，
    不推进时间轴），见 _cp_float_pop / _cp_float_info。
    """
    cp = conn.state.setdefault("cp", {})
    _old = int(cp.get(order, CP_INIT))
    # ③⁸⁵ Command「CP獲得無効」（スプリングショット・改/シークレットコード）：
    # 正增长全部无效；扣减照常。
    if int(gain) > 0:
        try:
            if _named_buff_agg(conn, int(order)).get("cp_gain_block"):
                return _old
        except Exception:
            pass
    # 2026-10-29 改造词条「錬気」：玩家 CP 获得量 +20%/条；「昂揚」：
    # CP 跨过 100 时 AT+10（记入本手 at_shift）。
    _eq_cp_tb = {}
    _gain = int(gain)
    try:
        if _gain > 0 and int(order) < enemy_first_order(conn):
            _eq_cp_tb = _eq_trait_bonus(conn, int(order))
            if _eq_cp_tb.get("cp_gain"):
                _gain = int(round(_gain * (
                    100.0 + float(_eq_cp_tb["cp_gain"])) / 100.0))
    except Exception:
        _eq_cp_tb = {}
    # 2026-10-22：战技/S技会扣 CP，低 CP 时不能扣成负数。
    cp[order] = max(0, min(CP_MAX, _old + int(_gain)))
    try:
        if (_eq_cp_tb.get("cp_surge") and _old < 100 <= int(cp[order])):
            conn.state["eq_at_extra"] = int(
                conn.state.get("eq_at_extra") or 0) + 10
            _status_log(conn, "> [改造词条] 昂揚：Order %s CP 达到 %s → "
                              "AT+10" % (order, cp[order]))
    except Exception:
        pass
    if cp[order] != _old:
        _delta = int(cp[order]) - _old
        try:
            BLOG.system(conn, "%s（Order%d）CP %d → %d（%+d）"
                        % (_battle_name(conn, order), int(order),
                           _old, int(cp[order]), _delta))
        except Exception:
            pass
        # 飘字队列：战斗内、正增长（或显式 loss）才记；False=已由别处飘。
        try:
            if (conn.state.get("in_battle") and show is not False
                    and (_delta > 0 or show == "loss")):
                _q = conn.state.setdefault("cp_float_q", [])
                _q.append([int(order), int(_delta)])
                if len(_q) > 64:
                    del _q[:-64]
        except Exception:
            pass
    return cp[order]


def _cp_float_pop(conn):
    """弹出待飘字的 CP 变化 → List[BattleAttackInfo]（skill 100000）。

    客户端没有独立的 CP 飘字通道：浮字来自 AttackPerformCmd 的
    AttackeeInfo.show_cp_diff / diff_cp。这些 info 放进 225 的
    battleTickInfo（第二个字符串槽）或 211 StartTurn 的 battleAttackInfo，
    客户端就会演出数字（is_main_skill=false → 不推进时间轴）。
    """
    try:
        q = conn.state.pop("cp_float_q", None) or []
    except Exception:
        return []
    infos = []
    for pair in q:
        try:
            order, delta = int(pair[0]), int(pair[1])
        except (TypeError, ValueError, IndexError):
            continue
        if not delta:
            continue
        try:
            pos = _order_battle_pos(conn, order)
        except Exception:
            pos = (8, 8)
        try:
            infos.append(attack_info(
                order, 100000, [order], pos, 0, kill=False,
                role_update={order: {"cp": _cp_get(conn, order)}},
                diffs_cp={order: delta}, main_skill=False,
                challenge_total=_raid_score(conn)))
        except Exception:
            continue
        if len(infos) >= 32:
            break
    return infos


def _regen_float_pop(conn):
    """弹出持续回复（アースグロウ）的 HP 回复飘字 → List[BattleAttackInfo]。

    2026-10-25 用户第 2 条：アースグロウ"没有每回合回血"。服务器血量账本
    和 224 都已经更新，但客户端队伍血条只在攻击包的 UIBattleInfo.Refresh
    时按 RoleData 重新动画，纯 224 要等下一手才看得到。与 `_cp_float_pop`
    相同：放进动作收尾的 225 battleTickInfo（第二个字符串槽），
    skill 100000（formulaType=1 → 回复样式）+ 正值 diff_hp，
    客户端立刻飘绿字并刷新血条。
    """
    try:
        q = conn.state.pop("regen_float_q", None) or []
    except Exception:
        return []
    infos = []
    rh = conn.state.get("role_hp") or []
    efo = enemy_first_order(conn)
    for pair in q:
        try:
            order, delta = int(pair[0]), int(pair[1])
        except (TypeError, ValueError, IndexError):
            continue
        if delta <= 0:
            continue
        # 世界BOSS 自身回复也走这里：HP 从 mob_hp 账本取（role_hp 的敌方行
        # 只在开场 115 时同步过，战斗中的扣血不写回）。
        if order >= efo:
            _hps = _mob_hp_ledger(conn)
            _idx = order - efo
            hp_val = int(_hps[_idx]) if 0 <= _idx < len(_hps) else 0
        else:
            hp_val = int(rh[order]) if 0 <= order < len(rh) else 0
        try:
            pos = _order_battle_pos(conn, order)
        except Exception:
            pos = (8, 8)
        try:
            infos.append(attack_info(
                order, 100000, [order], pos, 0, kill=False,
                role_update={order: {"hp": hp_val}},
                diffs={order: int(delta)}, main_skill=False,
                challenge_total=_raid_score(conn)))
        except Exception:
            continue
        if len(infos) >= 32:
            break
    return infos


def _queue_hurt_at_up(conn, order, at):
    """「ダメージを受ける度にAT+N」的 AT UP 演出（2026-10-24）。

    8057 = case 263 LoseDelay：`_fx=6`（atbonus 小光效）、
    `_fxOnFloatingText=60` → 客户端飘 **AT UP**（与微笑系 AT+15 同款，
    见 on_player_attack 的微笑段）。状态随本手攻击包的
    attackees_info.status 在动画结束瞬间演出；pstatus 记 left=1，
    本手结束后由 _clear_pending_at_up 立即 514 清掉，避免光效一直挂在
    被伤害者身上。
    """
    try:
        order = int(order)
        at = int(at)
        if at <= 0:
            return
        uid = _unit_uid(conn, order)
        if not uid:
            return
        _status_append(conn, uid, 8057, [at, 0, 0, 0, 0, 0])
        conn.state.setdefault("pending_at_up_fx", []).append([order, at])
        seq = conn.state.setdefault("pstatus", {}).setdefault(
            str(order), [])
        seq[:] = [it for it in seq if int(it.get("id") or 0) != 8057]
        seq.append({"id": 8057, "case": 263, "left": 1})
        conn.state.setdefault("pending_at_up_clear", []).append(order)
    except Exception:
        pass


def _merge_pending_at_up(conn, status_map, target_orders):
    """把本手待演的 8057 AT UP 并进 attackees_info.status。

    只有被伤害者本身是本手目标时才带（攻击包的 status 只对目标生效）。
    """
    try:
        pending = conn.state.pop("pending_at_up_fx", None)
    except Exception:
        pending = None
    if not pending:
        return status_map
    try:
        tset = set(int(o) for o in (target_orders or []))
    except (TypeError, ValueError):
        tset = set()
    sm = dict(status_map or {})
    for pair in pending:
        try:
            o, at = int(pair[0]), int(pair[1])
        except (TypeError, ValueError, IndexError):
            continue
        if o not in tset or at <= 0:
            continue
        sm.setdefault(o, []).append(
            _status_data(8057, [at, 0, 0, 0, 0, 0]))
    return sm or status_map


def _clear_pending_at_up(conn):
    """本手攻击包已发出 → 结束 8057 的账（514 + 下次攻击包 Remove）。

    与微笑 AT+15 的处理一致：8057 只是演出触发，没有图标（iconId=0），
    本手结束就从状态池摘掉；下次攻击包的 extra_status Remove 再把光效清掉。
    """
    try:
        orders = conn.state.pop("pending_at_up_clear", None)
    except Exception:
        return
    if not orders:
        return
    pstat = conn.state.get("pstatus") or {}
    for o in sorted(set(int(x) for x in orders)):
        seq = pstat.get(str(o))
        if not seq:
            continue
        keep = [it for it in seq if int(it.get("id") or 0) != 8057]
        if len(keep) == len(seq):
            continue
        if keep:
            pstat[str(o)] = keep
        else:
            pstat.pop(str(o), None)
        uid = _unit_uid(conn, o)
        if uid:
            try:
                _status_remove(conn, uid, 8057)
            except Exception:
                pass
        try:
            conn.state.setdefault("pending_status_remove", []).append(
                (o, 8057, [0, 0, 0, 0, 0, 0]))
        except Exception:
            pass


def _cp_float_clear(conn, orders):
    """清掉这些 Order 的待飘 CP——它们的 CP 变化已随攻击包 diffs_cp 演出。"""
    if not orders:
        return
    try:
        _drop = set(int(o) for o in orders)
    except (TypeError, ValueError):
        return
    q = conn.state.get("cp_float_q")
    if not q:
        return
    conn.state["cp_float_q"] = [p for p in q
                                if int(p[0]) not in _drop]


def gm_full_cp(conn, gain=100):
    """GM：全队场上单位 CP +gain（账本 + 224 AttrUpdate 直推显示）。

    HandleAttrUpdate：intargs=[order, RoleAttribute, value] → SetAttibute。
    RoleAttribute.Cp=5（反编译实证）。CP 上限 CP_MAX=200。返回改动人数。"""
    n = 0
    for order in range(len(player_starter_roles(conn))):
        val = _cp_add(conn, order, int(gain))
        conn.push(R.C_BATTLE, uint32=[[224]],
                  sint32=[[int(order), 5, val]], strings=[[]])
        n += 1
    return n


def gm_fixed_damage(conn, amount, magic=False, target="enemy"):
    """GM：造成 X 点固定物理/魔法伤害（③⁸⁶，2026-10-21 用户要求）。

    target="enemy"：对当前第 1 只存活敌人直接扣 X 点（不经过攻防公式），
                    可用来测血条/伤害飘字/击杀流程。技能用 100000
                    （battle_at，客户端常量，必预载）——只播相机轨，
                    不会因为怪物模型没有对应 Bsc 卡死。
    target="self" ：对当前第 1 个存活我方扣 X 点，**仍走**
                    _apply_player_damage → 魔法攻撃無効(772)/戦闘不能回避
                    (1058) 等被动照常结算；伤害数字为实际扣除值。
                    攻击动作借用敌方第一只的普攻（物理）/アーツ（魔法）。
    两种目标都 advance=False：不消耗回合、不推进 ATB、不 tick BUFF。
    返回 (ok, 说明)。
    """
    if not conn.state.get("in_battle"):
        return False, "当前不在战斗中"
    try:
        amount = max(1, int(amount))
    except (TypeError, ValueError):
        amount = 1000
    mobs = _battle_mobs(conn)
    efo = enemy_first_order(conn)
    tgt = str(target or "enemy").lower()
    if tgt in ("self", "player", "ally", "party", "我方", "自分"):
        rh = conn.state.get("role_hp") or []
        po = next((o for o in range(min(efo, len(rh)))
                   if int(rh[o]) > 0), None)
        if po is None:
            return False, "我方没有存活单位"
        d, procd = _apply_player_damage(conn, po, amount, magic=magic,
                                        reacquire=True)
        rh = conn.state.get("role_hp") or rh
        role_upd = {int(po): {"hp": int(rh[po])}}
        # ③⁸⁷：血条直更（224 AttrUpdate Hp=1）——攻击包的 role_update
        # 在非正常回合里客户端可能不落地（用户实机："伤害没反应"）；224
        # 是客户端 SetAttibute 的直接通道，先保证血条一定扣。
        _push_attr(conn, int(po), 1, int(rh[po]))
        _after_player_damage(conn)
        hps = _mob_hp_ledger(conn)
        eidx = next((i for i in range(len(hps)) if int(hps[i]) > 0), None)
        if eidx is None:
            return False, "没有存活敌人可以演出攻击"
        caster = efo + eidx
        skill = 100000
        try:
            _role = int((mobs.get("roles") or [])[eidx])
            if magic:
                _arts = (mob_skill_info(_role).get("arts") or [])
                if _arts:
                    skill = int(_arts[0])
            else:
                _atks = mobs.get("atk_list") or [mobs.get("atk")
                                                 or MOB_ATK_SKILL]
                skill = int(_atks[eidx % len(_atks)] or MOB_ATK_SKILL)
        except Exception:
            skill = 100000
        push_action(conn, caster, [int(po)], skill,
                    move_to=_order_pos(conn, caster),
                    target_point=_order_pos(conn, po),
                    damage=int(d), kill=False, role_update=role_upd,
                    advance=False, main_skill=True, status_tick=False,
                    tarry=0)
        note = "（魔法攻撃無効）" if (magic and d == 0) else (
            "（戦闘不能回避）" if procd else "")
        return True, ("对我方 Order %s 造成 %d 点%s伤害%s（HP→%s）"
                      % (po, d, "魔法" if magic else "物理", note,
                         rh[po]))

    # 敌方目标
    hps = _mob_hp_ledger(conn)
    if not hps:
        return False, "敌方血量账本为空"
    idx = next((i for i in range(len(hps)) if int(hps[i]) > 0), None)
    if idx is None:
        return False, "没有存活敌人"
    t = efo + idx
    before = int(hps[idx])
    after = max(0, before - amount)
    hps[idx] = after
    if after <= 0:
        _apply_death(conn, [t])
        _park_dead_in_atb(conn, [t])
    killing = all(int(h) <= 0 for h in hps)
    if killing and not conn.state.get("battle_lost"):
        push_end_battle(conn, win=True)
    # レイド挑战：固定伤害也算累计分（实际扣血，超伤不计）
    if conn.state.get("battle_type") == 2 and before > 0:
        actual = min(amount, before)
        conn.state["challenge_dmg"] = (
            int(conn.state.get("challenge_dmg") or 0) + actual)
        try:
            _score = _raid_score(conn)
            if _score is None:
                _score = int(conn.state["challenge_dmg"])
            conn.push(R.C_BATTLE, uint32=[[C2_TOTAL_DAMAGE], []],
                      sint32=[[int(_score)]], strings=[[]])
        except Exception:
            pass
    rh = conn.state.get("role_hp") or []
    caster = next((o for o in range(efo)
                   if o < len(rh) and int(rh[o]) > 0), 0)
    # ③⁸⁷：血条直更（224 Hp=1），见上面我方分支的同一注释。
    _push_attr(conn, int(t), 1, after)
    # 出手技能用该角色的 _commonAtk（客户端按每个角色自己的 CommonAtk 预载，
    # 8012 未必属于当前角色）——用 100000(battle_at) 时客户端不落地
    # roles_data_update（用户实机：伤害没反应）。
    _skill = PLAYER_ATK_SKILL
    try:
        _starters = player_starter_roles(conn)
        if 0 <= caster < len(_starters):
            _skill = int((role_battle_info().get(
                str(int(_starters[caster]))) or {}).get("atk")
                or PLAYER_ATK_SKILL)
    except Exception:
        _skill = PLAYER_ATK_SKILL
    push_action(conn, caster, [t], _skill,
                move_to=_order_pos(conn, caster),
                target_point=_order_pos(conn, t),
                damage=0, kill=False,
                role_update={int(t): {"hp": after}},
                diffs={int(t): -amount},
                advance=False, main_skill=True, status_tick=False,
                tarry=0)
    return True, ("对敌方 Order %s 造成 %d 点%s伤害（HP %s→%s%s）"
                  % (t, amount, "魔法" if magic else "物理", before, after,
                     "，击倒" if after <= 0 else ""))


# 战斗角色状态旗标（BattleRpcClientCmd.RoleStatusFlag=213，反编译实证）：
#   intargs[0]=order；strings[0]=Dictionary<RoleStatusFlag,int> JSON
#   → roleData.StatusFlag（BattleUnit.IsInvisible / Unactionable 等的**唯一**
#   客户端来源——光推状态 id 不够！2026-10-17 实机：月光蝶 11163/case1049 已
#   挂但客户端 IsInvisible 恒 false=不隐身/不变渲染层）。
# RoleStatusFlag 枚举（C#）：1 BanArts…5 Unactionable…11 Invisible。
#
# ⚠️⚠️ 2026-10-16 晚实机根因（PlayerBattleClientCmdRT.build 反编译+L 客户端日志
#   实证）：**S_BATTLE 的每个包都必须带 sint32 桶[0]**！build 固定读
#   p1=uint32[0] / p2=sint32[0]（=分发器的 intargs！）/ p3=strings[0] ——
#   **uint32[1] 客户端根本不读**。此前 213/224 把 order 塞在 uint32[1] 且没给
#   sint32 桶 → 客户端解析时 pop_sint32_array 直接 ArgumentOutOfRangeException
#   → 整个包被丢弃（客户端日志 22:11:47/22:12:44/22:19:13 三次=三次月光蝶施放，
#   旗标从未送达 → 这就是"隐身没生效"的最后一段断链）。同场 224（全队+CP）同样受影响。
#   → 正确形状：uint32=[[cmd]], sint32=[[intargs…]], strings=[[…]]（对照
#   C2_SPELL=sint32[[caster]] / C2_ATTACK=sint32[[]] 等已实机验证的包形）。
ROLE_FLAG_CASE = {
    1024: 2,    # BanCrafts
    1025: 1,    # BanArts
    1026: 3,    # BanItem
    1040: 5,    # Unactionable（気絶）
    1041: 5,    # Unactionable（石化）
    1042: 9,    # Chaos
    1045: 5,    # Unactionable（睡眠）
    1048: 5,    # Unactionable（凍結）
    1049: 11,   # Invisible
    1088: 12,   # SingleTaunt
    1089: 13,   # AreaTaunt
}
_ROLE_FLAG_KEYS = [str(i) for i in range(1, 14)]


def _role_flag_dict(conn, order):
    """按 pstatus 账本算该 order 的旗标全字典（缺键会让客户端字典索引抛异常，
    所以 13 个键全给）。"""
    d = {k: 0 for k in _ROLE_FLAG_KEYS}
    for it in (conn.state.get("pstatus") or {}).get(str(int(order))) or []:
        if it.get("icon_only"):
            continue          # 纯图标载体（土曜 jail=case1024）不算真封技
        f = ROLE_FLAG_CASE.get(int(it.get("case") or 0))
        if f:
            d[str(f)] += 1
    return d


def _sync_role_flags(conn, order):
    """有变化才推 213（RoleStatusFlag 字典）。"""
    d = _role_flag_dict(conn, order)
    sent = conn.state.setdefault("role_flags", {})
    if sent.get(str(int(order))) == d:
        return
    sent[str(int(order))] = d
    import json as _j
    # ⚠️ order 走 sint32[0]（=intargs）；见 ROLE_FLAG_CASE 上方 2026-10-16 根因注。
    conn.push(R.C_BATTLE, uint32=[[213]], sint32=[[int(order)]],
              strings=[[_j.dumps(d, ensure_ascii=False)]])
    _status_log(conn, "> [状态] Order %s 旗标更新：%s" % (order, d))


# ---- EP（アーツ点数）账本（2026-10-13 晚⑥）----
#   反编译实锤：客户端**没有任何本地扣 EP 的代码**（Ep 的全部写点 =
#   SetRoleFormula 的 `Ep = MaxEp` 回满 + RoleUpdate.SetToRoleData 绝对值）
#   ——原版 EP 账本的主人就是服务器：每次施法在 role_update 里下发绝对值。
#   上限 MaxEp = 设计 role._ep（role_ep.json）+ Σ 回路槽 EP（客户端
#   SetRoleFormula：MaxEp += Σ OrbmentUtil.GetSlotEp(row.Orbment,i,ranks[i])；
#   GetSlotEp(rank) = rank≥1 时 unlockEp + Σ升级ep[1..rank-1]，数据在
#   orbment_defaults.json）。アーツ消耗 = skill._cost_battle（ComputeCost：
#   ×EpCostRate[element]/100，默认全属性 100；skill_cost.json）。
#   账本按场重置（客户端每场从 RoleData.Ep=MaxEp 重建战斗单位）。
_ROLE_EP = None
_SKILL_COST = None


def _ep_data():
    """(role_id -> base_ep, {skill_id: meta})（servers/*.json，_build_ep_data.py 产）。"""
    global _ROLE_EP, _SKILL_COST
    if _ROLE_EP is None or _SKILL_COST is None:
        import json as _j
        import os as _o
        here = _o.path.dirname(_o.path.abspath(__file__))
        try:
            _ROLE_EP = _j.load(open(_o.path.join(here, "role_ep.json"), encoding="utf-8"))
        except (OSError, ValueError):
            _ROLE_EP = {}
        try:
            _SKILL_COST = _j.load(open(_o.path.join(here, "skill_cost.json"), encoding="utf-8"))
        except (OSError, ValueError):
            _SKILL_COST = {}
    return _ROLE_EP, _SKILL_COST


def order_role(conn, order):
    """Order → role id（先发 + 替补的顺序，同 BattleRoles 下标）。

    wa216：读 `battle_order_roles`（换人时对调过的动态映射），不再用
    静态 deploy/team_sub —— 否则后备上场后，Order 还是旧角色的身份。
    """
    try:
        roles = battle_order_roles(conn)
        if 0 <= int(order) < len(roles):
            return int(roles[int(order)])
    except Exception:
        pass
    return None


def _max_ep(conn, order):
    """该 Order 的 EP 上限（客户端 RoleData 同款最终值）。0 = 拿不到。

    以前只算「设计 base + 回路槽 EP」，漏掉衣装/潜在力/装备的 EP 加成
    （莉夏 299 vs 客户端 357）。player_attrs 复刻了 RoleData.ConstructRole，
    直接取 RoleAttribute.MaxEp(4) 才和客户端面板一致。
    """
    rid = order_role(conn, order)
    if rid is None:
        return 0
    # 2026-10-25 用户第 4 条：计算器测试阵容 EP 固定 9999（含上限）。
    try:
        _tl = conn.state.get("test_lineup") or {}
        if _tl.get("active") and \
                str(int(rid)) in (_tl.get("members") or {}):
            return 9999
    except Exception:
        pass
    try:
        import player_data as PD
        a = RA.player_attrs(conn, int(rid), PD.base_uid_of(conn, int(rid))) or {}
        v = int(a.get(4) or 0)
        if v > 0:
            # 公会设施 EP 加成不在 RoleData.ConstructRole 里，是战斗开场追加。
            # 514/515（MaxEp 被动/Command）走 _attr_mods / _fx_party。
            _flat, _pct = _attr_mods(conn, int(order))
            _pt = _fx_party_at(conn, order) \
                if not _is_enemy(conn, int(order)) else {}
            v = int(round(v * (100.0 + float(_pct.get(4, 0))
                               + float((_pt.get("attr_pct") or {}).get(4, 0)))
                          / 100.0
                          + float(_flat.get(4, 0))
                          + float((_pt.get("attr_flat") or {}).get(4, 0))))
            return v + int(_gb(conn, "ep_flat"))
    except Exception:
        pass
    base_ep, _ = _ep_data()
    base = int(base_ep.get(str(rid)) or 0)
    try:
        import player_data as PD
        oid = PD.orbment_id_of(rid)
        row = PD.orbment_row(oid)
        ranks = PD.orbment_slot_ranks(rid, conn)
        for slot in range(1, 7):
            r = int(ranks.get(slot) or 0)
            if r <= 0:
                continue
            base += int((row.get("unlock_eps") or {}).get(str(slot)) or 0)
            up = (row.get("upgrade_eps") or {}).get(str(slot)) or []
            for k in range(min(r - 1, len(up))):
                base += int(up[k] or 0)
    except Exception:
        pass
    # 公会设施 EP 固定加成（IncreaseEpMax，如「EP+25」）
    base += int(_gb(conn, "ep_flat"))
    return base


def _ep_get(conn, order):
    """当前 EP；账本没有该 Order 时按 MaxEp 种下（= 客户端新战斗的初始值）。"""
    ep = conn.state.setdefault("role_ep", {})
    if order not in ep:
        ep[order] = _max_ep(conn, order)
    return int(ep[order] or 0)


def _ep_set(conn, order, value):
    conn.state.setdefault("role_ep", {})[order] = int(value)
    return int(value)


def _cp_skill_cost(skill_id):
    """技能消耗的 CP 基数（skill_cost.json：expend==1 = CP；2 = EP）。

    注意：这里返回的是设计值/百分比（见 cost_type），**不是**实际扣多少；
    实际扣费请用 _cp_skill_charge（S技 cost_type=1/100 = 当前 CP 全消耗）。
    """
    try:
        _, sc = _ep_data()
        meta = sc.get(str(int(skill_id))) or {}
        if int(meta.get("expend") or 0) != 1:
            return 0
        return max(0, int(meta.get("cost") or 0))
    except Exception:
        return 0


def _is_scraft_skill(skill_id):
    """是否 S技（EnSubType.SCraft=1）。

    ⚠️ 2026-10-22 用户裁定（全局知识）：**S技也属于战技**——微笑 +AT/CP、
    護るべき絆的連撃等「通常攻撃/攻撃クラフト/アーツ」条件对 S技同样成立，
    不要再把 S技排除在战技判定之外。
    本函数现在只用于**敌方 AI 普通战技随机池**的区分：S技走 scrafts /
    抢S 专用通道，不混进普通战技随机池。
    """
    try:
        _, sc = _ep_data()
        return int((sc.get(str(int(skill_id))) or {}).get("sub_type")
                   or 0) == 1
    except Exception:
        return False


def _cp_skill_charge(conn, order, skill_id):
    """本手实际消耗的 CP。

    EnCostType（客户端 SkillInfo.CostType）：
      0 Value            = 固定值（普通战技）
      1 NowValuePercent  = 当前 CP × cost%（S技 1322162 = 100% → 清空）
      2 MaxValuePercent  = MaxCP × cost%
    """
    try:
        _, sc = _ep_data()
        meta = sc.get(str(int(skill_id))) or {}
        if int(meta.get("expend") or 0) != 1:
            return 0
        cost = max(0, int(meta.get("cost") or 0))
        if cost <= 0:
            return 0
        # 客户端 SkillInfo.ComputeCost：非 S技 = floor(cost × CpCostRate/100
        # + CpCostPoint)。CpCostRate/Point 由状态 694-697（RoleAttribute
        # 48/49）提供，个人被动走 _attr_mods，Command/Aura 走 _fx_party。
        if not _is_scraft_skill(skill_id):
            _flat, _pct = _attr_mods(conn, int(order))
            _pt = _fx_party_at(conn, order) \
                if not _is_enemy(conn, int(order)) else {}
            _rate_add = (float(_pct.get(48, 0))
                         + float((_pt.get("attr_pct") or {}).get(48, 0)))
            _point_add = (float(_flat.get(49, 0))
                          + float((_pt.get("attr_flat") or {}).get(49, 0)))
            # ③⁸⁵「CP消費減少/CP消費0」解除：负向补正全部无效，
            # 正向（如 煽動/執念/薄氷 的 CP消費+N）保留。
            try:
                if _named_buff_agg(conn, int(order)).get("cp_reduce_block"):
                    _rate_add = max(0.0, _rate_add)
                    _point_add = max(0.0, _point_add)
            except Exception:
                pass
            rate = 100.0 + _rate_add
            point = _point_add
            cost = max(0, int(cost * rate / 100.0 + point))
        ct = int(meta.get("cost_type") or 0)
        cur = max(0, int(_cp_get(conn, order)))
        if ct == 1:
            _out = min(cur, max(0, int(cur * cost / 100.0)))
        elif ct == 2:
            _out = min(cur, max(0, int(CP_MAX * cost / 100.0)))
        else:
            _out = min(cur, cost)
        # 2026-10-29 改造词条「節約」：玩家 CP 消耗 -10%/条。
        if _out > 0 and not _is_enemy(conn, int(order)):
            try:
                _save = float(_eq_trait_bonus(
                    conn, int(order)).get("cp_save") or 0)
                if _save:
                    _out = max(1, int(round(_out * (
                        100.0 - _save) / 100.0)))
            except Exception:
                pass
        return _out
    except Exception:
        return 0


def _hp_skill_charge(conn, order, skill_id):
    """本手实际消耗的 HP（EnExpend.HP=3）。

    cost_type 同 CP：0 Value / 1 当前 HP% / 2 最大 HP%。
    wa182 数值审计发现 10 个技能是 HP 消耗（expend=3），此前完全没扣。
    """
    try:
        _, sc = _ep_data()
        meta = sc.get(str(int(skill_id))) or {}
        if int(meta.get("expend") or 0) != 3:
            return 0
        cost = max(0, int(meta.get("cost") or 0))
        if cost <= 0:
            return 0
        ct = int(meta.get("cost_type") or 0)
        order = int(order)
        rh = conn.state.get("role_hp") or []
        rmx = conn.state.get("role_hp_max") or []
        cur = int(rh[order]) if 0 <= order < len(rh) else 0
        mx = int(rmx[order]) if 0 <= order < len(rmx) else cur
        if ct == 1:
            return max(0, int(cur * cost / 100.0))
        if ct == 2:
            return max(0, int(mx * cost / 100.0))
        return cost
    except Exception:
        return 0


def _ep_pay(conn, order, skill_id, role_upd):
    """アーツ（103）施法扣 EP，绝对值写进这一手的 role_update。"""
    _, sc = _ep_data()
    meta = sc.get(str(int(skill_id))) or {}
    if int(meta.get("expend") or 0) != 2:
        return 0                       # 非 EP 系技能（CP/HP/无消耗）不动账
    cost = int(meta.get("cost") or 0)
    if cost <= 0:
        return 0
    # 客户端 ComputeCost：EP = floor(cost × EpCostRate[element]/100)。
    # 680-693 = RoleAttribute 41-47；个人被动走 _attr_mods，
    # Command/Aura 走 _fx_party。
    _el = int(_skill_element(skill_id) or 0)
    if 1 <= _el <= 7:
        _flat, _pct = _attr_mods(conn, int(order))
        _pt = _fx_party_at(conn, order) \
            if not _is_enemy(conn, int(order)) else {}
        rate = (100.0 + float(_pct.get(40 + _el, 0))
                + float(_pct.get(59, 0))
                + float((_pt.get("attr_pct") or {}).get(40 + _el, 0))
                + float((_pt.get("attr_pct") or {}).get(59, 0)))
        cost = max(0, int(cost * rate / 100.0))
    _old = _ep_get(conn, order)
    new = max(0, _old - cost)
    _ep_set(conn, order, new)
    role_upd.setdefault(order, {})["ep"] = new
    try:
        BLOG.system(conn, "%s（Order%d）EP %d → %d（消耗 %d，技能「%s」）"
                    % (_battle_name(conn, order), int(order), _old, new,
                       cost, _battle_skill_name(skill_id)))
    except Exception:
        pass
    return cost


# ---------------------------------------------------------------------------
# 敌方抢S（割り込みS技，2026-10-12 深夜12）
# ---------------------------------------------------------------------------
# 规则（用户口径）：轮到玩家单位行动、玩家出招（101/103）时，若任一存活敌方的
# CP>=100，该敌方**抢在玩家动作之前**放 S技（无视 AT 顺序）——不消耗它的 AT
# 回合（时间轴只按玩家这一手推进一次），S技演完玩家那一手照常执行。
# 做法：把敌方 S技做成一条额外的 BattleAttackInfo，塞进玩家这一手 225 载荷
# 的**最前面**（客户端按列表顺序逐个演出，见 push_action 的 extra_infos）。
# S技消耗该敌方全部 CP（归 0，随 S技那一条的 role_update 落地）。
# 数据链：敌方 S技 id = mobs["scrafts"]（测试 spec 给）或
# role_battle_info.json（role._craftGroup -> craft_learning 组里的 _subType==1）。
ENEMY_SCRAFT_PERCENT = 0.08   # S技对每个我方的伤害 = 其最大血的 8%

_ROLE_BATTLE_INFO = None


def role_battle_info():
    """role_battle_info.json（离线导出）：role -> atk/scraft/spd/hp/group。"""
    global _ROLE_BATTLE_INFO
    if _ROLE_BATTLE_INFO is None:
        import json as _j
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "role_battle_info.json")
        try:
            with open(p, encoding="utf-8") as f:
                _ROLE_BATTLE_INFO = _j.load(f)
        except (OSError, ValueError):
            _ROLE_BATTLE_INFO = {}
    return _ROLE_BATTLE_INFO


def _mob_scrafts(conn):
    """每只敌人的 S技 id 列表（0 = 没有）。

    ③⁹²（2026-10-22 用户第 1 条「敌方抢S卡住」）：客户端 OrderMobs 只预载
    `CommonAtk / Counter / DeadAct / row.skills(= role._skill1..6)`。若 S技
    不在这个列表里，`GetSkillDirector` 返回 null → 抢S演出永远不结束。
    因此 role_battle_info.json 的 scraft 只从 `_skill1..6` 里取；这里再做
    一次防御性校验（旧数据/手改 spec 的场合）。
    """
    mobs = _battle_mobs(conn)
    n = len(mobs["roles"])
    tab = role_battle_info()
    sc = mobs.get("scrafts")
    if isinstance(sc, list) and len(sc) == n:
        return [int(x or 0) for x in sc]
    out = []
    for r in mobs["roles"]:
        row = tab.get(str(r)) or {}
        sid = int(row.get("scraft") or 0)
        skills = row.get("skills")
        if sid and isinstance(skills, list) and skills:
            if sid not in [int(x or 0) for x in skills]:
                sid = 0
        out.append(sid)
    return out


def _enemy_interrupt(conn):
    """有没有敌方要抢S：返回 (order, scraft_id) 或 None。

    条件：这只怪活着、有 S技、CP>=100（下标最小的那个先动手）。
    """
    scrafts = _mob_scrafts(conn)
    if not any(scrafts):
        return None
    mh = conn.state.get("mob_hp") or []
    efo = enemy_first_order(conn)
    for i, sid in enumerate(scrafts):
        if not sid:
            continue
        if mh and 0 <= i < len(mh) and int(mh[i]) <= 0:
            continue
        o = efo + i
        # 封技（case 1024）同样封印 S技；没有 CP 消耗问题，直接跳过该敌。
        if _status_has_case(conn, o, 1024):
            continue
        if _cp_get(conn, o) >= 100:
            return o, int(sid)
    return None


def _interrupt_info(conn, order, sid):
    """构造抢S 的 BattleAttackInfo：敌方 S技打全体存活我方。

    随这一条落地：我方挨打血（各自最大血 8%，保底 1）+ CP+5；
    敌方 CP 归 0；测试 spec 带 hp_override 时把怪的显示血量一并钉住。
    """
    rh = conn.state.get("role_hp") or []
    mx = conn.state.get("role_hp_max") or []
    targets = []
    role_upd = {}
    diffs = {}
    guard_orders = set()
    weak_orders = set()
    resist_orders = set()
    dmg_show = 0
    # 2026-10-22 用户实报：Guard 回合敌方抢S，本应我方 guard 住全部 S技。
    # AT 奖励已在 on_player_attack 里先挂（修改了顺序），这里同时看
    # 「敌方攻击者的 at_guard」和「我方当前回合持有者的 at_guard」。
    _our_guard = any(_at_bonus_flag(conn, o, "at_guard")
                     for o in _alive_player_orders(conn))
    for t in _alive_player_orders(conn):   # 2026-10-16：只打场上单位（修抢S打替补助っ人）
        if rh and t < len(rh) and int(rh[t]) <= 0:
            continue
        targets.append(t)
        # ③⁸⁸：抢S 也走属性公式（S技 power/元素 + 敌 STR/ATS vs 我 DEF/ADF）
        d, _smagic, _sweak, _sresist, _scrit = _enemy_attack_damage(
            conn, order, int(sid), t)
        if _sweak:
            weak_orders.add(t)
        if _sresist:
            resist_orders.add(t)
        # ③⁸⁷：敌方固定伤害模式（抢S也适用，仅 GM 测试覆盖）
        _fde = _fixed_damage_mode(conn).get("enemy")
        if _fde is not None:
            d = max(1, int(_fde))
        # ③⁷⁹f：Guard 挂在抢S的敌人（攻击者）身上 → 这一发被每个目标 guard
        # wa179c：我方当前回合持有 Guard 时，S技也应被全体 guard。
        if _our_guard or _at_bonus_flag(conn, order, "at_guard"):
            d = 0
            guard_orders.add(t)
        # ③⁷⁹g：S技割り込み也走不死蝶系结算（S技不在"再獲得"来源里 → 递减）
        d, _procd = _apply_player_damage(conn, t, d, magic=_smagic,
                                         reacquire=False)
        dmg_show = max(dmg_show, d)
        rh = conn.state.get("role_hp") or rh
        if rh and t < len(rh):
            role_upd.setdefault(t, {})["hp"] = rh[t]
        diffs[t] = -d
        role_upd.setdefault(t, {})["cp"] = _cp_add(
            conn, t, CP_GAIN_HURT, show=False)
    if rh:
        conn.state["role_hp"] = rh
    # 2026-10-17 败北流程：抢S 也可能把全队打倒（死者滞留 + 全灭推 202）。
    _after_player_damage(conn)
    # 抢S 打倒正在驱动アーツ的我方：同一个 attack_info 里带 cancel_spell，
    # 客户端 RemoveSpellFx（否则驱动光圈/法术区域残留 → "特效卡住"）
    _cancel_orders = []
    for _t in targets:
        try:
            _rh_x = conn.state.get("role_hp") or []
            if (0 <= int(_t) < len(_rh_x) and int(_rh_x[int(_t)]) <= 0
                    and _spelling_del(conn, _t)):
                _cancel_orders.append(int(_t))
        except Exception:
            pass
    # 敌方 S技：CP 全消耗（与玩家一致，战技/S技消耗不飘字）
    _cur_cp = _cp_get(conn, order)
    _cp_add(conn, order, -_cur_cp)
    role_upd.setdefault(order, {})["cp"] = _cp_get(conn, order)
    mobs = _battle_mobs(conn)
    if mobs.get("hp_override"):
        mh = conn.state.get("mob_hp") or []
        i = order - enemy_first_order(conn)
        if 0 <= i < len(mh):
            role_upd.setdefault(order, {})["hp"] = int(mh[i])
    if not targets:
        targets = _alive_player_orders(conn)[:1] or [0]
    # 2026-10-24：抢S 也是独立 attack_info（不进 push_action 的主攻击包），
    # 被伤害者的 8057 AT UP 必须并进这一条才会演出。
    _atup_map = _merge_pending_at_up(conn, None, targets)
    return attack_info(order, sid, targets, player_pos(conn),
                       dmg_show or 1, kill=False, role_update=role_upd,
                       diffs=diffs, guard_orders=guard_orders or None,
                       weak_orders=weak_orders or None,
                       resist_orders=resist_orders or None,
                       cancel_orders=_cancel_orders or None,
                       status_map=_atup_map,
                       challenge_total=_raid_score(conn))


# ---------------------------------------------------------------------------
# ③⁶¹ 魔法吟唱（驱动）系统 + 敌方战技/アーツ AI（2026-10-15 深夜）
# ---------------------------------------------------------------------------
# 客户端实证（反编译全链对齐，见 README §③⁶¹）：
#   * 施法 = 两段式。①"吟唱开始"推 205（Spell）→ SpellBehavior.AddSpellFx 挂
#     法术 FX（单位=驱动中，RoleData.spellingInfo=待发动法术，AT 卡显示アーツ
#     图标）；②时间轴轮到施法者 → SituationJudge→ArtSituation(IsSpell=true)→
#     ArtCastState，客户端**自动**发 101（skill=待发动アーツ）→ 服务器回
#     203+伤害 → 客户端 ConfirmSuccess 先 ArtCastRemoveSpellFx+Doll.PlayCast()
#     （发动动画）再演伤害。手册文本 4076 佐证："アーツ / EPを消費し、導力魔法
#     の駆動準備をします。次の順番が来た時に発動します"。
#   * 中断（驱动解除）：伤害 attackees_info[order].cancel_spell=true 且对方
#     IsSpell → AreaCtrl.RemoveArea→RemoveSpellFx（FX 熄灭、咏唱取消）。
#     来源=妨害石英（文本 6251"攻撃時に一定確率で敵のアーツ駆動を解除"）。
#     → 新人訓練 9515「15 敵が駆動中の技とアーツを3回解除」（cum_dispel×3）。
#   * 数据：servers/mob_skills.json（build_mob_skills.py：role._skill1..6 +
#     _addSkills 技能槽 → crafts（脚本 *_cNN）/ arts（type1 sub3））。
#   ⚠️ 概率/伤害百分比无原版数据，先拍板值（可调）。
ENEMY_ART_CHANCE = 0.35      # 敌方回合选"咏唱アーツ"的几率（有アーツ的怪）
ENEMY_CRAFT_CHANCE = 0.5     # 跳过アーツ后、有可用战技时的几率
ENEMY_SKILL_CRAFT_PERCENT = 0.05   # 敌方"技"命中我方 = 最大血 5%（普攻 4%）
ENEMY_ART_PERCENT = 0.06     # 敌方アーツ命中我方 = 最大血 6%
DISPEL_BASE = 0.15           # 妨害发动率 = 0.15 + 0.05×妨害等级（1..5）
DISPEL_ALWAYS = False        # 2026-10-17 用户要求"把妨碍的100%打断恢复原样"（曾调试期 True）
_MOB_SKILLS = None


def mob_skills_table():
    """mob_skills.json 缓存：{"roles": …, "skills": …}。"""
    global _MOB_SKILLS
    if _MOB_SKILLS is None:
        import json as _j
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "mob_skills.json")
        try:
            with open(p, encoding="utf-8") as f:
                _MOB_SKILLS = _j.load(f)
        except (OSError, ValueError):
            _MOB_SKILLS = {"roles": {}, "skills": {}}
    return _MOB_SKILLS


def mob_skill_info(role):
    """某怪 role 的 {crafts:[…], arts:[…]}；查不到=空。"""
    try:
        row = (mob_skills_table().get("roles") or {}).get(str(int(role))) or {}
        return {"crafts": [int(x) for x in (row.get("crafts") or [])],
                "arts": [int(x) for x in (row.get("arts") or [])]}
    except Exception:
        return {"crafts": [], "arts": []}


def _enemy_craft_cost(sid, cp_before=None, conn=None, order=None):
    """敌方 AI 判断是否"付得起"用的 CP 消耗。

    普通怪技能在 mob_skills.json 的 skills 段有 cost；角色战技（测试战斗
    spec）在 skill_cost.json。两边都查，取非零值。cost_type=1（当前值%）
    按 cp_before 换算，type=2 按 CP_MAX 换算。
    ③⁸⁵：敌方若带 CP 消耗修正（煽動/執念/薄氷）也计入；CP消費減少解除
    时忽略负向修正。敌方战技目前不在别处真扣 CP，这里只影响 AI 选招。
    """
    try:
        c = int(skill_meta(sid).get("cost") or 0)
    except Exception:
        c = 0
    if c > 0:
        base = c
    else:
        base = _cp_skill_cost(sid)
        try:
            _, sc = _ep_data()
            ct = int((sc.get(str(int(sid))) or {}).get("cost_type") or 0)
            if ct == 1:
                base = max(0, int(int(cp_before or 0) * base / 100.0))
            elif ct == 2:
                base = max(0, int(CP_MAX * base / 100.0))
        except Exception:
            pass
    if conn is not None and order is not None:
        try:
            _nb = _named_buff_agg(conn, int(order))
            _add = float((_nb.get("attr_flat") or {}).get(49, 0))
            if _nb.get("cp_reduce_block"):
                _add = max(0.0, _add)
            if _add:
                base = max(0, int(base + _add))
        except Exception:
            pass
    return base


def _valid_craft_ids(conn, rid):
    """该角色**客户端真正会预载**的战技 id（复刻 Craft.GetCrafts 条件）。

    ⚠️ 2026-10-22 实机：测试战斗敌方莉夏 AI 随机到 132342
    （`scb058_c01`）→ 客户端 `PlayAttack: Skill dosen't preload` →
    NullReferenceException 战斗卡死。craft_learning 是全家桶（同一张脸
    多套装扮共用 6601 组），只有通过解锁条件的那部分才进 RoleData.crafts
    并被 `OrderRole` 预载；不过滤就会选到没预载的 BSC。
    """
    try:
        import player_data as PD
        rj = PD._role_json()
        g = int(((rj.get("roles") or {}).get(str(int(rid))) or {})
                .get("craftGroup") or 0)
        if not g:
            return set()
        adv = (PD._adv_json().get("roles") or {}).get(str(int(rid))) or {}
        rarity = int(adv.get("rarity") or 0)
        # 客户端 Craft.GetCrafts 的 avatar 参数 = RoleData.AvatarId
        # （62112 = 62101）。实机日志：玩家实际使用 1322134/1322144
        # （龍爪斬・SP Ⅳ / 爆雷符・SP Ⅳ），正是 avatar 62101 这一组；
        # 132211/132251/132342 等其它装扮的 BSC 客户端不会预载。
        avatar = int(adv.get("avatar_id") or 0)
        server_crafts = [int(x) for x in
                         ((PD.craft_data(conn).get(str(g)) or {})
                          .get("crafts") or [])]
        if not server_crafts:
            server_crafts = [int(r[0]) for r in
                             (_craft_learning().get(str(g)) or [])
                             if isinstance(r, list) and r]
        try:
            import rewards as _RW
            chains = _RW._skill_chains()
        except Exception:
            chains = {}

        def _grp(s):
            return int((chains.get(str(s)) or {}).get("grp") or s)

        def _contains(lst, sk):
            gs = _grp(sk)
            return any(_grp(x) == gs for x in lst)

        swap = (conn.state.get("craft_swap") or {}).get(str(g)) or {}
        roots = set()
        for row in (_craft_learning().get(str(g)) or []):
            if not isinstance(row, list) or not row:
                continue
            try:
                sk = int(row[0])
                conds = [(int(row[i * 2 - 1]), int(row[i * 2]))
                         for i in (1, 2, 3)]
            except (IndexError, TypeError, ValueError):
                continue
            ok = True
            for c, p in conds:
                if c == 1 and rarity < p:
                    ok = False
                elif c == 3 and not _contains(server_crafts, sk):
                    ok = False
                elif c == 4 and avatar != p:
                    ok = False
                elif c == 5:
                    # 装备组条件无可靠数据 → 保守不启用（与被动过滤一致）
                    ok = False
                if not ok:
                    break
            if ok:
                roots.add(sk)
        # 把当前版本（craft_swap 后的 id）也加进来；没有 swap 数据时，
        # 用 skill_chains 组把 server_crafts 里同组的升级版一并纳入
        # （客户端 Craft.GetLearningSkill 也是按 SkillGroup 找当前版）。
        out = set()
        for sk in roots:
            try:
                out.add(int(swap.get(str(sk), sk)))
            except (TypeError, ValueError):
                out.add(sk)
            gs = _grp(sk)
            for cur in server_crafts:
                if _grp(cur) == gs:
                    out.add(int(cur))
        return out
    except Exception:
        return set()


# ------------------------------------------------------------ auto battle
# 2026-11-02 用户规则（简单版自动战斗）：
#   STR > ATS：战技倾向 100%，CP 不足时普攻
#   ATS > STR：战技 50% / 魔法 50%
# 战技默认只取普通クラフト（不含 S技）；魔法取当前装备石英可发动的
# 攻击型アーツ。S技仍由玩家手动/抢S 通道处理。
_AUTO_DATA = {}


def _auto_data(name):
    if name not in _AUTO_DATA:
        import json as _j
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), name)
        try:
            with open(p, encoding="utf-8") as f:
                _AUTO_DATA[name] = _j.load(f)
        except (OSError, ValueError):
            _AUTO_DATA[name] = {}
    return _AUTO_DATA[name]


def _auto_equipped_quartz(conn, rid):
    """角色当前装备的石英 item id：{槽(0=主,1..6): item_id}。"""
    try:
        uid = PD.base_uid_of(conn, rid) or ("role-local-%s" % int(rid))
    except Exception:
        uid = "role-local-%s" % int(rid)
    m = (conn.state.get("orbments") or {}).get(uid) or {}
    out = {}
    mi = int(m.get("master_iid") or 0)
    if mi:
        out[0] = mi
    for k, v in (m.get("iids") or {}).items():
        try:
            slot, iid = int(k), int(v)
        except (TypeError, ValueError):
            continue
        if iid:
            out[slot] = iid
    try:
        import items as IT
        for k, sid in (m.get("slots") or {}).items():
            try:
                slot = int(k)
            except (TypeError, ValueError):
                continue
            if slot in out:
                continue
            _key, rec = IT._rec_by_slot(conn, sid)
            if rec:
                out[slot] = int(rec.get("iid") or 0)
    except Exception:
        pass
    # 角色设计默认石英（如缇欧槽1 水1）不在 orbments 账本里时也要算进去；
    # 否则自动战斗会误判“没有アーツ”。
    try:
        qdef = (PD.role_def(rid, conn) or {}).get("quartz") or []
        for i, iid in enumerate(qdef):
            try:
                iid = int(iid or 0)
            except (TypeError, ValueError):
                continue
            if iid and i not in out:
                out[i] = iid
    except Exception:
        pass
    return out


def _auto_available_arts(conn, rid):
    """按当前装备的石英计算可发动的アーツ id 集合。"""
    try:
        oid = int(PD.orbment_id_of(rid) or 0)
    except Exception:
        return set()
    links = (_auto_data("auto_orbment_links.json").get(str(oid)) or [])
    if not links:
        return set()
    quartz = _auto_data("auto_quartz_elements.json")
    arts = _auto_data("auto_arts.json")
    eq = _auto_equipped_quartz(conn, rid)
    found = set()
    for group in links:
        vec = [0] * 7
        for slot in group:
            try:
                iid = int(eq.get(int(slot)) or 0)
            except (TypeError, ValueError):
                iid = 0
            q = quartz.get(str(iid)) if iid else None
            if not q:
                continue
            for i in range(7):
                try:
                    vec[i] += int(q[i] or 0)
                except (IndexError, TypeError, ValueError):
                    pass
        for sid, info in arts.items():
            need = info.get("need") or []
            if len(need) != 7:
                continue
            if all(int(need[i]) <= vec[i] for i in range(7)):
                try:
                    found.add(int(sid))
                except (TypeError, ValueError):
                    pass
    return found


def _auto_ep_cost(conn, order, skill_id):
    """与 _ep_pay 同口径的アーツ EP 消耗（不落账）。"""
    meta = _skill_cost_table().get(str(int(skill_id))) or {}
    if int(meta.get("expend") or 0) != 2:
        return 0
    cost = max(0, int(meta.get("cost") or 0))
    if cost <= 0:
        return 0
    try:
        el = int(_skill_element(skill_id) or 0)
        if 1 <= el <= 7:
            _flat, pct = _attr_mods(conn, int(order))
            pt = (_fx_party_at(conn, int(order))
                  if not _is_enemy(conn, int(order)) else {})
            rate = (100.0 + float(pct.get(40 + el, 0))
                    + float(pct.get(59, 0))
                    + float((pt.get("attr_pct") or {}).get(40 + el, 0))
                    + float((pt.get("attr_pct") or {}).get(59, 0)))
            cost = max(0, int(cost * rate / 100.0))
    except Exception:
        pass
    return cost


def _auto_role_for_order(conn, order):
    """自动战斗 Order→role id（先发/替补/助っ人，按本场动态映射）。

    2026-11-02（媞妲实报"自动/半自动普攻范围与手动不同"）：自动战斗的
    普攻、战技、S技、アーツ以前都直接索引 `player_starter_roles(conn)[order]`。
    替补/助っ人换上场后 order 越界（或副本编成让 order 与先发表不一致）时：
      * `_auto_usable_arts` 直接 IndexError；
      * 战技/S技池为空 → 只会普攻；
      * 普攻回退到第一个先发的 CommonAtk → 用别人的射程/范围走位。
    统一改走 `order_role`（= battle_order_roles，换人时已对调），再退回
    先发表，保证出手者始终用自己的招式。
    """
    try:
        rid = order_role(conn, order)
        if rid:
            return int(rid)
    except Exception:
        pass
    try:
        starters = player_starter_roles(conn)
        if 0 <= int(order) < len(starters):
            return int(starters[int(order)])
    except Exception:
        pass
    return 0


def _auto_usable_arts(conn, order):
    if _status_has_case(conn, order, 1025) \
            or _named_flag(conn, order, "block_arts"):
        return []
    try:
        ep = int(_ep_get(conn, order))
    except Exception:
        ep = 0
    out = []
    _rid = _auto_role_for_order(conn, order)
    if not _rid:
        return []
    for sid in _auto_available_arts(conn, _rid):
        meta = _skill_cost_table().get(str(sid)) or {}
        if int(meta.get("expend") or 0) != 2:
            continue
        if _auto_ep_cost(conn, order, sid) > ep:
            continue
        if not _is_arts_skill(sid):
            continue
        _bm = _battle_meta().get(str(int(sid))) or []
        try:
            if _bm and float(_bm[0] or 0) <= 0:
                continue          # 纯 debuff/侦查魔法不算攻击魔法
        except (IndexError, TypeError, ValueError):
            pass
        ti = _skill_target_info(sid)
        if _target_side(ti["select"], ti["smaps"], ti["cast"]) \
                not in ("enemy", "both"):
            continue
        out.append(sid)
    return out


def _auto_usable_crafts(conn, order):
    rid = _auto_role_for_order(conn, order)
    if not rid:
        return []
    group = int((role_battle_info().get(str(rid)) or {}).get("group") or 0)
    if not group:
        return []
    raw = ((PD.craft_data(conn).get(str(group)) or {}).get("crafts") or [])
    valid = _valid_craft_ids(conn, rid)
    if not valid:
        return []
    try:
        atk = int((role_battle_info().get(str(rid)) or {}).get("atk") or 0)
    except (TypeError, ValueError):
        atk = 0
    cp = _cp_get(conn, order)
    out = []
    for sid in raw:
        try:
            sid = int(sid)
        except (TypeError, ValueError):
            continue
        if sid == atk or sid not in valid:
            continue
        if _is_scraft_skill(sid):
            continue
        meta = _skill_cost_table().get(str(sid)) or {}
        if int(meta.get("expend") or 0) != 1:
            continue
        ti = _skill_target_info(sid)
        if _target_side(ti["select"], ti["smaps"], ti["cast"]) \
                not in ("enemy", "both"):
            continue
        try:
            if _cp_skill_charge(conn, order, sid) > cp:
                continue
        except Exception:
            continue
        out.append(sid)
    return out


def _auto_usable_scrafts(conn, order):
    """CP>=100 时可用的 S技（普通行动释放，不走抢S通道）。"""
    if _cp_get(conn, order) < 100:
        return []
    if _status_has_case(conn, order, 1024) \
            or _named_flag(conn, order, "block_craft"):
        return []
    rid = _auto_role_for_order(conn, order)
    if not rid:
        return []
    group = int((role_battle_info().get(str(rid)) or {}).get("group") or 0)
    if not group:
        return []
    raw = ((PD.craft_data(conn).get(str(group)) or {}).get("crafts") or [])
    valid = _valid_craft_ids(conn, rid)
    if not valid:
        return []
    out = []
    for sid in raw:
        try:
            sid = int(sid)
        except (TypeError, ValueError):
            continue
        if sid not in valid or not _is_scraft_skill(sid):
            continue
        meta = _skill_cost_table().get(str(sid)) or {}
        if int(meta.get("expend") or 0) != 1:
            continue
        try:
            if _cp_skill_charge(conn, order, sid) > _cp_get(conn, order):
                continue
        except Exception:
            continue
        out.append(sid)
    return out


def _auto_choose_action(conn, order):
    """返回 (kind, skill_id)；kind = scraft / craft / art / normal。"""
    import random as _rd
    cp = _cp_get(conn, order)
    # 2026-11-02 用户追加规则（所有角色）：
    #   CP >= 100 → 轮到自己时直接放 S技（不是抢S）
    #   90 <= CP < 100 → 普攻
    if cp >= 100:
        scrafts = _auto_usable_scrafts(conn, order)
        if scrafts:
            return "scraft", int(_rd.choice(scrafts))
    elif cp >= 90:
        return "normal", 0
    try:
        strv = float(_hit_attr(conn, order, 6))
        atsv = float(_hit_attr(conn, order, 8))
    except Exception:
        return "normal", 0
    crafts = _auto_usable_crafts(conn, order)
    arts = _auto_usable_arts(conn, order)
    if strv > atsv:
        if crafts:
            return "craft", int(_rd.choice(crafts))
        return "normal", 0
    if atsv > strv:
        if _rd.random() < 0.5:
            if crafts:
                return "craft", int(_rd.choice(crafts))
            if arts:
                return "art", int(_rd.choice(arts))
        else:
            if arts:
                return "art", int(_rd.choice(arts))
            if crafts:
                return "craft", int(_rd.choice(crafts))
    return "normal", 0


def _auto_targets_for_skill(conn, order, skill_id):
    """自动选择目标：最近敌人为锚点，范围技能按锚点展开。"""
    efo = enemy_first_order(conn)
    mobs = _battle_mobs(conn)
    n = len(mobs["roles"])
    hps = conn.state.get("mob_hp")
    if hps is None:
        hps = _initial_mob_hps(conn, n)
        conn.state["mob_hp"] = hps
    alive = [t for t in enemy_orders(conn)
             if 0 <= t - efo < n and int(hps[t - efo]) > 0]
    if not alive:
        return [], None
    myp = _order_pos(conn, order)

    def _dist(t):
        tp = _enemy_pos(conn, t)
        return math.hypot(int(tp[0]) - int(myp[0]),
                          int(tp[1]) - int(myp[1]))

    anchor = min(alive, key=_dist)
    ap = _enemy_pos(conn, anchor)
    targets = [anchor]
    try:
        ti = _skill_target_info(skill_id)
        if int(ti.get("area") or 0) != 1:
            tg = _resolve_skill_targets(conn, order, skill_id, ap,
                                        given=None, anchor=ap)
            if tg:
                targets = tg
    except Exception:
        pass
    return targets, ap


def _auto_targets_for_scraft(conn, order, skill_id):
    """S技选目标：攻击型走敌人；回复/辅助型走血量最低的友军或自己。"""
    ti = _skill_target_info(skill_id)
    side = _target_side(ti["select"], ti["smaps"], ti["cast"])
    if side == "self":
        return [int(order)], _order_pos(conn, order)
    if side in ("ally", "both"):
        base = _alive_orders_for_side(conn, "ally")
        if not base:
            return [], None
        rh = conn.state.get("role_hp") or []

        def _hp_pct(t):
            try:
                cur = int(rh[int(t)])
            except (IndexError, TypeError, ValueError):
                cur = 0
            try:
                mx = int((conn.state.get("role_hp_max") or [])[int(t)])
            except (IndexError, TypeError, ValueError):
                mx = 0
            return float(cur) / float(mx) if mx > 0 else float(cur)

        anchor = min(base, key=_hp_pct)
        pt = _order_pos(conn, anchor)
        tg = _resolve_targets_on_side(conn, "ally", skill_id,
                                      {"x": pt[0], "y": pt[1]}, [],
                                      anchor=pt, caster=int(order))
        return (tg or [anchor]), pt
    return _auto_targets_for_skill(conn, order, skill_id)


def _auto_skill_stop(conn, order, skill_id):
    try:
        row = _skill_range_table().get(str(int(skill_id))) or []
        rng = float(row[0]) if row else 1.0
        if len(row) > 3 and int(row[3] or 0):
            rng += float(_hit_attr(conn, order, 14))
        return max(1, int(round(rng)))
    except Exception:
        return 1


def _auto_move_only(conn, order, move):
    move = (int(move[0]), int(move[1]))
    conn.state.setdefault("player_pos_by_order", {})[str(int(order))] = move
    conn.state["player_pos"] = move
    conn.push(R.C_BATTLE, uint32=[[C2_MOVE], []], sint32=[[]],
              strings=[[_json({"x": move[0], "y": move[1]})]])
    try:
        BLOG.action(
            conn, "%s（Order%d）自动战斗：射程不足 → 只移动到 (%d,%d)"
                  % (_battle_name(conn, order), int(order), move[0], move[1]))
    except Exception:
        pass
    _push_end_turn(conn, order)


def _enemy_ai_crafts(conn, mobs, info):
    """敌方 AI 的可选战技池。

    普通怪继续用 mob_skills.json 的 role.crafts；测试战斗（GM spec 直传
    enemy_roles）额外把 spec 的 enemy_crafts 接进 AI。spec 列表是角色
    完整战技组，里面混有被动/Command/Aura、普攻、S技、以及没有 CP 消耗
    的条目——这里只保留**真战技**（skill_cost.json expend=1 且 cost>0），
    并排除普攻、S技和 skill_passives 里的被动 id。
    ⚠️ 还必须限制在角色**实际预载**的战技里，否则客户端播到未预载的
    BSC 会卡死（见 _valid_craft_ids）。
    """
    spec = mobs.get("enemy_crafts")
    if not spec:
        return list(info.get("crafts") or [])
    passives = _skill_passives()
    skip = set()
    try:
        skip.add(int(mobs.get("atk") or 0))
    except (TypeError, ValueError):
        pass
    for raw in (mobs.get("scrafts") or [])[:1]:
        try:
            skip.add(int(raw or 0))
        except (TypeError, ValueError):
            pass
    safe = set()
    try:
        rid = int((mobs.get("roles") or [0])[0])
        safe = _valid_craft_ids(conn, rid)
    except Exception:
        safe = set()
    out = []
    for raw in spec:
        try:
            sid = int(raw)
        except (TypeError, ValueError):
            continue
        if sid in out or sid in skip:
            continue
        if str(sid) in passives:
            continue
        if _is_scraft_skill(sid):
            # S技也是战技（效果判定照常），但敌方 AI 的 S技走 scrafts /
            # 抢S 专用通道，不放进普通战技随机池。
            continue
        if _cp_skill_cost(sid) <= 0:
            continue
        if sid not in safe:
            continue          # 未预载 BSC → 播到就 NullReference 卡死
        out.append(sid)
    return out


def skill_meta(sid):
    """技能小档案（mob_skills.json 的 skills 段）：cost/element/spell_delay…。"""
    try:
        return (mob_skills_table().get("skills") or {}).get(str(int(sid))) or {}
    except Exception:
        return {}


def _spelling(conn):
    """待发动法术账本 { "<order>": {"skill","target","point"} }。"""
    d = conn.state.get("battle_spelling")
    if not isinstance(d, dict):
        d = {}
        conn.state["battle_spelling"] = d
    return d


def _spelling_set(conn, order, skill_id, target, point):
    pt = [int(point[0]), int(point[1])] if point else None
    _spelling(conn)[str(int(order))] = {
        "skill": int(skill_id), "target": int(target or 0), "point": pt}


def _spelling_get(conn, order):
    return _spelling(conn).get(str(int(order)))


def _spelling_del(conn, order):
    return _spelling(conn).pop(str(int(order)), None)


def clear_spelling(conn):
    """开战/收场时清空咏唱账本。"""
    conn.state.pop("battle_spelling", None)


def _kansho_level(conn, order):
    """该 Order（须是我方角色）导力器里装的妨害石英最高等级；没有=0。

    妨害系 id=308001..308050（妨害 1..5，每级 +0..+9 升级档，等级=(id-308001)//10+1）。
    安装记账：conn.state["orbments"]["role-local-<rid>"]["iids"] / ["master_iid"]
    （handlers 272/273 写入；未安装=无键）。
    """
    try:
        starters = player_starter_roles(conn)
        if not (0 <= int(order) < len(starters)):
            return 0
        rid = int(starters[int(order)])
        m = (conn.state.get("orbments") or {}).get("role-local-%s" % rid) or {}
        ids = [int(m.get("master_iid") or 0)]
        ids += [int(x or 0) for x in (m.get("iids") or {}).values()]
        best = 0
        for iid in ids:
            if 308001 <= iid <= 308050:
                best = max(best, (iid - 308001) // 10 + 1)
        return best
    except Exception:
        return 0


_DISPEL_SKILLS = None


def _dispel_skill_rate(skill_id):
    """技能自带的「アーツ駆動解除」发动率（dispel_skills.json）；0=不是解除技。"""
    global _DISPEL_SKILLS
    if _DISPEL_SKILLS is None:
        try:
            import json as _j
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "dispel_skills.json"), encoding="utf-8") as f:
                _DISPEL_SKILLS = {
                    int(k): float(v) for k, v in
                    ((_j.load(f) or {}).get("skills") or {}).items()}
        except Exception:
            _DISPEL_SKILLS = {}
    try:
        return float(_DISPEL_SKILLS.get(int(skill_id)) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _try_disrupt_spelling(conn, caster, skill_id, targets,
                          miss_targets=None, cancel_orders=None):
    """战技/アーツ自带的「アーツ駆動解除」：打断目标正在驱动的技/アーツ。

    数据事实（2026-11-02）：所有带「駆動解除」描述的战技只加 status 550
    （case 1059 = InterruptSpellingSkill），**没有概率字段**。发动率由
    `build_dispel_skills.py` 按说明文本导出到 dispel_skills.json：
      * 文本里写了 NN% → 用 NN%
      * 文本里出现「確率」→ 30%（暂定）
      * 其余（没有「確率」）→ 100%
    命中判定沿用调用方已经算好的 miss_targets；成功时：
      * 清服务器咏唱账本（目标下次轮到不再发动）；
      * 把目标塞进 cancel_orders → attackees_info.cancel_spell=true →
        客户端 RemoveArea/RemoveSpellFx 熄灭驱动光圈；
      * 累计新人訓練 9515（cum_dispel）。
    返回成功解除的人数。
    """
    try:
        rate = _dispel_skill_rate(skill_id)
        if rate <= 0:
            return 0
        miss = set(int(x) for x in (miss_targets or []))
        import random as _rd
        n = 0
        for t in (targets or []):
            try:
                t = int(t)
            except (TypeError, ValueError):
                continue
            if t in miss or not _spelling_get(conn, t):
                continue
            if rate < 1.0 and _rd.random() >= rate:
                try:
                    _status_log(
                        conn, "> [战斗] 驱动解除未发动（技能 %s，%.0f%%）"
                              " → Order %s" % (skill_id, rate * 100, t))
                except Exception:
                    pass
                continue
            _spelling_del(conn, t)
            if cancel_orders is not None and t not in cancel_orders:
                cancel_orders.append(t)
            n += 1
            try:
                import achv as _AD
                _AD.on_dispel(conn)
            except Exception:
                pass
            try:
                _status_log(
                    conn, "> [战斗] 驱动解除！Order %s 的「%s」打断了 "
                          "Order %s 的咏唱（%.0f%%）"
                    % (caster, _battle_skill_name(skill_id), t, rate * 100))
            except Exception:
                pass
        return n
    except Exception:
        return 0


_KANSHO_RATES = None


def _kansho_rates():
    """kansho_rates.json：妨害石英 item id → 真实解除率（item _note1）。"""
    global _KANSHO_RATES
    if _KANSHO_RATES is None:
        try:
            import json as _j
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "kansho_rates.json"), encoding="utf-8") as f:
                _KANSHO_RATES = {
                    int(k): float(v) for k, v in
                    ((_j.load(f) or {}).get("items") or {}).items()}
        except Exception:
            _KANSHO_RATES = {}
    return _KANSHO_RATES


def _kansho_rate(conn, order):
    """该 Order 装备的妨害石英真实解除率；0=没装。

    数据来源：item 308001-308050 / 329001-329004 的 _note1
    「確率 NN%で敵が駆動中の技とアーツを解除」——按**当前装备的石英 id**
    取最大值（旧实现用 0.15+0.05×等级 的拍脑袋公式，且忽略 +0..+9 档）。
    """
    try:
        starters = player_starter_roles(conn)
        if not (0 <= int(order) < len(starters)):
            return 0.0
        rid = int(starters[int(order)])
        m = (conn.state.get("orbments") or {}).get("role-local-%s" % rid) or {}
        ids = [int(m.get("master_iid") or 0)]
        ids += [int(x or 0) for x in (m.get("iids") or {}).values()]
        rates = _kansho_rates()
        best = 0.0
        for iid in ids:
            try:
                best = max(best, float(rates.get(int(iid), 0.0) or 0.0))
            except (TypeError, ValueError):
                continue
        return best
    except Exception:
        return 0.0


def _advance_atb_custom(conn, order, extra):
    """兼容旧调用：アーツ开始咏唱 = 客户端 PreView(SpellDelay)（不是 base+extra）。"""
    _advance_atb(conn, order, float(extra or 0))


def push_cast_start(conn, order, skill_id, target, point, spell_delay=20):
    """③⁶¹ 吟唱开始：205（无伤害）+225 空载荷+226（时间轴推迟 spell_delay）。

    客户端 RPCArt 收到 event 5 → AddSpellPerformCmd（AddSpellFx+1.5s 咏唱）+
    roleData.spellingInfo=待发动法术 → 单位进入"驱动中"。EP/CP 的显示值随
    **发动**那一手的 role_update 落地（205 没有角色数据通道）。

    ③⁶³：target_point / target_battle_order **二选一**，按 skill 的
    TargetInfo.SelectMap（= skill_target.s_maps，见 _skill_select_map）——
    AI 施法时客户端拿这个 spellingInfo 建法术区域（AICreateArea）并把 Target
    记成 MapTile/BattleUnit，给错字段 → 轮到发动时 GetAreaFocusTile 强转炸、
    整场卡死（2026-10-15 用户实报）。顺序按 SelectMap 写死，别两个都给。
    """
    import json as _j
    if _skill_select_map(skill_id) and point:
        # 点选系（s_maps）：只给格子
        sp = {"skill_id": int(skill_id),
              "target_point": {"x": int(point[0]), "y": int(point[1])},
              "target_uid": "",
              "target_battle_order": 0}
    else:
        # 单位系：只给目标单位 Order+1（客户端 OnDeserialized 会 -1）
        sp = {"skill_id": int(skill_id),
              "target_point": None,
              "target_uid": "",
              "target_battle_order": (int(target) + 1) if target is not None else 0}
    conn.push(R.C_BATTLE, uint32=[[C2_SPELL], []],
              sint32=[[int(order)]], strings=[[_json(sp)]])
    conn.push(R.C_BATTLE, uint32=[[C2_SKILL_POLLING], []],
              sint32=[[POLLING_END]], strings=[["1"]])
    conn.push(R.C_BATTLE, uint32=[[C2_SKILL_POLLING], []],
              sint32=[[POLLING_END]], strings=[["[]", "[]"]])
    _advance_atb(conn, order,
                 float(spell_delay if spell_delay is not None else 20))
    conn.push(R.C_BATTLE, uint32=[[C2_END_TURN], []], sint32=[[]],
              strings=[[_json(_timeline_infos(conn.state["atb"])),
                        _json(_next_at_bonus(conn))]])
    return True


def _enemy_support_art_fire(conn, caster, skill_id, targets, point):
    """敌方辅助アーツ（クレスト/ラ・クレスト等）：给自己/敌方队友上 BUFF。

    2026-10-25 用户第 2 条："敌方释放辅助魔法目标变成我方了"——旧
    `_enemy_art_fire` 把 targets 过滤成"非敌方"，辅助技的空目标回退成
    第一个我方，结果敌方 BUFF 加到玩家身上。现在按 skill_target 的
    select 旗标选敌方自己/队友，0 伤害，只挂 status。
    """
    caster = int(caster)
    info = _skill_target_info(skill_id)
    side = _target_side(info["select"], info["smaps"], info["cast"])
    given = []
    for t in (targets or []):
        try:
            t = int(t)
        except (TypeError, ValueError):
            continue
        if _is_enemy(conn, t):
            given.append(t)
    if side == "self":
        tg = [caster]
    elif given:
        tg = given
    else:
        anchor = _enemy_pos(conn, caster)
        tg = _resolve_targets_on_side(conn, "enemy", skill_id, point, [],
                                      anchor=anchor, caster=caster)
    if not tg:
        tg = [caster]

    status_add = {}
    pstat = conn.state.setdefault("pstatus", {})
    touched = set()
    for add_id, params, _repl in \
            (_skill_adds().get(str(int(skill_id))) or []):
        try:
            aid = _battle_status_id(add_id)
            case = int(_status_cases().get(str(int(aid))) or 0)
        except (TypeError, ValueError):
            continue
        if not case or case in (1056, 1059):
            # 1059 = アーツ駆動解除标记（status 550，无图标），不挂持续状态
            continue
        tlist = [caster] if case in _SELF_STATUS_CASES else tg
        for t in tlist:
            t = int(t)
            pm = [int(x) for x in (params or [])]
            p0 = int(pm[0]) if pm else 0
            left = (p0 if 1 <= p0 <= 99
                    else (9999 if p0 == 0 else STATUS_TURNS_DEFAULT))
            seq = pstat.setdefault(str(t), [])
            old = [it for it in seq if int(it.get("id") or 0) == aid]
            _stacked = None
            if old:
                # 2026-10-25 用户第 1 条：与玩家侧同一套叠层规则。
                _stacked = _stack_buff_params(skill_id, case, old[-1], pm)
                if _stacked is not None:
                    pm = _stacked
                seq[:] = [it for it in seq
                          if int(it.get("id") or 0) != aid]
                uid0 = _enemy_uid(conn, t)
                if uid0:
                    _status_remove(conn, uid0, aid)
            seq.append({"id": aid, "case": case, "left": left,
                        "params": pm, "src": caster,
                        "src_skill": int(skill_id), "fresh": t == caster})
            uid = _enemy_uid(conn, t)
            if uid:
                _status_append(conn, uid, aid, pm)
            status_add.setdefault(t, []).append(_status_data(aid, pm))
            touched.add(t)
            try:
                _status_log(conn, "> [状态] 敌方 Order %s 获得 %s"
                                  "（case %s，%s 回合，辅助アーツ%s）"
                            % (t, aid, case, left,
                               "，叠加至 %s%%" % pm[2]
                               if _stacked is not None else ""))
            except Exception:
                pass
    for t in sorted(touched):
        try:
            _sync_role_flags(conn, t)
        except Exception:
            pass
        try:
            _sync_status_attrs(conn, t)
        except Exception:
            pass

    role_upd = {}
    role_upd.setdefault(caster, {})["cp"] = _cp_add(
        conn, caster, CP_GAIN_ATTACK)
    ep = _enemy_pos(conn, caster)
    if isinstance(point, dict):
        pp = (int(point.get("x", ep[0])), int(point.get("y", ep[1])))
    else:
        pp = ep
    try:
        _wb_after_boss_action(conn, caster)      # 行动结束被动（世界BOSS）
    except Exception:
        pass
    push_action(conn, caster, tg, int(skill_id),
                move_to=ep, target_point=pp,
                damage=0, kill=False, role_update=role_upd, diffs={},
                status_map=status_add or None,
                advance=True,
                tarry=_apply_skill_tarry(conn, caster, skill_id,
                                         RA.skill_delay(skill_id)[0]),
                # 主行动 true：客户端 226 弹 AT 队列时，只有主行动
                # TimeLinePerformCmd 会同步左侧 AT 图标（2026-11-02）。
                main_skill=True)
    try:
        BLOG.action(
            conn, "%s（Order%d）发动辅助アーツ「%s」→ 敌方 %s（不造成伤害）"
            % (_battle_name(conn, caster), caster,
               _battle_skill_name(skill_id),
               " / ".join(_battle_name(conn, t) for t in tg)))
    except Exception:
        pass
    return True


def _enemy_art_fire(conn, caster, skill_id, targets, point):
    """③⁶¹ 敌方咏唱完成的アーツ发动：打我方（载荷里的**全部**我方目标）。

    客户端此刻在 ArtCastState（等 RPCAttack/event 3）——所以发动走
    push_action(spell=False)=203，客户端先 ArtCastRemoveSpellFx+PlayCast
    （发动动画）再演伤害。伤害 = 各自最大血 × ENEMY_ART_PERCENT（可调）。
    ③⁶³：载荷里可能带多个我方（范围アーツ/命中多人）——**每个目标各算各的**
    （旧实现只打第一个，用户报"有打到其他人也只判定队首的人挨打"），
    飘字走 diffs（逐目标各自的伤害）。
    """
    # 2026-10-25 用户第 2 条：敌方辅助アーツ（クレスト等）→ 给敌方自己
    # 上 BUFF，不打玩家。
    _ti = _skill_target_info(skill_id)
    _side = _target_side(_ti["select"], _ti["smaps"], _ti["cast"])
    if _side in ("self", "ally"):
        return _enemy_support_art_fire(conn, caster, skill_id, targets, point)
    tg = []
    for t in targets or []:
        t = int(t)
        if not _is_enemy(conn, t) and t >= 0 and t not in tg:
            tg.append(t)
    if not tg:
        # 范围アーツ客户端可能不带目标：按 click 点/全图解析我方目标。
        try:
            _ti2 = _skill_target_info(skill_id)
            if int(_ti2.get("smaps") or 0) and int(_ti2.get("area") or 1) != 1:
                tg = _resolve_targets_on_side(
                    conn, "ally", skill_id, point, [], anchor=None, caster=None)
        except Exception:
            tg = []
        if not tg:
            tg = _alive_player_orders(conn)[:1] or [0]
    rh = conn.state.get("role_hp") or []
    mx = conn.state.get("role_hp_max") or []
    role_upd = {}
    diffs = {}
    dmg_show = 0
    try:
        BLOG.action(
            conn, "%s（Order%d）发动アーツ「%s」（%s）→ 目标：%s"
            % (_battle_name(conn, caster), int(caster),
               _battle_skill_name(skill_id), int(skill_id),
               " / ".join(_battle_name(conn, t) for t in tg)))
    except Exception:
        pass
    _crit = _at_bonus_flag(conn, caster, "at_crit_actor")
    # ③⁸⁷：敌方固定伤害模式下 AT Critical 不再 ×1.5
    if _fixed_damage_mode(conn).get("enemy") is not None:
        _crit = False
    _death = _at_bonus_flag(conn, caster, "at_death_actor")
    _ik_art = _skill_instakill_add(skill_id)
    # ③⁸⁰ 続16：被 AT 即死打倒的我方目标 → status 141（fx5 光效）
    death_fx = set()
    # ③⁷⁹f：Guard 在攻击者（施法敌人）身上 → 这一发アーツ被每个目标 guard
    _self_guard = _at_bonus_flag(conn, caster, "at_guard")
    crit_orders = set()
    guard_orders = set()
    weak_orders = set()
    resist_orders = set()
    for t in tg:
        # ③⁸⁸：敌方アーツ也走属性公式（敌 ATS vs 我 ADF + 元素倍率）
        d, _emagic, _eweak, _eresist, _ecrit = _enemy_attack_damage(
            conn, caster, int(skill_id), t, magic=True)
        # 2026-10-27 用户第 5 条：火曜的「フォルテ叠层 → BOSS 自身伤害
        # +10%/层」也要作用于**アーツ**（旧实现只在普攻/战技路径修）。
        try:
            if _wb_is_boss(conn, caster):
                d = _wb_modify_boss_hit_damage(
                    conn, caster, t, int(skill_id), d,
                    is_craft=False, magic=True, is_art=True)
        except Exception:
            pass
        if _ecrit:
            crit_orders.add(t)
        if _eweak:
            weak_orders.add(t)
        if _eresist:
            resist_orders.add(t)
        # ③⁸⁷：敌方固定伤害模式（アーツ也适用，仅 GM 测试覆盖）
        _fde = _fixed_damage_mode(conn).get("enemy")
        if _fde is not None:
            d = max(1, int(_fde))
        if _crit:
            d = int(round(d * 1.5))
            crit_orders.add(t)
        if _self_guard:
            d = 0
            crit_orders.discard(t)
            guard_orders.add(t)
            try:
                _status_log(conn, "> [AT奖励] Guard 生效：Order %s 的アーツ"
                                  "被 Order %s guard" % (caster, t))
            except Exception:
                pass
        elif _death and len(rh) > t and int(rh[t]) > 0:
            if _fx_role(conn, t).get("instant_death_immune"):
                _status_log(conn, "> [状态] Order %s 的「一撃での戦闘不能を"
                                  "無効化」发动：即死被挡下" % t)
                resist_orders.add(t)        # 客户端 RESIST 飘字
            else:
                d = int(rh[t])
                _status_log(conn, "> [AT奖励] 敌 Order %s 的即死效果：Order %s 被秒杀"
                            % (caster, t))
        # ③⁹⁰：アーツ自带即死（skill_adds case1056）
        if _ik_art and len(rh) > t and int(rh[t]) > 0 and not _death:
            _ik_id, _ik_case, _ik_p = _ik_art
            if (_fx_role(conn, t).get("instant_death_immune")
                    or _status_resisted(conn, t, _ik_id, _ik_case)):
                resist_orders.add(t)
                _status_log(conn, "> [状态] Order %s 抵抗即死（技能 %s）"
                            % (t, skill_id))
            else:
                import random as _rik2
                _ch2 = _instakill_chance(skill_id)
                _roll2 = _rik2.random()
                _status_log(conn, "> [状态] 技能 %s 即死判定：%.0f%%"
                                  "（技能 LV%s）" %
                            (skill_id, _ch2 * 100,
                             int(_skill_chain(skill_id).get("lv") or 1)))
                if _roll2 < _ch2:
                    d = int(rh[t])
                    death_fx.add(t)
                    _status_log(conn, "> [状态] 技能 %s 的即死发动："
                                      "Order %s 被秒杀" % (skill_id, t))
                try:
                    BLOG.status(
                        conn, "%s 的「%s」即死效果 → %s：%s"
                        % (_battle_name(conn, caster),
                           _battle_skill_name(skill_id),
                           _battle_name(conn, t),
                           ("发动（掷骰 %.2f < %.0f%%）"
                            % (_roll2, _ch2 * 100)) if _roll2 < _ch2 else
                           ("未发动（掷骰 %.2f ≥ %.0f%%）"
                            % (_roll2, _ch2 * 100))))
                except Exception:
                    pass
        # 世界BOSS 阶段强制アーツ的固定最大 HP%（土曜 フォトンシュート 85%）
        _wb_fixed = (conn.state.get("_wb_fixed_pct") or {}).get(str(int(caster)))
        if _wb_fixed is not None and not _self_guard and not _death:
            try:
                mxv = float(mx[t]) if len(mx) > t else 0.0
                if mxv > 0:
                    d = max(1, int(round(mxv * float(_wb_fixed) / 100.0)))
                    _status_log(conn, "> [世界BOSS] 阶段固定 %s%% 最大HP → %s"
                                % (_wb_fixed, d))
            except Exception:
                pass
        # ③⁷⁹g：魔法攻撃無効 / 戦闘不能回避（アーツ触发不重新获得次数）
        _hp_before_t = int(rh[t]) if len(rh) > t else 0
        d, _procd = _apply_player_damage(conn, t, d, magic=True,
                                         reacquire=False)
        if d <= 0:
            crit_orders.discard(t)
        if _death and d > 0 and len(rh) > t and int(rh[t]) <= 0:
            death_fx.add(t)          # 即死真的打倒了（没被回避/无效）
        dmg_show = max(dmg_show, d)
        if len(rh) > t:
            # ③⁹²：戦闘不能回避 = HP 停在 1、不进死亡（同普攻路径）。
            role_upd.setdefault(t, {})["hp"] = rh[t]
        diffs[t] = -d
        role_upd.setdefault(t, {})["cp"] = _cp_add(
            conn, t, CP_GAIN_HURT, show=False)
        try:
            _aflags = []
            if t in guard_orders:
                _aflags.append("Guard（伤害归 0）")
            if t in crit_orders:
                _aflags.append("暴击×1.5")
            if t in weak_orders:
                _aflags.append("弱点")
            if t in resist_orders:
                _aflags.append("抗性")
            if _procd:
                _aflags.append("戦闘不能回避/魔法无效发动")
            BLOG.damage(
                conn, "%s → %s：造成 %d 伤害（HP %d → %d）%s"
                % (_battle_name(conn, caster), _battle_name(conn, t),
                   int(d), _hp_before_t,
                   int(rh[t]) if len(rh) > t else 0,
                   ("　[" + " / ".join(_aflags) + "]") if _aflags else ""))
        except Exception:
            pass
    try:
        (conn.state.get("_wb_fixed_pct") or {}).pop(str(int(caster)), None)
    except Exception:
        pass
    if rh:
        conn.state["role_hp"] = rh
    # 2026-10-17 败北流程：アーツ打完可能全灭（死者滞留 + 先推 202）。
    _after_player_damage(conn)
    # ③⁶⁷续6：アーツ命中证据（实机核对隐身用）。
    _status_log(conn, "> [战斗] 敌 Order %s アーツ %s 命中 %s（逐目标 %s）"
                % (caster, skill_id, tg, diffs))
    role_upd.setdefault(caster, {})["cp"] = _cp_add(conn, caster, CP_GAIN_ATTACK)
    # 演出位置：客户端 101 载荷的目标点优先（ArtCastState 算出的落点），
    # 没有就用第一个目标的账本位置
    if isinstance(point, dict) and point.get("x") is not None:
        pp = (int(point.get("x")), int(point.get("y")))
    else:
        pp = _order_pos(conn, tg[0])
    # ③⁶⁴：**原地释放**——魔法是全图射程，不用走到目标面前（用户报"放魔法时
    # 走到敌人面前"）。move_to 用施法者自己的位置（账本），target_point 仍是
    # 落点（演出的命中位置）。
    _st_map = {}
    for t in sorted(death_fx):
        _st_map.setdefault(t, []).append(_status_data(141, [0] * 6))
    # 被打倒的我方如果正处在"驱动中"，清掉咏唱账本并在伤害包里带
    # cancel_spell，客户端才会 RemoveSpellFx（否则驱动光圈/法术区域残留）。
    _cancel_orders = []
    for t in tg:
        if len(rh) > t and int(rh[t]) <= 0 and _spelling_del(conn, t):
            _cancel_orders.append(int(t))
    # 2026-11-02：アーツ自带的驱动解除（status 550；目前数据里主要是战技，
    # 这里一并兼容）
    _try_disrupt_spelling(conn, caster, skill_id, tg, None, _cancel_orders)
    try:
        _wb_after_boss_action(conn, caster)      # 行动结束被动（世界BOSS）
    except Exception:
        pass
    push_action(conn, caster, tg, int(skill_id),
                move_to=_enemy_pos(conn, caster), target_point=pp,
                damage=0, kill=False, role_update=role_upd, diffs=diffs,
                # AT 即死：被打倒的我方目标挂 status 141（fx5 光效）
                status_map=_st_map or None,
                cancel_orders=_cancel_orders or None,
                crit_orders=crit_orders or None,
                guard_orders=guard_orders or None,
                weak_orders=weak_orders or None,
                resist_orders=resist_orders or None,
                # 驱动时间在 205 已推；这里补释放后的 _delay 硬直
                advance=True,
                tarry=_apply_skill_tarry(conn, caster, skill_id,
                                         RA.skill_delay(skill_id)[0]),
                # 主行动 true：与客户端 AT 图标同步（见 _monday_boss_self_art_fire）
                main_skill=True)
    try:
        import game_server as _GS
        _GS.log("> [战斗] 敌 Order %s アーツ发动（skill %s）→ 我方 %s −%s"
                % (caster, skill_id, tg, dmg_show))
    except Exception:
        pass
    return True


def _apply_rengeki(conn, caster, target, hps, hp_after, dmg_float,
                   role_upd, events=None, cfg=None):
    """固定多段伤害：護るべき絆 6×STR×5（默认）或狂気追撃 6×AGL×3600。

    默认触发条件：**攻击クラフト/カウンター** 让对方发动了「戦闘不能回避」。
    cfg 非空时改为具名 buff 追撃：chance/hits/stat/mult/cp/label。
    返回造成的总伤害（0 = 未发动）。
    """
    fx = _fx_role(conn, caster)
    if cfg:
        chance = int(cfg.get("chance") or 0)
        hits_n = int(cfg.get("hits") or 6)
        mult = int(cfg.get("mult") or 5)
        stat = int(cfg.get("stat") or 6)
        cp_hit = int(cfg.get("cp") or 10)
        label = cfg.get("label") or "追撃"
    else:
        if not fx.get("rengeki"):
            return 0
        chance = int(fx.get("rengeki_chance") or 0)
        hits_n = int(fx.get("rengeki_hits") or 6)
        mult = int(fx.get("rengeki_mult") or 5)
        stat = 6
        cp_hit = int(fx.get("rengeki_cp") or 10)
        label = "護るべき絆"
    import random as _rr
    roll = _rr.random() * 100.0
    if roll >= chance:
        try:
            BLOG.status(
                conn, "%s 的「%s」判定：未发动"
                "（掷骰 %.1f ≥ %d%%）"
                % (_battle_name(conn, caster), label, roll, chance))
        except Exception:
            pass
        return 0
    efo = enemy_first_order(conn)
    i = int(target) - efo
    if not (0 <= i < len(hps)):
        return 0
    statv = _player_combat_attr(conn, caster, stat)
    per = max(1, int(round(statv * mult)))
    stat_label = {6: "STR", 13: "AGL"}.get(stat, "ATTR%d" % stat)
    total = 0
    hits = 0
    survive_hits = 0
    _cp = 0
    for _hit in range(hits_n):
        before = int(hps[i])
        if before <= 0:
            break
        # 2026-10-22 用户第 3 条：連撃每一 Hit 都是一次独立伤害。
        # 打空且敌仍有「戦闘不能回避」→ 消耗 1 层、HP 停 1，继续下一 Hit；
        # 层数耗尽 → 该 Hit 真正打倒（HP 0），剩余 Hit 不再结算。
        new = max(0, before - per)
        _surv = False
        if new <= 0 and _enemy_survive_take(conn, target):
            new = 1
            _surv = True
            survive_hits += 1
        applied = before - new
        hps[i] = new
        total += applied
        hits += 1
        _cp = _cp_add(conn, int(target), -cp_hit, show="loss")
        if events is not None:
            try:
                _rec = _enemy_survive_state(conn, int(target))
                _left = int(_rec.get("left") or 0)
                _sid = int(_rec.get("add") or 0)
            except Exception:
                _left, _sid = 0, 0
            # 2026-10-24：击杀那一下的飘字用完整固定伤害 per（不被剩余 HP
            # 截断）；被戦闘不能回避挡下（HP 停 1）时仍按实扣血量。
            events.append({"target": int(target), "hit": hits,
                           "damage": (int(per) if int(new) <= 0
                                      else int(applied)),
                           "hp": int(new),
                           "cp": int(_cp), "survived": bool(_surv),
                           "left": _left, "sid": _sid})
        try:
            BLOG.damage(
                conn, "%s 的「%s」 %d/%d Hit → %s：%d 固定伤害"
                "（%s×%d，无视减伤%s；HP %d → %d，CP → %d）"
                % (_battle_name(conn, caster), label, hits, hits_n,
                   _battle_name(conn, target), applied,
                   stat_label, mult,
                   "　[戦闘不能回避发动，HP 停 1]" if _surv else "",
                   before, new, _cp))
        except Exception:
            pass
        if new <= 0:
            break          # 回避层数耗尽，真正死亡
    if total:
        hp_after[int(target)] = int(hps[i])
        dmg_float[int(target)] = int(dmg_float.get(int(target), 0)) - total
        role_upd.setdefault(int(target), {})["hp"] = int(hps[i])
        role_upd.setdefault(int(target), {})["cp"] = _cp_get(conn, int(target))
        try:
            BLOG.status(
                conn, "%s 的「%s」发动（掷骰 %.1f < %d%%）："
                "目标 %s，%d Hit × %s×%d，合计 %d 伤害，CP-%d"
                "（其中 %d Hit 被戦闘不能回避挡下）"
                % (_battle_name(conn, caster), label, roll, chance,
                   _battle_name(conn, target), hits,
                   stat_label, mult, total,
                   hits * cp_hit, survive_hits))
        except Exception:
            pass
    return total


def on_player_attack(conn, strs, is_spell=False, auto=False,
                     skip_at_bonus=False):
    """客户端 101 Attack（或 103 Spell 转进来的）—— 手动战斗时玩家在 UI 上出了招。

    报文（PlayerBattle.Attack，全在 strings 桶，Order 都 **+1**）：
        strs[0] = JSON([攻击者 Order+1, ...])
        strs[1] = JSON([目标 Order+1, ...])
        strs[2] = JSON(skillId)
        strs[3] = JSON({"x":px,"y":py})   目标点

    服务器照单执行：扣目标血量 -> push_action 把这一手演出去。
    怪物血量账本在 conn.state["mob_hp"]（下标 = order - ENEMY_FIRST_ORDER），
    打完发**真实血量**出去 —— 客户端 AttackPerformCmd.OnDataUpdate 里
    先 UpdateRoleData（落地血量）再检查 `Hp <= 0 && !IsDeath` 记死亡，
    所以血到 0 就是死了，不需要额外的 kill 标记。

    is_spell=True 表示这一手来自 103（アーツ）—— quest 102 第 2 步的
    "普通攻击无效"规则放行；普通攻击（is_spell=False）伤害记 0。
    """
    # 2026-10-17 公会低減系（563xx）：每次单位动作前判定一次（前 3 回合 2%）。
    # 自动战斗的 111 入口已经判过一次，避免同回合抽两次。
    if not auto:
        guild_proc_tick(conn)
    import json as _j

    def _load(i, default):
        try:
            return _j.loads(strs[i]) if len(strs) > i else default
        except (ValueError, TypeError):
            return default

    attackers = _load(0, []) or []
    attackees = _load(1, []) or []
    skill_id = _load(2, PLAYER_ATK_SKILL) or PLAYER_ATK_SKILL
    _e0 = enemy_slot0()
    point = _load(3, {"x": _e0[0], "y": _e0[1]}) or {}
    if not attackers:
        return False

    caster = int(attackers[0]) - 1
    targets = [int(t) - 1 for t in attackees]
    # 清掉上一手可能残留的"回避演出排队"（本手重新收集）。
    conn.state.pop("_survive_ui_events", None)
    # 2026-10-22：玩家单位若中了气绝/石化/睡眠/冻结，也不许出招。
    # 正常客户端会发 111(AiMode=0) 走 on_action_request 的待機；这里兜底
    # 客户端仍发 101 的情况（与敌方 AI 同一条规则）。
    _pblock = _action_block_status(conn, caster)
    if _pblock:
        _bcase, _bname, _bsid = _pblock
        if not skip_at_bonus:
            _at_bonus_begin(conn, caster)
        _spelling_del(conn, caster)
        try:
            BLOG.action(
                conn, "%s（Order%d）中了「%s」（status %s）→ 本回合无法行动，待機"
                % (_battle_name(conn, caster), int(caster), _bname, _bsid))
        except Exception:
            pass
        conn.push(R.C_BATTLE, uint32=[[C2_WAIT], []], sint32=[[]],
                  strings=[[]])
        _push_end_turn(conn, caster)
        return True
    # 火曜世界BOSS：我方成功释放 フォルテ/ラ・フォルテ → BOSS 伤害 +10% 叠层
    try:
        _wb_on_player_buff_skill(conn, caster, skill_id)
    except Exception:
        pass
    # ---- 2026-10-25 用户第 2 条：目标侧解析 ----
    # 客户端 101 对支援/范围アーツ经常带 attackees=[]（只带点）；旧实现
    # 直接走"空挥"，或者沿用 103 之前选的敌方目标 → クレスト/ラ・フォルテ
    # 加到敌人身上。这里按 skill_targets 的 select 旗标重新解析：
    #   我方支援 → 自己/队友；敌方范围 → 点附近的敌人。
    _pend0 = _spelling_get(conn, caster)
    _tinfo0 = _skill_target_info(skill_id)
    _side0 = _target_side(_tinfo0["select"], _tinfo0["smaps"],
                          _tinfo0["cast"])
    _area0 = int(_tinfo0["area"])
    _smaps0 = int(_tinfo0["smaps"])
    # select=1/2/3 = 以自己为锚点（范围中心是施法者，不是点击点）；
    # 例 ホーリーブレス/セイクリッドブレス/グラールスフィア。
    _self_anchor0 = int(_tinfo0["select"] or 0) in (1, 2, 3)
    if not _is_enemy(conn, caster):
        _pt0 = point
        _anc = None
        if _pend0 and int(_pend0.get("skill") or 0) == int(skill_id):
            _pt0 = _pend0.get("point") or point
            if _area0 in (1, 2) and _pend0.get("target") is not None:
                try:
                    _anc = _order_pos(conn, int(_pend0["target"]))
                except (TypeError, ValueError):
                    _anc = None
        if _anc is None and _self_anchor0:
            _anc = _order_pos(conn, caster)
        if _side0 == "self":
            targets = [int(caster)]
        elif _side0 in ("ally", "both"):
            # 2026-10-25 用户第 1/3/4 条：客户端 101 已经给出命中列表
            # （单体回复=选中的人；ラ・クレスト/アースグロウ/アダマスガード
            # =范围判定的全部友军）。**以它为准**——旧实现用 103 存下的
            # 锚点重新解析，结果永远选到队首（或替补 Order5）。
            # 只有 attackees=[]（只带点）时才按点/锚点解析。
            #
            # ⚠️ 2026-11-01 用户实报「辅助魔法目标错」：单体（area 1/2）
            # 回复/辅助アーツ不能全信 101。实机 02:30:47 ティアラ：
            #   103 点 (7,11) = ティータ（Order2）的站位，服务器 103 解析
            #   目标 = Order2；轮到发动时客户端 101 的 attackees 却是
            #   [1] = リース（Order0）（ArtCastState.CastTargets 落到了
            #   队首），旧逻辑照 101 执行 → 回复挂给 Order0。
            # 单体技能在 103 吟唱时已锁定目标，应以 `_pend0.target` 为准；
            # 范围技（可能多人）仍用客户端命中列表。
            _pend_t = None
            if (_pend0 and int(_pend0.get("skill") or 0) == int(skill_id)
                    and _side0 == "ally" and _area0 in (1, 2)
                    and len(targets) <= 1):
                try:
                    _pend_t = int(_pend0.get("target"))
                except (TypeError, ValueError):
                    _pend_t = None
            if (_pend_t is not None and _pend_t >= 0
                    and _pend_t < len(player_starter_roles(conn))
                    and _named_order_alive(conn, _pend_t)):
                targets = [_pend_t]
            elif targets:
                if _side0 == "ally":
                    _nf0 = len(player_starter_roles(conn))
                    targets = [int(t) for t in targets
                               if 0 <= int(t) < _nf0]
            else:
                _rt0 = _resolve_skill_targets(conn, caster, skill_id,
                                              _pt0, [], anchor=_anc)
                if _rt0:
                    targets = _rt0
        elif not targets:
            # 敌方目标（select/cast=64 等）。2026-10-25 用户第 4 条：
            # アイシクルエッジ 打敌人却"范围内无目标，空挥"——アーツ发动时
            # 客户端 101 经常 attackees=[]（只带目标点）。103 吟唱时已经选过
            # 目标，优先用待发动账本；再不行按范围/最近敌人兜底。
            # ⚠️ 只在「アーツ发动」时兜底：普通攻击点空地（attackees=[]）
            # 仍保持原版的空挥，不能自动吸附到最近的敌人。
            _art_fire0 = (bool(_pend0)
                          and int(_pend0.get("skill") or 0) == int(skill_id))
            _ft0 = None
            if _art_fire0:
                try:
                    _ft0 = int(_pend0.get("target"))
                except (TypeError, ValueError):
                    _ft0 = None
            if (_ft0 is not None and _is_enemy(conn, _ft0)
                    and _named_order_alive(conn, _ft0)):
                targets = [_ft0]
            elif _smaps0 and _area0 != 1:
                _rt0 = _resolve_skill_targets(conn, caster, skill_id, _pt0,
                                              [], anchor=_anc)
                if _rt0:
                    targets = _rt0
            elif _art_fire0:
                # 单体：点附近的存活敌人（点在敌人身上 = 该敌人，点空 = 最近）
                _alive0 = [int(_o) for _o in enemy_orders(conn)
                           if _named_order_alive(conn, _o)]
                _near0 = (_nearest_order(conn, _alive0,
                                         (point.get("x"), point.get("y")))
                          if _alive0 else None)
                if _near0 is not None:
                    targets = [int(_near0)]
    # ③⁶⁷ 支援系战技（月光蝶 power=0，skill_target 149 自身系）：客户端可能
    # 不带攻击对象——有附加效果且非攻击技时放行，目标回退自身。
    _adds0 = _skill_adds().get(str(int(skill_id))) or []
    # 2026-11-01：CP 最大（200）时施放 S技的追加效果。必须在 CP 消耗前
    # 取值（「CP最大時に使用すると」= 施放瞬间满 CP）。
    _cp_at_use = _cp_get(conn, int(caster))
    _cp_max_use = bool(_cp_at_use >= CP_MAX
                       and not _is_enemy(conn, caster))
    _cpmax_full_heal = bool(_cp_max_use
                            and int(skill_id) in _CPMAX_FULL_HEAL_SKILLS)
    if _cp_max_use:
        _cp_extra = _cpmax_extra_adds(skill_id)
        if _cp_extra:
            _adds0 = list(_adds0) + _cp_extra
            try:
                _status_log(
                    conn, "> [状态] CP 最大（%d/%d）施放 S技「%s」："
                          "追加 status %s（DEF+30%%/5回合%s）"
                    % (_cp_at_use, CP_MAX, _battle_skill_name(skill_id),
                       [int(x[0]) for x in _cp_extra],
                       "，STR/ATS+25%/3回合"
                       if int(skill_id) in _CPMAX_STR_ATS_SKILLS else ""))
            except Exception:
                pass
        if _cpmax_full_heal:
            try:
                _status_log(
                    conn, "> [状态] CP 最大（%d/%d）：S技「%s」HP 完全回复"
                    % (_cp_at_use, CP_MAX, _battle_skill_name(skill_id)))
            except Exception:
                pass
    # 2026-10-27 用户第 2 条：撤销 2026-10-22 临时加的「龙爪斩附带炎伤/
    # DEF DOWN 99 回合」测试效果（只保留 132211 的 _kbDistance 牵引）。
    _meta0 = _battle_meta().get(str(int(skill_id))) or [100]
    _support = bool(_adds0) and float(_meta0[0] or 0) <= 0
    # 2026-10-25 用户第 1/2 条：**辅助/回复技不造成伤害**。
    #   * コバルトスフィア（164）power=0 的妨害 → 旧代码走 max(1) 伤害，
    #     还触发"命中敌人 CP+10"；
    #   * formulaType=1（回復/補助）也一律不进入伤害结算。
    try:
        _no_dmg_skill = (int(_meta0[2] or 0) == 1
                         or float(_meta0[0] or 0) <= 0)
    except (TypeError, ValueError, IndexError):
        _no_dmg_skill = False
    # 2026-11-01 用户实报「艾莉大招回血、复活都丢失」（オーラレイン）：
    # skill_adds 的 status 538（case 1057 Resurrect）参数是
    # [hpType,hpVal,epType,epVal,cpType,cpVal]，属于**回复/复活**，
    # 不是纯状态。客户端 Select/Cast 旗标含 SelfTeamDeaths，但 101 的
    # attackees 可能漏掉战斗不能的队友；这里按技能附加补齐全部先发
    # 友军（含死者），后续回复/复活结算与 status 538 都覆盖到。
    try:
        _has_res = any(
            int(_status_cases().get(str(int(_a))) or 0) == 1057
            for _a, _p, _r in (_adds0 or []))
        _cast_res = int((_tinfo0 or {}).get("cast") or 0)
        # 只对「含 SelfTeamDeaths(8) 的复活技」补齐队伍（128461 cast=15）
        if _has_res and (_cast_res & 8) and not _is_enemy(conn, caster):
            _n_party = len(player_starter_roles(conn))
            for _o in range(_n_party):
                if int(_o) not in targets:
                    targets.append(int(_o))
    except Exception:
        pass
    if not targets and _support:
        targets = [caster]
    elif not attackees and not targets:
        # 2026-10-22 用户："约修亚的雷光击在范围内没有敌人的时候点击卡住"。
        # 客户端在"范围内无敌人"时仍会发 101（attackees=[]），但 RPCAttack
        # 必须收到 203+225+226（事件 3）才会结束演出；旧实现直接 return
        # False → 服务器不回任何包 → 客户端永远等，点一下就卡死。
        # 空挥：回一条没有 attackees 的攻击演出，照常结束本回合。
        if not skip_at_bonus:
            _at_bonus_begin(conn, caster)
        # 2026-11-01 用户第 2 条：アーツ目标在吟唱期间死亡时，客户端
        # ArtCastState 的 GetHitTargets() 回空表 → 101 attackees=[]。
        # 这里必须把待发动账本清掉，否则本手结束、账本残留，下一次
        # 同技能会被误判成"发动"（EP 已扣但状态机已重置）。
        if _pend0 and int(_pend0.get("skill") or 0) == int(skill_id):
            _spelling_del(conn, caster)
        _apos = _order_pos(conn, caster)
        _apt = (int(point.get("x", _e0[0])), int(point.get("y", _e0[1])))
        push_action(conn, caster, [], int(skill_id), _apos, _apt,
                    damage=0, kill=False, diffs={}, main_skill=True,
                    tarry=RA.skill_delay(int(skill_id))[0])
        try:
            BLOG.action(conn, "%s（Order%d）使用「%s」（%s）→ 范围内无目标，空挥"
                        % (_battle_name(conn, caster), int(caster),
                           _battle_skill_name(skill_id), int(skill_id)))
        except Exception:
            pass
        return True
    # 金曜 docx：指定 BUFF 解除对应能力低下 / 攻击型导力魔法解除 DEX 降低
    try:
        _wb_friday_cleanse_on_skill(conn, caster, skill_id, targets)
    except Exception:
        pass

    # ---- ③⁶¹ アーツ发动：不是普攻 —— 是本单位之前"吟唱开始"存下的アーツ，
    #      时间轴轮到后由客户端 ArtCastState 自动发 101（skill=同一アーツ）。
    #      命中判定：skill 与该 Order 的待发动记录一致。 ----
    pend = _pend0
    is_art_fire = bool(pend) and int(pend.get("skill") or 0) == int(skill_id)
    if is_art_fire:
        _spelling_del(conn, caster)

    # ---- ③⁶¹ 敌方单位发动的アーツ（101 由客户端 ArtCastState 代发）----
    if _is_enemy(conn, caster):
        if is_art_fire and _monday_is_boss(conn, caster):
            _prof = _wb_profile(conn) or {}
            if int(skill_id) in (121, 123) \
                    or int(skill_id) in (_prof.get("self_arts") or {}):
                return _monday_boss_self_art_fire(conn, caster,
                                                  int(skill_id))
        return _enemy_art_fire(conn, caster, int(skill_id), targets, point)

    # 封技（case 1024）/封魔（case 1025）：客户端菜单会锁，但服务器也兜底。
    # ⚠️ 2026-10-22 用户实报"敌人被封技了却还是能普攻"：封技的官方说明是
    # 「攻撃とクラフト、Sクラフトが使用不能」（text 75543）——**普攻也禁用**，
    # 不是只封印战技。アーツ（封魔是另一条）与道具/移动不受影响。
    # 反击是服务器自动结算的被动演出，不经过 101，不受此限。
    _is_art_action = bool(is_spell or is_art_fire)
    _block_arts = (_status_has_case(conn, caster, 1025)
                   or _named_flag(conn, caster, "block_arts"))
    _block_all = _status_has_case(conn, caster, 1024)
    _block_craft = (_block_all
                    or _named_flag(conn, caster, "block_craft"))
    _is_normal = int(skill_id) in (8012, 8013)
    if _block_arts and _is_art_action:
        return _force_status_wait(conn, caster,
                                  "中了「封魔」（status 105 / case 1025）")
    if not _is_art_action and _block_craft and (_block_all or not _is_normal):
        return _force_status_wait(conn, caster,
                                  "中了「封技/クラフト使用不可」"
                                  "（status 104 / case 1024）")

    # wa148 战斗日志：玩家/自动这一手用什么技能、打谁
    try:
        _verb = "发动アーツ" if (is_art_fire or is_spell) else "使用"
        BLOG.action(conn, "%s（Order%d）%s「%s」（%s）→ 目标：%s"
                    % (_battle_name(conn, caster), caster, _verb,
                       _battle_skill_name(skill_id), int(skill_id),
                       " / ".join("%s（Order%d）"
                                  % (_battle_name(conn, t), t)
                                  for t in targets) or "无"))
    except Exception:
        pass

    # ---- 敌方抢S：出手前先看有没有敌方要插队（2026-10-12 深夜12）----
    # ⚠️ 必须在玩家这一手的伤害/CP 结算**之前**判定 —— 否则"这一击把怪打到
    # 100 CP"会当场触发抢S，演出顺序变成怪抢在"把它打满的那一击"前面放 S技
    # （逻辑颠倒）。原版手感：攒满后在你**下一手**抢。
    # AT 奖励：这一手是新回合。**必须在抢S判定之前**——Guard/Critical
    # 是本回合队首的奖励，先挂上才能让接下来敌方抢S吃到 Guard
    # （2026-10-22 用户实报：黎恩抢S在 Guard 回合，我方没 guard 住）。
    if not skip_at_bonus:
        _at_bonus_begin(conn, caster)
    extra_infos = []
    intr = _enemy_interrupt(conn)
    if intr:
        extra_infos.append(_interrupt_info(conn, intr[0], intr[1]))
        # 2026-10-12 深夜13：抢S演出——先推 210 SBreak[1, 敌Order]：
        #   打过 sbreak-fx 补丁的客户端会把该敌的 AT 卡片提到时间轴最顶端
        #   （TimeLineManager.SBreak → 模型 Delay=-1 重排 + 视图头像归位）；
        #   未打补丁的客户端只是把 IsSbreaking 旗标置一下（下一个 203 清掉，
        #   无副作用）。⚠️ 这个 210 必须在动作包（203/225/226）之前发出。
        conn.push(R.C_BATTLE, uint32=[[C2_SBREAK], []],
                  sint32=[[1, int(intr[0])]], strings=[[]])
        # S技消耗该敌的 AT 回合位（原版：抢S后计量归位）——把它的 delay 推进，
        # 别让它抢完立刻又轮到。
        _advance_atb(conn, intr[0], RA.skill_delay(intr[1])[0],
                     use_bonus=False)
        try:
            import game_server as _GSi
            _GSi.log("! [战斗] 敌方抢S：Order %s 抢放技能 %s（在玩家 %s 这一手之前演）"
                     % (intr[0], intr[1], caster))
            BLOG.action(
                conn, "%s（Order%d）抢放 S 技「%s」（%s），插在 %s 这一手之前"
                % (_battle_name(conn, intr[0]), int(intr[0]),
                   _battle_skill_name(intr[1]), int(intr[1]),
                   _battle_name(conn, caster)))
        except Exception:
            pass

    # 2026-10-22 用户实报：谢莉在敌方抢S中已经受到致死伤害，却还放出了
    # 这一手战技、动作结束才倒下。抢S 的伤害已经结算/滞留了，这里再查
    # 一次出手者 HP：已倒下 → 取消本手伤害，只播抢S + 一个 100000 空收尾。
    if intr:
        _rh_now = conn.state.get("role_hp") or []
        if 0 <= int(caster) < len(_rh_now) and int(_rh_now[caster]) <= 0:
            _cpos = _order_pos(conn, caster)
            push_action(
                conn, caster, [], 100000, _cpos,
                (int(point.get("x", _cpos[0])),
                 int(point.get("y", _cpos[1]))),
                damage=0, kill=False, diffs={}, extra_infos=extra_infos,
                # 100000 的 _delay = 0：主行动只让客户端弹一格 AT 图标，
                # 不推进时间轴（main_skill=false 会让图标与效果错位）。
                main_skill=True, status_tick=False, tarry=0)
            try:
                BLOG.action(
                    conn, "%s（Order%d）在敌方抢S中倒下 → 本手取消"
                    % (_battle_name(conn, int(caster)), int(caster)))
            except Exception:
                pass
            return True

    # 混乱（1042）：即使是玩家手动选的招，也强制改为随机行动。
    if _status_has_case(conn, caster, 1042):
        return _confused_act(conn, caster)

    # 2026-10-22 演出拆分：本手内的「戦闘不能回避」发动先记事件，稍后按
    # 主攻击 / 連撃第1轮 / 第2轮 / 总结分别随攻击包更新图标（动画结束时）。
    conn.state["_survive_ui_events"] = []

    mobs = _battle_mobs(conn)
    hps = conn.state.get("mob_hp")
    if hps is None:
        n = len(mobs["roles"])
        hps = _initial_mob_hps(conn, n)
        conn.state["mob_hp"] = hps

    # 记录这一手的类型：quest 102 第 2/3 步按「アーツ击破 / クラフト击破」计数。
    # 103 = アーツ；101 + 非普攻技能 id = クラフト；其余算普通攻击。
    # ⚠️ 2026-10-26：アーツ的命中结算也会走 101（先 103 吟唱），必须把
    # is_art_fire / skill_cost.sub_type 3/4 都认成 arts，否则会被 quest102 的
    # 「普攻无效」弹开（实机：103 吟唱 180 → 101 结算时 is_spell=False）。
    _is_arts = is_spell or is_art_fire or _is_arts_skill(skill_id)
    if _is_arts:
        conn.state["last_hit_kind"] = "arts"
    elif int(skill_id) not in (8012, 8013):
        conn.state["last_hit_kind"] = "craft"
    else:
        conn.state["last_hit_kind"] = "normal"

    # ③⁷⁹g 護るべき絆系：使用クラフト时给味方全体刷微笑（arts 不算 craft；
    # 御伽語り的战斗开始版在 passive_inject 里挂）。
    try:
        if (not _is_arts) and int(skill_id) not in (8012, 8013):
            _fx_c = _fx_role(conn, caster)
            if _fx_c.get("smile_on_craft"):
                _smile_apply(conn, caster,
                             reason="使用战技「%s」（護るべき絆系 Passive）"
                                    % _battle_skill_name(skill_id),
                             during_action=True)
    except Exception:
        pass

    # quest 102 第 2 步：普通攻击无效（只有アーツ能打动）——伤害记 0，血不减
    arts_only = (not _is_arts) and _quest_arts_only(conn)
    if arts_only:
        try:
            import game_server as GS
            GS.log("> [主线102] 普通攻击被弹开（本步只能用アーツ/魔法）")
        except Exception:
            pass

    # ③⁶² 正常伤害：逐目标按设计表实算（普攻/クラフト/S技/アーツ 同一条路，
    # 大小由 skill 的 power/atkType + 双方属性决定，见 player_damage）；
    # 飘字改走 diffs（逐目标各自的伤害），不再用均一的 -damage。
    # 133591：出招前判定「瞬迅剣・改」必暴击
    try:
        _text_on_use_pre(conn, caster, skill_id)
    except Exception:
        pass
    hp_after = {}
    dmg_float = {}          # {order: -伤害} —— attack_info 的逐目标飘字
    efo = enemy_first_order(conn)
    _turn_dmg = 0
    _crit = _at_bonus_flag(conn, caster, "at_crit_actor")
    # ③⁸⁷：我方固定伤害模式下 AT Critical 不再 ×1.5（保证每击正好 X）
    if _fixed_damage_mode(conn).get("self") is not None:
        _crit = False
    _death = _at_bonus_flag(conn, caster, "at_death_actor")
    # ③⁸⁰ 続16（2026-10-18 用户："AT奖励的即死光效要挂上去"）：
    # 被 AT 即死秒杀的目标挂 status 141（即死，_fx=5 的死亡光效，与爆雷符
    # 132231 的 case 1056 同一个 status）。走 attackees_info.status 通道
    # （客户端 AttackPerformCmd.OnEndFx → Doll.AddStatusFx(5)）。
    _at_death_fx = set()
    # ③⁷⁹f（2026-10-17 用户口径）：Guard 不是"防御型 buff"，而是给**拿到
    # Guard 的这个单位**的负面效果——轮到它这一回合，它出手打谁，谁就必定
    # guard（伤害 0）。即 Guard 旗标挂在**攻击者**身上，不是目标身上。
    _self_guard = _at_bonus_flag(conn, caster, "at_guard")
    crit_orders = set()
    guard_orders = set()
    weak_orders = set()
    resist_orders = set()
    survived_targets = set()
    miss_targets = set()
    # ---- ③⁸⁶ 回复クラフト/回复アーツ（Skill.IsInjured=false）----
    # 2026-10-25 用户第 1 条："媞妲的回复战技没有效果"。
    # 设计表 `_formulaType=1` 且 `_power>0` 的技能是回复技（例 122233
    # バイタルカノン Ⅲ：power 210 / atkType 0 / target 174 / delay 25）。
    # 旧实现只走伤害循环：友方目标下标 < enemy_first_order 被整段跳过，
    # 既不回复也不飘字。回复量 = 最终 STR/ATS（同 atkType）× power/100
    # × 713/714 回复量倍率；不加乱数、不减防、不打 MISS。技能说明
    # 「全状態異常/能力低下を解除」→ 每个被回复目标顺手清 debuff。
    _is_heal_skill = False
    try:
        _is_heal_skill = (len(_meta0) > 2
                          and int(_meta0[2] or 0) == 1
                          and float(_meta0[0] or 0) > 0)
    except (TypeError, ValueError, IndexError):
        _is_heal_skill = False
    if _is_heal_skill or _no_dmg_skill:
        # 2026-10-25 用户第 4 条：回复类 S 技不应被 AT Guard 抵销。
        # Guard 只对"造成伤害的攻击"生效；回复/辅助直接清掉本回合旗标。
        _self_guard = False
    if _is_heal_skill and not arts_only:
        _rh_h = conn.state.setdefault("role_hp", [])
        _rmx_h = conn.state.get("role_hp_max") or []
        # 回复战技也走同一入口；增强表已排除回复/辅助，保持原值。
        _hp_power = _skill_power(conn, skill_id)
        _hp_magic = bool(_meta0[1]) if len(_meta0) > 1 else False
        _hp_atk = _player_combat_attr(conn, caster, 8 if _hp_magic else 6)
        _hp_gain = _heal_gain(conn, caster)
        for _ht in targets:
            _ht = int(_ht)
            if _ht >= efo or not (0 <= _ht < len(_rh_h)):
                continue
            _hcur = int(_rh_h[_ht] or 0)
            if _hcur <= 0:
                continue            # HP回復不复活（复活走 status 538）
            _hval = max(0, int(round(_hp_atk * _hp_power / 100.0 * _hp_gain)))
            if _crit:
                _hval = int(round(_hval * 1.5))
                crit_orders.add(_ht)
            _htop = int(_rmx_h[_ht]) if _ht < len(_rmx_h) else 0
            _hnew = _hcur + _hval
            if _htop > 0:
                _hnew = min(_htop, _hnew)
            _happlied = _hnew - _hcur
            if _happlied <= 0:
                continue
            _rh_h[_ht] = _hnew
            hp_after[_ht] = _hnew
            dmg_float[_ht] = _happlied
            conn.state["role_hp"] = _rh_h
            if _hp_magic:
                _wb_heal_steal(conn, _happlied, _ht)
            try:
                _hname = _battle_skill_name(skill_id)
            except Exception:
                _hname = str(skill_id)
            _clear_debuff_statuses(conn, _ht,
                                   reason="回复技能「%s」" % _hname)
            try:
                BLOG.system(
                    conn, "%s（Order%d）的「%s」回复 %s（Order%d）HP +%d"
                          "（%d → %d）"
                    % (_battle_name(conn, caster), int(caster), _hname,
                       _battle_name(conn, _ht), _ht, _happlied,
                       _hcur, _hnew))
            except Exception:
                pass
    # ---- ③⁹¹ アナライズ（情報分析，skill 360/1360）----
    # 设计原效果：補助・単体・敵の情報を解析（power=0）——**不造成伤害**。
    # 客户端效果 = AttackeeInfo.show_mob_info → DamageArgs.IsWatch →
    # WatchPerformCmd.Show(defender, visible:true)（敌人情报卡，数值全显示）。
    # 同时把目标登记进魔獣図鑑 watch，让手帐「情報記録数」同步。
    _observe = _observe_add(skill_id)
    _observe_targets = set()
    if _observe and not arts_only:
        _observe_targets = {int(t) for t in targets if int(t) >= efo}
        try:
            import battlestats as _BSobs
            for _ot in sorted(_observe_targets):
                _BSobs.watch_role(conn, _battle_role_of(conn, _ot))
        except Exception:
            pass
        try:
            BLOG.status(
                conn, "%s（Order%d）的「%s」解析了 %s 的情报"
                      "（不造成伤害；魔獣図鑑登录 + 情报卡）"
                % (_battle_name(conn, caster), int(caster),
                   _battle_skill_name(skill_id),
                   " / ".join(_battle_name(conn, t)
                              for t in sorted(_observe_targets)) or "无"))
        except Exception:
            pass
    # 2026-10-29 装备改造特殊词条：本手统一读取一次。
    _eq_tb = _eq_trait_bonus(conn, caster)
    conn.state.pop("eq_crit_chain_this_action", None)
    import random as _eqr
    for t in targets:
        if _observe:
            # 情報分析没有伤害：跳过命中/伤害/飘字（HP/CP 都不动）。
            continue
        i = t - efo
        if 0 <= i < len(hps):
            if _no_dmg_skill:
                # 辅助/回复技：不掷命中、不造成伤害、不飘伤害数字；
                # 附加状态仍由下面的 _adds0 块结算。
                hp_after[t] = int(hps[i])
                continue
            _pcrit = False
            _elem = 0
            # 2026-10-22 用户第 3 条：命中判定（只对敌方目标；友方回复/
            # 支援技不掷）。MISS 时 is_hit=false，客户端飘 MISS、不扣血。
            if t >= efo and not arts_only:
                _hit_ok, _hit_pct = roll_hit(conn, caster, t, skill_id)
                if not _hit_ok:
                    miss_targets.add(t)
                    hp_after[t] = int(hps[i])
                    dmg_float[t] = 0
                    continue
            if arts_only:
                d = 0
            else:
                d, _pcrit, _elem = player_damage(
                    conn, caster, int(skill_id), t)
                if _pcrit:
                    crit_orders.add(t)       # ③⁷⁹g 被动クリティカル
                if _elem > 0:
                    weak_orders.add(t)
                elif _elem < 0:
                    resist_orders.add(t)
                # 木曜 80% 物理闪避 → 客户端飘 MISS（而不是 0 伤害）
                if int(d) <= 0 and int(t) in (
                        conn.state.get("_wb_evade_orders") or set()):
                    miss_targets.add(t)
                    hp_after[t] = int(hps[i])
                    dmg_float[t] = 0
                    _status_log(conn, "> [世界BOSS] 木曜 闪避 → "
                                      "Order %s MISS" % int(t))
                    continue
            if _crit and not arts_only:
                d = int(round(d * 1.5))          # AT 奖励 Critical ×1.5
                crit_orders.add(t)
            if _self_guard:
                # 攻击者带 Guard → 这一手被目标 guard（伤害 0，演出 is_guard）
                d = 0
                crit_orders.discard(t)
                guard_orders.add(t)
                try:
                    _status_log(conn, "> [AT奖励] Guard 生效：Order %s 的攻击"
                                      "被 Order %s guard（%s）"
                                % (caster, t, skill_id))
                except Exception:
                    pass
            elif _death and not arts_only and int(hps[i]) > 0:
                # AT 奖励 即死：一撃で HP 0 + status 141 的死亡光效。
                # 2026-10-25 用户第 2 条（"世界BOSS 两次被即死死掉"）：
                # 即死無効（200001 有効率 0 → 抵抗率 100）必须也挡住 AT 即死。
                # AT 奖励本身是"必杀"奖励，只被**完全免疫**挡下；部分有効率
                # （普通杂鱼组 200001=30%）不掷骰，保持必中手感。
                _ich = _status_resist_chance(conn, t, 141, 1056)
                if _ich >= 100.0:
                    resist_orders.add(t)
                    _status_log(
                        conn, "> [AT奖励] 即死对 Order %s 无效"
                              "（即死耐性 %s%%）→ 只结算普通伤害"
                              % (t, int(_ich)))
                else:
                    d = int(hps[i])
                    # 月曜 docx：即死只能把 HP 削减到 20%（不能直接秒杀）
                    _dcap = _wb_instant_death_cap(conn, t, d)
                    if _dcap != d:
                        _status_log(
                            conn, "> [世界BOSS] 月曜 即死只能削减至 20%%"
                                  "（伤害 %s → %s）" % (d, _dcap))
                        d = _dcap
                    if d > 0:
                        _at_death_fx.add(t)
                        _status_log(
                            conn, "> [AT奖励] Order %s 的即死效果：目标 %s 被秒杀"
                                  % (caster, t))
            # 2026-10-29 改造词条：爆燃（3 层灼熱引爆）/ 余燼 / 延焼。
            _eq_burn = _eq_burn_entry(conn, t)
            _eq_had_burn = bool(_eq_burn)
            _eq_stacks = int(_eq_burn.get("eq_stacks") or 0) if _eq_burn else 0
            if _eq_tb.get("burn_detonate") and _eq_stacks >= 3 \
                    and t >= efo and t not in guard_orders \
                    and int(d) > 0 and not arts_only:
                _det = int(round(_eq_trait_atk(conn, caster) * 2.5))
                d = int(d) + _det
                _eq_burn_clear(conn, t)
                _eq_burn = None
                _status_log(
                    conn, "> [改造词条] 爆燃：Order %s 的 3 层灼熱引爆"
                          "（+%s 伤害）" % (t, _det))
            # ③⁷⁸：レイド积分只计**实际扣掉的血**（超伤不计）——此前打 5733 血的
            # 怪一发 28268 记 28268，“打死后分数不对”。
            _before = int(hps[i])
            _survived = False
            if _before > 0 and int(d) >= _before:
                _survived = _enemy_survive_take(conn, t)
            if _survived:
                hps[i] = 1
                survived_targets.add(t)
            else:
                hps[i] = max(0, _before - int(d))
            _applied = _before - hps[i]
            hp_after[t] = hps[i]
            # 2026-10-24 用户："击杀对手时，对手有多少血伤害就跳多少，不应该
            # 这样，伤害跳字不应该有敌方血量的限制"。跳字用**计算伤害 d**；
            # 只有"实扣血量"（_applied）进 HP 账本/积分/CP 判定。
            # 目标被戦闘不能回避挡下（HP 停 1）时仍按实扣血量显示，避免出现
            # "飘 9999 但血条只掉 1999"的演出（那不是击杀）。
            dmg_float[t] = (-int(d) if (_before > 0 and int(hps[i]) <= 0)
                            else -_applied)
            if _applied > 0:
                _wake_sleep_on_damage(conn, t, _applied)
            _turn_dmg += _applied
            # 2026-10-29 改造词条：命中触发。
            if t >= efo and _applied > 0 and t not in guard_orders:
                if _eq_tb.get("burn_chance") \
                        and _eqr.random() * 100.0 < float(
                            _eq_tb.get("burn_chance") or 0):
                    _eq_burn_apply(conn, caster, t)
                if _eq_tb.get("crit_chain") and t in crit_orders \
                        and not conn.state.get("eq_crit_chain_this_action"):
                    if _eqr.random() < 0.30:
                        _eq_cp = 30 if _eq_had_burn else 15
                        _cp_add(conn, caster, _eq_cp)
                        conn.state["eq_crit_chain_this_action"] = True
                        _status_log(
                            conn, "> [改造词条] 連鎖会心：Order %s 暴击"
                                  " → CP+%s" % (caster, _eq_cp))
                # 击杀时：余燼回 CP / 延焼扩散 / 清灼熱。
                if _before > 0 and int(hps[i]) <= 0 and _eq_had_burn:
                    if _eq_tb.get("burn_ember"):
                        _eq_ember = 20 if _eq_tb.get("burn_detonate") else 10
                        _cp_add(conn, caster, _eq_ember)
                        _status_log(
                            conn, "> [改造词条] 余燼：Order %s 的灼熱目标"
                                  "死亡 → CP+%s" % (caster, _eq_ember))
                    if _eq_tb.get("burn_spread"):
                        for _ot in enemy_orders(conn):
                            _ot = int(_ot)
                            if _ot == t or not _named_order_alive(conn, _ot):
                                continue
                            _eq_burn_apply(conn, caster, _ot, 1)
                        _status_log(
                            conn, "> [改造词条] 延焼：灼熱目标死亡 → 扩散")
                    _eq_burn_clear(conn, t)
                # 疾風共鸣 II：击杀后 AT+15。
                if _before > 0 and int(hps[i]) <= 0 \
                        and _eq_tb.get("wind_kill_at"):
                    conn.state["eq_at_extra"] = int(
                        conn.state.get("eq_at_extra") or 0) \
                        + int(_eq_tb["wind_kill_at"])
                    _status_log(conn, "> [改造词条] 疾風共鸣：击杀 → AT+%s"
                                % int(_eq_tb["wind_kill_at"]))
            try:
                _flags = []
                if t in guard_orders:
                    _flags.append("Guard（伤害归 0）")
                if t in crit_orders:
                    _flags.append("暴击×1.5")
                if t in weak_orders:
                    _flags.append("弱点")
                if t in resist_orders:
                    _flags.append("抗性")
                if _survived:
                    _flags.append("戦闘不能回避发动（HP 停 1）")
                if t in _at_death_fx:
                    _flags.append("AT 奖励即死")
                if arts_only:
                    _flags.append("本步普通攻击无效")
                BLOG.damage(
                    conn, "%s → %s：造成 %d 伤害%s（HP %d → %d）%s"
                    % (_battle_name(conn, caster), _battle_name(conn, t),
                       int(d),
                       ("（实际扣血 %d）" % _applied
                        if int(d) != _applied else ""),
                       _before, int(hps[i]),
                       ("　[" + " / ".join(_flags) + "]") if _flags else ""))
            except Exception:
                pass
    # 2026-10-24 用户第 4 条：ビーチの熱戦/潜入捜査（敵全体 Passive）
    # 第 2 条——クラフト造成伤害、或攻击目标回避成功时，概率解除**敌方**
    # 戦闘不能回避 + 敌方全体 CP-N。只在敌方身上结算。
    _beach_proc = _enemy_scope_proc_info(conn, caster)
    if _beach_proc:
        _is_craft_skill = ((not is_spell) and (not is_art_fire)
                           and (_skill_type_of(skill_id) == 2
                                or _is_scraft_skill(skill_id)))
        _did_dmg_enemy = any(
            int(dmg_float.get(t) or 0) < 0
            for t in targets if int(t) >= efo)
        if _is_craft_skill and (_did_dmg_enemy or miss_targets):
            _apply_enemy_scope_proc(conn, caster, _beach_proc, role_upd)
    # 2026-10-22 用户第 3 条：我方 MISS 且敌人在其普攻射程内 → 敌方普攻反击
    # （必中）。每条反击是主攻击之后的独立演出 info。
    _counter_infos = []
    for _ct in sorted(miss_targets):
        _ci = enemy_counter_info(conn, _ct, caster)
        if _ci is not None:
            _counter_infos.append(_ci)
    # ③⁷⁹p（2026-10-18）：微笑系「AT+15 / CP+30」按技能原文——
    # 「通常攻撃/攻撃クラフト/アーツを使用して**敵にダメージを与えると**、
    # 自身にAT+15、CP+30」：必须是**攻击/战技(含S技)/魔法命中敌人造成伤害**
    # （支援技/被弹开/打空不触发）。旧实现的伤害门槛是对的；真正的问题是
    # ①AT+15 在延迟前扣（已改到 push_action 的 at_shift，延迟算完后扣）；
    # ②城镇/挑战战里助っ人被错误算进队伍导致目标 order 错位、攻击打不到
    # 敌人（见 player_starter_roles 的 ③⁷⁹p）；③没有飘字/光效。
    # 一次行动只算一次（不随命中目标数增加）。
    # 133591 プリズムキャリバー AT / 142191 战技魔法后 AT15 标记
    try:
        _text_on_use_post(conn, caster, skill_id, _turn_dmg > 0)
    except Exception:
        pass
    # ③⁸⁵ Command 具名 debuff（煽動/撃鉄/スプリングショット/マッドネス
    # スマイル 等）：命中造成伤害或（部分）被 Guard 时结算。
    try:
        _cmd_hits = [t for t in targets
                     if int(dmg_float.get(t, 0)) < 0]
        _command_named_signal(conn, caster, skill_id,
                              hit_orders=_cmd_hits,
                              guard_orders=guard_orders)
    except Exception:
        pass
    _smile_cp = 0
    _smile_at = 0
    _smile_pi = None        # 主攻击后的 8057 演出 info（稍后挂 CP+30 飘字）
    _sm = _smile_info(conn, caster)
    # 2026-10-22 用户裁定（全局知识）：**S技也属于战技**——微笑/連撃等
    # 「通常攻撃/攻撃クラフト/アーツ」条件对 S技同样成立。
    if _sm and _turn_dmg > 0:
        _sid, _sdmg, _sat, _scp = _sm
        _smile_at = int(_sat)
        _smile_cp = int(_scp)
        _status_log(conn, "> [状态] 微笑效果：Order %s 使用技能 %s 造成伤害 → "
                          "AT+%s / CP+%s" % (caster, skill_id, _sat, _scp))
    # 说明文本「敵にダメージを与えると CP+N、AT+M」（163311/163348 系）
    _fxc = _fx_role(conn, caster)
    _te_cp = int(_fxc.get("on_damage_cp") or 0)
    _te_at = int(_fxc.get("on_damage_at") or 0)
    _te_cp += int((_named_buff_agg(conn, caster).get("on_damage_cp") or 0))
    if _turn_dmg > 0 and (_te_cp or _te_at):
        # role_upd 在本函数后段才建立，CP 部分留到「命中 +10」块一起结算
        _smile_at += _te_at
        _status_log(conn, "> [被动] 说明文本：Order %s 造成伤害 → "
                          "CP+%s / AT+%s" % (caster, _te_cp, _te_at))
    if _turn_dmg > 0:
        try:
            _named_buff_trigger(conn, caster, "on_damage", skill_id)
            _named_buff_trigger(conn, caster, "on_damage_or_hurt", skill_id)
        except Exception:
            pass
    # 125541 系：与伤害时目标敌 CP-30、自身 AT+（味方全体 → 算上 aura）
    _fxc_pt = _fx_party_at(conn, caster)
    _edc_cp = (int(_fxc.get("on_damage_enemy_cp") or 0)
               + int(_fxc_pt.get("on_damage_enemy_cp") or 0))
    _edc_at = (int(_fxc.get("on_damage_enemy_cp_at") or 0)
               + int(_fxc_pt.get("on_damage_enemy_cp_at") or 0))
    if _turn_dmg > 0 and (_edc_cp or _edc_at):
        _efo_m = enemy_first_order(conn)
        for _t2 in targets:
            if _t2 >= _efo_m and dmg_float.get(_t2, 0) < 0:
                _cp_add(conn, _t2, -_edc_cp, show="loss")
        _smile_at += _edc_at
        _status_log(conn, "> [被动] 说明文本：Order %s 造成伤害 → "
                          "敌CP-%s / AT+%s" % (caster, _edc_cp, _edc_at))
    # 2026-10-29 改造词条：奔流（S技后回 CP）/ 残影（行动后概率 AT+10）。
    if _eq_tb.get("cp_flow") and _turn_dmg > 0 \
            and _is_scraft_skill(skill_id):
        _cp_add(conn, caster, 30)
        if _eq_tb.get("cp_s_after_at"):
            _smile_at += int(_eq_tb["cp_s_after_at"])
        _status_log(conn, "> [改造词条] 奔流：S 技后 CP+30"
                          + (" / AT+%s" % int(_eq_tb["cp_s_after_at"])
                             if _eq_tb.get("cp_s_after_at") else ""))
    if _eq_tb.get("wind_afterimage"):
        if _eqr.random() < 0.20:
            _smile_at += 10
            _status_log(conn, "> [改造词条] 残影：行动后 AT+10")
    # "「ゼロ・フィールド」使用時 敌全体 CP-N"（与是否造成伤害无关）
    try:
        _text_on_use_enemy_cp(conn, caster, skill_id)
    except Exception:
        pass
    # ③⁶⁷续7：牵引（龙爪斬 132211 等 _kbDistance<0）——把敌人拉到施法者身边：
    # 算 new_position 随 attackees_info 下发（客户端 DamageArgs.KnockbackPoint
    # → 演出把目标挪过去），同时更新服务器 enemy_pos 账本（后续咏唱/近战
    # 用新位置）。正值（击退）暂不实现——普攻 _kbDistance=1，原版表现未证实，
    # 按"宁撤勿留"只做负距离的拉拽。
    kb_map = {}
    _kb_n = _kb_distance_of(skill_id)
    _kb_dir = int((_battle_meta().get(str(int(skill_id))) or
                   [0, 0, 0, 0, 0])[4] or 0)
    # 负=牵引（所有方向）；正=击退，仅处理「FromCasterToTarget(4) 且
    # 距离>=5」——百烈撃 5 格 → 沿连线推到地图边缘（见 _kb_destination）。
    # 普攻的 _kbDistance=1 不动，避免引入未证实的逐击漂移。
    # ⚠️ 101 的 target point = 客户端点击的目标格（CurrTile）。世界BOSS
    # 走 enemy_roles 时服务器没有它的实际部署坐标（enemy_pos 默认 slot0
    # 可能是别处），击退方向会算错（2026-10-23 用户实报：BOSS 在北、
    # Cassius 在南，却被推到西边）。单目标技能先用点坐标同步账本。
    if (_kb_n < 0 or (_kb_n >= 5 and _kb_dir in (4, 5))) and not arts_only:
        _sync_kb_target_point(conn, targets, point)
    if (_kb_n < 0 or (_kb_n >= 5 and _kb_dir in (4, 5))) and not arts_only:
        for t in targets:
            if t < efo:
                continue
            _verb = "牵引" if _kb_n < 0 else "击退"
            # 2026-10-25 用户第 3 条：大体型敌人（bm 模型 / 世界BOSS）不可
            # 被击退或牵引——大型怪被拖动会让客户端碰撞/站位错乱。
            if _is_large_enemy(conn, t):
                _status_log(conn, "> [战斗] %s %s：Order %s 是大型敌人，"
                                  "免疫位移（位置不变）" % (skill_id, _verb, t))
                continue
            nxt = _kb_destination(conn, caster, t, _kb_n, _kb_dir)
            if nxt != _enemy_pos(conn, t):
                kb_map[t] = nxt
                conn.state.setdefault("enemy_pos", {})[str(int(t))] = nxt
                _status_log(conn, "> [战斗] %s %s：Order %s → (%s,%s)"
                            % (skill_id, _verb, t, nxt[0], nxt[1]))
    # レイドバトル（type=2）：累计伤害推 TotalDamage(227)，客户端计分板/榜用。
    if conn.state.get("battle_type") == 2 and _turn_dmg:
        try:
            total = int(conn.state.get("challenge_dmg") or 0) + _turn_dmg
            conn.state["challenge_dmg"] = total
            _score = _raid_score(conn)
            if _score is None:
                _score = total
            conn.push(R.C_BATTLE, uint32=[[C2_TOTAL_DAMAGE], []],
                      sint32=[[int(_score)]], strings=[[]])
        except Exception:
            pass

    # ---- ③⁶⁷ 战技附加状态（skill_adds.json）----
    # 攻击系（爆雷符 141 即死）：挂到敌方目标（attackees_info.status）+
    # 概率秒杀；支援系（月光蝶 522 SPD↑ / 501 隐身 / 709 暴伤↑）：走
    # extra_status 给客户端上图标，同时进 pstatus 账本（隐身影响敌方选目标）。
    status_add = {}
    extra_status = {}
    # AT 即死秒杀的目标：挂 status 141（fx 5）。若技能本身已经挂了 141
    # （爆雷符同回合触发），不重复挂。
    for _t in sorted(_at_death_fx):
        _lst = status_add.setdefault(int(_t), [])
        if not any(int((s.get("status") or {}).get("id") or 0) == 141
                   for s in _lst):
            _lst.append(_status_data(141, [0, 0, 0, 0, 0, 0]))
        _status_log(conn, "> [AT奖励] Order %s 挂 status 141（即死 fx5）"
                    % int(_t))
    post_infos = list(_counter_infos)   # 主攻击之后的附加演出（反击/微笑）
    _attr_touched = set()        # ③⁷⁹n：本手改过属性的目标 → 批量 224 同步
    _observe_touched = set()     # ③⁸⁸：会心/伤害%/暴伤变化 → 同步 19/21/24
    # ③⁷⁹p：微笑系发动时给出手者挂一个 AT 奖励同款小光效（status 905 =
    # CP 回复・fx 6 "atbonus"）——用户要求"跟 AT 条 EP 回复一样的音效"。
    # 走 attackees_info.status（与 _at_bonus_turn_start 完全相同的通道），
    # 动作演出结束时 Doll.AddStatusFx(6) 点亮；pstatus 记 left=1，本手
    # _status_tick 立刻 514 解除（只亮一下，和 AT 奖励一致）。
    if _smile_at:
        # ③⁸⁰（2026-10-18 用户）：model 上的跳字要显示 **AT UP**，不是 CP。
        # 原版 AT+15 用的是 status 8057：case 263 = LoseDelay（AT 提前），
        # _fx = 6（atbonus 小光效，与 905 同款）、_fxOnFloatingText = 60。
        # 以前借用 905（case 260 GainCp，跳字 153 = CP UP）→ 实机只看到
        # "CP" 字。改挂 8057 后客户端的 StatusFTHandler 会按 60 播 AT UP。
        # CP+30 仍然实际加到账本（role_update 绝对值），但不再发 CP 飘字
        # （用户口径：AT+15 的提示优先于 CP）。
        _sid_fx = 8057
        _params_fx = [int(_smile_at), 0, 0, 0, 0, 0]
        _uid_fx = _unit_uid(conn, caster)
        if _uid_fx:
            _status_append(conn, _uid_fx, _sid_fx, _params_fx)
            conn.state.setdefault("pstatus", {}).setdefault(
                str(int(caster)), []).append(
                    {"id": _sid_fx, "case": 263, "left": 1})
        # ③⁸⁰ 続3（用户实报"爆雷符飞到自己身上 + 自己受击动作"）：
        # status 8057 **不能**塞进主攻击的 attackees_info —— 客户端会把出手者
        # 当承伤目标（is_hit=true + 技能 IsInjured → PlayInjured；飞道具演出
        # 也会以该目标为准）。改成主攻击**之后**的独立 info：
        #   skill 100000（battle_at，只有相机轨、非伤害技）+ 只有 8057 状态。
        # ⚠️ 2026-10-18 用户实报"AT UP 之前还跳 MISS"：is_hit 必须 **true**。
        #   客户端 MissFTHandler 的条件就是 `!DamageArgs.IsHit`，false 必然
        #   先飘 MISS。skill 100000 的 _formulaType=1 → IsInjured=false，
        #   且这个 info 没有 HP diff，所以 true 不会受击、不会动血条，只会
        #   让 StatusFTHandler 正常飘 AT UP(60) 小光效。
        _cpos = _order_pos(conn, caster)
        _pi = attack_info(caster, 100000, [int(caster)], _cpos, 0,
                          kill=False, diffs={},
                          status_map={int(caster): [
                              _status_data(_sid_fx, _params_fx)]},
                          main_skill=False,
                          challenge_total=_raid_score(conn))
        _pi["attackees_info"][str(int(caster))]["is_hit"] = True
        post_infos.append(_pi)
        _smile_pi = _pi
    if _adds0 and not arts_only:
        pstat = conn.state.setdefault("pstatus", {})
        enemy_tgt = [t for t in targets if t >= efo]
        # case 1078：不是状态，是命中时立即结算的固定伤害（见
        # _fixed_damage_1078）。同一技能可能同时带普段(11162)与
        # ステルス中(12298)两档 → 按出手者是否带 11163 二选一。
        _f1078 = []
        for _aid, _pm, _rp in _adds0:
            if int(_status_cases().get(str(int(_aid))) or 0) == 1078:
                _f1078.append((int(_aid),
                               [int(x) for x in (_pm or [])]))
        _f1078_pick = None
        if _f1078:
            _stealth = any(int(it.get("id") or 0) == 11163
                           for it in (pstat.get(str(int(caster))) or []))
            _f1078_pick = (_f1078[-1] if (_stealth and len(_f1078) > 1)
                           else _f1078[0])
        for add_id, params, _repl in _adds0:
            add_id = _battle_status_id(add_id)
            case = int(_status_cases().get(str(add_id)) or 0)
            if case == 1078:
                continue          # 立即伤害，不挂状态
            if case in _RESOURCE_CASES:
                continue          # HP/EP/CP 即时增减，统一在 role_upd 后结算
            if case in _SELF_STATUS_CASES:
                # 伤害转换类：挂在**出手者自己**身上（不是技能目标）。
                # params[0] 是持续回合；fresh=True → 本手结束不扣，从下一手
                # 行动结束开始 -1。
                _p = [int(x) for x in (params or [])]
                _p0 = int(_p[0]) if _p else 0
                _left = _p0 if 1 <= _p0 <= 99 else STATUS_TURNS_DEFAULT
                _seq = pstat.setdefault(str(int(caster)), [])
                _old = [it for it in _seq
                        if int(it.get("id") or 0) == int(add_id)]
                _uid_self = _unit_uid(conn, int(caster))
                if _old:
                    _seq[:] = [it for it in _seq
                               if int(it.get("id") or 0) != int(add_id)]
                    if _uid_self:
                        _status_remove(conn, _uid_self, int(add_id))
                _seq.append({"id": int(add_id), "case": case,
                             "left": _left, "params": _p,
                             "src": int(caster),
                             "src_skill": int(skill_id), "fresh": True})
                if _uid_self:
                    _status_append(conn, _uid_self, add_id, _p)
                _status_log(
                    conn, "> [状态] Order %s 获得自身转换状态 %s"
                          "（case %s，%s 回合）" % (caster, add_id, case, _left))
                try:
                    BLOG.status(
                        conn, "%s（Order%d）获得自身转换状态 %s（case %s，"
                        "%s 回合）　来源：技能「%s」（%s）"
                        % (_battle_name(conn, int(caster)), int(caster),
                           int(add_id), case, _left,
                           _battle_skill_name(skill_id), int(skill_id)))
                except Exception:
                    pass
                continue
            if case == 1059:
                # アーツ駆動解除是命中瞬间的标记（status 550 无图标），
                # 不挂成持续状态；实际打断见 _try_disrupt_spelling。
                continue
            sd = _status_data(add_id, params)
            if case == 1057:
                # 2026-11-01 复活/回复型 S技（オーラレイン 等）：
                # 只有**战斗不能**的我方目标需要 status 538 →
                # 客户端 DamageArgs.IsResurrect 播复活演出；活人只吃回复，
                # 不能挂 538（否则会播死亡光效）。数值结算见
                # `_apply_resurrect_cases`（role_upd + dmg_float）。
                for _t in [int(x) for x in targets if int(x) < efo]:
                    if _t in miss_targets:
                        continue
                    if _named_order_alive(conn, _t):
                        continue
                    status_add.setdefault(_t, []).append(
                        {"status_change": 1, "status": {
                            "id": int(add_id),
                            "case_params": [int(x) for x in (params or [])],
                            "tick_counter": -1, "event_counter": -1}})
                continue
            if case == 1056 and enemy_tgt:
                # 即死：概率发动（INSTAKILL_CHANCE）——命中直接清零。
                # ③⁷⁸（2026-10-17 用户报"回回用回回即死"）：此前**无条件**把 141
                # 即死标记挂给所有目标（敌人活着也带"即死"状态）；日志取证全库
                # 从未有即死发动记录（132231 从未上过日志）——用户看到的"即死"
                # 实为 130% 倍率伤害的普通击杀。现在只在**真的 roll 中并秒杀**
                # 时才挂状态；爆雷符本体就是単体打击（note1："単体・高確率で戦闘不能"）。
                import random as _rk2
                killed = []
                for t in enemy_tgt:
                    if t in miss_targets:
                        continue
                    ti = t - efo
                    # ③⁹⁰：异常状态抗性（status_group）——抵抗成功时只显示
                    # RESIST，不挂即死状态、不秒杀。
                    if _status_resisted(conn, t, add_id, case):
                        resist_orders.add(t)
                        continue
                    _ch3 = _instakill_chance(skill_id)
                    _roll3 = _rk2.random()
                    _alive3 = 0 <= ti < len(hps) and int(hps[ti]) > 0
                    _status_log(conn, "> [状态] %s 即死判定：%.0f%%（技能 LV%s）"
                                      " → Order %s" %
                                (skill_id, _ch3 * 100,
                                 int(_skill_chain(skill_id).get("lv") or 1),
                                 t))
                    try:
                        if not _alive3:
                            _rs = "未判定：目标已经倒下"
                        elif _roll3 < _ch3:
                            _rs = "发动（掷骰 %.2f < %.0f%%）" % (
                                _roll3, _ch3 * 100)
                        else:
                            _rs = "未发动（掷骰 %.2f ≥ %.0f%%）" % (
                                _roll3, _ch3 * 100)
                        BLOG.status(
                            conn, "%s 的「%s」即死效果 → %s：%s"
                            % (_battle_name(conn, caster),
                               _battle_skill_name(skill_id),
                               _battle_name(conn, t), _rs))
                    except Exception:
                        pass
                    if _alive3 and _roll3 < _ch3:
                        # 不死蝶「一撃での戦闘不能を無効化」（status 8244）
                        if _enemy_pstatus_has(conn, t, 8244):
                            try:
                                BLOG.status(
                                    conn, "%s 的「一撃での戦闘不能を無効化」"
                                    "发动：即死被无效"
                                    % _battle_name(conn, t))
                            except Exception:
                                pass
                            continue
                        # 即死也要先过「戦闘不能回避」：发动 → HP 停 1、
                        # 不挂即死状态，并记入 survived_targets 供連撃。
                        if _instakill_survive(conn, t, hps, hp_after,
                                              dmg_float, survived_targets):
                            continue
                        # 月曜 docx：即死只能把 HP 削减到 20%（不能直接秒杀）
                        _dcap = _wb_instant_death_cap(conn, t,
                                                      int(hps[ti]))
                        if _dcap != int(hps[ti]):
                            dmg_float[t] = (int(dmg_float.get(t, 0))
                                            - int(hps[ti]) + int(_dcap))
                            hps[ti] = max(0, int(hps[ti]) - int(_dcap))
                            hp_after[t] = hps[ti]
                            _status_log(
                                conn, "> [世界BOSS] 月曜 即死只能削减至 20%%"
                                      "（→%s）" % int(hps[ti]))
                            continue
                        dmg_float[t] = int(dmg_float.get(t, 0)) - int(hps[ti])
                        # レイド积分：秒杀扣掉的血也算实际伤害（本击 227 已推过，
                        # 记进 challenge_dmg 让累计/结算一致）
                        if conn.state.get("battle_type") == 2 and int(hps[ti]) > 0:
                            conn.state["challenge_dmg"] = (
                                int(conn.state.get("challenge_dmg") or 0)
                                + int(hps[ti]))
                        hps[ti] = 0
                        hp_after[t] = 0
                        killed.append(t)
                        _status_log(conn, "> [状态] %s 的即死（case 1056）发动！"
                                    "Order %s 被秒杀" % (skill_id, t))
                for t in killed:
                    status_add.setdefault(t, []).append(sd)
                continue
            if enemy_tgt and not any(t < efo for t in targets):
                for t in targets:               # 纯敌向：挂敌方
                    if t in miss_targets:
                        continue
                    if _status_resisted(conn, t, add_id, case):
                        resist_orders.add(t)
                        continue
                    _pm_t = _monday_boss_adjust_params(
                        conn, t, add_id, case, params)
                    _sd_t = _status_data(add_id, _pm_t)
                    status_add.setdefault(t, []).append(_sd_t)
                    # ③⁸⁷（用户："我方给敌方造成 debuff 以后立刻消失"）：
                    # 敌方 debuff 不能只挂在攻击包上——客户端每个攻击包队尾
                    # 都会按状态池（S_STATUS 513）全量重建，不在池里的 fx/图标
                    # 会被清掉。非一次性状态（排除即死 141/case1056）同时记
                    # pstatus（order 键）+ 推 513（敌方 uid），由该敌行动时
                    # _status_tick 推 515/514。
                    if case == 1056 or int(add_id) == 141:
                        continue
                    p0 = int(_pm_t[0]) if _pm_t else 0
                    left = p0 if 1 <= p0 <= 99 else STATUS_TURNS_DEFAULT
                    _seq = pstat.setdefault(str(int(t)), [])
                    _old = [it for it in _seq
                            if int(it.get("id") or 0) == int(add_id)]
                    if _old:
                        _seq[:] = [it for it in _seq
                                   if int(it.get("id") or 0) != int(add_id)]
                    _seq.append({"id": int(add_id), "case": case,
                                 "left": left,
                                 "params": [int(x) for x in (_pm_t or [])],
                                 "src": int(caster),
                                 "src_skill": int(skill_id),
                                 # 敌方目标没有在本次行动中行动过 →
                                 # 它下一次行动就该 -1，不能 fresh。
                                 "fresh": False})
                    _status_at_shift(conn, int(t), case, _pm_t)
                    _uid_e = _enemy_uid(conn, int(t))
                    if _uid_e:
                        if _old:
                            _status_remove(conn, _uid_e, int(add_id))
                        _status_append(conn, _uid_e, add_id, _pm_t)
                    # 世界BOSS 反应（火曜 STR/ATS 降低重置 / 土曜 ダークマター）
                    _wb_on_boss_status(conn, int(t), add_id, case)
                    _sync_role_flags(conn, int(t))
                    # 敌方属性类 debuff（DEF/DEX 等，如 119/129）：也要用
                    # 224 把新绝对值推给客户端，否则面板/观察里看不到下降。
                    if case in _ATTR_CASE_MAP:
                        _attr_touched.add(int(t))
                    _status_log(conn, "> [状态] 敌方 Order %s 获得 %s"
                                "（case %s，%s 回合，图标/池已推）"
                                % (t, add_id, case, left))
                    try:
                        BLOG.status(
                            conn, "%s 对 %s 施加 status %s（case %s，"
                            "%s 回合）　来源：技能「%s」（%s）"
                            % (_battle_name(conn, caster),
                               _battle_name(conn, t), int(add_id), case,
                               left, _battle_skill_name(skill_id),
                               int(skill_id)))
                    except Exception:
                        pass
            else:
                for t in targets:               # 自身/友方向：BUFF
                    if t in miss_targets:
                        continue
                    extra_status.setdefault(str(t), []).append(sd)
                    # ③⁷⁹n：所有持久 BUFF 都进回合账本（属性系 516-541、
                    # 隐身 1049、暴伤 1080、免疫/反击计数 1058/768/1068…）；
                    # 只跳过瞬时/标记 case。params 一并存下。
                    # 2026-10-25 用户第 3 条：case 1 的持续回复类
                    # （アースグロウ status 10302 / メルティライズ 10301）
                    # 有图标、有 5 回合，也要进 pstatus 才能每回合结算。
                    _p_icon = _status_icon_id(add_id)
                    if (case > 1 or _p_icon > 0) \
                            and case not in _ALLY_INSTANT_CASES \
                            and case not in _RESOURCE_CASES:
                        p0 = int(params[0]) if params else 0
                        # caseParams[0] == 0 = TICK_COUNTER_CAP_INFINITE
                        # （设计语义），不是"3 回合"。
                        left = (p0 if 1 <= p0 <= 99
                                else (9999 if p0 == 0
                                      else STATUS_TURNS_DEFAULT))
                        # 护盾类（アダマスガード 502 / GM 盾）的"回合"其实是
                        # 剩余次数（eventCounterCap=1）——旧值 9999 会挡无数次。
                        if case in (768, 769, 770, 771, 772, 773):
                            _cap0 = int((_status_meta().get(
                                str(int(add_id))) or {}).get(
                                    "eventCounterCap") or 0)
                            if _cap0 > 0:
                                left = _cap0
                        _seq = pstat.setdefault(str(int(t)), [])
                        # ③⁸⁰（2026-10-18 用户实报"月光蝶这类 BUFF 重新放
                        # 变成叠加，图标回合数也不重置"）：同一 status id 再次
                        # 获得 = **刷新**，不是再叠一层。
                        #   * 服务器：先删掉 pstatus 里同 id 的旧条目，否则
                        #     _attr_mods 会把两份 SPD%/隐身/暴伤% 加在一起；
                        #   * 客户端：HandleAppendCmd 对已存在的 id 是 no-op，
                        #     不先推 514 Remove 的话 TickCounter 不会归零。
                        # 所以走 514 → 513 重挂（与微笑、戦闘不能回避同一套路）。
                        _old = [it for it in _seq
                                if int(it.get("id") or 0) == int(add_id)]
                        _p_new = [int(x) for x in (params or [])]
                        _stacked = None
                        if _old:
                            # 2026-10-25 用户第 1 条：クレスト/フォルテ 等
                            # 叠一层（25+25=50，图标转红）；
                            # 其余同 id BUFF 仍只刷新回合（③⁸⁰）。
                            _stacked = _stack_buff_params(
                                skill_id, case, _old[-1], _p_new)
                            if _stacked is not None:
                                _p_new = _stacked
                            _seq[:] = [it for it in _seq
                                       if int(it.get("id") or 0) != int(add_id)]
                            _uid_r = _unit_uid(conn, t)
                            if _uid_r:
                                _status_remove(conn, _uid_r, int(add_id))
                            if _stacked is not None:
                                _status_log(
                                    conn, "> [状态] Order %s 的 %s（case %s）"
                                          "再次获得 → 叠加至 %s%%（上限 %s%%），"
                                          "回合重置为 %s（图标转红色版）"
                                    % (t, add_id, case, _p_new[2],
                                       _STACKABLE_ATTR_CAP.get(
                                           _ATTR_CASE_MAP[case][0], 0), left))
                            else:
                                _status_log(
                                    conn, "> [状态] Order %s 的 %s（case %s）"
                                          "再次获得 → 刷新回合（%s 回合，不叠加）"
                                    % (t, add_id, case, left))
                        _seq.append(
                            {"id": int(add_id), "case": case, "left": left,
                             "params": _p_new,
                             "src": int(caster),
                             "src_skill": int(skill_id),
                             # 只有出手者自己跳过本回合的第一跳；
                             # 给队友的 BUFF 下个行动就要 -1。
                             "fresh": int(t) == int(caster)})
                        _status_at_shift(conn, int(t), case, _p_new)
                        if case in _ATTR_CASE_MAP:
                            _attr_touched.add(int(t))
                        if case in (676, 677, 678, 679, 702, 703, 704, 705,
                                    1080):
                            _observe_touched.add(int(t))
                        # ③⁶⁷续6：**双通道**——同样进客户端状态池（S_STATUS 513）。
                        # 光走攻击包（extra_status）的话池里没有这条状态：
                        # ①任何状态池刷新（UpdateRoleStatusFx：把不在池里的 doll
                        # fx 全部清掉）都会把刚挂的特效吞掉 ②状态计数/面板不同步。
                        # 514 到期移除此前就有；passive_inject 也走 513，口径一致。
                        # ③⁶⁷续12（2026-10-17 客户端反编译定案）：**必须即推**。
                        # 演出中/演出后推 513 都无战斗监听者（战斗侧只在地牢里听
                        # 状态池事件）；doll fx 只由两条读池/读包路径产生：
                        #   B=攻击包 extra_status → UpdateStatusPerformCmd（动画结束
                        #     即 AddStatusFx）；C=每个攻击包队列尾端的全量重建
                        #     （读实时池，**把不在池里的 fx 清掉**）。
                        # 所以 513 要赶在 C（本包队尾）之前进池——即"随出招同一瞬间
                        # 推"（本行），之前 4s 延迟版会把 B 刚挂的环在 C 清掉、
                        # 要等下个攻击包才补上（"下回合才见光圈"）。213 旗标同理即推。
                        _uid = _unit_uid(conn, t)
                        if _uid:
                            _status_append(conn, _uid, add_id, _p_new)
                            _sync_role_flags(conn, int(t))
                        if _stacked is not None:
                            # 攻击包的 extra_status 也要带合并后的值，
                            # 否则客户端演出包里还是 +25（图标不红）。
                            extra_status[str(t)][-1] = _status_data(
                                add_id, _p_new)
                        _status_log(conn, "> [状态] Order %s 获得 %s"
                                    "（case %s，%s 回合，图标+池+旗标已推）"
                                    % (t, add_id, case, left))
                        try:
                            BLOG.status(
                                conn, "%s 获得 status %s（case %s，"
                                "%s 回合）　来源：技能「%s」（%s）"
                                % (_battle_name(conn, t), int(add_id), case,
                                   left, _battle_skill_name(skill_id),
                                   int(skill_id)))
                        except Exception:
                            pass
        # case 1078 固定伤害：命中当下立即结算（无视减伤，不挂状态）。
        if _f1078_pick and enemy_tgt:
            _fid, _fpm = _f1078_pick
            _fattr = int(_fpm[0]) if _fpm else 0
            _frate = int(_fpm[1]) if len(_fpm) > 1 else 0
            for t in enemy_tgt:
                _fixed_damage_1078(
                    conn, caster, int(t), _fpm, skill_id,
                    hps, hp_after, dmg_float, survived_targets,
                    guard=bool(_self_guard))
            try:
                BLOG.status(
                    conn, "%s 的「%s」附加固定伤害 status %s：%s×%d "
                    "→ 立即结算（无视减伤，不挂状态）"
                    % (_battle_name(conn, caster),
                       _battle_skill_name(skill_id), _fid,
                       _ATTR_LABEL.get(_fattr, "attr%d" % _fattr),
                       _frate // 100))
            except Exception:
                pass
        # ③⁷⁹n：属性 buff 落地后立即用 224 把新值推给客户端（观察面板可见）
        for _t in sorted(_attr_touched):
            try:
                _sync_status_attrs(conn, int(_t))
            except Exception:
                pass
        if _observe_touched:
            try:
                _sync_observe_stats(conn)
            except Exception:
                pass
        # ③⁶⁷续5：把随攻击包下发的 extra_status 证据落日志（实机核对用）。
        if extra_status:
            try:
                _status_log(conn, "> [状态] extra_status 随攻击包下发：%s"
                            % {k: [b["status"]["id"] for b in v]
                               for k, v in extra_status.items()})
            except Exception:
                pass

    # move_to：普攻/战技按 skill_range 的射程决定"先走位再发动"（wa179b）；
    # 自身圆心技能/アーツ发动保持原地。基准仍是出手者自己的 per-order 位置。
    pos = _skill_move_to(conn, caster, targets, skill_id, point)
    # CP：战技/S技先按 skill_cost.json 的 expend=1 扣 CP；**命中敌人再 +10**
    # （普攻/战技/S技/アーツ 同一条全局规则）；最后结算微笑 +30。
    # 2026-10-22 用户口径：初始 100 → 爆雷符 -20 = 80 → 命中 +10 = 90
    # → 微笑 +30 = 120。战技以前扣完费就结束，漏了"击中 +10"。
    # 挨打的怪 +5（和血量一起发绝对值）。
    role_upd = {t: {"hp": h} for t, h in hp_after.items()}
    # CP：战技/S技先按 skill_cost.json 的 expend=1 扣 CP；**命中敌人再 +10**
    # （普攻/战技/S技/アーツ 同一条全局规则）；最后结算微笑 +30。
    # 2026-10-22 用户口径：初始 100 → 爆雷符 -20 = 80 → 命中 +10 = 90
    # → 微笑 +30 = 120。战技以前扣完费就结束，漏了"击中 +10"。
    # 2026-11-02 用户口径：**先扣再结算 +**——CP 回复类 skill_adds（case 260）
    # 必须在扣费之后，否则满 CP 时 +20 会被上限吃掉、再扣 60（神圣子弹自身
    # 只回到 140，而不是 160）。资源结算放到扣费之后。
    _cost_upd = None
    _cp_main_value = None
    _cp_cost = _cp_skill_charge(conn, caster, skill_id)
    if _cp_cost > 0:
        _cp_before = _cp_get(conn, caster)
        # 2026-10-24 用户澄清：「双飘」指**减 CP（被动/Command）与加 CP**
        # 都要能飘，**战技消耗不飘**。消耗只走 cost_update 改 HUD 数值，
        # 不进飘字队列（负数默认不入队）。
        _cp_new = _cp_add(conn, caster, -_cp_cost)
        role_upd.setdefault(caster, {})["cp"] = _cp_new
        _cost_upd = {int(caster): {"cp": _cp_new}}
        _cp_main_value = _cp_new
        try:
            BLOG.system(
                conn, "%s（Order%d）CP %d → %d（消耗 %d，技能「%s」）"
                % (_battle_name(conn, caster), int(caster), _cp_before,
                   _cp_new, _cp_before - _cp_new,
                   _battle_skill_name(skill_id)))
        except Exception:
            pass
    # case 256-261：skill_adds 附带的 HP/EP/CP 即时增减。必须在 role_upd
    # 建好之后、死亡判定（dead_now）之前结算；敌方 HP 变化写回
    # hps/hp_after/dmg_float，我方变化写 role_upd（绝对值 → 客户端刷新）。
    _res_cp_diff = {}
    _res_ep_diff = {}
    if _adds0 and not arts_only:
        _res_extra, _res_hp_diff, _res_cp_all, _res_ep_all = \
            _apply_resource_cases(
                conn, caster, targets, efo, _adds0, hps, hp_after,
                dmg_float, role_upd, miss_targets)
        _turn_dmg += _res_extra
        # 出手者只走 role_upd 的绝对值（不飘字、不进主攻击 attackees_info）；
        # 但**回复类技能**例外：艾莉神圣子弹等目标本来就包含自己，必须让
        # 自身也吃到 +CP 飘字（否则队友有绿色 +20、自己没显示）。
        if _is_heal_skill:
            _res_cp_diff = dict(_res_cp_all)
            _res_ep_diff = dict(_res_ep_all)
        else:
            _res_cp_diff = {k: v for k, v in _res_cp_all.items()
                            if int(k) != int(caster)}
            _res_ep_diff = {k: v for k, v in _res_ep_all.items()
                            if int(k) != int(caster)}
        # 资源回复后的最终 CP 也要成为本手主值（否则 18462 会用扣费后的
        # 旧值覆盖 role_upd，回复类技能的自身 +20 在客户端最终值里丢失）。
        if _cp_main_value is not None:
            _cp_main_value = int(_cp_get(conn, caster))
    # 2026-11-01 艾莉大招「回血、复活都丢失」：skill_adds case 1057
    # （Resurrect）的 [hpType,hpVal,epType,epVal,cpType,cpVal] 结算。
    # 复活的目标还要拉回 ATB / 重挂世界BOSS阶段 debuff。
    if _adds0 and not arts_only:
        try:
            _resurrected = _apply_resurrect_cases(
                conn, caster, targets, efo, _adds0, role_upd, dmg_float,
                miss_targets, full_heal=_cpmax_full_heal)
        except Exception:
            _resurrected = []
        if _resurrected:
            try:
                _unpark_atb(conn, _resurrected)
            except Exception:
                pass
            try:
                _wb_reapply_party_status(conn, _resurrected)
            except Exception:
                pass
    # 2026-11-01：オーラレイン/メディカルダンス系说明的「全状態異常解除」
    # ——回复分支只清了**活人**，复活的目标与施放前已死的队友也要清。
    if (not arts_only and not _is_enemy(conn, caster)
            and int(skill_id) in _CPMAX_STATUS_CLEAR_SKILLS):
        try:
            _clear_reason = "S技「%s」（全状態異常解除）" % _battle_skill_name(
                skill_id)
        except Exception:
            _clear_reason = "S技（全状態異常解除）"
        for _ct in [int(x) for x in targets if int(x) < efo]:
            try:
                if not _named_order_alive(conn, _ct):
                    continue     # 已倒且没被复活的单位不推 514（避免死娃娃 NRE）
                _clear_debuff_statuses(conn, _ct, reason=_clear_reason)
            except Exception:
                pass
    # 1081/1082（HurtConvertToHp / DamageConvertToHpPassive）：造成伤害的
    # 一部分回血。1083/1084 同族回 EP/CP（被动版）。
    if _turn_dmg > 0 and not _is_enemy(conn, int(caster)):
        _pfx = _fx_role(conn, int(caster)) or {}
        _ppt = _fx_party_at(conn, caster)
        _pcm = _combat_status_mods(conn, int(caster))
        _ls = (float(_pfx.get("lifesteal") or 0)
               + float(_ppt.get("lifesteal") or 0)
               + float(_pcm.get("lifesteal") or 0)
               + float(_pfx.get("hp_convert") or 0)
               + float(_ppt.get("hp_convert") or 0))
        _lsp = float(_pcm.get("heal_point") or 0)
        _epc = (float(_pfx.get("ep_convert") or 0)
                + float(_ppt.get("ep_convert") or 0)
                + float(_pcm.get("ep_convert") or 0))
        _epp = float(_pcm.get("ep_convert_point") or 0)
        _cpc = (float(_pfx.get("cp_convert") or 0)
                + float(_ppt.get("cp_convert") or 0)
                + float(_pcm.get("cp_convert") or 0))
        _cpp = float(_pcm.get("cp_convert_point") or 0)
        _rh = conn.state.get("role_hp") or []
        _rmx = conn.state.get("role_hp_max") or []
        if (_ls > 0 or _lsp > 0) and 0 <= int(caster) < len(_rh):
            _heal = max(1, int(round(_turn_dmg * _ls / 100.0))
                        + int(round(_lsp)))
            _top = int(_rmx[caster]) if caster < len(_rmx) else int(_rh[caster])
            _new = min(_top, int(_rh[caster]) + _heal) if _top > 0 \
                else int(_rh[caster]) + _heal
            _old_hp = int(_rh[caster])
            if _new != _old_hp:
                _rh[caster] = _new
                conn.state["role_hp"] = _rh
                role_upd.setdefault(caster, {})["hp"] = _new
                try:
                    BLOG.system(
                        conn, "%s（Order%d）伤害转换回复 HP +%d（%d → %d）"
                        % (_battle_name(conn, int(caster)), int(caster),
                           _new - _old_hp, _old_hp, _new))
                except Exception:
                    pass
        if _epc > 0 or _epp > 0:
            _ep_new = _ep_set(conn, caster,
                              _ep_get(conn, caster)
                              + max(1, int(round(_turn_dmg * _epc / 100.0))
                                    + int(round(_epp))))
            role_upd.setdefault(caster, {})["ep"] = _ep_new
        if _cpc > 0 or _cpp > 0:
            _cp_new2 = _cp_add(conn, caster,
                               max(1, int(round(_turn_dmg * _cpc / 100.0))
                                   + int(round(_cpp))))
            role_upd.setdefault(caster, {})["cp"] = _cp_new2
    # 消耗走 cost_update：客户端在攻击开始先应用它并刷新 HUD（CP 100→80），
    # 主攻击 roles_data_update 再落到"命中 +10"后的值（→90），最后微笑
    # 的 8057 演出 info 把 CP 推到最终值（→120）。
    # （CP 消耗块已移到资源结算之前，见上方 2026-11-02 注释。）
    # HP 消耗（EnExpend.HP=3，cost_type 0/1/2）——wa182 审计发现 10 个技能。
    # 最低保留 1 HP（客户端在 HP 不足时本来就不能选该技能）。
    _hp_cost = _hp_skill_charge(conn, caster, skill_id)
    if _hp_cost > 0:
        _rh = conn.state.setdefault("role_hp", [])
        if 0 <= int(caster) < len(_rh):
            _hp_before = int(_rh[caster])
            _hp_new = max(1, _hp_before - _hp_cost)
            _rh[caster] = _hp_new
            role_upd.setdefault(caster, {})["hp"] = _hp_new
            _cost_upd = _cost_upd or {}
            _cost_upd.setdefault(int(caster), {})["hp"] = _hp_new
            try:
                BLOG.system(
                    conn, "%s（Order%d）HP %d → %d（消耗 %d，技能「%s」）"
                    % (_battle_name(conn, caster), int(caster), _hp_before,
                       _hp_new, _hp_before - _hp_new,
                       _battle_skill_name(skill_id)))
            except Exception:
                pass
    # "击中敌人"以实际造成伤害为准（Guard/打空/本步被弹开不加）。
    # S技也属于战技，同样先 +10，再吃微笑 +30。
    if _turn_dmg > 0:
        _cp_before_hit = _cp_get(conn, caster)
        # 2026-10-26 用户：普攻/战技命中 +10 CP 只更新 HUD，不跳字
        _cp_after_hit = _cp_add(conn, caster, CP_GAIN_ATTACK, show=False)
        role_upd.setdefault(caster, {})["cp"] = _cp_after_hit
        _cp_main_value = _cp_after_hit
        try:
            BLOG.system(
                conn, "%s（Order%d）命中敌人 CP +%d（%d → %d）"
                % (_battle_name(conn, caster), int(caster),
                   _cp_after_hit - _cp_before_hit, _cp_before_hit,
                   _cp_after_hit))
        except Exception:
            pass
        # 说明文本「与伤害时 CP+10」（163311/163348）
        if _te_cp:
            _cp_before_t = _cp_get(conn, caster)
            _cp_after_t = _cp_add(conn, caster, _te_cp)
            role_upd.setdefault(caster, {})["cp"] = _cp_after_t
            _cp_main_value = _cp_after_t
            try:
                BLOG.system(
                    conn, "%s（Order%d）说明文本 CP +%d（%d → %d）"
                    % (_battle_name(conn, caster), int(caster),
                       _cp_after_t - _cp_before_t, _cp_before_t,
                       _cp_after_t))
            except Exception:
                pass
    _smile_cp_gain = 0
    _cp_final_value = None
    if _smile_cp:
        # ③⁷⁹p 微笑「AT+15、CP+30」的 CP 部分（在出手 +10 之后再叠加）。
        # 飘字发**实际增量**（CP 已满 → 0），与 AT 奖励回复同语义。
        _cp_before_smile = _cp_get(conn, caster)
        # wa215：微笑 CP+30 由 _smile_pi（8057 演出 info）飘字 → 不进队列
        role_upd.setdefault(caster, {})["cp"] = _cp_add(conn, caster,
                                                        _smile_cp,
                                                        show=False)
        _cp_final_value = int(role_upd[caster]["cp"])
        _smile_cp_gain = _cp_final_value - _cp_before_smile
        try:
            BLOG.system(
                conn, "%s（Order%d）CP %d → %d（被动「微笑」+%d，"
                "在技能消耗之后结算）"
                % (_battle_name(conn, caster), int(caster),
                   _cp_before_smile, int(role_upd[caster]["cp"]),
                   _smile_cp_gain))
        except Exception:
            pass
        # CP+30 飘字挂在主攻击后的 8057 演出 info 上（不能挂主攻击：
        # attackees_info 出现出手者会被客户端当成承伤目标，播受击动作）。
        if _smile_pi is not None:
            _it = (_smile_pi.get("attackees_info") or {}).get(str(int(caster)))
            if _it is not None:
                _it["show_cp_diff"] = True
                _it["diff_cp"] = int(_smile_cp_gain)
            # 最终 CP 也在这一条落地（主攻击只到"消耗+命中"）。
            _smile_pi["roles_data_update"] = _role_update(
                {int(caster): {"cp": int(_cp_final_value)}})
    if not _observe:
        # 情報分析没有伤害，被解析的敌人不按「挨打」+5 CP。
        # 2026-10-25 用户第 2 条：**只有实际受到伤害的敌人**才加挨打 CP。
        # 旧实现对所有 targets 无条件 +5 → ラ・フォルテ/ブレス 这种我方
        # BUFF/回复アーツ也会给全队 +5，用户实报"上 BUFF 魔法全队加了 5CP"。
        # dmg_float：敌人受伤为负、我方回复为正、未命中/Guard 为 0。
        for t in targets:
            t = int(t)
            if not _is_enemy(conn, t):
                continue
            if int(dmg_float.get(t, 0)) >= 0:
                continue
            role_upd.setdefault(t, {})["cp"] = _cp_add(
                conn, t, CP_GAIN_HURT, show=False)
    # 2026-10-22 演出拆分快照：主攻击 info 只带**連撃前**的 HP/飘字；
    # 連撃各段由 post_infos 逐段落地（否则主攻击一落地怪就死了，看不到过程）。
    _surv_defer = conn.state.get("_survive_ui_events") or []
    _main_surv_n = len(_surv_defer)
    _main_role_upd = {t: dict(v) for t, v in role_upd.items()}
    _main_dmg_float = dict(dmg_float)
    _rg_events = []
    # 護るべき絆 Ⅱ/Ⅲ 效果 2：攻撃クラフト让敌方「戦闘不能回避」发动时，
    # **立即** 6 Hit × STR×5 固定伤害（无视减伤，CP-10/Hit）。
    # ⚠️ 必须在即死/1078 固定伤害都结算完之后判定：爆雷符的即死被回避时
    # survived_targets 这时才会被填入（旧版在状态处理之前判定，永远看不到，
    # 结果只剩一个 6 回合的 1078 延迟状态——用户实报）。
    _rengeki_total = 0
    _rg_fx = _fx_role(conn, caster)
    # 2026-10-22 用户裁定：S技也属于战技 → 護るべき絆的連撃对 S技同样发动。
    _rg_craft = (not is_spell) and (not is_art_fire) \
        and int(skill_id) not in (8012, 8013)
    if _rg_craft and _rg_fx.get("rengeki"):
        if survived_targets:
            # 2026-10-22 用户第 3 条：多目标同时触发戦闘不能回避时，
            # **每个目标各结算一次連撃**（旧版只打 sorted()[0]）。
            _rengeki_total = 0
            for _rt in sorted(survived_targets):
                _rengeki_total += _apply_rengeki(
                    conn, caster, _rt, hps, hp_after, dmg_float, role_upd,
                    events=_rg_events)
            if _rengeki_total and conn.state.get("battle_type") == 2:
                try:
                    _total2 = (int(conn.state.get("challenge_dmg") or 0)
                               + _rengeki_total)
                    conn.state["challenge_dmg"] = _total2
                    _score2 = _raid_score(conn)
                    if _score2 is None:
                        _score2 = _total2
                    conn.push(R.C_BATTLE, uint32=[[C2_TOTAL_DAMAGE], []],
                              sint32=[[int(_score2)]], strings=[[]])
                except Exception:
                    pass
        else:
            try:
                _t0 = targets[0] if targets else 0
                _st0 = _enemy_survive_state(conn, _t0)
                _why = ("该敌人没有戦闘不能回避" if int(
                    _st0.get("cap") or 0) <= 0
                    else "本次攻击没有触发敌方的戦闘不能回避")
                BLOG.status(
                    conn, "%s 的「護るべき絆」連撃判定：未发动（%s）"
                    % (_battle_name(conn, caster), _why))
            except Exception:
                pass
    # 狂気：攻击クラフト造成伤害时，按概率发动追撃（6×AGL×3600，CP-10/Hit）
    _pursuit_total = 0
    _did_dmg = any(int(dmg_float.get(t) or 0) < 0 for t in targets)
    if _rg_craft and targets and _did_dmg:
        _pu = (_named_buff_agg(conn, caster).get("pursuit") or [])
        if _pu:
            _pcfg = dict(_pu[0])
            _pcfg["label"] = "狂気・追撃"
            _pursuit_total = _apply_rengeki(
                conn, caster, targets[0], hps, hp_after, dmg_float,
                role_upd, events=_rg_events, cfg=_pcfg)
            if _pursuit_total and conn.state.get("battle_type") == 2:
                try:
                    _total3 = (int(conn.state.get("challenge_dmg") or 0)
                               + _pursuit_total)
                    conn.state["challenge_dmg"] = _total3
                    _score3 = _raid_score(conn)
                    if _score3 is None:
                        _score3 = _total3
                    conn.push(R.C_BATTLE, uint32=[[C2_TOTAL_DAMAGE], []],
                              sint32=[[int(_score3)]], strings=[[]])
                except Exception:
                    pass
    # 2026-10-22 連撃演出（用户第 1 条：不能不追加动画，否则看不出机制）：
    #   main info（連撃前 HP/飘字） → post_infos：逐 Hit 的短攻击。
    #   **追加 Hit 用该角色的普通攻击 `_commonAtk`，不再用原战技 id**——
    #   用原 id 会把整段战技 BSC 重播（用户实报"爆雷符动画播那么多次"）。
    #   每段的 attackees_info.status 用 status_change=3(Update) 携带最新
    #   EventCounter，客户端在该段动画结束时刷新图标数字（逐格 -1）。
    if _main_surv_n:
        for _ev in _surv_defer[:_main_surv_n]:
            _ent = _survive_status_entry(conn, _ev.get("order"),
                                         _ev.get("sid"), _ev.get("left"))
            if _ent:
                status_add.setdefault(int(_ev["order"]), []).append(_ent)
    if _rg_events:
        _by_t = {}
        for _ev in _rg_events:
            _by_t.setdefault(int(_ev["target"]), []).append(_ev)
        _rg_point = (int(point.get("x", pos[0])),
                     int(point.get("y", pos[1])))
        _rg_ct = _raid_score(conn)
        _rg_infos = []
        # 追加 Hit 的演出技能：普通攻击（短动作，客户端已预载）。
        _rg_anim_skill = _common_atk_skill(conn, caster) or int(skill_id)
        # 可见轮数（battle_spec/GM）：
        #   缺省（None）= 全部 Hit 逐击（默认；看得到每层回避被打破）；
        #   0  = 不追加任何攻击 info，連撃全部并入主攻击（调试/快速用）；
        #   >0 = 第 1..N 轮逐击 + 剩余合并（预算式）；
        #   <0 = 全部 Hit 逐轮演（与缺省相同）。
        try:
            _rg_raw = mobs.get("rengeki_rounds")
            _rg_rounds = (-1 if _rg_raw is None else int(_rg_raw))
        except (TypeError, ValueError):
            _rg_rounds = -1
        if _rg_rounds < 0:
            _rg_rounds = max((len(v) for v in _by_t.values()), default=0)
        if _rg_rounds == 0:
            # 并入主攻击：status 只更新到最终层数；HP/CP/伤害已是最终值
            for _t, _evs in _by_t.items():
                _sv = [x for x in _evs if x.get("survived")]
                if not _sv:
                    continue
                _le = _sv[-1]
                _ent = _survive_status_entry(
                    conn, _t, _le.get("sid"), _le.get("left"))
                if _ent:
                    status_add.setdefault(int(_t), []).append(_ent)
        else:
            # ① 可见轮：每轮同时命中所有还有该轮事件的目标
            for _r in range(_rg_rounds):
                _tgt_r, _upd_r, _dif_r, _stm_r = [], {}, {}, {}
                for _t, _evs in _by_t.items():
                    if _r >= len(_evs):
                        continue
                    _e = _evs[_r]
                    _tgt_r.append(_t)
                    _upd_r[_t] = {"hp": int(_e.get("hp") or 0),
                                  "cp": int(_e.get("cp") or 0)}
                    _dif_r[_t] = -int(_e.get("damage") or 0)
                    if _e.get("survived"):
                        _ent = _survive_status_entry(
                            conn, _t, _e.get("sid"), _e.get("left"))
                        if _ent:
                            _stm_r[_t] = [_ent]
                if not _tgt_r:
                    break
                _rg_infos.append(attack_info(
                    caster, int(_rg_anim_skill), _tgt_r, _rg_point, 0,
                    kill=False, role_update=_upd_r, diffs=_dif_r,
                    status_map=_stm_r or None, challenge_total=_rg_ct,
                    main_skill=False))
            # ② 剩余 Hit 合并成一次「乱舞」总结
            _tgt_s, _upd_s, _dif_s, _stm_s = [], {}, {}, {}
            for _t, _evs in _by_t.items():
                _rest = _evs[_rg_rounds:]
                if not _rest:
                    continue
                _tgt_s.append(_t)
                _upd_s[_t] = {"hp": int(_rest[-1].get("hp") or 0),
                              "cp": int(_rest[-1].get("cp") or 0)}
                _dif_s[_t] = -sum(int(x.get("damage") or 0) for x in _rest)
                _sv = [x for x in _rest if x.get("survived")]
                if _sv:
                    _le = _sv[-1]
                    _ent = _survive_status_entry(
                        conn, _t, _le.get("sid"), _le.get("left"))
                    if _ent:
                        _stm_s[_t] = [_ent]
            if _tgt_s:
                _rg_infos.append(attack_info(
                    caster, int(_rg_anim_skill), _tgt_s, _rg_point, 0,
                    kill=False, role_update=_upd_s, diffs=_dif_s,
                    status_map=_stm_s or None, challenge_total=_rg_ct,
                    main_skill=False))
            if _rg_infos:
                post_infos = _rg_infos + post_infos
            # 主攻击 info 只演到連撃前：恢复快照（HP/飘字/CP）
            role_upd = _main_role_upd
            dmg_float = _main_dmg_float
    conn.state.pop("_survive_ui_events", None)
    # 主攻击只落到"消耗后 + 命中 +10"的值；微笑 +30 的最终值由 8057 演出
    # info 的 roles_data_update 落地（见上）。这样 CP 的顺序是
    # 100 → 80（cost_update）→ 90（主攻击）→ 120（微笑）。
    if _cp_main_value is not None:
        role_upd.setdefault(int(caster), {})["cp"] = int(_cp_main_value)
    # EP：アーツ（103）按设计 _cost_battle 扣（见 _ep_pay；账本=服务器）。
    # ③⁶¹：发动那一手（is_art_fire）不重复扣——EP 已在"吟唱开始"（103）扣过，
    # 这里只是把账本现值随 role_update 落给客户端显示。
    if is_spell and not is_art_fire:
        _ep_pay(conn, caster, skill_id, role_upd)
    elif is_art_fire:
        role_upd.setdefault(caster, {})["ep"] = _ep_get(conn, caster)
    # ⚠️ 中间击杀（其余怪还活着）也要立刻把死怪"滞留"：只靠 push_action 的
    # kill 分支（= 团灭那次）不够——死怪以正常延迟留在 ATB 里，轮到时会给
    # 死人推动作 → 回合冻结（2026-10-10 用户实测"敌方回合卡住了"的三怪战）。
    cancel_orders = []          # ③⁶¹：要让客户端灭 FX 的目标（击杀施法者/妨害解除）
    # 水曜：首次被击倒 → 以 15% 最大 HP 复活（全场一次），不进入死亡流程
    try:
        _wb_try_revive(conn, hps, hp_after, role_upd)
    except Exception:
        pass
    dead_now = [t for t, h in hp_after.items() if int(h) <= 0]
    if dead_now:
        _apply_death(conn, dead_now)
        _park_dead_in_atb(conn, dead_now)
        # 成就：击倒敌人计数（週間 9214「敵 2000 体」，2026-10-11 全表挂钩）
        try:
            import achv as _AK
            _AK.on_kills(conn, len(dead_now))
        except Exception:
            pass
        # ③⁶¹（2026-10-15 用户实测"怪死了，驱动特效还在"）：击倒在咏唱中的怪
        # → 清账 + 该目标的伤害带 cancel_spell（客户端 RemoveArea→RemoveSpellFx，
        # 驱动光环+法术区域随之熄灭）。击杀**不计** cum_dispel（那是妨害解除）。
        for _t in dead_now:
            if _spelling_del(conn, _t):
                cancel_orders.append(_t)
                try:
                    import game_server as _GK
                    _GK.log("> [战斗] 咏唱中的 Order %s 被击倒 → 咏唱中断（FX 清除）"
                            % _t)
                except Exception:
                    pass
    # ⚠️ 击杀的最后一击：**先把 202 EndBattle 推出去，再发动作包（203/225/226）**。
    # 客户端 HandleServerEnd 只把 IsBattleFinish 记下来，真正的胜利结算在下一次
    # TurnEndState.OnEnter（= 本手动作演完必到）——202 必须先到，否则那次 TurnEnd
    # 读到的还是 false，客户端会继续找"下一个单位的动作"，永远等不到 →
    # 时间轴同步死循环 + The given key was not present in the dictionary
    # （2026-10-10 用户实机"考试第一战打完客户端未响应"，客户端日志实锤）。
    killing = all(int(h) <= 0 for h in hps)
    # 金曜 doom：玩家每行动 1 回合层数 -1（每个角色单独计算）。以前只在
    # _push_end_turn（待機/移动）里结算 → 正常出招时倒计时卡住、2469 图标
    # 反而被 _status_tick 单独扣到 0 先消失（用户第 4 条）。
    if not killing and not conn.state.get("battle_lost"):
        try:
            _wb_after_player_action(conn, caster)
        except Exception:
            pass
    # 2026-10-17：抢S 已经把全队打倒（battle_lost）时，别再推胜利 202 把
    # 判定翻过来——同归于尽按败北算（202(false) 已在 _after_player_damage 推过）。
    if killing and not conn.state.get("battle_lost"):
        push_end_battle(conn, win=True)
    # 2026-11-02：战技/アーツ自带的「アーツ駆動解除」（status 550 / case1059）。
    # 数据表见 servers/dispel_skills.json；发动率按说明文本（NN% / 確率30% /
    # 无確率100%）。这一段必须早于下面的 push_action（cancel_orders 要随包发出）。
    _try_disrupt_spelling(conn, caster, skill_id, targets,
                          miss_targets, cancel_orders)
    # ---- ③⁶¹ 妨害石英：攻击"驱动中"的敌人 → 驱动解除（9515 cum_dispel）----
    # 文本 6251："クオーツ「妨害」を装備すれば、攻撃時に一定確率で敵のアーツ
    # 駆動を解除できます"。发动率 = 0.15 + 0.05×妨害等级；**2026-10-15 用户裁定
    # 先 100%（DISPEL_ALWAYS=True），说恢复再改回**。
    try:
        import random as _rk
        klv = _kansho_level(conn, caster)
        # 2026-11-02：优先用妨害石英物品说明上的真实概率
        # （308001-308050 / 329001-329004 = 10%-40%；旧 0.15+0.05×lv 是估的）。
        _krate = _kansho_rate(conn, caster)
        if klv > 0 or _krate > 0:
            chance = 1.0 if DISPEL_ALWAYS else (
                _krate or min(1.0, DISPEL_BASE + 0.05 * klv))
            for t in targets:
                if _spelling_get(conn, t) and _rk.random() < chance:
                    _spelling_del(conn, t)
                    cancel_orders.append(t)
                    try:
                        import achv as _AD
                        _AD.on_dispel(conn)
                    except Exception:
                        pass
                    try:
                        import game_server as _GD
                        _GD.log("> [战斗] 驱动解除！Order %s 打断了 Order %s 的"
                                "咏唱（妨害%s・%.0f%%）"
                                % (caster, t, klv, chance * 100))
                    except Exception:
                        pass
    except Exception:
        pass          # ⚠️ 别把上面"击杀施法者"的 cancel 清掉（旧版在此重置=bug 隐患）
    # kill=False：死亡记账/出队上面已经做过了（dead_now），这里只把这一手的
    # 演出（含最终血量）发出去。（extra_infos = 抢S，在函数开头就备好了）
    # ③⁶¹：アーツ发动（is_art_fire）时输出走 203（客户端 ArtCastState 等的是
    # RPCAttack/event 3），只有"吟唱开始"才用 205。
    push_action(conn, caster, targets, int(skill_id),
                move_to=pos, target_point=(point.get("x", pos[0]), point.get("y", pos[1])),
                damage=0, kill=False, role_update=role_upd,
                cost_update=_cost_upd, diffs=dmg_float,
                miss_orders=miss_targets or None,
                # 微笑 CP+30 的飘字挂在主攻击后的 8057 演出 info 上
                # （见 _smile_pi）；主攻击 attackees_info 不能出现出手者，
                # 否则客户端把施术者当承伤目标播受击动作。
                diffs_cp=_res_cp_diff or None,
                diffs_ep=_res_ep_diff or None,
                at_shift=_smile_at + int(
                    conn.state.pop("eq_at_extra", 0) or 0),
                spell=(is_spell and not is_art_fire),
                extra_infos=extra_infos or None,
                post_infos=post_infos or None,
                cancel_orders=cancel_orders or None,
                status_map=status_add or None,
                extra_status=extra_status or None,
                kb_map=kb_map or None,
                crit_orders=crit_orders or None,
                guard_orders=guard_orders or None,
                weak_orders=weak_orders or None,
                resist_orders=resist_orders or None,
                # アナライズ：让客户端弹敌人情报卡（show_mob_info）
                show_mob_orders=_observe_targets or None,
                # アーツ发动那一手：驱动时间已在 103（SpellDelay）推过，
                # 这里再按技能 _delay 推**释放后的硬直**（用户实报"驱动-
                # 秒放-继续行动"：旧版 advance=False 把 _delay 吞掉了）。
                # 2026-11-02：发动也必须是主行动——客户端 226 每次弹 AT 队列，
                # 但左侧图标只在主行动 TimeLinePerformCmd 里 Next()；旧版
                # 发动填 false → 图标比实际效果慢一格（大乱闘玩家实报）。
                advance=True,
                main_skill=True,
                tarry=_apply_skill_tarry(conn, caster, skill_id,
                                         RA.skill_delay(skill_id)[0]))
    # 走位后发动：把新位置写进账本，下一手从这里继续。
    if pos != _order_pos(conn, caster):
        conn.state.setdefault("player_pos_by_order", {})[str(caster)] = pos
        conn.state["player_pos"] = pos
        _status_log(conn, "> [战斗] Order %s 走位后发动「%s」→ (%s,%s)"
                    % (caster, _battle_skill_name(skill_id), pos[0], pos[1]))
    # 2026-10-22 用户：敌方脚下的 HP 条也要像玩家挨打一样跟着伤害减少。
    # 攻击包的 roles_data_update 在敌方单位上不一定会触发血条刷新，补一条
    # 224 AttrUpdate(Hp) 直更（与 gm_fixed_damage 同一通道，反编译
    # HandleAttrUpdate → RoleData.SetAttibute(Hp) → 下一次 PlayHpBar 读新值）。
    try:
        for _t in targets:
            _t = int(_t)
            if _t < efo or _t not in hp_after:
                continue
            conn.push(R.C_BATTLE, uint32=[[224]],
                      sint32=[[_t, 1, int(hp_after[_t])]], strings=[[]])
    except Exception:
        pass
    return True


def _push_end_turn(conn, caster_order):
    """"这个单位动作演完了" —— 226 EndTurn 推进客户端时间轴。

    226 是唯一会调 AddTimelinePerformCmd 的通道（见 push_action 注释），
    所以不管是攻击、移动还是待机，收尾都是它。
    """
    # 世界BOSS 行动结束被动（水曜回复/木曜层数/土曜清异常/日曜模式/
    # 金曜 doom 倒计时）——必须在 _status_tick 之前结算。
    try:
        if _is_enemy(conn, caster_order):
            _wb_after_boss_action(conn, caster_order)
        else:
            _wb_after_player_action(conn, caster_order)
    except Exception:
        pass
    _status_tick(conn, caster_order)   # ③⁶⁷：buff 回卷
    # 2026-11-02 玩家反馈（冻结不掉血 / 中毒像加血）：毒/炎伤/冻结的跳字
    # 由 _status_tick 放进 _dot_float_infos；旧版只有 push_action 会消费，
    # 冻结/待机/移动走这条 _push_end_turn 时跳字一直滞留到下一次攻击，
    # 带着**过期的绝对 HP** 再落地，看起来像没伤害/加血。这里随本动作
    # 的 225 tick 一起发出去。
    _dot_infos = conn.state.pop("_dot_float_infos", None) or []
    # wa215：本动作里产生的 CP 增减（移动/待机的被动结算等）在 226 之前
    # 补一个 225 tick——客户端 _battleCmd 还在，飘字随本次动作演出。
    # ⚠️ 必须放**第二槽** battleTickInfo：RPCMove/RPCStandby 的 HandleCmd
    # 不读 battleAttackInfo，只有 HandleTick 会把 tick 转成演出。
    _cp_infos = _cp_float_pop(conn)
    # 2026-10-25：アースグロウ 的 HP 持续回复也走同一条 225 tick
    # （正向 diff_hp → 绿字 + UIBattleInfo.Refresh 刷新队伍血条）。
    _regen_infos = _regen_float_pop(conn)
    _tick_infos = _dot_infos + _regen_infos + _cp_infos
    if _tick_infos:
        # ⚠️ 225 是 DataSegment 分片协议：必须先发片数头 "1"，再发
        # 数据片 + battleTickInfo。旧版只发 `["[]", json]` 一包 → 客户端把
        # "[]" 当片数（Int32）解析抛异常（output_log 实锤
        # "Cannot deserialize JSON array into type 'System.Int32'"，
        # HandleSkillPolling: Exception），tick 全部丢失 → 移动/待機时
        # アースグロウ/メルティライズ 不回血不回 CP 也没有跳字。
        conn.push(R.C_BATTLE, uint32=[[C2_SKILL_POLLING], []],
                  sint32=[[POLLING_END]], strings=[["1"]])
        conn.push(R.C_BATTLE, uint32=[[C2_SKILL_POLLING], []],
                  sint32=[[POLLING_END]],
                  strings=[["[]", _json(_tick_infos)]])
    _advance_atb(conn, caster_order, ATB_MOVE_TARRY)
    conn.push(R.C_BATTLE, uint32=[[C2_END_TURN], []], sint32=[[]],
              strings=[[_json(_timeline_infos(conn.state["atb"])),
                        _json(_next_at_bonus(conn))]])


def on_player_move(conn, intargs):
    """客户端 104 Move —— 玩家手动模式下选了"移動"。

    报文（PlayerBattle.Move）：intargs = [mover+1, x, y]。
    回 206 Move（strargs[0] = 目标点 JSON，客户端 HandleMove 拿它当
    `_battleCmd.movePosition`、_eventType=6）+ 226 EndTurn。

    226 是**必需的**：HandleEndTurn 里 `if (_battleCmd != null)` 才
    `Event.Dispatch(_eventType)` —— 没有 226，RPCMove.HandleCmd
    （= AddMovePerformCmd，移动表演）根本不会被调到。

    **移动按"完整回合动作"处理**：实测客户端在 226 之后会走
    回合结束流程（上报 115 + 新回合 109），也就是它把移动当成消耗回合。
    一开始发"原样 timeline"（想让玩家移动完接着行动）会让客户端
    `CheckNeedSync` 发现队首对不上（C:1 S:0）然后卡在半路：
    菜单回不来、点格子也没反应。所以这里跟攻击一样 `_advance_atb`。
    """
    if not intargs or len(intargs) < 3:
        return False
    mover = int(intargs[0]) - 1
    x, y = int(intargs[1]), int(intargs[2])
    # 2026-10-25 用户："被石化的人还能动"——石化/气绝/睡眠/冻结时连移动也
    # 不许（客户端正常会锁菜单，这里兜底任何漏网上行）。与 101/111 同规则。
    _mb = _action_block_status(conn, mover)
    if _mb:
        _bcase, _bname, _bsid = _mb
        return _force_status_wait(
            conn, mover, "中了「%s」（status %s）" % (_bname, _bsid))
    # ③⁸⁹ MOV：服务器兜底校验（客户端 A* 已按 unit.Property.Mov 限制
    # 可点范围；这里防脏包/客户端不同步）。切比雪夫距离 ≤ MOV 是任何
    # 合法路径的必要条件：4 向路径长=曼哈顿 ≥ 切比雪夫，8 向路径=切比雪夫。
    # 当前值优先用 attr_display（与发给客户端的 224 完全一致），
    # 没有记录时回落到 _player_combat_attr（含装备/被动/Command）。
    if mover < enemy_first_order(conn):
        try:
            cx, cy = _order_pos(conn, mover)
            _disp = (conn.state.get("attr_display") or {}).get(str(mover)) or {}
            mov = int(_disp.get(11) or 0)
            if mov <= 0:
                mov = max(0, int(_player_combat_attr(conn, mover, 11)))
            if mov > 0 and max(abs(x - cx), abs(y - cy)) > mov:
                _status_log(conn, "> [移动] Order %s 目标 (%d,%d) 超出 "
                                  "MOV=%d（当前位置 %s）→ 原地"
                            % (mover, x, y, mov, (cx, cy)))
                x, y = cx, cy
        except Exception:
            pass
    _at_bonus_begin(conn, mover)       # AT 奖励：移动也是这一手的回合开始
    # 记玩家位置账本：攻击时的 move_to 要用（见 player_pos 注释）；
    # ③⁶³ 起同时记 per-order（敌方 AI 打非队首目标时找位置用）
    if mover < enemy_first_order(conn):
        conn.state["player_pos"] = (x, y)
        conn.state.setdefault("player_pos_by_order", {})[str(mover)] = (x, y)
    conn.push(R.C_BATTLE, uint32=[[C2_MOVE], []], sint32=[[]],
              strings=[[_json({"x": x, "y": y})]])
    _push_end_turn(conn, mover)
    try:
        import game_server as GS
        GS.log(f"> 移动响应 206+226 mover={mover} -> ({x},{y})")
        BLOG.action(conn, "%s（Order%d）移动到 (%d,%d)"
                    % (_battle_name(conn, mover), mover, x, y))
    except Exception:
        pass
    return True


def on_player_wait(conn, intargs):
    """客户端 105 Wait —— 玩家选了"待機"。回 207 + 226。"""
    order = _atb_order(conn)[0]
    _at_bonus_begin(conn, order)       # AT 奖励：待机也是这一手的回合开始
    conn.push(R.C_BATTLE, uint32=[[C2_WAIT], []], sint32=[[]], strings=[[]])
    _push_end_turn(conn, order)
    try:
        BLOG.action(conn, "%s（Order%d）选择待機"
                    % (_battle_name(conn, order), int(order)))
    except Exception:
        pass
    return True


_ITEM_BATTLE = None


def _item_battle_meta():
    """servers/item_battle.json：道具 → {skill(param1), kind(hp/hp_pct/cp/ep/other),
    value, delay}（_build_item_battle.py 导出，见那边注释）."""
    global _ITEM_BATTLE
    if _ITEM_BATTLE is None:
        import json as _j2
        import os as _os
        try:
            with open(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)),
                                    "item_battle.json"), encoding="utf-8") as f:
                _ITEM_BATTLE = _j2.load(f)
        except (OSError, ValueError):
            _ITEM_BATTLE = {}
    return _ITEM_BATTLE


def _player_max_hp(conn):
    """我方各 Order 的血上限 {order: max_hp}（设计属性 base + hpr×(lv-1)，
    与 achv._team_power 同口径；Order 顺序 = 先发 + 替补）。"""
    out = {}
    try:
        import achv as A
        roles = list(player_starter_roles(conn)) + list(bench_roles(conn))
        stats = A._role_stats()
        for o, rid in enumerate(roles):
            s = stats.get(str(int(rid)))
            if not s:
                continue
            lv = max(1, A._role_lv(conn, int(rid)))
            out[o] = float(s.get("hp") or 0) + float(s.get("hpr") or 0) * (lv - 1)
            # 公会设施 HP%（无装备下界；道具回复上限/继续复活兜底用）
            out[o] *= 1.0 + _gb(conn, "hp_pct") / 100.0
    except Exception:
        return {}
    return out


def on_player_use(conn, intargs, strs):
    """客户端 106 Use —— 手动战斗里用消耗品（2026-10-13 晚）。

    报文（PlayerBattle.Use，反编译 L317421）：
        intargs = [slotId, itemId]
        strs    = [JSON([施术者 Order+1]), JSON([目标 Order+1…]), JSON({"x","y"})]

    回包与攻击同一条 **203+225+226**：客户端 106 的接收方是 RPCItem
    （EventType=0，永不派发），但 RPCHandler.ListenerAll 给全池挂了同一个
    request（RPCType=Item），226 派发 event3 → RPCAttack.HandleCmd 里
    `_typeHandlers[Item] → OnHandleItem`（BattleAttackInfoOption.Item →
    nrm_useitem 动画 + AddUpdateStatusPerformCmd）。
    ⚠️ info.skill 必须是客户端 design 里存在的技能 id ——
    GetAttackData 里 GetSkill(info.skill).SetSkillInfoEffect() 无判空，
    填 0 直接 NRE 崩客户端。取 item._param1（与客户端
    ItemUIState.OnClick 的 GetSkillInfo(item.Param1) 同源）。
    回复量：attackees_info.diff_hp 给正值（回复飘字）；HP 落地走
    roles_data_update **绝对值**（同攻击的 _role_update，客户端直接赋值）。
    效果表 item_battle.json（2026-10-13 晚⑦ 语义修正：**508=HP回復 /
    510=EP回復 / 512=CP回復 / 538=「戦闘不能」解除（復活）**，此前把
    510/538 标反）。HP/CP/EP/复活全部**实数值**落地：
      * hp/hp_pct → role_hp 账本，diff_hp 飘字
      * cp → cp 账本（CP_MAX=200），diff_cp 飘字
      * ep → role_ep 账本（见 EP 账本一节），diff_ep 飘字
      * revive → 死目标挂 status 538 载荷复活（PlayRecover），另见分支注释
    """
    import json as _j
    import items as IT

    def _load(i, default):
        try:
            return _j.loads(strs[i]) if strs and len(strs) > i else default
        except (ValueError, TypeError):
            return default

    attackers = _load(0, []) or []
    attackees = _load(1, []) or []
    point = _load(2, {}) or {}
    if not attackers or not attackees or not intargs or len(intargs) < 2:
        return False
    item_id = int(intargs[1])
    caster = int(attackers[0]) - 1
    targets = [int(t) - 1 for t in attackees]

    # 2026-10-25：石化/气绝/睡眠/冻结时不许使用道具（道具也是行动入口）。
    # 注意必须在 IT.take 之前拦——否则道具被消耗却不出效果。
    _ub = _action_block_status(conn, caster)
    if _ub:
        _bcase, _bname, _bsid = _ub
        return _force_status_wait(
            conn, caster, "中了「%s」（status %s）" % (_bname, _bsid))

    # AT 奖励：用道具也是这一手的回合开始
    _at_bonus_begin(conn, caster)
    _crit = _at_bonus_flag(conn, caster, "at_crit_actor")
    crit_orders = set()

    meta = _item_battle_meta().get(str(item_id)) or {}
    skill_id = int(meta.get("skill") or 0)
    if skill_id <= 0:
        # 表里没有：演出仍要走完（否则客户端等 226 卡住），技能 id 用
        # ティアの薬的 40001 兜底（design 必有，只影响动画样式）。
        skill_id = 40001

    took = IT.take(conn, item_id, 1)

    # ---- 回复计算：账本 role_hp（下标 Order，115 回合上报），上限用设计属性 ----
    diffs = {}
    diffs_cp = None
    diffs_ep = None
    status_map = None
    role_upd = {}
    hp_led = conn.state.get("role_hp") or []
    kind = meta.get("kind") or "other"
    amount = int(meta.get("value") or 0)
    if kind in ("hp", "hp_pct") and hp_led:
        maxes = _player_max_hp(conn)
        for o in targets:
            if not (0 <= o < len(hp_led)):
                continue
            cur = int(hp_led[o] or 0)
            if cur <= 0:
                continue        # 死了不复活（原版回复药不能救倒；気付け薬另论）
            heal = amount
            if kind == "hp_pct":
                mx = int(maxes.get(o) or 0)
                heal = mx * amount // 100 if mx else 0
            if _crit:                       # AT 奖励 Critical：回复 ×1.5
                heal = int(round(heal * 1.5))
                crit_orders.add(o)
            new = cur + heal
            mx = int(maxes.get(o) or 0)
            if mx and cur < mx:
                # 只在"现血低于设计上限"时才截断。role_stats 是**无装备下界**，
                # 实战现血（115 上报）通常远高于它——cur >= mx 时截断会把回复
                # 全额吞掉（用户吃 300 的药一点不涨），所以那种情况不加帽。
                new = min(new, mx)
            diffs[o] = new - cur
            role_upd[o] = {"hp": new}
            hp_led[o] = new
        conn.state["role_hp"] = hp_led
    elif kind == "revive":
        # 复活/苏生药（2026-10-13 晚⑦，用户"把复活药也修一下"）。
        # 数据 = item_battle.json kind=revive（_add1=538「戦闘不能」解除）：
        #   _add1_param=[模式,数值,…]，模式 1=固定值 / 2=上限百分比
        #   （enum Game.Player.Common.ValueType Point=1/Percent=2，见设计反编
        #   349164 Resurrect 处理器 [hpType,hpVal,epType,epVal,cpType,cpVal]）。
        # 死目标（hp 账本 <=0）→ 复活血量 = 固定值/百分比（截设计上限）；
        #   载荷 attackees_info[o].status = [{"status_change":1,"status":
        #   {"id":538,"case_params":物品 _add1_param 原值,"tick_counter":-1,
        #   "event_counter":-1}}] —— 设计 status 行 538 的 _case=1057=
        #   StatusCase.Resurrect；客户端 DamageArgs.IsResurrect（Defender.
        #   IsDeath && Add && Case==Resurrect）→ TeamCtrl.Remove/AddMember +
        #   IsDeath=false + Doll.PlayRecover()（复活演出，反编译 85285）。
        # 活目标 → 当普通 HP 回复（同 hp 分支）。
        # kind2=="cp"（ゼラムパウダー 538+540 CP+100）→ 附加 CP 回复。
        maxes = _player_max_hp(conn)
        params = [int(x) for x in (meta.get("params") or [])]
        status_map = {}
        revived = []
        for o in targets:
            if not (0 <= o < len(hp_led)):
                continue
            cur = int(hp_led[o] or 0)
            mx = int(maxes.get(o) or 0)
            heal = amount
            if meta.get("mode") == 2:
                heal = mx * amount // 100 if mx else 0
            if _crit:                       # AT 奖励 Critical：回复 ×1.5
                heal = int(round(heal * 1.5))
                crit_orders.add(o)
            if cur <= 0:
                # 金曜 doom 归零：docx「无视复活」→ 复活道具/技能无效
                if (conn.state.get("wb_no_revive") or {}).get(str(o)):
                    _status_log(conn, "> [世界BOSS] 金曜 doom：Order %s "
                                      "无视复活（道具无效）" % o)
                    continue
                new = min(heal, mx) if mx else heal      # 死：复活 + status 载荷
                status_map[o] = [{"status_change": 1, "status": {
                    "id": 538, "case_params": params,
                    "tick_counter": -1, "event_counter": -1}}]
                revived.append(o)
            else:
                new = cur + heal                          # 活：普通回复
                if mx and cur < mx:
                    new = min(new, mx)
            diffs[o] = new - cur
            role_upd[o] = {"hp": new}
            hp_led[o] = new
        conn.state["role_hp"] = hp_led
        if revived:
            _unpark_atb(conn, revived)
            # docx：阶段全队 DEBUFF 在复活上场时重新附加
            _wb_reapply_party_status(conn, revived)
        if meta.get("kind2") == "cp" and int(meta.get("value2") or 0) > 0:
            cp = conn.state.setdefault("cp", {})
            diffs_cp = {}
            for o in targets:
                if o < 0:
                    continue
                cur = int(cp.get(o, CP_INIT))
                new = min(CP_MAX, cur + int(meta.get("value2") or 0))
                cp[o] = new
                role_upd.setdefault(o, {})["cp"] = new
                diffs_cp[o] = new - cur
    elif kind == "cp":
        # CP 回复（2026-10-13 晚⑤，用户"把其他消耗品也修复一下"）。
        # 账本 = conn.state["cp"]（与战技/抢S/挨打共用，_cp_get/_cp_add 同源），
        # 上限 CP_MAX=200（原版口径）。role_update.cp 走
        # _role_update 绝对值 → 客户端 SetToRoleData 直接落地；飘字走
        # AttackeeInfo 的 diff_cp/show_cp_diff（晚⑥改，不再借 diff_hp）。
        cp = conn.state.setdefault("cp", {})
        diffs_cp = {}
        for o in targets:
            if o < 0:
                continue
            cur = int(cp.get(o, CP_INIT))
            new = min(CP_MAX, cur + amount)
            cp[o] = new
            role_upd[o] = {"cp": new}
            diffs_cp[o] = new - cur
    elif kind == "ep":
        # EP 回复（2026-10-13 晚⑥，用户"EP药也得修"）。
        # 账本 = conn.state["role_ep"]（_ep_get/_max_ep，服务器是 EP 主人，
        # 见 battle.py EP 账本一节）；飘字走 diff_ep/show_ep_diff。
        diffs_ep = {}
        for o in targets:
            if o < 0:
                continue
            cur = _ep_get(conn, o)
            mx = _max_ep(conn, o)
            new = min(mx, cur + amount) if mx > 0 else cur + amount
            _ep_set(conn, o, new)
            role_upd[o] = {"ep": new}
            diffs_ep[o] = new - cur
    else:
        for o in targets:
            diffs[o] = 0

    pos = player_pos(conn)
    tp = (point.get("x", pos[0]), point.get("y", pos[1]))
    hp_payload = diffs
    if (diffs_cp is not None or diffs_ep is not None) and kind != "revive":
        # 纯 CP/EP 药没有 HP 飘字（diff_hp 是攻击字段，不混入）；复活药
        # （ゼラムパウダー=538+540）HP 与 CP 两种飘字都要发，不跳。
        hp_payload = None
    # 道具也是玩家的一次行动 → 金曜 doom 倒计时 -1（世界BOSS 专用，无副作用）
    if not conn.state.get("battle_lost"):
        try:
            _wb_after_player_action(conn, caster)
        except Exception:
            pass
    push_action(conn, caster, targets, skill_id, move_to=pos, target_point=tp,
                damage=0, kill=False, role_update=role_upd or None,
                diffs=hp_payload, diffs_cp=diffs_cp, diffs_ep=diffs_ep,
                status_map=status_map,
                crit_orders=crit_orders or None,
                # 道具的时间轴 tarry = DesignItemRow.Delay（客户端
                # GetTarry(_attacker.CurrSelectItem.Delay)）
                tarry=RA.item_delay(item_id))
    try:
        import game_server as GS
        GS.log("> [战斗] 用道具 %s（slot %s）skill=%s kind=%s %s：目标 %s -> %s"
               % (item_id, intargs[0], skill_id, kind,
                  "扣1" if took else "**扣不动**（仍演出）", targets, diffs))
        BLOG.action(
            conn, "%s（Order%d）使用道具 %s（%s）→ %s　效果=%s"
            "　HP变化=%s CP变化=%s EP变化=%s"
            % (_battle_name(conn, caster), int(caster), int(item_id),
               BLOG.skill_name(skill_id), " / ".join(
                   _battle_name(conn, o) for o in targets), kind,
               diffs, diffs_cp, diffs_ep))
    except Exception:
        pass
    # 成就计数（2026-10-13 晚⑦）：复活药 → 9508「08 戦闘中にセラスの薬を
    # 使用」（cum_revive）；医薬品（hp/hp_pct/revive）→ 3441 模範的メディック。
    if kind in ("revive", "hp", "hp_pct"):
        try:
            import achv as _AC
            _AC.on_battle_item(conn, kind)
        except Exception:
            pass
    return True


def on_player_spell(conn, intargs, strs, auto=False, skip_at_bonus=False):
    """客户端 103 Spell —— 玩家放アーツ（魔法）。

    报文（PlayerBattle.Spell，PlayerBattle.cs:385）：
        intargs = [attacker+1, skillId]；strargs[0] = 目标点 JSON。
    （跟 101 不同：103 带的是**真正的アーツ技能 id** 和点击的目标点，
    不是占位的普攻 id —— 205 回包要用它，客户端 RPCArt 拿它取技能数据。）

    ③⁶¹（2026-10-15）起改为**两段式**（手册 4076 + 反编译 SpellBehavior/
    ArtCastState 实证）：
      103 = "吟唱开始"：①EP 立即扣（账本）②记下待发动法术（battle_spelling）
      ③推 205（无伤害；客户端挂法术 FX=驱动中）+226（时间轴把施法者推迟
      spell_delay）→ 轮到施法者时客户端 ArtSituation→ArtCastState **自动**发
      101（skill=同一アーツ）→ on_player_attack 识别 is_art_fire → 203 演出伤害。
    quest 102 第 2 步"普通攻击无效"不拦アーツ（发动那手 is_spell 允许命中）。
    """
    if not intargs:
        return False
    import json as _j
    caster = int(intargs[0]) - 1
    # 2026-10-25：石化/气绝/睡眠/冻结时不许吟唱（103 也是行动入口）。
    _sb = _action_block_status(conn, caster)
    if _sb:
        _bcase, _bname, _bsid = _sb
        return _force_status_wait(
            conn, caster, "中了「%s」（status %s）" % (_bname, _bsid))
    skill_id = int(intargs[1]) if len(intargs) > 1 else PLAYER_ATK_SKILL
    point = None
    try:
        if strs and strs[0]:
            # 兼容两种调用：内层列表（正常：["{x,y}"]）或误传外层桶
            # （[[...]]）。2026-11-01 实机辅助魔法目标错就是外层桶导致
            # json.loads(list) 失败 → point 回退敌方 0 号位。
            _raw_pt = strs[0]
            if isinstance(_raw_pt, (list, tuple)):
                _raw_pt = _raw_pt[0] if _raw_pt else None
            if _raw_pt:
                point = _j.loads(_raw_pt)
    except (ValueError, TypeError):
        point = None
    if not isinstance(point, dict):
        _e0 = enemy_slot0()
        point = {"x": _e0[0], "y": _e0[1]}
    orders = enemy_orders(conn)
    if not orders:
        return False
    # 目标选择（③⁶³ 起）：**点在哪个敌人身上就选哪个**——103 只带目标"点"，
    # 而 sMaps=0 的アーツ payload 只能带单位 Order（吟唱 FX 会飞向该单位）；
    # 点空/点不到就用第一个存活敌人兜底（血量账本可能还没建 —— 第一手就是アーツ）。
    efo = enemy_first_order(conn)
    hps = conn.state.get("mob_hp") or []
    eslots = _safe_enemy_slots(conn)
    _px, _py = point.get("x"), point.get("y")
    _tinfo = _skill_target_info(skill_id)
    _side = _target_side(_tinfo["select"], _tinfo["smaps"], _tinfo["cast"])
    if _side in ("self", "ally", "both"):
        # 2026-10-25 用户第 2 条：補助（DEF/STR/回避/回复/反射…）的目标
        # 是**我方**。旧实现一律按敌人点选 → クレスト 加到敌人、ティア
        # 治疗敌人。这里按 skill_target 的 select 旗标选自己/队友。
        _pick_side = "both" if _side == "both" else "ally"
        _self_anchor = int(_tinfo["select"] or 0) in (1, 2, 3)
        _anchor = _order_pos(conn, caster) if _self_anchor else None
        _cand = _resolve_targets_on_side(
            conn, _pick_side, skill_id, point, [], anchor=_anchor,
            caster=caster)
        if _side == "self" or _self_anchor:
            _cand = [int(caster)]
        target = _nearest_order(conn, _cand, (_px, _py)) \
            if _cand else int(caster)
        if target is None:
            target = int(caster)
    else:
        # 敌方单体/范围：点在哪个敌人身上就选哪个（103 只带目标点）。
        target = None
        for o in orders:
            i = o - efo
            if 0 <= i < len(hps) and int(hps[i]) <= 0:
                continue
            if i < len(eslots) and (eslots[i][0], eslots[i][1]) == (_px, _py):
                target = o
                break
        if target is None:
            # 2026-10-25：点没精确落在部署槽上时，选**离点击点最近的存活
            # 敌人**（旧实现直接取第一个存活敌人，多怪时会打错目标）。
            _alive = [o for o in orders
                      if not (0 <= (o - efo) < len(hps)
                              and int(hps[o - efo]) <= 0)]
            _near = _nearest_order(conn, _alive, (_px, _py))
            target = _near if _near is not None else (
                _alive[0] if _alive else orders[0])
    pt = (point.get("x"), point.get("y"))
    # ---- ③⁶¹：103 = 吟唱开始 ----
    # AT 奖励：アーツ也是"这个单位的回合开始"（发动那一手 101 不再重复）
    if not skip_at_bonus:
        _at_bonus_begin(conn, caster)
    role_upd = {}
    _ep_pay(conn, caster, skill_id, role_upd)        # EP 立即扣（显示随发动那手落）
    _spelling_set(conn, caster, skill_id, target, pt)  # 待发动账本
    # 成就：アーツ使用回数（9546 アーツ使用 30 回）——计入"吟唱开始"这一手
    try:
        import achv as _AA
        _AA.on_arts(conn)
    except Exception:
        pass
    _pdelay = float(RA.skill_delay(skill_id)[1])
    if _pdelay <= 0:
        # 同敌方：没有 spellDelay 的技能（部分被当アーツ用的クラフト）
        # 退回 _delay，避免"驱动 0 秒直接放出"。
        _pdelay = float(RA.skill_delay(skill_id)[0]) or 20.0
    push_cast_start(conn, caster, skill_id, target, pt,
                    _apply_skill_tarry(conn, caster, skill_id,
                                       _pdelay, spell=True))
    try:
        import game_server as _GC
        _GC.log("> [战斗] 玩家 Order %s 开始咏唱アーツ %s（%s・延时%s）"
                % (caster, skill_id, skill_meta(skill_id).get("name") or "",
                   skill_meta(skill_id).get("spell_delay")))
    except Exception:
        pass
    return True


def _party_has_master_quartz(conn):
    """先发队伍里是否有人装备核心回路（マスタークオーツ，item _class=7）。

    实锤：开场演出 skill 100099 的 BSC=`battle_battlestart`，它引用的 fx 包里
    有 `ui_text_masterarts` 纹理（内容 = **MASTER ARTS 発動**）。这是**核心回路
    的战斗开始效果**演出，队伍全员都没装核心回路时原版不会播
    （用户 2026-10-18 指出）。
    """
    try:
        orb = conn.state.get("orbments") or {}
        for rid in player_starter_roles(conn):
            m = orb.get("role-local-%s" % int(rid)) or {}
            if int(m.get("master_iid") or 0):
                return True
    except Exception:
        pass
    return False


def on_battle_ready(conn):
    """客户端 114 OpeningSkill —— 战斗场景初始化完毕（"Init Complete! GameStart!"）。

    114 是 StartStatusState 发出来的（RPCStartStatus.OnSendRPC -> OpeningSkill()）。
    而 HandlerStateBase 那一套是"发一个请求，然后挂起等 RPC 事件"：
    RPCHandler.Excute -> ListenerAll 给**池子里所有** RPCBase 都挂上监听，
    任何一个事件被 Dispatch 就会走到 OnRPCEndCB = StartPerform 把状态机放行。

    以前这里只回空的 StartTurn(211) 放行——**开场特效也没了**（用户 2026-10-18：
    "落地好像有播放，但是特效是没有的"）。客户端侧实证：
      * `RPCStartStatus.HandleCmd` 演的是 `cmd.battleAttackInfo`；
      * `OpeningSkill()` 先建空 BattleCmd，225 SkillPolling 把 attack info
        追加进去，218 OpeningSkill（`HandleOpeningSkill`）只带 SyncTimeline
        并把 `_battleCmd` 用事件 15 派发；
      * design skill **100099 的 `_skillScript = battle_battlestart`**
        （`OrderBattleCommonSkill` 在战斗资源加载时预载 100000-100100 的 BSC）。
    所以原版开场 = 「225(100099 battle_battlestart) + 218(时间轴)」。

    RPCStartStatus 监听所有 RPC 事件，所以 218 本身就会放行状态机；不能再回 211。

    ⚠️ ③⁷⁹p（2026-10-18 用户）：skill 100099 不是通用"BATTLE START"，而是
    **MASTER ARTS 発動**（核心回路的战斗开始效果）——fx 包 artfx_fx_battle_1
    里的 `ui_text_masterarts` 纹理实锤。先发队伍里没有任何人装备核心回路时
    不播，回空的 211 放行即可（RPCATBonus 接住空列表）。
    """
    # 敌人属性有効率（情报卡用）先推，和战斗开场无关
    _push_enemy_element_rates(conn)
    # 世界BOSS 常驻被动图标（水曜 复活一次）
    try:
        _wb_apply_boss_passive_icons(conn)
    except Exception:
        pass
    # GM 测试战：跳过 MASTER ARTS 开场演出（2026-10-26 用户实报
    # "世界BOSS测试战斗一进战斗就卡住"）。测试战不走挑战面板，客户端
    # RPCStartStatus 处理 225/218 时 GetAttackData NRE；正式挑战
    # （battle_type=2）不受影响。211 同样能放行 RPCStartStatus（它监听
    # 所有 RPC 事件），这是没有核心回路时的既有路径。
    if conn.state.pop("gm_test_battle", False):
        try:
            _status_log(conn, "> [战斗] GM 测试战：跳过 MASTER ARTS 开场演出")
        except Exception:
            pass
        return push_start_turn(conn)
    if not _party_has_master_quartz(conn):
        try:
            _status_log(conn, "> [战斗] 队伍未装备核心回路 → 不播 MASTER ARTS 开场演出")
        except Exception:
            pass
        return push_start_turn(conn)
    tl = _timeline_infos(conn.state.get("atb") or [])
    info = {
        "caster": [0],
        "skill": OPENING_SKILL_ID,
        "target": {"x": 8, "y": 8},
        # IsMapCenter：BSC 以地图中心为演出中心
        "is_opening": True,
        "is_main_skill": False,
        "total_damage": 0,
        # ⚠️ 客户端 GetAttackData 直接 GetEnumerator()，null 会 NRE
        "attackees_info": {},
        "extra_status": {},
        # ⚠️ AttackPerformCmd.OnDataUpdate 对这两个字段**无 null 检查**
        # （UpdateRoleData 第一行就解引用 roleUpdate）——实机 02:13:13
        # 一进战斗就 NRE 卡死，栈：AttackPerformCmd.OnDataUpdate →
        # PlayerBattle.UpdateRoleData。必须发"空更新"对象。
        "cost_update": _empty_role_data_update(),
        "roles_data_update": _empty_role_data_update(),
    }
    # 225 是 DataSegment 分片协议（同 push_action）：先片数，再 JSON 列表
    conn.push(R.C_BATTLE, uint32=[[C2_SKILL_POLLING], []],
              sint32=[[POLLING_END]], strings=[["1"]])
    conn.push(R.C_BATTLE, uint32=[[C2_SKILL_POLLING], []],
              sint32=[[POLLING_END]],
              strings=[[_json([info]), "[]"]])
    conn.push(R.C_BATTLE, uint32=[[C2_OPENING_SKILL], []], sint32=[[]],
              strings=[[_json(tl)]])
    try:
        _status_log(conn, "> [战斗] 开场演出：225+218（skill %s battle_battlestart）"
                    % OPENING_SKILL_ID)
    except Exception:
        pass
    return info
