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
  * 自动攻略（wipeOut，2026-11-02 实装）：★3 全达成 + 钥匙够 → 扣钥匙、
    开该层 `wipe_gift` 礼盒 → 4097 [0,0,1] + GiftBoxResultInfo JSON
    （客户端事件 7 弹奖励报告）。
  * BuyKey（2026-11-02 实装）：客户端钥匙不足时自己算
    `count = CostKey - 当前钥匙`、`price = GetTowerApPrice(BuyApTimes) * count`
    并弹确认框；确认后发 cmd3 [towerId, count, wipeOut]。
    服务器按 `cost - 当前钥匙` 重新计算缺口（不信客户端 count 的数量），
    每把 50 BC（progressive_price 的 _towerAp 首行；后续行 -1 → 沿用 50），
    扣 BC → 发钥匙（可超上限）→ 4099 [0, towerId, wipeOut]。
    客户端 OnBuyKeyRply：非扫讨打开编队；扫讨立刻再发 StartStage(wipe)。
    BC 不足回 7（CAN_NOT_WITHDRAW → 客户端弹预付提示），不会误报 ★3。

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
import random

import server_config as SC

FLOORS = None
ENTRY_QUEST = 204      # 「爆弾の捜索（1）」完成后才开放无限之塔入口
ENERGY = 4096          # EnergyType.EndlessTower
C2_STAGE_START = 4097
C2_SYNC = 4098
C2_BUY_KEY = 4099
ERR_KEY_NOT_ENOUGH = 3
ERR_CANNOT_WITHDRAW = 15
ERR_CAN_NOT_WITHDRAW = 7      # BuyKey BC 不足：客户端弹预付提示
TOWER_KEY_BC = 50             # 每把钥匙 50 BC（_towerAp 首行；后续沿用）
PRICES = None

# 2026-11-02 用户指定：正常攻略（手动打）的追加掉落。
#   现有 itemdrop 池掉落保持不变；另按层说明追加一次判定：
#     * 1-70 层：说明物品是回路（class 6/7/15）→ 10%；
#     * 71-200 层：「制覇者」/「真・制覇者」装備品引換補助チケ
#       （item 168 / 3071）→ 10%。
#   2026-11-02 晚：三类（回路 / 制覇者 / 真・制覇者）统一改为 10%
#   （原 20% / 15% / 15%）。
# 自动攻略（wipeOut）不受影响，仍 100% 发 wipe_gift。
NORMAL_QUARTZ_RATE = 0.10
NORMAL_TICKET_RATE = 0.10
NORMAL_TICKET_IDS = (168, 3071)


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


def _prices():
    global PRICES
    if PRICES is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "progressive_price.json")
        try:
            with open(path, encoding="utf-8") as f:
                PRICES = json.load(f) or {}
        except (OSError, ValueError):
            PRICES = {}
    return PRICES


def tower_ap_price(times):
    """客户端 DesignProgressivePriceForm.GetTowerApPrice(times) 的复刻。

    `_towerAp > 0` 的行直接用；`-1` 或行不存在 → 沿用最后一个正值
    （设计表首行 50，后续全是 -1 → 恒 50 BC/把）。
    """
    rows = _prices()
    last = TOWER_KEY_BC
    for key in sorted(rows, key=lambda x: int(x)):
        row = rows.get(key) or {}
        v = int(row.get("_towerAp") or 0)
        if v > 0:
            last = v
        elif v == -1:
            pass                    # 客户端取上一行的值，last 已保留
    row = rows.get(str(int(times or 1))) or {}
    v = int(row.get("_towerAp") or 0)
    return v if v > 0 else last


def normal_drop(tower_id):
    """正常通关的追加掉落物品与概率：返回 (item_id, rate)。

    数据源 = 该层 `wipe_gift`（礼盒里的唯一物品槽，另有米拉货币）：
      * class 6/7/15 = 回路 → 10%；
      * item 168 / 3071 = 制覇者/真・制覇者 装备引换券 → 10%。
    现有 itemdrop 池（86101…）的掉落保持原样，不在这里处理。
    无追加物品时返回 (0, 0.0)。
    """
    try:
        row = floor_row(tower_id)
        gid = int(row.get("wipe_gift") or 0)
        if not gid:
            return 0, 0.0
        import items as IT
        import rewards as RW
        res = RW.resolve_group(gid) or {}
        for raw_iid in (res.get("items") or {}):
            iid = int(raw_iid)
            if IT.item_class(iid) in IT.QUARTZ_CLASSES:
                return iid, NORMAL_QUARTZ_RATE
            if iid in NORMAL_TICKET_IDS:
                return iid, NORMAL_TICKET_RATE
        return 0, 0.0
    except Exception:
        return 0, 0.0


def roll_normal_drop(tower_id):
    """按 normal_drop 的概率 roll 一次；命中返回 item_id，未命中返回 0。"""
    iid, rate = normal_drop(tower_id)
    if iid and rate > 0 and random.random() < rate:
        return iid
    return 0


