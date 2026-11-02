# -*- coding: utf-8 -*-
"""无限之塔（PlayerEndlessTower）服务器侧（2026-10-21）。

用户报"无限之塔进不去"。反编译 + 实机排查：
  * 入口 = tutorial 57（_arg3="panel_tower"）→ panel_tower；
  * PanelEndlessTower.OnPanelEnable → SyncUpdateGroup：
        Sync() 后 `while (BuyApTimes == 0) yield return frame;`
    —— 服务器**没有 S_ENDLESS_TOWER 处理器**，客户端永远等不到 4098，
       PanelLoadingMinor("EndlessTower") 一直不关 = 进不去。
  * 面板只认 4098 里的 intArgs[1]（BuyApTimes）；必须 >=1 才会跳出等待。

协议（PlayerEndlessTowerServerCmd L64993 / ClientCmdRT L356337）：
  上行 cmd 在 sint32[0]，参数在 sint32[1]：
    cmd1 StartStage [towerId, wipeOut]
    cmd2 Sync       []
    cmd3 BuyKey     [towerId, count, wipeOut]
  下行 cmd 在 sint32[0]，参数 sint32[1]，字符串 strings[0]：
    4097 StageStartReply [errorNo, ?, wipeOutFlag]
         errorNo=0 → 正常；带 wipeOutFlag=1 且 strings[0] 有 JSON 才发 7 号
         事件（扫荡奖励）。错误码走 TowerErrorHandler：
             3 → 键不足（intArgs[1]=towerId）
             15/13/11/17 → 弹提示 + 事件 6（OnFail，关掉扫荡 loading）
             其它 → 9616 提示
    4098 SyncReply      [errorNo, BuyApTimes]
    4099 BuyKeyRply     [errorNo, towerId, wipeOutFlag]

本服实现：
  * Sync → 4098 [0, max(1, buy_times)]（0 会让客户端死循环）；
  * StartStage → 校验层号/钥匙 → 扣 EnergyType.EndlessTower(4096) →
    4097 [0,0,0] → battle.start_trigger_battle(trigger 200000+id)。
  * 胜利 → quest 60500+id complete（triggerOnReward = 1060000+id 礼盒）
    + 该层 3 个 stage_achv 授星。
  * 通关掉落（2026-10-21）：每层说明「【ドロップ】…」= _rRewardTextId，
    同时作 itemdrop 池 id（86101…）。rewards.battle_reward 在该层开战时
    （conn.state["tower_battle"]）roll 1 格（等概率；嵌套 type4 池递归）。
  * 扫荡（wipeOut）暂不支持：4097 [15] → 客户端弹 9618 并关 loading。
  * BuyKey 暂不支持：4099 [15, towerId, 0]（同样走 OnFail，不会卡死）。

★ 每层敌人编成（2026-10-21 还原）：客户端 design 的 mob_group
   23571-23770 只有占位 `_skin=nm001_05`，原版编成不随客户端保存。
   社区 wiki `akatuki.swiki.jp/index.php?無限の塔` 的报酬表保留了全
   200 层的「敵：」栏 → `tower_floor_lineups.json`；
   `build_tower_mobs.py` 把名字翻译成 role 行并生成 `tower_mobs.json`，
   `battle._load_trigger_mobs` 自动叠加到 trigger_mobs：
     * 1-70 层：role 800001-800322 存在按层编排的原版套装（每 10 层
       一组 22 个 role，id 间隔 50），**role/数值均为原版精确数据**；
     * 71-194/196-199 层：wiki 只给名字，role 取自 800xxx 同名变体
       （按目标 HP 选最接近的一行），HP 按层数/推奨戦力曲线覆盖；
     * 195/200 层：wiki 原版即为ランダム → random_pool 每次开战抽 4-6 人
       （battle.trigger_mob_spec 的 random_pool 分支）。

数据：endless_tower.json（build_endless_tower.py 生成）。
"""
import json
import os

FLOORS = None
ENERGY = 4096          # EnergyType.EndlessTower
C2_STAGE_START = 4097
C2_SYNC = 4098
C2_BUY_KEY = 4099
ERR_KEY_NOT_ENOUGH = 3
ERR_CANNOT_WITHDRAW = 15


def _log(msg):
    try:
        import game_server as GS
        GS.log(msg)
    except Exception:
        pass


def _floors():
    global FLOORS
    if FLOORS is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "endless_tower.json")
        try:
            with open(path, encoding="utf-8") as f:
                FLOORS = (json.load(f) or {}).get("floors") or {}
        except (OSError, ValueError):
            FLOORS = {}
    return FLOORS


def floor_row(tower_id):
    return _floors().get(str(int(tower_id or 0))) or {}


def is_tower_trigger(tid):
    tid = int(tid or 0)
    return 200001 <= tid <= 200200


def _reply(conn, cmd, args, strs=None):
    """下行：sint32[0]=cmd, sint32[1]=args, strings[0]=strs。"""
    import rpc_ids as R
    conn.push(R.C_ENDLESS_TOWER,
              sint32=[[int(cmd)], [int(x) for x in (args or [])]],
              strings=[list(strs or [])])