def entry_unlocked(conn):
    """无限之塔入口是否开放（2026-10-31 用户要求：quest 204 完成后才开放）。

    客户端入口 = trigger 724（`_aPanelName=panel_tower`，可客户端触发）。
    服务端在 h_trigger / design.fire_trigger 里拦 724：quest 204 未完成时
    ACK 0（客户端不执行 ShowPanel），玩家点塔入口不会有任何反应。
    这样也不会再出现「面板打开后 _topStage=null NRE → 永久 loading」。
    """
    try:
        import quests as Q
        return Q.done(conn, ENTRY_QUEST)
    except Exception:
        return False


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


def _ensure_current_quest(conn):
    """打开面板时，把「当前层」的任务预先接取（2026-10-31 用户第 4 条）。

    客户端 PanelEndlessTower.CheckTopStage 从第 1 层往后找第一个
    「星数够 + QuestUtil.IsBrowsable(quest)」的层；**第一层都不 browsable**
    时 topStage 仍是 null 就 return，随后 InitializeFocusStage 对
    `_topStage.Group` 直接 NRE → 协程死掉 → PanelLoadingMinor("EndlessTower")
    永远不关 = 玩家看到的「进去一直 loading」。

    为什么第一层会不 browsable：第 1 层 quest 60501 的 `_triggerOnBrowse`
    = 46001，条件包含「quest 204 已完成」。线上 24 个账号里只有测试号
    做过 204，其他人 `IsBrowsable(60501)` 恒为 false → 首次打开面板
    必触发上面的 NRE。客户端 DLL 侧由 `patchdll --tower-browse` 给
    60501 开洞；服务器这里预接当前层任务，保证任务表/进度/宝箱显示正常，
    玩家点「出撃」时也不用再等接取（`_start` 里仍保留一次 Q.start 兜底）。
    """
    try:
        import quests as Q
    except Exception:
        return
    for tid in sorted(_floors(), key=lambda x: int(x)):
        row = floor_row(tid)
        qid = int(row.get("quest") or 0)
        if not qid or Q.done(conn, qid):
            continue
        if not Q.started(conn, qid):
            try:
                Q.start(conn, qid)
                _log("> [无限之塔] Sync 预接取当前层 quest %s（第 %s 层）"
                     % (qid, tid))
            except Exception as e:
                _log("! [无限之塔] Sync 预接取 quest %s 失败：%s %s"
                     % (qid, type(e).__name__, e))
        return


def handle(conn, u32, u64, s32, strs):
    cmd = int(s32[0][0]) if s32 and s32[0] else 0
    arg = [int(x) for x in (s32[1] if len(s32) > 1 else [])]
    if cmd == 2:                      # Sync
        _ensure_current_quest(conn)
        n = max(1, int(conn.state.get("tower_buy_ap_times") or 0))
        _reply(conn, C2_SYNC, [0, n])
        _log("> [无限之塔] Sync -> 4098 [0,%s]（BuyApTimes）" % n)
        return
    if cmd == 1:                      # StartStage
        _start(conn, arg)
        return
    if cmd == 3:                      # BuyKey
        _buy_key(conn, arg)
        return
    _log("! [无限之塔] 未知 cmd %s %s" % (cmd, arg))


def _buy_key(conn, arg):
    """cmd3 BuyKey [towerId, count, wipeOut]（2026-11-02 实装）。

    客户端在 CheckKeyEnough 失败时弹 9615 确认框，count = CostKey - 当前钥匙，
    price = GetTowerApPrice(BuyApTimes) * count。服务器不信任 count：按本层
    cost 与当前钥匙重算缺口，按缺口收费发钥匙，避免改包多买/少付。

    · 缺口 0（钥匙已够，竞态/改包）→ 直接回成功，不扣 BC；
    · BC 不足 → 4099 [7, tower, wipe]：客户端 TowerErrorHandler 的 7 分支
      走 HandleCanNotWithDraw（预付提示），不能用 15（那是 ★3 未达成提示）；
    · 成功 → 4099 [0, tower, wipe]；wipe=1 时客户端立刻再发 StartStage。
    """
    import currency as CUR
    import energy as E
    tower = int(arg[0]) if arg else 0
    wipe = bool(int(arg[2]) if len(arg) > 2 else 0)
    row = floor_row(tower)
    if not row:
        _reply(conn, C2_BUY_KEY, [1, tower, 0])
        _log("! [无限之塔] BuyKey 层号 %s 不存在 -> 4099 [1]" % tower)
        return
    cost = int(row.get("cost") or 1)
    have = E.get(conn, ENERGY)
    need = max(0, cost - have)
    if need <= 0:
        _reply(conn, C2_BUY_KEY, [0, tower, 1 if wipe else 0])
        _log("· [无限之塔] BuyKey 第 %s 层钥匙已够 %s/%s，无需购买"
             % (tower, have, cost))
        return
    times = max(1, int(conn.state.get("tower_buy_ap_times") or 1))
    unit = tower_ap_price(times)
    price = unit * need
    if not CUR.can_pay(conn, [(1, price)]) or not CUR.spend(conn, [(1, price)]):
        _reply(conn, C2_BUY_KEY, [ERR_CAN_NOT_WITHDRAW, tower,
                                  1 if wipe else 0])
        _log("! [无限之塔] BuyKey 第 %s 层 BC 不足：需 %s（%s 把 x %s）"
             " 持有 %s -> 4099 [7]"
             % (tower, price, need, unit, CUR.get(conn, 1)))
        return
    conn.state["tower_buy_ap_times"] = times + 1
    E.grant(conn, ENERGY, need)         # 推 513；钥匙可超上限
    _reply(conn, C2_BUY_KEY, [0, tower, 1 if wipe else 0])
    _log("> [无限之塔] BuyKey 第 %s 层：买 %s 把 x %s BC（第 %s 次）"
         " → 钥匙 %s，BC 余 %s%s"
         % (tower, need, unit, times, E.get(conn, ENERGY),
            CUR.get(conn, 1), "（自动攻略）" if wipe else ""))