def _set_energy_payload(conn):
    """只让客户端 HUD 刷新钥匙数（E.spend 已推 513，这里不用重复）。"""
    return


def handle(conn, u32, u64, s32, strs):
    cmd = int(s32[0][0]) if s32 and s32[0] else 0
    arg = [int(x) for x in (s32[1] if len(s32) > 1 else [])]
    if cmd == 2:                      # Sync
        n = max(1, int(conn.state.get("tower_buy_ap_times") or 0))
        _reply(conn, C2_SYNC, [0, n])
        _log("> [无限之塔] Sync -> 4098 [0,%s]（BuyApTimes）" % n)
        return
    if cmd == 1:                      # StartStage
        _start(conn, arg)
        return
    if cmd == 3:                      # BuyKey（未实现）
        tower = int(arg[0]) if arg else 0
        _reply(conn, C2_BUY_KEY, [ERR_CANNOT_WITHDRAW, tower, 0])
        _log("· [无限之塔] BuyKey 未实现（tower=%s count=%s）"
             % (tower, arg[1] if len(arg) > 1 else 0))
        return
    _log("! [无限之塔] 未知 cmd %s %s" % (cmd, arg))


def _start(conn, arg):
    import energy as E
    import battle as B
    tower = int(arg[0]) if arg else 0
    wipe = bool(int(arg[1]) if len(arg) > 1 else 0)
    row = floor_row(tower)
    if not row:
        _reply(conn, C2_STAGE_START, [1])       # 通用错误：9616
        _log("! [无限之塔] 层号 %s 不存在 -> 4097 [1]" % tower)
        return
    if wipe:
        # 扫荡奖励 JSON 未实现；error 15 会让客户端弹 9618 并派发 event 6
        # （OnFail 关掉 "EndlessTowerWipe" loading），不会卡住。
        _reply(conn, C2_STAGE_START, [ERR_CANNOT_WITHDRAW])
        _log("· [无限之塔] 第 %s 层扫荡未实现 -> 4097 [15]" % tower)
        return
    cost = int(row.get("cost") or 1)
    have = E.get(conn, ENERGY)
    if have < cost:
        _reply(conn, C2_STAGE_START, [ERR_KEY_NOT_ENOUGH, tower])
        _log("· [无限之塔] 第 %s 层钥匙不足 %s/%s -> 4097 [3,%s]"
             % (tower, have, cost, tower))
        return
    E.spend(conn, ENERGY, cost)
    # ★ 客户端 HandleStartCmd 对未知 quest 会 new Quest()；而
    #   HandleCompleteCmd/HandleCompleteStepCmd 都有 HasQuest 守卫——
    #   不先推 513（Start），胜利时的 530/514 会被客户端直接丢掉，
    #   下一层仍显示锁。所以开战前就接取本层任务。
    qid = int(row.get("quest") or 0)
    if qid:
        try:
            import quests as Q
            Q.start(conn, qid)
            _log("> [无限之塔] 第 %s 层接取 quest %s（先 513）" % (tower, qid))
        except Exception as e:
            _log("! [无限之塔] 第 %s 层接取 quest %s 失败：%s %s"
                 % (tower, qid, type(e).__name__, e))
    _reply(conn, C2_STAGE_START, [0, 0, 0])
    conn.state["tower_battle"] = tower
    mg = int(row.get("mob_group") or 0)
    scene = int(row.get("scene") or 208)
    trig = int(row.get("trigger") or 0)
    _log("> [无限之塔] 第 %s 层开战：扣钥匙 %s（余 %s）mob_group %s scene %s"
         % (tower, cost, E.get(conn, ENERGY), mg, scene))
    B.start_trigger_battle(conn, mg, scene, trigger_id=trig)


def after_battle(conn, battle_tid):
    """胜利收尾（battle.push_end_battle 胜利分支调用，训练后同位置）。"""
    tid = int(battle_tid or 0)
    if not is_tower_trigger(tid):
        return
    tower = tid - 200000
    row = floor_row(tower)
    if not row:
        return
    conn.state.pop("tower_battle", None)
    qid = int(row.get("quest") or 0)
    if qid:
        try:
            import quests as Q
            Q.start(conn, qid)          # 防御：旧流程/重进时客户端没有该 quest
            Q.complete(conn, qid)       # 推 514 + triggerOnReward 礼盒
            _log("> [无限之塔] 第 %s 层通关：quest %s 完成 + 礼盒 %s"
                 % (tower, qid, row.get("reward_trigger")))
        except Exception as e:
            _log("! [无限之塔] 第 %s 层 quest %s 完成失败：%s %s"
                 % (tower, qid, type(e).__name__, e))
    stars = [int(x) for x in (row.get("stage_achvs") or []) if int(x or 0)]
    if stars:
        try:
            import achv
            achv.grant(conn, stars)
            _log("> [无限之塔] 第 %s 层授星 %s" % (tower, stars))
        except Exception as e:
            _log("! [无限之塔] 授星失败：%s %s" % (type(e).__name__, e))