def _gift_json(res):
    """GiftBoxResultInfo（客户端 ReportItems 直接读 currency/item/role 三键）。"""
    def _d(m):
        return {str(int(k)): int(v) for k, v in (m or {}).items() if int(v)}
    return json.dumps({"currency": _d(res.get("currency")),
                       "item": _d(res.get("items")),
                       "role": _d(res.get("roles"))},
                      ensure_ascii=False, separators=(",", ":"))


def _wipe_out(conn, tower, row):
    """自动攻略（扫讨）：已 ★3 通关的层，用钥匙直接领一次通关奖励。

    ★ 2026-11-02 用户第 4 条「无限塔的自动攻略修一下」——旧实现回
    `4097 [15]`（客户端弹 9618「无法自动攻略」），完全没实现。

    客户端（PanelEndlessTower，反编译 301828/302071/302283）：
      * 按钮 isEnabled = StageAchvs 全达成 且 WipeOutGift != 0；
      * OnWipeOutBtnClick → StartStage(towerId, wipeOut=true) → cmd1 [tower,1]；
      * 4097 StageStartReply：intArgs=[0, ?, 1] 且 strings[0] 有 JSON 时
        派发事件 7 → CReportData(ReportType.EndlessTowerRush) 奖励报告。
    服务器侧：层已解锁（调用方已校验前一层）/ 三星全达成 / 钥匙够 →
    扣该层 cost 把钥匙 → 用与正常攻略相同的 `rewards.tower_clear_drops`
    入账（现有池 + 20%/15% 追加）→ 回 4097 [0,0,1]+JSON。
    ★ 2026-11-02 用户第 2 条：自动攻略不再固定发 `wipe_gift`（100% 回路），
      掉落与正常攻略一致。
    """
    import energy as E
    import rewards as RW
    stars = [int(x) for x in (row.get("stage_achvs") or []) if int(x or 0)]
    acc = conn.state.get("achievements") or {}
    if stars and not all(str(a) in acc for a in stars):
        _reply(conn, C2_STAGE_START, [ERR_CANNOT_WITHDRAW])
        _log("! [无限之塔] 第 %s 层自动攻略：评价未全达成 %s -> 4097 [15]"
             % (tower, stars))
        return
    cost = int(row.get("cost") or 1)
    have = E.get(conn, ENERGY)
    if have < cost:
        _reply(conn, C2_STAGE_START, [ERR_KEY_NOT_ENOUGH, tower])
        _log("· [无限之塔] 第 %s 层自动攻略：钥匙不足 %s/%s -> 4097 [3,%s]"
             % (tower, have, cost, tower))
        return
    E.spend(conn, ENERGY, cost)
    # 与正常攻略共用同一掉落函数：现有池 + 20%/15% 判定 + 奖励编辑器追加。
    res = RW.tower_clear_drops(conn, tower)
    RW.grant_result(conn, res, tag="无限之塔自动攻略 第%s层" % tower)
    _reply(conn, C2_STAGE_START, [0, 0, 1], [_gift_json(res)])
    _log("> [无限之塔] 第 %s 层自动攻略：钥匙-%s（余 %s）奖励 %s"
         % (tower, cost, E.get(conn, ENERGY), RW.result_summary(res)))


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
    # ★ 2026-10-30 安全审计：层号来自客户端，必须按顺序推进——
    #   上一层 quest 未完成时拒绝开战（否则改包可跳层刷奖励/授星）。
    if SC.ONLINE_RULES and tower > 1:
        prev = floor_row(tower - 1)
        pq = int(prev.get("quest") or 0)
        if pq:
            import quests as Q2
            if not Q2.done(conn, pq):
                _reply(conn, C2_STAGE_START, [ERR_CANNOT_WITHDRAW])
                _log("! [无限之塔] 第 %s 层未解锁（前一层 quest %s 未完成）"
                     " -> 4097 [15]" % (tower, pq))
                return
    if wipe:
        # 2026-11-02 用户第 4 条：自动攻略（扫讨）已实装。
        _wipe_out(conn, tower, row)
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
