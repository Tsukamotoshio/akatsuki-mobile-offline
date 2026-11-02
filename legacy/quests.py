"""任务引擎（终版 design 驱动）—— quest 101 / 102 的完整链。

取代 quest102.py（旧实现是"服务器自己编步骤推进"，现在改为照终版触发器走）：

  quest 101「遊撃士協会へ」（steps=1）
      接取：无条件（trigger 110101 无动作）—— 进城自动接
      完成：到公会点ミシェル（街区事件 5001）→ Complete +
            执行 reward 触发器 1000101（**发角色 302=クロエ** + XP 100 + 礼盒）
  quest 102「遊撃士の認定試験」（steps=6）—— **"完成窗口"模型**（2026-10-10 深夜定案）：
      客户端 CheckCompletedStep（CheckQuestCondition.cs）是**精确相等**：
          !HasPendingStep() && Status==Pending && Step == CompletedStep
      两块教学板/蓝光点的 _clientTriggerable 检查由它门控 —— 窗口不对，
      客户端连 S_INTERACT 都不发（实机日志实证）。所以 102 的推进 = 把
      completed_step 推到设计表要求的精确值（全程无 pending，见 advance_window）：
        进本（pending=1，遭遇对话 50015 可踩）→ 第 1 场考试魔獣胜利
        →（推 killed_mobs 2 只，客户端自查 110206「2×100101」）
        → 窗口 2（AVG 20142 → **アーツ板 50017/AVG 20004 可踩**；
          此窗口内副本战斗普通攻击/战技打不动，只能アーツ）
        → アーツ击破 → 110228 → 窗口 3（**クラフト板 50019/AVG 20005 可踩**）
        → クラフト击破 → 110229 → 窗口 4（救出，AVG 10124）
        → 110230（进 20052 时补推）→ 窗口 5（AVG 10125；最后一层刷猟兵）
        → 击破猟兵 → 110231（AVG 10126）→ 窗口 6
        → 回公会报告 → 110234（完成）+ reward 1000102
      步数文案（design 60031-60036）与窗口一一对应：1=突入 / 2=アーツ /
      3=クラフト / 4=救出 / 5=猟兵 / 6=报告。

进度记在 conn.state：
    quests    : {str(qid): {"status": 0未接/3进行/4完成, "pending_step": n,
                            "completed_step": n}}
    q102      : {"kills": n, "arts": n, "craft": n, "boss": bool}（日志用）
    q101      : {"step": n}
"""

import datetime as _dt
import json
import os
import threading

import design as D
import rpc_ids as R

# 任务 512 DataSegment 的「片数 + 数据」两包必须原子发送。`_push_resync`
# 可能从多个 threading.Timer 线程并发调用（训练结算/剧情尾/换日）——
# 两线程各发一个 "1" 头再各发数据时，客户端会收到「头、头、数据、数据」，
# 把第二个 "1" 当 QuestSyncData JSON 解析 → JsonSerializationException →
# `PlayerQuest.HandleSyncCmd` NullReference（2026-10-25 14:21:42 实机）。
_QUEST_SYNC_LOCK = threading.RLock()

Q101 = 101
Q102 = 102

# 考试副本：instance 12 / section 51（终版 panel trigger 1001 的 _aPanelParams=[12,51,0]）。
# 旧 50012 写的是 (11,51)——11/12 都叫「クロスベル市ジオフロント」，进本两个都收。
EXAM_INSTANCE = 12
EXAM_SECTION = 51
EXAM_PREPARE_TRIGGER = 1001     # panel_dungeon_prepare [12,51]
EXAM_ENTER_TRIGGER = 50012      # 兜底：直接进本(11,51)
# 考点剧情（AVG 10003）结束、110227 接取 102 之后，隔多久弹「出击准备」面板
# （设计：对话结束 → 面板自动弹出；留一点缓冲等 AVG 收尾。离线测试置 0）。
EXAM_PANEL_DELAY = 2.0

# ★ 2026-10-31 线上实报（callum521，04:00:40）：点考点光点 5003 → 服务器推
#   110226（AVG 10003），但客户端没有回报尾触发器 110227（日志无 110227、
#   存档也没有 102），表现就是"米歇尔开始考试的提示有了，但去ジオフロント
#   的准备面板不弹"。客户端侧 AVG 为什么没走完（场景切换中丢队列/资源卡住）
#   服务器无法直接判定，但可以给玩家一条恢复路径：
#   点过一次 5003 之后，**隔 EXAM_INTRO_RETRY_SECONDS 再点 5003** = 玩家已
#   从 AVG 里出来了（AVG 面板会挡住城镇点击）→ 视为"开场已经看过/播不出来"，
#   直接接取 102 + 弹准备面板，不再重播 109 帧的 AVG。
#   exam_intro 进 SAVE_KEYS：玩家卡住后重启客户端/换连接也能恢复。
EXAM_INTRO_RETRY_SECONDS = 30.0

# 考试层（cros 钢系专用层，见 dungeon.SECTION_FLOORS / build_section_floors.py）。
# 2026-10-10 对照国服首测视频 + 楼层↔任务全表扫描实锤：考试场地 =
# "地下空间A区域"（ジオフロント）= 60001_00000（触发器条件直指 quest 102）；
# 后续楼层 20051/20052/20053（每层 1 只怪 + 关底球），猟兵 Boss 刷在最后一层。
EXAM_FLOORS = ("60001_00000", "20051_00000", "20052_00000", "20053_00000")
EXAM_BOSS_FLOOR = "20053_00000"

# 第 1 步的考试对象：mob_group 100101 = nm006_03（110206 的 _cQuestMob1Id=100101）。
# 考试层 60001_00000 自带的 3 只静态魔獣（floor_mobs.json 的 group =
# 楼层 JSON 的 MobId：101/102/103；role 100101/100102/100103）。
# 2026-10-10 窗口模型：第 1 场战斗后直接推 killed_mobs=2（设计里这场 = 2 只
# 的量的"2×100101"），实测可让客户端自查 110206（不再要求真的两场）。
EXAM_MOB_GROUP = 100101
EXAM_FLOOR_MOB_GROUPS = (101, 102, 103)

# quest 102 的"完成窗口"号（= 客户端 CheckCompletedStep 的精确值）。
# 对应关系见模块 docstring；舞台场景都挂在这些窗口上（design 50015-50028）。
WIN_INTRO = 1        # 进本（pending=1；遭遇对话 50015/AVG 20003）
WIN_ARTS = 2         # アーツ窗口（50017/20004；普通攻撃无效）
WIN_CRAFT = 3        # クラフト窗口（50019/20005）
WIN_RESCUE = 4       # 救出窗口（AVG 10124 = 50026）
WIN_BOSS = 5         # 猟兵窗口（AVG 10125 = 50027）
WIN_REPORT = 6       # 报告窗口（AVG 10126 = 50028）

# 窗口之间补播用（没有板承载时兜底，见 _fire_scene_if_unplayed）：
WIN_SCENE_TRIGGERS = {
    WIN_ARTS: (50017, "アーツ教学 20004"),
    WIN_CRAFT: (50019, "クラフト教学 20005"),
    WIN_RESCUE: (50026, "救出 10124"),
    WIN_BOSS: (50027, "猟兵 10125"),
}

# 动态任务魔獣（nm006_03 = 緑ヒツジン）的 uid 池：旧动态刷怪模型遗留
# （2+2+1 只，未死的每层重刷）——2026-10-10 窗口模型后不再动态刷，仅保留
# uid 判定兼容。地图静态怪 uid 不会撞（整段从 101000901 起）。
QUEST_MOB_UID_BASE = 101000901
EXAM_MOB_POOL = 5
# nm006_03 的战斗 role：role_model_info 42024 = nm006_03/nm006_03，
# 按 lv1 档取 role 100341（hp 150 / spd 17 / 普通攻击 9006）。
NM006_ROLE = 100341
NM006_HP = 150.0
NM006_SPD = 17.0
NM006_ATK = 9006

# 第 5 步的猟兵 boss（动态刷在最后一层）：猟兵《ニーズヘッグ》剣+斧两个人
# （剧情 60035："誘拐犯が猟兵だって？…この２人、かなりデキる"）。
BOSS_UID = 101000951
BOSS_ROLES = [10901, 11001]          # role：剣 / 斧
BOSS_HP = [179.6, 270.9]
BOSS_SPD = [17.4, 17.4]
BOSS_ATK = 8119
BOSS_GROUP = 1513                    # mob_group：skin uc003_09（猟兵野外模型）


def _log(msg):
    try:
        import game_server as GS
        GS.log(msg)
    except Exception:
        pass


def _push_quest(conn, cmd, *args):
    conn.push(R.C_QUEST, uint32=[[cmd], list(args)], strings=[[]])


# After/Future（イベント书 8081-8088 的 quest）：原设计窗口
# 2024-03-21 06:00 ～ 2024-06-12 12:00 JST，2026 年已过期。
# 用户 2026-10-18 指定改为 2026-10-18 ～ 2050-10-18（JST 06:00）。
AFTER_FUTURE_QUESTS = tuple(range(48081, 48089))
AFTER_FUTURE_START = "202610180600"
AFTER_FUTURE_END = "205010180600"


def push_after_future_dates(conn):
    """C_QUEST Date(544)：覆盖 After/Future 8 条 quest 的日期窗口。

    客户端 PlayerQuest.HandleDateCmd 把 (start,end,tz,cycle) 写进
    _questDateSettingLookup；QuestUtil 取日期时优先于设计表。

    2026-10-30 用户：After/Future 必须主线全部结束后才开放。
    最终话 = quest 932「仲間（最終話）」；未完成时不推 Date 覆盖，
    客户端回退设计表里的 2024 年窗口 → 活动书不显示。
    """
    if not done(conn, 932):
        return
    for qid in AFTER_FUTURE_QUESTS:
        conn.push(R.C_QUEST, uint32=[[544], [qid, 9, 0]],
                  strings=[[AFTER_FUTURE_START, AFTER_FUTURE_END]])


def _qstate(conn):
    return conn.state.setdefault("quests", {})


# 序章任务 → 剧情成就（S 链，2026-10-10 深夜考证自 achievement 表 desc
# "序章『XX』をクリアした"）：105 詐欺事件の調査(3) → 【S1】(25 BC)、
# 107 遊撃士の仕事 → 【S2】(200 BC)。完成时授予 → 客户端轮询取走 →
# 手帳出现"可领取" → 领取走 achv cmd19（会真的发 BC）。
#
# 2026-10-11 全量考证：achievement 3381-3433 =【S1】-【S53】全 53 条，
# desc「<章>『任务名』をクリアした」的「任务名」反查 quest 表 _name 文本
# **逐条自动配对**（_incoming/_map_story_quests.py），标 #≈ 的两条是官方
# 自己 desc 重复（二章『ツァイス支部の応援』出现两次，3386 在 S7 前、
# 3388 在 S7 后）——只能按 id 序近似挂到 264/303 两条同名任务上。
# 一章以后的任务链尚未实装，**这里先把映射全铺好**：剧情做过去时
# quests.complete 会照常授予对应 S 成就，不需要再改代码。
QUEST_ACHV = {
    # —— 序章 ——
    105: 3381, 107: 3382,
    # —— 一章 ——
    201: 3383, 203: 3384, 206: 3385,
    # —— 二章 ——
    264: 3386,      # ≈ ツァイス支部の応援要請(1)（desc 与 3388 重复）
    305: 3387,
    303: 3388,      # ≈ ツァイス支部の応援要請(2)
    # —— 三章 ——
    403: 3389, 404: 3390, 407: 3391,
    # —— 四章 ——
    503: 3392, 506: 3393, 561: 3394,
    # —— 五章 ——
    657: 3395, 608: 3396, 610: 3397,
    # —— 六章 ——
    704: 3398, 708: 3399, 711: 3400,
    # —— 七章 ——
    801: 3401, 802: 3402, 803: 3403, 804: 3404, 805: 3405, 806: 3406,
    807: 3407, 808: 3408, 809: 3409, 810: 3410, 811: 3411, 812: 3412,
    813: 3413, 814: 3414, 815: 3415, 816: 3416, 817: 3417, 818: 3418,
    820: 3419, 822: 3420, 824: 3421,
    # —— 终章 ——
    902: 3422, 904: 3423, 906: 3424, 908: 3425, 910: 3426, 912: 3427,
    914: 3428, 916: 3429, 918: 3430, 920: 3431, 924: 3432, 932: 3433,
}

# 考试后引导旗标（左下角气泡换人，2026-10-10 深夜资源考证）：
#   _Dialog90020i（ミシェル「遊撃士資格認定試験は、もうすぐ開始…」6001）
#       显示条件 = 反向 NOT(quest 9001 完成 OR quest 102 第 1 步)；
#   _Dialog90181（クロエ「実績を達成するとメッセージが届くようですね！
#       手帳を開いて報酬を受け取りに行きましょう！」6029）
#       显示条件 = quest 9018 status3 第 1 步。
# 昨晚关掉"占位任务批量自动完成"后没人点这两个旗标 → 气泡卡在ミシェル旧状态。
EXAM_MARKER_DONE = 9001
EXAM_TUTORIAL = 9018

# 聊天/社区教程（9050/9051，type32 单步教程）：**开启动作本身即第 1 步完成**。
# 客户端完成信号 95509/95519（挂在聊天室 输入/退出 按钮上）的条件是
# CheckCompletedStep(step1)（无 pending + completed==1==Step）；只 Start 会
# 卡在 pending1 → 实机 2026-10-16："点开聊天后前一步引导不消失，进行不下去"。
# atype2 接取走 start_tutorial_windowed；老档由 _heal_tutorial_windows 自愈。
TUTORIAL_WINDOW_QUESTS = frozenset((9050, 9051))


# ---------------------------------------------------------------------------
# 教学链级联（design trigger 95xxx 状态机，2026-10-10 深夜资源考证）
# ---------------------------------------------------------------------------
# 95xxx = 教学任务状态机：95|<任务后两位>|<s>（s=1 接取 atype2 / s=9 完成
# atype1 / s=2..8 推进 atype3）。多数行带 _clientTriggerable=1——客户端在
# 特定按钮上挂"触发器发送器"（28 字节小组件，厂里数据驱动），点按钮并自查
# 条件通过后发 S_TRIGGER 上报（resources.assets 实证）：
#   95189 ← panel_bracer_journal 実績页 Button_CollectAll（一键领取）→ 完成 9018；
#   95469 ← panel_identify 的 Button_Identfy（鉴定确认）→ 完成 9046；
#   95479 ← panel_training 教官选择 Button_Confirm（或 Skip9047）→ 完成 9047。
# 少数行**没有** _clientTriggerable（95461=开 9046 / 95471=开 9047）——
# 客户端永远不会发，官方由服务器接续执行。此前缺的就是 95189 的后续一步：
#   9018 完成 → 没人开 9046 → 气泡 6078「さっそく鑑定してみましょう～！」
#   + 鑑定红点（Button_Identify 的 Sprite_Notice）永不出现（用户报"指引断掉"）。
# 实机 2026-10-10 18:11 日志实证：点一键领取 → 客户端 S_TRIGGER [95189] →
# 我们完成 9018 后链条即断（无 95461）+ design 里 95461 非客户端发送项。
TUTORIAL_IDENTIFY = 9046
TUTORIAL_TRAIN = 9047
TUTORIAL_GACHA = 9004

# 教学任务完成 → 接续执行的服务器侧启动触发器（design 行 atype2；可多个）
# 顺序（用户对照国服视频的引导线）：成就(手帐) → 鉴定 → 抽卡 → 训练
# (9047 教程 → 9013 第二遍) → **编成(9010)** → **新人訓練(9035 按钮引导)**
# →（用户打开依頼面板时）9021 选关 → 主线 160。
TUTORIAL_CASCADE = {
    9018: (95461,),            # 実績報酬领取(95189 完成 9018) → 开 9046 鑑定教程
    9046: (95041,),            # 鑑定完成(95469) → 开 9004 **抽卡**
                               #   （气泡 6008「ブレイサーコインが溜まった
                               #   みたいね♪ 支援を要請しましょ♥」+ FirstDraw）
    9004: (95471,),            # 抽卡完成(95049) → 开 9047 **训练**
                               #   ⚠️ 历史坑（2026-10-10 深夜）：曾在这里同时开
                               #   9013 → 9013+9047 两套教程指示器（_90131 /
                               #   _90471）在 panel_training 同屏各亮一个「次へ」
                               #   （用户实机报"进入训练界面出现两处明显错误的
                               #   次へ"）→ 已改回严格顺序链。
    9047: (95131,),            # 训练完成 → 开 **9013**（训练面板的第二遍引导
                               #   「仲間が増えた→訓練」；其完成 95139 由面板
                               #   Confirm/Skip9013 按钮上报）。⚠️ 9013 的完成
                               #   标记 90140 = 队例子菜单「編成」按钮的门控——
                               #   9013 完成前编成按钮不出现（实机 2026-10-10
                               #   两轮定位："编成按钮没有解锁、那个位置是空的"）。
    9013: (95101,),            # 9013 完成 → 开 **9010 编成教程**（气泡 6028
                               #   「さっそく新メンバーを出撃チームに編成しましょう！」；
                               #   此时编成按钮 90140 已满足）。9010 由客户端
                               #   95109（编成完了/Button_Skip9010）完成 →
                               #   160 解锁。官方顺序：9047 → 9013 → 9010。
    9010: (95351,),            # 编成完成 → 开 **9035 新人訓練按钮引导**
                               #   （2026-10-11 凌晨实钉：_90351 指示器 + 气泡
                               #   _Dialog90351 都挂在 panel_main_quickbar 的
                               #   Button_TutorialQuest＝「新人訓練」快捷按钮上；
                               #   点击按钮发 95359 完成 9035 并打开 panel_quickbattle）。
                               #   ⚠️ 不是 9048——9048 实为オーブメント店购买教程
                               #   （_90481 在 panel_orbment，95489 发送器在
                               #   Button_3Buy），与本链无关。
                               #   ⚠️ 9035 完成后**不开** 9021（见下）。
    9050: (95511,),            # 聊天教程完成(95509) → 开 **9051（装备/所持物教程）**
                               #   （窗口1）。实机 2026-10-16 晚：9050 完成后没人
                               #   接 9051 → 主界面左列被 [panel_main_quickbar]
                               #   的 98023（9051可接+9050完成）压住不还、且无
                               #   任何指引 = 用户报"图标全部消失、进行不下去"。
                               #   客户端全量字节扫描实证**从不发 95511**——服务器接续。
    #
    # ⚠️ **9021（依頼「选关」教学）不在此表里**（2026-10-11 凌晨修正）：
    #   曾把 9035: (95211,) 挂在这——9035 完成的**同一秒**就开 9021，而用户
    #   此时还在新人訓練面板里做任务，依頼一览已经冒出 9021 的指示器（加上
    #   160 的「次へ」→ 两个指针同屏，用户实机报"后续的引导乱套了"）。
    #   正确时机 = **用户真正打开依頼面板那一刻**（S_TRAINING_EVENT Sync），
    #   由 training.handle cmd=1 调 quests.quickbattle_tutorial_open()。
    #   设计依据：95211 的教程指示器 _90211 挂在 panel_quickbattle 的场景里
    #   （2026-10-11 资源考证）——面板开了它才有意义。
    #   另：9049「选章」整条跳过（单章点章是空操作+全屏输入锁死锁）、
    #   9038「次难度」不接线（气泡文案属全清关时刻）。）
}

# 教学线收尾后要**静默收掉**的"过路标记"（不做气泡引导、直接置完成）。
# 9002/9003 = 考试期（102）的引导：9002 的 5 步 + 气泡 6002
# 「試験会場は、ジオフロントか！？よし、【探査】から出発するぜ！」（条件 =
# 9001 完成 + 9002 未完成）——我们的考试流程是手工搭的、从没驱动过它们，
# 导致 6002 气泡至今挂在左上角（用户截图实锤）。102 完成时静默收尾两个标记。
# 9013 现在由 cascade 正规接续（9047 完成 → 95131 开 9013），不再静默处理。
# ⚠️ 历史教训：9010 曾在这里被静默完成（现改回正规启动，见上面 cascade）。
TUTORIAL_MARKER_COMPLETE = {102: (9002, 9003)}


# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# 可见任务表 + 存档（客户端只显示服务器同步下来的任务）
# ---------------------------------------------------------------------------

def _heal_9016(conn):
    """女王生誕祭链自愈（2026-10-12 深夜11，用户报"女王诞辰主线完成后没有
    任务了"）：201（女王生誕祭の支援1）已完成 → 202 却一直不出现。
    根因：202 的接取条件 = 201 完成 + **252/253 完成**（trigger 120291/
    120292），而 252（飛行船の機能拡張）的 qualify 挂 quest **9016**
    （+Lv10）——9016 是"章节进度标记"（type 32、无名字，在 _AUTO_SKIP 里
    故意不主动完成），它的推进链（95161→95162-54→95169）随 201 剧情走，
    我们从没驱动过（实测 can_start：251/253=True、252=False）。
    自愈：201 已接（或完成）且 9016 未完成 → 静默置完成（等价于走完它的
    触发链）。
    ⚠️ 2026-10-13 放宽为"201 已接"：用户要求回退到"接 201 前"亲自重玩，
    而 252（王都）在 201 进行中就要可接（qualify 挂 9016+Lv10），9016 必须
    先行完成——否则用户玩到王都接不了 252 会卡链。9016 无玩家可见内容
    （无名字/无描述，type32 标记），提前完成无副作用。
    ⚠️ 2026-10-13 傍晚：从 visible_quests（）抽出成独立函数——complete(201)
    现在直接调用（见 complete 尾部），不再依赖"下次任务同步(256)"。"""
    try:
        if (started(conn, 201) or done(conn, 201)) and not done(conn, 9016):
            _r9 = D.quest(9016) or {}
            _sc9 = int(_r9.get("_stepCount") or 1)
            _qstate(conn).setdefault("9016", {"id": 9016}).update(
                {"status": 4, "completed_step": _sc9,
                 "pending_step": 0, "pending_step_data": {}})
            _log("> [女王链] 自愈：201 已接/完成 → 静默完成标记 9016"
                 "（252 飛行船の機能拡張 解锁）")
            persist(conn)
            return True
    except Exception:
        pass
    return False


def _heal_9017(conn):
    """抽卡教学自愈（③⁶⁹ 2026-10-16，用户报"主菜单装備按钮一直不解锁"）。

    装備按钮（panel_main_menubtn 的子菜单 Button_EqptUpgrade）门控 = 客户端
    resources.assets 上 TriggerTogglable(条件 trigger 90180) → **quest 9017
    完成**（反编译 227406 CheckTriggers + 二进制实读实锤）。9017 =「支援要請
    （抽卡）首次教学」（type32 隐藏任务，2 步）：其接取触发器 95171 **全库无
    客户端发送者**——原版由服务器在新手期主动下发，mock 从没做过 → 按钮永远
    隐藏（SetActive(false)，不是灰显）。
    自愈：新手期已过（101 完成）且 9017 未完成 → **直接补记完成**。
    ⚠️ 2026-10-26 实机：旧实现推 95171 把 9017 打开后，客户端在城镇显示
    `panel_main_menubtn` 的支援要請引导（文本 6026 + 高亮 協会 + 「次へ」）。
    该引导会挡住城镇输入，玩家点 協会/次へ都没有反应（用户实报"开场引导
    卡住"，清档/改友情点都无效；GM 补推 95172/95179 完成后界面立刻恢复）。
    9017 只是抽卡教学，补记完成后装備按钮同样解锁；玩家仍可正常打开協会
    抽卡。"""
    try:
        if done(conn, Q101) and not done(conn, 9017):
            qs = conn.state.setdefault("quests", {})
            qs["9017"] = {"id": 9017, "status": 4,
                          "completed_step": 2, "pending_step": 0,
                          "pending_step_data": {}}
            try:
                import handlers as _H
                _H._quest_push(conn, 514, 9017)   # 客户端 Close 掉 9017 引导
            except Exception:
                pass
            _log("> [教学] 9017 直接补记完成（避免支援要請 guide 卡住城镇；"
                 "装備按钮已解锁）")
            persist(conn)
            return True
    except Exception:
        pass
    return False


def _push_resync(conn):
    """主动全量重同步：任务状态表(512) + 探索 Sync(cmd 3)。

    ⚠️ 2026-10-13 傍晚加（用户报"完成诞辰1以后又消失了，挡路任务在哪"）：
    客户端只在登录/重连时发任务同步(256)与探索同步(16)——完成 201 后 256
    不再发 → 自愈补的 9016 到不了客户端 → 252/253（qualify 挂 9016）无法
    受注 → 面板空。
    客户端消费链（反编译实锤）：
      * PlayerQuest.HandleSyncCmd(512)：`_quests = Data.quests` 全量替换 +
        RaiseQuestSyncedEvent；
      * PlayerExploration.HandleServerSync(cmd 3)：_cityList/_mapList 全量替换
        + Event.Dispatch(1) → BulletinQuestCtrl.GetQuestStartable 面板重算。
    顺序：先 512（任务状态）再 Sync（触发面板重算），两个包 TCP 保序送达。

    ⚠️ 2026-10-20：用户实报"完成欢迎会(654)后主线和支线消失，打一场战斗
    训练回来又出现"。256 只在登录发；完成/接取后客户端用旧的 _quests/CityList
    重算面板 → ロレント(city 601) 的主线/委托被跳过，只剩每周委托。
    修：start()/complete()/abort 一律调用本函数（所有任务，不再只限女王链）。
    重入保护：visible_quests 内部的自愈可能再次 complete → _push_resync，
    用 `_quest_sync_building` 标记阻止嵌套推送（否则 DataSegment 分片交织）。
    """
    # RLock：同线程递归（visible_quests 自愈 → complete → 本函数）靠
    # `_quest_sync_building` 直接返回；**跨线程**（Timer）必须整段串行，
    # 否则两个 DataSegment 的“片数/数据”包会交织（见文件头注释）。
    with _QUEST_SYNC_LOCK:
        if conn.state.get("_quest_sync_building"):
            return
        _vis = None
        conn.state["_quest_sync_building"] = True
        try:
            import handlers as _H
            _vis = visible_quests(conn)
            data = json.dumps({"quests": _vis},
                              ensure_ascii=False, separators=(",", ":"))
            _H._data_segment(conn, R.C_QUEST, 512, data)
        except Exception:
            pass
        finally:
            conn.state.pop("_quest_sync_building", None)
        try:
            import handlers as _H2
            _H2.send_exploration_sync(conn, quests=_vis)
        except Exception:
            pass


def visible_quests(conn):
    """任务同步（h_quest 256）用的任务表 —— 状态表 + 全表扫描的可接取任务。

    通用版（替换旧的 101/102 硬编码）：
      1. "内部占位任务"（既无名字也无客户端脚本、如 9010/9016 这类章节进度
         标记）——老服务器直接置完成，这里也静默完成，让依赖它们的任务
         （如 160）能解锁；
      2. type 1（主线）/ 2（委托）里，没接过且满足接取条件
         （conditions.can_start）的报 Startable(2)；
      3. 过滤：repeatable（训练/日常类，另做）、9999（占位主线）。
    未接的 101 仍然"可接"—— SceneExploration 靠它决定是否播序章 AVG。
    """
    import conditions as C
    # ⚠️⚠️ 2026-10-10 深夜：占位任务"批量自动完成"**整体关闭**。
    # 起因（用户实机对照视频连报）：这个批次把 9501-9509 / 9016 / 42981-99 /
    # 43491-95 / 9xxx 这一类"章节/功能标记任务"一次性全部点亮 →
    #   ① 菜单卡、队伍扩栏（队列底下四个）、飞行船扩建等越过剧情提前开放；
    #   ② 感叹号里冒出 252「飛行船の機能拡張」这种该阶段不该有的委托
    #      （实测门槛 = quest 9016 完成 + Lv10，9016 正是被批次点亮的）。
    # 这些标记现在只随剧情推进（触发器）完成。开发期要一键全开时，把
    # AUTO_COMPLETE_MARKERS 打回 True（或跑 dev_unlock_menus.py）。
    _AUTO_SKIP = {"9010", "9016"}
    AUTO_COMPLETE_MARKERS = False
    # 考试后引导旗标自愈（老存档：102 已完成但旗标缺失）——只改状态，
    # 随本次同步把 9001/9018 下发给客户端（运行期新流程即时推包，不走这里）。
    try:
        exam_flags_apply(conn, push=False)
    except Exception:
        pass
    # 教学链自愈（老存档：9018 已完成但 9046 没开——级联逻辑上线前领的奖）。
    try:
        tutorial_chain_heal(conn)
    except Exception:
        pass
    # 女王生誕祭链自愈①（9016 标记）——实现抽到 _heal_9016()（complete(201)
    # 也会直接调它，不再只依赖任务同步时机）。
    _heal_9016(conn)
    # 抽卡教学自愈（③⁶⁹）：9017 未接 → 下发 95171（装備按钮解锁的前置）。
    _heal_9017(conn)
    # ★ ③⁷⁹m2 坏状态自愈（2026-10-18 实机 353）：status3 且
    #   pending_step >= stepCount（把"最后一步=報告"当成进行中）→ 客户端
    #   UIGuildQuestLabelsCtrl.OnClickInDistrict 用 pending_step 查
    #   ex_quest_guide[quest][step]（设计表只有 0..stepCount-1）→
    #   KeyNotFoundException，点街头任务标签面板不弹。原版语义 =
    #   推进到最后一步即全部步骤完成（待公会报告），这里顺手纠正。
    _healed_last = False
    for _qk, _q in list(_qstate(conn).items()):
        try:
            _qid = int(_qk)
        except Exception:
            continue
        if int(_q.get("status") or 0) != 3:
            continue
        _n = int(_q.get("pending_step") or 0)
        if not _n:
            continue
        _sc = int((D.quest(_qid) or {}).get("_stepCount") or 0)
        # ★ 2026-10-18 13:00 实机（20008）：1 步任务（日替 20001-20019 全是
        #   stepCount=1）的 pending_step=1 是**正常进行中**，不是坏状态。
        #   旧条件 `_n >= _sc` 会在每次登录把正在做的日替直接改成
        #   completed=1/pending=0（待公会报告）——用户刚恢复的 20008 一登录
        #   就变成"已完成"。自愈只适用于 stepCount>1 的"最后一步=報告"
        #   旧档；1 步任务不碰。
        if _sc > 1 and _n >= _sc:
            _q["completed_step"] = _sc
            _q["pending_step"] = 0
            _q["pending_step_data"] = {}
            _healed_last = True
            _log("> [任务 %s] 坏状态自愈：pending=%s >= stepCount=%s"
                 " → 全部步骤完成（待公会报告）" % (_qid, _n, _sc))
    if _healed_last:
        persist(conn)
    # 女王链自愈②（2026-10-13 白天添加，同日傍晚**撤销**）——原本是"前一章
    # 主线完成 → 静默完成挡路委托"（202←252/253、203←251、204←257、
    # 205←260+41125）。⚠️ 用户明确指示："我要亲自玩这些委托内容，不要跳过"
    # ——_MAIN_WALLS 清空（代码保留，将来要恢复自动跳只须填回各章列表）。
    # 挡路委托现在完全靠玩家自己按原版流程玩掉。
    _MAIN_WALLS = ()
    for _main, _sides in _MAIN_WALLS:
        try:
            if done(conn, _main):
                continue
            _prev = _main - 1
            if _prev < 201 or not done(conn, _prev):
                continue
            for _sq in _sides:
                if done(conn, _sq):
                    continue
                try:
                    _can = C.can_start(conn, _sq)
                except Exception:
                    _can = False
                if not _can:
                    continue
                _rq = D.quest(_sq) or {}
                _scq = int(_rq.get("_stepCount") or 1)
                _qstate(conn).setdefault(str(_sq), {"id": _sq}).update(
                    {"status": 4, "completed_step": _scq,
                     "pending_step": 0, "pending_step_data": {}})
                _log("> [女王链] 自愈②：主线 %s 解锁 → 静默完成挡路委托 %s" % (_main, _sq))
                persist(conn)
        except Exception:
            pass
    # 「レベル達成」成就自愈（老存档：等级已到但成就缺失）——silent 只记账，
    # 随 InitData 的 achieved 列表下发（实时升级走 leveling.add_xp 的推送）。
    # 顺带给"已达成未领取"的成就补通知面板条目（老存档没有通知链路时缺的）。
    try:
        import achv as _A
        _A.sync_level(conn, silent=True)
        _A.ensure_reward_notifications(conn)
        # 新人訓練（achvType5 9501..）自愈：队伍已满 3 人 / 160 已完成等
        # 条件已达成的补授（2026-10-11：用户组了 3 人队但 9501 没授到）。
        _A.sync_tutorial(conn, silent=True)
        # 2026-10-27 用户第 8 条：老档已通关活动探索地 → 9531 补进度。
        _A.heal_event_dgn(conn)
        # 2026-10-27 用户第 3 条：老档已完成回想战斗 → 新人訓練 37（9537）
        # 的 cum_recollect 补进度。
        _A.heal_recollect(conn)
        # 2026-10-27 用户第 2 条：9543 已达成但 cum_gacha_named 未记账
        # → 补到 20（后续指名召集继续累加）。
        _A.heal_named(conn)
        # 2026-10-27 用户第 2 条：老档已有覚醒变身 → 新人訓練 48（9548）
        # 的 cum_awaken 补进度。
        _A.heal_awaken(conn)
        # 2026-11-02 策略 A：旧版 train_count 被角色训练污染 → 一次性归零
        # （熟練度訓練 = 装备 +値训练；已领取的 9514/3121 不回收）。
        if _A.heal_prof_split(conn):
            persist(conn)
        # 可判定进度类（训练回数/稀有度/章节训练评价）自愈补授（够了就发）。
        _A.sync_progress(conn, silent=True)
    except Exception:
        pass
    # 礼盒队列一次性迁移（历史 bug：31 个礼盒只入队没发放——2026-10-11 修）。
    # 发完清空，之后重复调用秒返回。
    try:
        import rewards as _RW0
        n_box = _RW0.settle_pending_giftboxes(conn)
        if n_box:
            _log("> [礼盒迁移] 补发 %d 个历史礼盒（见 rewards.settle_pending_giftboxes）"
                 % n_box)
    except Exception:
        pass
    # quest 156 第 2 步六店铺自愈（老档/重启后 25101-25106 没接 →
    # 客户端不画店面光点 = "点任务没有下一个地点"）。
    try:
        q156_ensure_shops(conn)
    except Exception:
        pass
    # 石英背包迁移（bp 2→8；"装备核心回路一直在loading"修复，见 items.py 头）。
    try:
        import items as _IT0
        n_q = _IT0.migrate_bags(conn)
        if n_q:
            _log("> [背包迁移] %d 件石英 bp 2->8（Quartz 栏）" % n_q)
    except Exception:
        pass
    # 聊天/社区教程窗口自愈（9050/9051，见 _heal_tutorial_windows）。
    try:
        _heal_tutorial_windows(conn)
    except Exception:
        pass
    # 日替任务周期复位（③⁷⁹f：20001-20019 每天 06:00 JST 换期）。
    try:
        daily_quests_rollover(conn)
    except Exception as e:
        _log("! [每日讨伐] 周期复位失败：%s %s" % (type(e).__name__, e))
    # ★ 大乱闘解锁标记 42999（空名/无触发器，原版活动期完成）。
    #   2026-10-18 实锤：book2 每章首关浏览触发器 39051=AllPassed(
    #   38982=quest106完成, 38992=AnyPassed(38962,38972,38998))；
    #   38998 的唯一条件是 quest 42999 Completed。服务器从未完成它 →
    #   客户端 IsBrowsable 把整个大乱闘书页过滤成空。本服常开，
    #   登录时静默完成该标记（只写状态，无奖励/无客户端可见内容）。
    try:
        if not done(conn, 42999):
            _qstate(conn).setdefault("42999", {"id": 42999}).update(
                {"status": 4, "completed_step": 1,
                 "pending_step": 0, "pending_step_data": {}})
            _log("> [大乱闘] 标记 quest 42999 静默完成（解锁 6 章浏览）")
            persist(conn)
    except Exception:
        pass
    out = dict(conn.state.get("quests") or {})
    changed = True
    did_auto = False
    while AUTO_COMPLETE_MARKERS and changed:   # 占位任务可能互相依赖，级联几轮
        changed = False
        for key, q in D.table("quest").items():
            if key in out or q.get("_name") or q.get("_client") or key in _AUTO_SKIP:
                continue
            if q.get("_type") not in (1, 2, 32, 33):
                continue
            if C.can_start(conn, int(key)):
                row = {"id": int(key), "status": 4,
                       "completed_step": q.get("_stepCount") or 1,
                       "pending_step": 0, "pending_step_data": {}}
                # ⚠️ 必须写回 conn.state（can_start 读的是 state；只写 out 的话
                #    下游任务永远解锁不了）。
                conn.state.setdefault("quests", {})[key] = row
                out[key] = row
                changed = True
                did_auto = True
                _log("> [任务] 内部标记 %s 自动完成" % key)
    if did_auto:
        persist(conn)
    for key, q in D.table("quest").items():
        if key in out:
            continue
        if q.get("_type") not in (1, 2):
            continue
        if q.get("_repeatable") or int(key) == 9999:
            continue
        if C.can_start(conn, int(key)):
            out[key] = {"id": int(key), "status": 2, "completed_step": 0,
                        "pending_step": 0, "pending_step_data": {}}
    # ★ 大乱闘按星期（2026-10-18）：非当日章节的 quest 注入
    #   status=1(Unstartable)，让 PanelQuickBattle 把阶段显示为锁定。
    #   只改本次同步副本，不写 conn.state/存档。
    try:
        import training as _T
        out.update(_T.royale_locked_quests(conn))
    except Exception:
        pass
    return out


try:
    import server_config as _SC_SAVE
    SAVE_PATH = _SC_SAVE.LEGACY_SAVE_PATH
except Exception:
    SAVE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "save_state.json")
# roles_owned / deploy 也要存 —— 不然读档后 クロエ（quest101 奖励入队的 302）
# 会丢，出击队伍里只剩ナハト。player_lv/xp = 玩家等级/经验（leveling）。
# last_city/last_map = 上次所在城市/地图（客户端的 SwitchCity(48)/UpdateLocation(96)
# 上报；读档后 Sync 直接回到那里，剧情战斗"回城"也用它）。
# qb_entrance = 快速战斗（战斗训练）各关入场次数（面板显示用）。
# achievements / achv_rewarded = 成就达成表 / 已领奖表（achv.py；训练关星级要它）。
# energies = 体力/AP 当前值（energy.py；训练关 Execute 扣 Action 体力）。
# currencies / items / item_slot_next = 货币（currency.py）/ 背包物品（items.py）。
SAVE_KEYS = ("quests", "quest_reward_paid", "daily_cycle",
             "q101", "q102", "pending_exp",
             # 2026-10-31：引导回退到 102 之后（重走新手教学）时置位，
             # 阻止 achv_rewarded 的 9018 老档自愈把它直接判完成。
             "guide_replay_after_102",
             # 2026-10-31：考点开场 AVG（110226 → AVG 10003）的触发记录。
             # 客户端偶发不回报尾触发器 110227（实机 04:00:40 点 5003 后
             # 日志无 110227、存档也没有 102），玩家会卡在"故事看了但
             # 出击准备面板不弹"。再次点 5003 时据此走恢复路径。
             "exam_intro",
             "pending_giftboxes",
             # 2026-10-31：每日友情点发放日（JST 06:00），防重复领取。
             "friend_point_daily",
             # 2026-11-02 A 方案：真好友账本（friends.py）。
             #   friends          已互为好友的 uid
             #   friend_apply_in  收到的申请（tag apply）
             #   friend_apply_out 发出的申请（tag waiting）
             #   friend_block     黑名单
             "friends", "friend_apply_in", "friend_apply_out", "friend_block",
             # 2026-10-31：塔/训练首通 + 大乱斗每日首通 BC 账本
             # （rules_online.extra_battle_bonus；旧进度补记标记同存）。
             "bonus_tower_first", "bonus_training_first",
             "bonus_royale_day", "bonus_first_backfill_v1",
             "roles_owned", "deploy", "team_sub", "deploy_uids",
             "team_sub_uids", "deploy_slots", "player_lv",
             # 角色複製体（指名召集 ×N：role-local-<rid>#<serial>）+
             # serial 计数器（单调递增，uid 永不重用）——2026-10-12 晚
             # role_uid_override = 変身保留旧 uid（覚醒 62105→62106 时
             # 62106 的实例 uid 仍是 "role-local-62105"）
             "role_dupes", "role_dupe_serial", "role_uid_override",
             # 本体已被单独解雇、但複製体仍存活的 rid（2026-10-27 独立 UID）
             "role_base_gone",
             "player_xp", "mails", "last_city", "last_map", "qb_entrance",
             # 2026-11-02：战斗训练挑战次数的复位日（JST 06:00 业务日序号）。
             # 客户端显示「剩余次数 = _dailyTimes − qb_entrance[te]」，
             # 换日时把有次数限制的关卡计数清零（training._rollover_daily）。
             "qb_entrance_day",
             # 开服新人礼包（990001）已发标记（2026-10-26；删除/领取后不重发）
             "welcome_mail_sent",
             # 2026-10-30：开局误发 100 万 BC / 1000 友情已回收标记。
             "starter_grant_reclaimed_v1",
             # 训练关"说明掉落"补发标记（2026-10-18：_rushGift 里的
             # 1077 遊撃士・剣の推薦状/セプチウム池——training.backfill_stage_drops）
             "train_drop_backfill_v1",
             # 剧情战斗胜利后的收尾 AVG 窗口：期间忽略同任务光点，防止
             # 把战前场景/战斗再触发一遍（2026-10-18 356 循环实锤）
             "post_battle_guard",
             # 去过的城市/世界（2026-10-13：探索クエスト面板按 CityList 全量
             # 下发——离开后的城市任务不该从面板消失；handlers.h_exploration
             # 累积/推断，见 cmd==16 注释）
             "visited_cities", "visited_maps",
             "achievements", "achv_rewarded", "energies", "currencies",
             # 体力自然回复的周期起点 {str(type): epoch 秒}（2026-10-14 晚⑫：
             # サーバ必须按客户端的 6h/6min 回复模型记账，见 energy.py 头注释——
             # 不存 → 重启后周期错位，"客户端显示 1 把键、服务器账上 0"）。
             "energy_cycle",
             "items", "item_slot_next",
             "notifications",    # 通知列表（成就"報酬が受取可能"等）
             "role_lv",          # 角色等级/经验账本（rewards.add_role_exp）
             # 2026-10-22：历史残留角色进度一次性自愈标记（player_data.
             # heal_stale_role_state；修复 62105 抽到即 Lv30/潜在力+8）
             "role_state_heal_v1",
             # 着替/衣装強化（2026-10-12 深夜）：
             #   avatar_lv     = 装扮衣装等级 {avatarId: lv}（262 type=3 升级）
             #   avatar_unlock = 装扮收藏账 [avatarId...]（着替换走的旧装扮
             #                   仍可换回——客户端按钮只认 role.Avatar 字典）
             "avatar_lv", "avatar_unlock",
             # ミッシィ效果账（2026-10-12 深夜7）：
             #   role_attr_bonus = 潜在力 {uid: {attrId: 点数}}（21/31 训练）
             #   craft_swap      = 战技升级 {craft_group: {原id: 当前id}}（91/41）
             "role_attr_bonus", "craft_swap",
             # "场景只播一次"标记（板/蓝光点补播名单）。2026-10-10 傍晚加入：
             # 存档检查点跨服务器重启继续时，教学场景不该再重播一遍。
             "fired_interact_triggers",
             # 副本楼层索引（跨重启"从当前位置继续"）。2026-10-10 深夜加入：
             # 进本（dungeon S_ENTER）读它续层；0 档模板无此键 = 第 1 层，
             # 语义不变。检查点恢复后回城再进本，直接落在存档时的楼层。
             # ⚠️ 2026-10-13 晚⑤：加 dungeon_floor_key（="instance:section"）——
             # 旧版只存 idx，换副本（或同副本另一难度）再进时会**沿用上一个
             # 副本的层号** → clamp 到最后一层 = 直达 BOSS 层没普通层（用户
             # 实机）。key 不一致 = 新副本 → 从第 0 层开始；一致才续层。
             "dungeon_floor_idx", "dungeon_floor_key",
             # 2026-11-02 用户第 2 条：进本 AP 已扣标记（="instance:section"）。
             # AP 改为客户端回 18（楼层建好）时才扣；这个键落盘后，断线重连
             # 再回 18 不会重复扣。离本/通关/撤退清空（dungeon.clear_entry_ap）。
             "dungeon_ap_paid_key",
             # 2026-11-01 用户第 8 条：探索地内**已击破怪 / 已用交互点**
             # （按楼层名记账）。以前只在内存里，重登后层号还在（续层到
             # BOSS）但上一层击破数丢了 → 通关评价只算当前层。新一局 /
             # 通关 / 撤退 / 离本都会清（dungeon S_ENTER _same 判定）。
             "dead_mobs", "used_interacts",
             # 探索地 CP 继承账（2026-11-01 用户第 2 条）：{role_id: cp}。
             # 同一探索地内下一场战斗恢复；新探索地/离本/通关/撤退时清空。
             # 存盘是为了断线重登后仍能延续上一场结束时的 CP。
             "dungeon_cp",
             # 模式图副本（宝物庫/みっしぃ 中/究）进本抽中的布局名（2026-10-13
             # 晚⑧）：同一次访问重进/断线恢复沿用同一张图（dungeon_floor_name）。
             # ③⁶⁰：探索地**多层**跑法（中1/上2/究3 层）的每层抽签名单
             # （dungeon_floor_names=[...]）。
             "dungeon_floor_name", "dungeon_floor_names",
             # 2026-10-29 断线续玩（resume_state.py）：探索地/副本恢复点。
             # in_dungeon 标记当前在副本内；resume_state 是完整快照（instance/
             # section/floor/已用交互/已杀怪/队伍 HP/CP/EP）。断线 flush 时由
             # quests.persist 调 resume_state.snapshot 生成。
             "in_dungeon", "resume_state",
             # イベント探索解锁账（2026-10-13 晚⑥）：{event_id: {节idx: 截止epoch}}。
             # 面板重开必拉列表，不存=刚开的锁立刻被覆盖回去（用户实机）。
             "evt_unlock",
             # 私人活动副本（2026-10-31）：当前参加中的 eventKey。
             # 断线/重启后仍能识别房间，通关时把进度记回房间账本。
             "event_dungeon_key", "event_dungeon_instance",
             # AP 上限（energy.py 分隊升级抬的）与报告结算 BC 的"已发"标记。
             # 2026-10-10 深夜补：忘了放这里 → 重启后上限回落 100 而 AP 是
             # 101（101/100 显示错）+ BC 可能重发。get_cap 也有自愈兜底。
             "energy_cap", "story_bc_102",
             # BC 购买 AP 的次数档位（progressive_price 行号；2026-10-12
             # 深夜11）：不存 → 重启后价格档位回 50（已买过 N 次也按首档算）。
             # 2026-10-21：同存 buy_ap_day（JST 06:00 业务日序号）→ 跨日重置档位。
             "buy_ap_times", "buy_ap_day",
             # 无限之塔 BC 买钥匙的次数档位（BuyApTimes；2026-11-02）。
             # 设计表 _towerAp 首行 50、后续 -1 → 恒 50 BC/把，但档位
             # 仍要落盘：Sync 4098 回给客户端，跨会话保持。
             "tower_buy_ap_times",
             # 抽卡盒已抽次数（gacha_box._boxLimited；2026-10-21 用户第 9 条：
             # 限 1 回的盒抽完要从列表消失，重登也不能再出现）。
             "gacha_draws",
             # 每个盒/每个角色的累计抽取数（2026-11-01）：登录 cmd3 回给
             # 客户端，跨会话保持「残り 0/X」；否则重登历史清零，超抽角色
             # 又显示满库存/黑剪影。
             "gacha_role_draws",
             # 登录奖励（③⁸⁴ 2026-10-21）：{cycle: JST 06:00 日序号,
             # groups: {组: {day, checked}}}。不存 → 重启后每天都能重复领。
             "login_bonus",
             # LINE開放設計図 一次性发放标记（2026-10-21 用户第 11 条）。
             "star_line_bp_v1",
             # 成就计数（2026-10-11：train_count 之前不在名单 → 训练后重启
             # 丢失，"训练角色成就没计数"的隐蔽元凶之一）：
             #   train_count      = 熟練度（装备 +値）訓練回数（3121/9505 系）
             #   char_train_count = キャラクター訓練回数（3101 系）
             #   qb_clear_count   = 战斗训练通关次数（3471 系）
             #   achv_daily       = 日間 13 条计数（逐日重置）
             #   achv_pct_snapshot= 进度百分比去抖快照（防重复推 PercentageChanged）
             # 2026-11-02：prof_split_v1 = train_count 拆分迁移标记（策略 A，
             #   旧版被角色训练污染的计数已归零；只执行一次）。
             # 2026-10-11 成就全表挂钩批次追加：
             #   achv_weekly / achv_monthly = 週間/月間挑战计数（逐周/逐月重置）
             #   raid_all                  = レイド累计（总伤害/场数/单场最高）
             #   dgn_cleared               = 探索地首通 section 集合（3201 系/区域成就）
             #   achv_cum                  = 全部"永久累计"计数管道（cum_* 键都在
             #                               这个 dict 里——SAVE_KEYS 只放一个键；
             #                               含 cum_daily_done/cum_weekly_done）
             "train_count", "char_train_count", "qb_clear_count",
             "prof_split_v1", "achv_daily", "achv_pct_snapshot",
             "achv_weekly", "achv_monthly", "raid_all", "dgn_cleared",
             # 探索地评价账（⑮⁸ 2026-10-15）：{section: 历史最佳评价 S/A/B/C}。
             # 只升不降；旧档已通关但无记录 → rank_of 按 grandfather 视作 S。
             "dgn_ranks",
             # 初回 S 評価 BC 已发名单（③⁵⁹ 2026-10-15）："site<k>:tier<1|2|3>"
             # （探索地，每站点×难度档一次）/ 非探索地 "sec:<id>"。不存 →
             # 重启后同档再拿 S 会重复发 BC。
             "dgn_first_s",
             "achv_cum",
             # 戦闘手帳（2026-10-11 上午加："手帐战斗标签全是0"的修复）：
             #   combat_stats  = 累積/一般/勝利/ダンジョン/S-Break 计数
             #   monster_book  = 魔獣図鑑 meet/watch 表（手帳「情報記録数」）
             #   orbments      = 回路面板插的石英记账（uid -> slots）
             "combat_stats", "monster_book", "orbments",
             # 男女主默认普通石英已补标记（2026-11-01；只补一次，玩家
             # 之后自己拔掉/换掉不会再次塞回）。见 player_data.
             # ensure_default_quartz。
             "default_quartz_done",
             # 星盘（メディカルクォーツ，③⁷⁹i）：{roleUid: StarPlateData 账本}
             # ——LINE 组选择 / 开放组 / 插着的星石 uid。没有它重登后星盘
             # 又回到"无数据"（面板 NRE）。
             "star_plates",
             # 背包 v2（2026-10-12 深夜10）：
             #   bag_v2_migrated = 一次性搬运完成标记（没有它每次登录会把
             #     玩家手动转移回リュック的东西再搬回倉庫）
             #   qb_pending      = 训练关战斗结束挂起的结算（重启/掉线后
             #     下次开训练面板照样补发）
             #   dungeon_loot    = 本次副本战利品账（通关报告的"获得物"）
             "bag_v2_migrated", "qb_pending", "dungeon_loot",
             # 背包/倉庫/角色栏位容量账（2026-10-26）：以前没进白名单，
             # 买的容量和旧档自动扩容一重启就丢（A01 登录时扩到 285/80，
             # persist 写不进去）。{bp: cap} / {bp: 已购次数} / 角色扩充。
             "backpack_caps", "backpack_buys", "role_max_extra",
             # 2026-11-01：角色栏位一次性旧档迁移标记（严格上限后不再自动扩）
             "role_fit_migrated",
             # 礼盒幂等账（2026-10-11：exec_trigger 礼盒动作改为即时发放，
             # 这个列表记 "tid:gid" 防链播/重复点火双发；老档积压由
             # rewards.settle_pending_giftboxes 一次性迁移）。
             "granted_giftbox_triggers",
             # 武術大会（arena.py，2026-10-17）：赛季/名次/对手/战绩/领奖账。
             # レイドバトル挑战（challenge.py，2026-10-17）：每日次数/累计伤害。
             # role_locked = 编成锁定名单（S_ROLE 260；解雇校验镜像客户端）。
             "arena", "challenge", "role_locked",
             # 装备强化（equip.py，2026-10-17）：equip_lv = {rid:[武器+N,防具+N]}，
             # equip_ovr = {rid:[武器id,防具id]}（+9 转生覆写/穿脱同步）。
             # equip_items = 装備穿脱账（2026-10-16）：
             #   {roleUid: {"1".."4": {"iid","slot","attr"}}}。
             "equip_lv", "equip_ovr", "equip_items",
             # レイドボス討伐（conquering.py，2026-10-17）：回合/队伍/credit/进度。
             "conquering",
             # 飞行船（airship.py，2026-10-20）：船等级 / 舱室 / 仓库 / 已开放舱位。
             "airship",
             # ③⁷⁷⑧ 身分証明（改名 275 / 自己紹介 274）——玩家档案。
             # ⚠️ 2026-10-16 晚：改名落盘最初漏加此三键——内存里有、persist
             # 白名单外 → 重启即丢（用户实测时当场发现）。加入后 restore 也带回。
             "player_name", "change_name_cnt", "player_context",
             # ギルド（guild.py，2026-10-17）：自己的公会 / 已申请的 NPC 公会。
             "guild", "guild_apply")


def persist(conn):
    """把任务进度落盘 —— 服务器重启后 restore() 能接着跑（序章不重播）。

    ⚠️ 保险 1：conn.state 里没有 quests 时拒绝写 —— 防止"半成品 conn"（测试桩/
    异常路径）把整份进度冲掉（2026-10-09 本地抽卡自测用假 conn 调用持久化，
    把 quests 键从存档里抹掉，客户端因此重播了序章）。
    ⚠️ 保险 2（2026-10-10 深夜吃过的亏）：只认真实连接（game_server.Conn 有
    .addr）。离线自测的 FakeConn **带 quests** 也能过保险 1，跑一次自测就把
    真人存档覆盖成测试桩状态（window 6/丢 fired/丢 energies）——差点毁档。"""
    if not hasattr(conn, "addr"):
        return
    # 线上新账号刚建号时 quests 还是空的；用 _account_ready 放行，
    # 否则 welcome mail / player_name 等初始状态永远不落盘。
    if not conn.state.get("quests") and not conn.state.get("_account_ready"):
        return
    try:
        # 断线续玩：先把当前探索地状态整理进 resume_state（在副本外会自动清掉）
        try:
            import resume_state as _RS
            _RS.snapshot(conn)
        except Exception:
            pass
        data = {k: conn.state.get(k) for k in SAVE_KEYS if conn.state.get(k)}
        try:
            import server_config as _SC
            _online = bool(
                (_SC.ONLINE or getattr(conn, "dev_multi", False))
                and (getattr(conn, "account_uid", None)
                     or conn.state.get("account_uid")))
        except Exception:
            _online = False
        if _online:
            import save_store as _SS
            _SS.save(conn, data)
        else:
            with open(SAVE_PATH, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def restore(conn):
    """登录时把上次的进度装回这个连接。"""
    try:
        try:
            import server_config as _SC
            _online = bool(
                (_SC.ONLINE or getattr(conn, "dev_multi", False))
                and (getattr(conn, "account_uid", None)
                     or conn.state.get("account_uid")))
        except Exception:
            _online = False
        if _online:
            import save_store as _SS
            data = _SS.load(conn)
        else:
            with open(SAVE_PATH, encoding="utf-8") as f:
                data = json.load(f)
        for k in SAVE_KEYS:
            if data.get(k):
                conn.state[k] = data[k]
        _log("> 已恢复任务存档：quests=%s" % list(data.get("quests") or {}))
    except (OSError, ValueError):
        pass
    # 回填：已通关的训练关补发星级成就（授星机制上线之前通关的）
    try:
        import training as T
        T.backfill_stars(conn)
    except Exception:
        pass
    # 回填：戦闘手帳统计（2026-10-11 才实装——老存档用 qb_clear_count 回填下界）
    try:
        import battlestats as _BS
        _BS.backfill(conn)
        # 2026-10-25：旧存档図鑑键是 booktabs 行 id，客户端要 role id
        _BS.migrate_book_ids(conn)
    except Exception:
        pass


def status(conn, qid):
    q = _qstate(conn).get(str(qid))
    return int(q.get("status", 0)) if q else 0


def started(conn, qid):
    return status(conn, qid) == 3


def done(conn, qid):
    return status(conn, qid) == 4


def step_of(conn, qid):
    st = conn.state.get("q%s" % qid)
    return int(st.get("step", 0)) if st else 0


def step(conn):
    """兼容旧接口：quest 102 当前步骤。"""
    return step_of(conn, Q102)


def push_trigger(conn, tid, ok=True):
    """服务器主动推触发器事件（客户端收到后会自己跑表现类动作）。"""
    conn.push(R.C_TRIGGER, uint32=[[512], [1 if ok else 0, tid]])


# ---------------------------------------------------------------------------
# 通用任务状态
# ---------------------------------------------------------------------------

_QUALIFY_TRIGGER_MAP = None


def quest_by_qualify_trigger(tid):
    """反查：触发器 id 是否某个任务的接取条件触发器（_triggerOnQualify）。

    "接受任务"的街区事件发来的就是它（handlers.h_exploration cmd 32），
    如 160 的接受 = 事件 116001。
    """
    global _QUALIFY_TRIGGER_MAP
    if _QUALIFY_TRIGGER_MAP is None:
        _QUALIFY_TRIGGER_MAP = {}
        for key, q in D.table("quest").items():
            tq = q.get("_triggerOnQualify") or 0
            if tq:
                _QUALIFY_TRIGGER_MAP[int(tq)] = int(key)
    return _QUALIFY_TRIGGER_MAP.get(int(tid or 0))


def start(conn, qid):
    if started(conn, qid) or done(conn, qid):
        return False
    q = _qstate(conn).setdefault(str(qid), {"id": qid})
    q.update({"status": 3, "completed_step": 0, "pending_step": 1,
              "pending_step_data": {}})
    conn.state.setdefault("q%s" % qid, {})["step"] = 1
    # ★ 2026-10-20（至高のジェラート 553）：步3 的 AVG 12415 有 3 个选项，
    #   分别接取隐藏分支子任务 25322/25323/25324（触发器 155331-333）。
    #   步4 回ミスラ店时要按玩家选择播对应的品尝场景
    #   （155339→AVG 12419 / 155340→12420 / 155341→12421）。记下最终分支；
    #   重玩 12415 改选别的分支时以最新一次为准。
    if int(qid) in (25322, 25323, 25324):
        conn.state["q553_branch"] = int(qid)
    _push_quest(conn, 513, qid)          # Start（客户端把步骤置 1）
    _log("> [任务 %s] 接取：%s" % (qid, D.quest_name(qid)))
    persist(conn)
    # 2026-10-20：接取后立刻全量重同步，避免面板用旧表重算（见 _push_resync）。
    _push_resync(conn)
    return True


def set_step(conn, qid, n):
    # ★ 2026-10-26：156 第2步是「六店铺子任务」窗口，不是普通 pending 步。
    #   设计里店铺 AVG 的尾触发器 115646-651 条件是 quest156
    #   **Ctype3 step2（无 pending / completed=2）**；用 set_step 进
    #   pending2 时客户端自查永远失败（output_log: can not trigger 115646）。
    #   这里改用 complete_step 进窗口，子任务/店面光点由 q156_ensure_shops 接。
    if int(qid) == 156 and int(n) == 2:
        complete_step(conn, qid, 2)
        try:
            q156_ensure_shops(conn)
        except Exception:
            pass
        _log("> [任务 156] 第 2 步进入 completed=2 窗口（六店铺子任务）")
        return
    # 步骤推进 = 战斗胜利后的收尾 AVG 已经走到尾触发器 → 解除光点守卫
    try:
        conn.state.get("post_battle_guard", {}).pop(str(qid), None)
    except Exception:
        pass
    st = conn.state.setdefault("q%s" % qid, {})
    st["step"] = n
    st["kills"] = 0
    st["arts"] = 0
    st["craft"] = 0
    q = _qstate(conn).setdefault(str(qid), {"id": qid})
    q["status"] = 3
    q["pending_step"] = n
    # 补记"上一步完成"：102 的杀怪推进链（110206/110229…）直接 set_step，
    # 不经过 complete_step —— 客户端和 completed_step 就永远停在 0，导致
    # 50017/50019 这种"完成第 n 步后"的条件永不成立（2026-10-10 修）。
    # 走正常 complete_step 再推进的旧流程里 prev 已是 n-1，不会重复推送。
    prev = int(q.get("completed_step") or 0)
    if n >= 2 and prev < n - 1:
        q["completed_step"] = n - 1
        _push_quest(conn, 530, qid, n - 1)   # CompleteStep(n-1)：补窗口
    _push_quest(conn, 528, qid, n)       # StartStep
    desc = D.step_desc(qid, n)
    _log("> [任务 %s] 第 %s 步：%s" % (qid, n, desc or ""))
    _fire_pending_scene(conn, qid, n)    # 进行中场景（104 第 6 步的伏击等）
    _fire_done_scene_without_plate(conn, qid, n - 1)
    # quest 156 第 2 步：六个店铺子任务跟着接（客户端只在子任务 Pending 时
    # 画店面光点——不接就没有"下一个地点"，见 Q156_SHOPS 头注释）。
    if qid == 156:
        try:
            q156_ensure_shops(conn)
        except Exception:
            pass
    # quest 857：步3 场景 185730（AVG 12724）的尾 185731 → 步4；进入步4 后
    # 2 秒补推 185732（AVG 12725，尾 185733 → 全部完成）。只在副本 22 内推。
    # ★ 2026-10-20 20:18 实机（用户："播完两段剧情动画后卡住了"）：
    #   185733 的客户端自查是 **Ctype3 步4**（completed=4、无 pending）。
    #   旧版只 set_step(4)（pending=4）就播 12725 → 播完自查不通过 →
    #   客户端不发 185733 → 任务永远停在步4（存档就是 completed=3/pending=4）。
    #   与 656/356 同模型：先 complete_step(4) 建完成窗口，再播 AVG。
    if int(qid) == 857 and n == 4:
        try:
            complete_step(conn, 857, 4)
            _q857_later(conn, 185732, 2.0)
        except Exception:
            pass
    persist(conn)


def _step_check_trigger(qid, n):
    """第 n 步的 check 触发器（_stepTriggersOnCheck[n-1]，0=没有）。"""
    row = D.quest(qid) or {}
    arr = row.get("_stepTriggersOnCheck") or []
    if 1 <= n <= len(arr):
        return int(arr[n - 1] or 0)
    return 0


def _mob_check_conditions(tid):
    """check 触发器的讨伐计数条件 → [(mobId, count)]（最多 2 组）。

    例：353 マインツ鉱山の手配魔獣 步1 的 135306 =
    {_cQuestMob1Id: 100227, _cQuestMob1Count: 1}（グランドファング ×1）。
    """
    t = D.trigger(tid) or {}
    out = []
    if not t.get("_cQuestMobEnabled"):
        return out
    for i in (1, 2):
        mid = int(t.get("_cQuestMob%dId" % i) or 0)
        cnt = int(t.get("_cQuestMob%dCount" % i) or 0)
        if mid and cnt > 0:
            out.append((mid, cnt))
    return out


def _mob_kills_met(q, qid, n):
    """第 n 步的 _cQuestMob 条件是否已满足 → (ok, check_trigger_id)。

    日替（20001-20019）的 check 触发器**没有 _aQuest 推进动作**（只有
    _aAvgId），所以完成步骤必须由服务器在条件满足时补 530；353 手配魔獣
    的 135306 自带 _aQuestAtype=3，由触发器自己推进。"""
    tid = _step_check_trigger(qid, n)
    conds = _mob_check_conditions(tid)
    if not conds:
        return False, tid
    km = ((q.get("pending_step_data") or {}).get("killed_mobs") or {})
    return all(int(km.get(str(mid)) or 0) >= cnt for mid, cnt in conds), tid


def _finish_mob_step(conn, qid, n):
    """讨伐条件已满足 → 完成第 n 步并推 check 触发器（幂等）。

    2026-10-18 用户实报"太阳之岩每日没打够 7 只也完成了"：旧
    finish_daily_for_section 在通关 section 时无条件 complete_step，完全
    跳过 _cQuestMob 计数。现在只有计数达标才推进。"""
    q = _qstate(conn).get(str(qid)) or {}
    if int(q.get("pending_step") or 0) != n:
        return False
    ok, tid = _mob_kills_met(q, qid, n)
    if not ok or not tid:
        return False
    q["check_fired"] = n
    t = D.trigger(tid) or {}
    has_quest_action = bool(t.get("_aQuestEnabled"))
    if not has_quest_action:
        complete_step(conn, qid, n)
    D.fire_trigger(conn, tid)
    _log("> [任务 %s] 讨伐条件达成 -> %s check %s"
         % (qid, "完成第 %s 步 + 推" % n if not has_quest_action else "推", tid))
    persist(conn)
    return True


_ROLE_SPECIES = None


def _role_species():
    """servers/role_species.json（build_role_species.py）：role → modelInfo。

    ③⁸⁹c（2026-10-19 用户实报 20012 巨石の砦・西区画 每日打完没完成）：
    同一只怪在不同区域/等级有多个 role 变体（100243 / 100324 都叫
    ボーンウォリアー、modelInfo 同为 42073，只是 _levelManual 25/37）。
    floor_mobs 的 pick_role 取"同皮肤最小 id"，西区画实际刷成 100243，
    而日替目标写的是 100324 → 击杀计数的 id 对不上。本表用于把同一
    modelInfo 的变体识别为同一种怪（只在每日讨伐的对应区段内生效）。
    """
    global _ROLE_SPECIES
    if _ROLE_SPECIES is None:
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "role_species.json"), encoding="utf-8") as f:
                _ROLE_SPECIES = json.load(f)
        except (OSError, ValueError):
            _ROLE_SPECIES = {}
    return _ROLE_SPECIES


def on_enemy_killed(conn, roles):
    """战斗胜利：把击破的敌方 role 计入"讨伐计数步"（_cQuestMob）。

    353 手配魔獣（用户 2026-10-18："为什么矿山的手配魔兽任务没有完成"）：
    步1 的完成条件是击破 100227（グランドファング，中級1-5 稀有怪，
    floor_mobs 里只在 50601_00001 等少数楼层出现）。旧实现只在点光点时
    直接 complete_step（把讨伐步骤跳过了），从未记录击破。
    现在：写 pending_step_data.killed_mobs（客户端 529 同结构，任务面板
    显示 n/N）+ 推 529；满足后 2s 补推 check 触发器（客户端若先自查上报
    135306 则 pending 已变，定时器自动放弃）。
    返回 True = 有任务计数更新。
    """
    import threading
    kills = {}
    for r in roles or []:
        try:
            rid = int(r)
        except Exception:
            continue
        kills[rid] = kills.get(rid, 0) + 1
    if not kills:
        return False
    changed = False
    for qk, q in list(_qstate(conn).items()):
        try:
            qid = int(qk)
        except Exception:
            continue
        if int(q.get("status") or 0) != 3:
            continue
        n = int(q.get("pending_step") or 0)
        if not n:
            continue
        tid = _step_check_trigger(qid, n)
        conds = _mob_check_conditions(tid)
        if not conds:
            continue
        data = q.get("pending_step_data")
        if not isinstance(data, dict):
            data = {}
        km = data.get("killed_mobs")
        if not isinstance(km, dict):
            km = {}
        # ③⁸⁹c：每日讨伐的"同种变体"识别（只在任务对应区段内生效）。
        # 例：20012 目标是 100324 ボーンウォリアー，但 floor_mobs 在西区画
        # 刷的是同名同模型的 100243（Lv25 变体）→ 击杀应按同种计入。
        sp = _role_species()
        drec = _daily_sites_data().get(str(qid)) or {}
        try:
            dsecs = {int(x) for x in (drec.get("sections") or [])}
        except (TypeError, ValueError):
            dsecs = set()
        try:
            sec = int(conn.state.get("dungeon_section") or 0)
        except (TypeError, ValueError):
            sec = 0
        # 手配魔獣（453/459 等）：任务指定的也是"某只怪"，原版 role id 是
        # 站点本地变体（459 = 100328，西区画楼层实际刷同模型的 100269）。
        # 与每日讨伐同样按 modelInfo 识别同名变体，否则永远计不上。
        is_tebikari = "手配魔獣" in (D.quest_name(qid) or "")
        same_site = (bool(dsecs) and sec in dsecs) or is_tebikari
        got = False
        for mid, _cnt in conds:
            kn = int(kills.get(mid) or 0)
            if same_site:
                tmi = sp.get(str(mid))
                if tmi:
                    for rid, rn in kills.items():
                        if rid != mid and sp.get(str(rid)) == tmi:
                            kn += rn
                            _log("> [任务 %s] 同种变体 %s ×%s 计入 %s"
                                 % (qid, rid, rn, mid))
            if kn:
                km[str(mid)] = int(km.get(str(mid)) or 0) + kn
                got = True
        if not got:
            continue
        data["killed_mobs"] = km
        q["pending_step_data"] = data
        push_step_data(conn, qid, data)
        ok = all(int(km.get(str(mid)) or 0) >= cnt for mid, cnt in conds)
        _log("> [任务 %s] 讨伐计数 %s（第 %s 步）%s"
             % (qid, km, n,
                "→ 达成，2s 后补推 check %s" % tid if ok else "→ 未达成"))
        changed = True
        if ok and q.get("check_fired") != n:
            q["check_fired"] = n

            def _later(_c=conn, _qid=qid, _n=n, _tid=tid):
                try:
                    qq = _qstate(_c).get(str(_qid)) or {}
                    if int(qq.get("pending_step") or 0) != _n:
                        return
                    # 日替的 check 触发器只有 AVG、没有 _aQuest 推进动作：
                    # 服务器必须先 complete_step 再推触发器（353 等自带动作
                    # 的触发器中 _finish_mob_step 只负责 fire）。
                    if not _finish_mob_step(_c, _qid, _n):
                        D.fire_trigger(_c, _tid)
                        _log("> [任务 %s] 讨伐达成 → 推 check %s"
                             % (_qid, _tid))
                except Exception:
                    pass

            _th = threading.Timer(2.0, _later)
            _th.daemon = True
            _th.start()
    if changed:
        persist(conn)
    return changed


def _fire_done_scene_without_plate(conn, qid, done_n):
    """"第 done_n 步完成"的场景（Ctype3+AVG），仅当**没有交互板承载**它时
    在这里补播（如 102 的 50026/50027/50028 -> AVG 10124/10125/10126——
    它们对应的板在原版的其他楼层，我们单层 mock 里没有）。
    有板的（50017/50019）留给玩家走到板时播，保持"走到那里出剧情"的原感。"""
    if done_n <= 0:
        return
    # ★ 2026-10-20（656 步2/步4）：剧情战胜利后补推的 check 触发器
    #   （165607/165609）播的就是本步完成场景（AVG 12528/12531，只是 tid
    #   与 165630/165638 不同）。check_fired 已记 → 不能再用兄弟 tid 补播，
    #   否则同一段 AVG 播两遍（656 实机链条）。对所有任务通用。
    _q = _qstate(conn).get(str(qid)) or {}
    if int(_q.get("check_fired") or 0) == int(done_n):
        return
    # ★ ③⁷⁹l（2026-10-18 用户实报"中间跳了没有调查必要的对话"）：
    #   302 步7/9 同一步有多段 Ctype3 场景，其中只有第一段是"完成场景"：
    #     步7：完成场景 130236/AVG10055 已播；旧逻辑又补 50101/AVG10203
    #          （= 两连战后的日谈，尾 130235 → AVG 29024「これ以上調べる
    #          必要はなさそうだな」→ 59922 回城）——用户在城里看到这句
    #          错位台词，实锤。
    #     步9：完成场景 130240/AVG10057 播完后，旧逻辑又补 130241/AVG20093
    #          （链内场景，客户端已自行播过；第二遍尾 130244 还被客户端
    #          "can not trigger" 拒绝）。
    #   这两步的额外场景都是链内容、不是缺板补漏 → 直接跳过。
    if (qid, done_n) in ((302, 7), (302, 9)):
        return
    try:
        import dungeon as DG
        carried = set()
        for its in (DG.FLOOR_INTERACTS or {}).values():
            for rec in its.values():
                tid = int(rec.get("trigger") or 0)
                if tid:
                    carried.add(tid)
        fired = conn.state.setdefault("fired_interact_triggers", [])
        cands = []
        for key, t in D.table("trigger").items():
            if not t.get("_aAvgEnabled") or not t.get("_cQuestEnabled"):
                continue
            if int(t.get("_cQuestCtype") or 0) != 3:
                continue
            if int(t.get("_cQuestId") or 0) != qid or \
                    int(t.get("_cQuestStep") or 0) != done_n:
                continue
            if t.get("_aQuestEnabled"):
                continue                     # 任务操作型（1102xx）不在这补
            cands.append((int(key), t))
        if not cands:
            return
        # ★ 2026-10-18 实机（quest 304 步3 → 步4，用户"对话播完卡住"）：
        #   同一步可能有**两个** Ctype3+AVG 触发器（130428 AVG 10062 /
        #   130429 AVG 20102；前者带体力条件，后者无条件）。点光点时
        #   通用路径已经 fire 了 130428 并记入 fired；AVG 10062 的尾
        #   触发器 130432 推进到步4 后，旧逻辑只按"tid 是否在 fired"
        #   过滤，于是又 fire 了 130429 → 客户端再播 AVG 20102，其尾
        #   触发器仍是 130432 → OnAvgPlayComplete 判 `_triggerID ==
        #   evt.EventID` 重复，直接 return **不走 OnAvgFinish** → AVG
        #   面板永久卡死（output_log 12:31:41）。同一步只要**任一**候选
        #   已播过，就不再补播它的兄弟场景。
        played = [tid for tid, _t in cands if tid in fired]
        if played:
            _log("> [任务 %s] 第 %s 步完成场景已播过（%s），跳过重复补播"
                 % (qid, done_n, played))
            return
        for tid, t in cands:
            if tid in carried:
                continue
            fired.append(tid)
            D.fire_trigger(conn, tid)
            _log("> [任务 %s] 第 %s 步完成场景 trigger %s（AVG %s，无板承载，"
                 "换步时补播）" % (qid, done_n, tid, t.get("_aAvgId")))
            return
    except Exception:
        pass


_AVG_GRAPH = None


def _avg_graph():
    """AVG id → {tail, options, chars}（build_avg_tails.py 生成）。"""
    global _AVG_GRAPH
    if _AVG_GRAPH is None:
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "avg_graph.json"), encoding="utf-8") as f:
                _AVG_GRAPH = {int(k): v for k, v in json.load(f).items()}
        except Exception:
            _AVG_GRAPH = {}
    return _AVG_GRAPH


def _avg_tail_less(avg_id):
    """AVG 播完没有任何可上报的尾触发器（tail=0 且无选项）→ 步骤要服务器补推进。

    2026-10-19 用户实报 307 中间几步"要点两下才能播放"：客户端日志
    `OnAvgPlayComplete: id:0 / no trigger send`——307 步 5-8 的 AVG
    20130/10120/20131/20136 都没有尾触发器。旧流程只能把任务停在
    "completed=n、无 pending"的窗口，等玩家再点一次光点走 between 分支
    （advance_after）才进下一步——于是每段剧情都要多一次空点击。
    有 tail 或带选项的 AVG 不能自动推进（选项分支/尾触发器自己会推），
    返回 False。"""
    if not avg_id:
        return False
    rec = _avg_graph().get(int(avg_id))
    if not rec:
        return False
    return int(rec.get("tail") or 0) == 0 and not (rec.get("options") or [])


def _avg_has_decline_option(avg_id):
    """该 AVG 是否有“选完什么触发器都不发”的选项（通常是否决/やめる）。

    2026-11-01 实机（quest 104 步2 拒绝出航）：
    完成场景 110428/AVG 20014「リーベル王国ボース市行き…出発しますか？」，
    选项 20015（搭乗）尾 110429；选项 20016（やめる）尾 **0**。
    选“やめる”后客户端不发任何包，任务停在 between(completed=2/无 pending)；
    再点同一光点必须**重播确认**，不能 advance_after 直接跳到步3（跳过出航）。
    """
    if not avg_id:
        return False
    graph = _avg_graph()
    rec = graph.get(int(avg_id)) or {}
    for o in (rec.get("options") or []):
        try:
            orec = graph.get(int(o)) or {}
        except (TypeError, ValueError):
            continue
        if int(orec.get("tail") or 0) == 0:
            return True
    return False


def clear_scene_guard_for_trigger(conn, tid):
    """客户端上报的触发器若正好是当前步场景 AVG 的尾触发器，清除防跳步守卫。

    2026-10-20 实机（quest 656 步3）：完成场景 165632 的 AVG 29024 的尾触发器
    是 **59922（DgnEnd）**，不是步骤推进触发器；旧守卫只等 set_step 才失效
    （30 秒超时），玩家点光点约 1 分钟都被"场景播放中"忽略 → 以为卡死。
    这里在任意 S_TRIGGER 到达时检查：若 tid == 守卫记录的 AVG 的 tail/选项，
    说明场景已播完，立刻清守卫（所有任务通用）。
    """
    g = conn.state.get("quest_scene_guard")
    if not isinstance(g, dict) or not g:
        return
    tail = int(tid or 0)
    if not tail:
        return
    graph = _avg_graph()
    for qk, sg in list(g.items()):
        try:
            avg = int((sg or {}).get("avg") or 0)
        except Exception:
            continue
        if not avg:
            continue
        rec = graph.get(avg) or {}
        tails = set()
        t0 = int(rec.get("tail") or 0)
        if t0:
            tails.add(t0)
        for o in (rec.get("options") or []):
            try:
                tails.add(int(o))
            except (TypeError, ValueError):
                pass
        # ★ 2026-10-26：156 步1 的 AVG 12102 是带选项的分支
        #   （avg_graph options = 12103/12104），客户端播完实际回报的是
        #   通用 115627（无动作）——不在 graph 的 tail/options 里。不补这条，
        #   守卫一直挂到 30 秒超时，玩家点 115602 全被"场景播放中"忽略
        #   （用户重置 156 后实报"第二步还是卡住"）。
        if int(avg) == 12102:
            tails.add(115627)
        if tail in tails:
            g.pop(qk, None)
            _log("· [任务 %s] 场景 AVG %s 尾触发器 %s 已回，清除防跳步守卫"
                 % (qk, avg, tail))


def _avg_chain_roots(adv, graph):
    """尾触发器 = adv 的 AVG（leaves）以及递归指向它们的「选择链根」。"""
    leaves = {a for a, rec in graph.items()
              if int(rec.get("tail") or 0) == int(adv)}
    reach = set(leaves)
    changed = True
    while changed:
        changed = False
        for a, rec in graph.items():
            if a in reach:
                continue
            if any(int(o) in reach for o in (rec.get("options") or [])):
                reach.add(a)
                changed = True
    return leaves, (reach - leaves)


def _auto_marker_scene(conn, qid, n):
    """第 n 步完成却没有 Ctype3+AVG 直接场景时，自动找入场触发器。

    2026-10-18 全主线自查（用户："直接自查一遍所有主线修复"）：
    有些步骤的剧情不在"完成场景"触发器里，而是挂在**入场触发器**上，
    AVG 数据 `triggerID` 才是推进触发器（quest 304 步4-10 / 305 步1-5 /
    307 步3 / 402 步6 / 403 步1 / 805 步3）。算法：
      1. adv = 第 n 步 → n+1 的 _aQuestAtype=3 推进触发器；
      2. 在 avg_graph 里找 tail=adv 的 AVG（leaves）和递归指向
         leaves 的选择链根（roots，例如带选项的 10088-10091）；
      3. 找 `_aAvgId` 是 roots/leaves 的入场触发器；
      4. 优先无条件触发器（本档 quest 25227 未完成时走 fallback 版），
         其次按队伍同伴（q304_companion）匹配 AVG 角色集合，最后按 id。
    只返回触发器 id；调用方需先把第 n 步推成 completed 窗口（generic 路径
    在 complete_step 之后调用），AVG 尾触发器才能过客户端自查。
    """
    try:
        if D.scene_trigger_for_step(qid, n):
            return 0                       # 已有直接完成场景
        trig = D.table("trigger")
        advs = []
        for key, t in trig.items():
            # 动作：推进到第 n+1 步
            if not t.get("_aQuestEnabled") or \
                    int(t.get("_aQuestAtype") or 0) != 3:
                continue
            if int(t.get("_aQuestId") or 0) != qid or \
                    int(t.get("_aQuestStep") or 0) != n + 1:
                continue
            # 条件：
            #   * 原版 Ctype3（已完成第 n 步）；或
            #   * **完全没有任务条件**的纯推进触发器（仅 _clientTriggerable）。
            # 20520 步1 的 25420 属于后者（AVG 24037 尾直接推进步2）——
            # 旧版强制要求 Ctype3，advs 为空 → AVG 24037 整段被跳过
            # （用户："第一步没跳任何东西就跳过了"，日志 14:42:28 实锤）。
            if t.get("_cQuestEnabled"):
                if int(t.get("_cQuestCtype") or 0) != 3:
                    continue
                if int(t.get("_cQuestId") or 0) != qid or \
                        int(t.get("_cQuestStep") or 0) != n:
                    continue
            elif not t.get("_clientTriggerable"):
                continue
            advs.append(int(key))
        if not advs:
            return 0
        # 推进触发器自己带 AVG 的，advance_after 会放；不需要入场。
        for a in advs:
            at = D.trigger(a) or {}
            if at.get("_aAvgEnabled") and int(at.get("_aAvgId") or 0):
                return 0
        graph = _avg_graph()
        leaves, roots = set(), set()
        for a in advs:
            lf, rt = _avg_chain_roots(a, graph)
            leaves |= lf
            roots |= rt
        if not leaves and not roots:
            return 0
        companion = conn.state.get("q304_companion")
        best = None
        for key, t in trig.items():
            if not t.get("_aAvgEnabled"):
                continue
            aid = int(t.get("_aAvgId") or 0)
            if aid not in roots and aid not in leaves:
                continue
            ok = True
            unconditional = True
            for ck, cv in t.items():
                if not (ck.startswith("_c") and ck.endswith("Enabled")):
                    continue
                if not cv:
                    continue
                unconditional = False
                if ck != "_cQuestEnabled":
                    ok = False             # 等级/体力等条件：不自动选
                    break
                oq = int(t.get("_cQuestId") or 0)
                cs = int(t.get("_cQuestStatus") or 0)
                if oq and oq != qid and not (cs == 4 and done(conn, oq)):
                    ok = False             # 其它任务条件必须已完成
            if not ok:
                continue
            score = 0
            if aid in roots:
                score += 5                 # 优先选择链根（完整剧情）
            if unconditional:
                score += 3
            chars = set(int(x) for x in
                        ((graph.get(aid) or {}).get("chars") or []))
            if companion == "tita":
                if 15 in chars:
                    score += 4
                if 47 in chars:
                    score -= 4
            elif companion == "tio":
                if 47 in chars:
                    score += 4
                if 15 in chars:
                    score -= 4
            cand = (score, -int(key), int(key))
            if best is None or cand > best:
                best = cand
        return best[2] if best else 0
    except Exception:
        return 0


def pending_of(conn, qid):
    """当前 pending 步（0 = between 态/未接）。

    从 q-state 读（"quests" 键在 SAVE_KEYS 里，重启后可恢复）；
    旧的 q<id> 草稿键（如 q160）**不**在 SAVE_KEYS，不能依赖它。"""
    q = _qstate(conn).get(str(qid))
    return int(q.get("pending_step", 0)) if q else 0


def completed_of(conn, qid):
    q = _qstate(conn).get(str(qid))
    return int(q.get("completed_step", 0)) if q else 0


def window_of(conn, qid):
    """"完成窗口"值：无 pending 时 = completed_step，否则 0。

    客户端 CheckCompletedStep 就是"无 pending 且 Step==CompletedStep"——
    触发器/场景板的 _clientTriggerable 检查走它。quest 102 全程用它。"""
    q = _qstate(conn).get(str(qid))
    if not q:
        return 0
    if int(q.get("pending_step") or 0):
        return 0
    return int(q.get("completed_step") or 0)


def advance_window(conn, qid, step):
    """quest 102 的窗口推进：把 completed_step 从当前值逐级推到 step（无 pending）。

    为什么逐级：客户端 UI 按 CompleteStep 通知逐条走，跳号容易显怪；
    每级推 530 CompleteStep(n)。q<id> 草稿键的 step 同步为当前阶段号
    （_quest_arts_only 等旧接口读它）。幂等：已到/超过返回 False。"""
    q = _qstate(conn).setdefault(str(qid), {"id": qid})
    cur = int(q.get("completed_step") or 0)
    if cur >= step:
        return False
    q["status"] = 3
    for n in range(cur + 1, step + 1):
        q["completed_step"] = n
        q["pending_step"] = 0
        q["pending_step_data"] = {}
        _push_quest(conn, 530, qid, n)
    st = conn.state.setdefault("q%s" % qid, {})
    st["step"] = step
    st["kills"] = 0
    st["arts"] = 0
    st["craft"] = 0
    _log("> [任务 %s] 完成窗口 -> %s（%s）"
         % (qid, step, D.step_desc(qid, step) or ""))
    persist(conn)
    return True


def _fire_scene_if_unplayed(conn, tid, label=""):
    """窗口场景（50017/50019/50026/50027）没播过就补播。

    正常路径由玩家踩板/摸蓝光点播（fired_interact_triggers 记账）；
    这里是没有板承载/玩家绕路时的兜底，保证剧情不漏。"""
    fired = conn.state.setdefault("fired_interact_triggers", [])
    if tid in fired:
        return False
    t = D.trigger(tid)
    if not t or not t.get("_aAvgEnabled"):
        return False
    fired.append(tid)
    D.fire_scene(conn, tid)          # 带场景闸门（防叠播）
    _log("> [任务 102] 补播窗口场景 %s（AVG %s）%s"
         % (tid, t.get("_aAvgId"), label))
    return True


def complete_step(conn, qid, n):
    """第 n 步"完成"（pending 清掉，completed=n）——步骤机的窄窗口。

    客户端 CheckCompletedStep 条件要求 `!HasPendingStep() && CompletedStep==n`
    才让 AVG 结束触发器（如 160 的 116027）通过自查；所以点光点时要先推
    530 CompleteStep，再放场景 AVG，AVG 播完客户端发回的推进触发器才能过
    IsTriggerable。state 里 q<id>.step=0 表示"无 pending 步"（between 态）。

    ⚠️ 同时解除 post_battle_guard：剧情战斗胜利后的尾触发器走到
    complete_step = 战后 AVG 已播完，光点可以恢复正常处理。
    """
    try:
        conn.state.get("post_battle_guard", {}).pop(str(qid), None)
    except Exception:
        pass
    st = conn.state.setdefault("q%s" % qid, {})
    st["step"] = 0
    st["kills"] = 0
    st["arts"] = 0
    st["craft"] = 0
    q = _qstate(conn).setdefault(str(qid), {"id": qid})
    q["status"] = 3
    q["completed_step"] = n
    q["pending_step"] = 0
    q["pending_step_data"] = {}
    _push_quest(conn, 530, qid, n)       # CompleteStep(id, step)
    _log("> [任务 %s] 第 %s 步完成（窗口期，等场景/推进触发器）" % (qid, n))
    persist(conn)


def advance_after(conn, qid, n):
    """第 n 步之后继续（兜底：该步没有场景 AVG，或 between 态重按时）。

    优先直接 exec 推进触发器（atype=3 → 下一步/末步完成），找不到就手动走。"""
    tid = D.advance_trigger_id(qid, n)
    if tid:
        D.exec_trigger(conn, tid)
        return
    row = D.quest(qid) or {}
    sc = int(row.get("_stepCount") or 1)
    if n >= sc:
        complete(conn, qid)
    elif n + 1 >= sc:
        # ★ ③⁷⁹m2（2026-10-18）：推进到最后一步 = 全部步骤完成（待公会报告）。
        #   与 design.exec_trigger 的 atype3 规则（step >= stepCount →
        #   complete_step）一致。**不能** set_step(sc)：客户端
        #   UIGuildQuestLabelsCtrl.OnClickInDistrict 会用 pending_step 去查
        #   ex_quest_guide[quest][step]，而设计表只到 0..stepCount-1 →
        #   KeyNotFoundException（实机：353 手配魔獣点街头任务标签复现）。
        complete_step(conn, qid, sc)
        _log("> [任务 %s] 推进到最后一步 → 全部步骤完成（待公会报告）" % qid)
    else:
        set_step(conn, qid, n + 1)


def rescue(conn, qid, mode="step"):
    """主线/支线卡关兜底（2026-10-27 用户第 3 条）。

    客户端自查失败时服务器收不到 AVG 尾触发器，任务会永久停在
    pending/completed 窗口。这里提供三种**人工确认后**的救援：

      soft/resync：只清掉本任务的 post_battle_guard，重推当前步骤
                   528/530 和当前场景，不推进步骤；
      step（默认）：把当前 pending 步补成 completed（发 530），再走
                   advance_after 正常推进/播下一段；between 态直接推进；
      quest：强制完成整个任务（会走正常完成/奖励流程）；
      reset：重置为未接取（删状态、清已播场景）。

    返回 dict 供 GM 日志；不吞异常，调用方需 try/except。
    """
    qid = int(qid)
    mode = (mode or "step").lower()
    row = D.quest(qid) or {}
    if not row:
        return {"ok": False, "qid": qid, "error": "unknown quest"}
    st = status(conn, qid)
    q = _qstate(conn).get(str(qid)) or {}
    pending = int(q.get("pending_step") or 0)
    completed = int(q.get("completed_step") or 0)
    step_n = int((conn.state.get("q%s" % qid) or {}).get("step") or 0)
    sc = max(1, int(row.get("_stepCount") or 1))
    actions = []
    if mode == "reset":
        info = reset_quest(conn, qid)
        return {"ok": True, "qid": qid, "mode": mode,
                "actions": ["reset"], "detail": info}
    if st == 4:
        return {"ok": True, "qid": qid, "mode": mode,
                "actions": ["already completed"]}
    if st == 0:
        if mode in ("start", "auto"):
            start(conn, qid)
            return {"ok": True, "qid": qid, "mode": mode,
                    "actions": ["start"]}
        return {"ok": False, "qid": qid, "mode": mode,
                "error": "quest not started"}

    # 只清本任务的收尾守卫；真正在战斗时不碰。
    if not conn.state.get("in_battle"):
        pbg = conn.state.get("post_battle_guard")
        if isinstance(pbg, dict) and str(qid) in pbg:
            pbg.pop(str(qid), None)
            actions.append("clear post_battle_guard")

    if mode in ("soft", "resync"):
        # 不推进，只把客户端拉回当前窗口；场景重播可能重复，管理员确认后使用。
        if pending > 0:
            n = min(pending, sc)
            _push_quest(conn, 528, qid, n)
            tid = pending_scene_trigger(qid, n)
            if tid:
                D.fire_scene(conn, tid)
                actions.append("replay pending scene %s" % tid)
        elif completed > 0:
            n = min(completed, sc)
            _push_quest(conn, 530, qid, n)
            tid = D.scene_trigger_for_step(qid, n)
            if tid:
                D.fire_scene(conn, tid)
                actions.append("replay completed scene %s" % tid)
        persist(conn)
        _push_resync(conn)
        return {"ok": True, "qid": qid, "mode": "soft",
                "pending": pending, "completed": completed,
                "step": step_n, "actions": actions}

    if mode == "quest":
        complete(conn, qid)
        actions.append("force complete quest")
        return {"ok": True, "qid": qid, "mode": mode,
                "actions": actions}

    # step（默认）：补当前步的完成窗口，再交给正常推进链。
    n = pending or completed
    if n <= 0:
        n = min(sc, max(1, completed + 1))
        set_step(conn, qid, n)
        actions.append("recover to step %s" % n)
        return {"ok": True, "qid": qid, "mode": "step",
                "pending": pending, "completed": completed,
                "step": step_n, "actions": actions}
    if n > sc:
        n = sc
        actions.append("clamp step to %s" % sc)
    if pending > 0:
        complete_step(conn, qid, n)
        actions.append("complete step %s" % n)
    advance_after(conn, qid, n)
    actions.append("advance after %s" % n)
    persist(conn)
    _push_resync(conn)
    return {"ok": True, "qid": qid, "mode": "step",
            "pending": pending, "completed": completed,
            "step": step_n, "actions": actions}


def audit(conn):
    """列出进行中任务的步骤状态，供 GM `questaudit` 排障。"""
    out = []
    for key, q in (_qstate(conn) or {}).items():
        try:
            qid = int(key)
        except (TypeError, ValueError):
            continue
        st = int(q.get("status") or 0)
        if st not in (3,):
            continue
        row = D.quest(qid) or {}
        out.append({
            "qid": qid,
            "name": D.quest_name(qid) or "",
            "step": int(q.get("completed_step") or 0),
            "pending": int(q.get("pending_step") or 0),
            "step_input": int((conn.state.get("q%s" % qid) or {}).get("step") or 0),
            "step_count": int(row.get("_stepCount") or 0),
        })
    return out


def complete(conn, qid, run_reward=True):
    try:
        conn.state.get("post_battle_guard", {}).pop(str(qid), None)
    except Exception:
        pass
    if done(conn, qid):
        return False
    row = D.quest(qid) or {}
    sc = int(row.get("_stepCount") or 1)
    q = _qstate(conn).setdefault(str(qid), {"id": qid})
    q.update({"status": 4, "completed_step": sc,
              "pending_step": 0, "pending_step_data": {}})
    conn.state.setdefault("q%s" % qid, {})["step"] = 0
    _push_quest(conn, 530, qid, sc)      # CompleteStep（最后一步）
    _push_quest(conn, 514, qid)          # Complete
    # ③⁸⁴：任务完成可能解锁 gacha 行（如 quest 104/203 → 友情支援男2/女2）。
    # 给客户端补推 UnlockGacha(11)，不必等下次登录 cmd13。
    try:
        import handlers as _H
        _H.push_gacha_unlocks(conn, qid)
    except Exception as e:
        _log("! [抽卡] 解锁推送失败：%s %s" % (type(e).__name__, e))
    _log("> [任务 %s] 完成！" % qid)
    # 2026-11-01 用户第 3 条（成就不计数）：每日任务（quest type=16）
    # 完成时累计 9119「毎日クエスト 2回」/ 週間 9241。旧版这两个计数键
    # 从未自增，玩家做多少次进度都停在 0%。
    if int(row.get("_type") or 0) == 16:
        try:
            import achv as _Adq
            _Adq.on_daily_quest(conn)
        except Exception as e:
            _log("! [成就] 每日任务计数失败：%s %s"
                 % (type(e).__name__, e))
    # 2026-10-17：奖励已由旧流程（探索地通关即 complete）提前发过的任务，
    # 回退成"等报告"后再次 complete 时不能再发一次（quest_reward_paid 标记）。
    _paid = conn.state.get("quest_reward_paid") or []
    _skip_reward = any(int(x) == int(qid) for x in _paid)
    if run_reward and not _skip_reward:
        rw = int(row.get("_triggerOnReward") or 0)
        if rw:
            D.exec_trigger(conn, rw)
    if _skip_reward:
        conn.state["quest_reward_paid"] = [x for x in _paid
                                           if int(x) != int(qid)]
        _log("> [任务 %s] 奖励已在旧流程发放过，跳过 _triggerOnReward" % qid)
    aid = QUEST_ACHV.get(int(qid))
    if aid:
        try:
            import achv as A
            A.grant(conn, [aid])
        except Exception as e:
            _log("! [任务 %s] 授予成就 %s 失败：%s" % (qid, aid, e))
    if int(qid) == 102:
        try:
            exam_flags_apply(conn, push=True)
        except Exception as e:
            _log("! [气泡] 旗标推送失败：%s" % e)
    # 女王生誕祭链（2026-10-13 傍晚）：链上任务完成时立即补 9016（挡路委托
    # 252/253 的解锁标记，幂等）+ 主动全量重同步（512 任务表 + 探索 Sync）。
    # 生效链：完成 201 → 252/253 可受注（9016 完成）+ 王都 201 进 CityList
    # （visited 推断）→ 客户端收 512（_quests 全量替换）+ Sync（Dispatch(1)）
    # → 任务面板重算 → 面板直接出现 252/253（不必重登）。
    # 背景：256 任务同步只在登录/重连发；不推的话"完成后挡路委托不出现"。
    # 覆盖整条链（201-205 主线 + 251-255/257/260 挡路委托）：完成任一环都推，
    # 保证下一环条件满足时面板立刻可见（用户 2026-10-13 亲手玩这条链）。
    if int(qid) in (201, 202, 203, 204, 205,
                    251, 252, 253, 254, 255, 257, 260):
        try:
            _heal_9016(conn)
        except Exception:
            pass
    # 教学链级联（95189 完成 9018 → 95461 开 9046；95469 完成 9046 → 95471 开 9047）
    try:
        tutorial_cascade(conn, qid)
    except Exception as e:
        _log("! [教学链] 级联失败：%s %s" % (type(e).__name__, e))
    # 新人訓練成就联动（9502 = quest 160 完成；以后可判定的条目继续加）
    try:
        import achv as _A
        _A.sync_tutorial(conn)
    except Exception as e:
        _log("! [成就] 新人訓練联动失败：%s %s" % (type(e).__name__, e))
    persist(conn)
    # 2026-10-20：完成任意任务后立刻全量重同步（512 任务表 + 探索城市表），
    # 否则客户端继续用旧 _quests/CityList 重算 → 主线/支线从面板消失，
    # 要等下一场战斗训练（触发探索 Sync）才回来（用户实报 654 完成）。
    _push_resync(conn)
    return True


def exam_flags_apply(conn, push=True):
    """考试后引导旗标：quest 9001 完成 + quest 9018 起始（左下角气泡换人）。

    - _Dialog90020i（ミシェル「試験はもうすぐ開始…」6001）显示于
      NOT(9001 完成 OR 102 第 1 步) → 9001 完成后隐藏；
    - _Dialog90181（クロエ「実績を達成するとメッセージが届く…手帳…」6029）
      显示于 9018 status3 第 1 步 → 9018 起始后显示。

    push=True：运行期即时推包（513/530/514，客户端幂等）；
    push=False：只改 state（登录同步用；避免与 DataSegment 分片交织）。
    幂等：旗标已在时不动。返回实际处理的项。
    """
    # ⚠️ 修复（2026-10-10 晚二轮，用户实测"一进游戏引导全开"）：
    # 下面 9018 的起始分支原来只查 `not started` —— 已完成的 9018（status4）
    # 会被当成"没开始"，**每次登录都被重置回窗口1** → 6029 气泡/_Memo/実績页
    # 高亮（_90181 系列）全复活。已领取过奖励（achv_rewarded 非空）的档，
    # 官方上 9018 早已完成 → 这里直接还原为完成（缺的 9046 等由
    # tutorial_chain_heal 补）。
    # 2026-10-31：引导回退专用。存档里 guide_replay_after_102=True 时，
    # 玩家是**主动要求从 102 之后重走**，不能被下面"领过奖就当作 9018
    # 已完成"的老档自愈直接跳过 9018。9018 完成后清掉旗标，恢复原行为。
    if done(conn, EXAM_TUTORIAL) and conn.state.pop("guide_replay_after_102", None):
        _log("> [气泡] 9018 已完成，清除引导回退旗标（guide_replay_after_102）")
    if (not done(conn, EXAM_TUTORIAL)
            and conn.state.get("achv_rewarded")
            and not conn.state.get("guide_replay_after_102")):
        _qstate(conn).setdefault(str(EXAM_TUTORIAL), {"id": EXAM_TUTORIAL}).update(
            {"status": 4, "completed_step": 1, "pending_step": 0,
             "pending_step_data": {}})
        _log("> [气泡] 修复：9018 还原为已完成（曾被旧自愈在登录时误重置）")
    if not done(conn, 102):
        return []
    fired = []
    # 报告结算的"新ストーリー通過"BC（用户对照视频：250BC + 「ブレイサーコイン
    # X枚ゲット」弹窗）。终版 design 里 102 的奖励只有米拉，250 以视频为准
    # （疑为早期版本数值）；改数就改这一处。幂等：只发一次。
    if not conn.state.get("story_bc_102"):
        try:
            import currency as C
            C.grant(conn, 1, 250)      # 1 = BC(Cash)；客户端余额事件自动弹通知
            conn.state["story_bc_102"] = True
            _log("> [报告结算] 新ストーリー通過 BC +250（客户端将弹「ブレイサーコイン 250枚ゲット」）")
            fired.append("bc:250")
        except Exception as e:
            _log("! [报告结算] BC 推送失败：%s" % e)
    if not done(conn, EXAM_MARKER_DONE):
        if push:
            # ⚠️ 必须先 513(Start)：客户端 HandleStartCmd 对未知 id 会 new Quest()，
            # 而 Complete/CompleteStep 有 HasQuest 守卫——不认识就直接丢。
            # （2026-10-10 深夜实机：先发 530/514 被丢，旧气泡没被隐藏掉。）
            _push_quest(conn, 513, EXAM_MARKER_DONE)
            complete(conn, EXAM_MARKER_DONE, run_reward=False)
        else:
            row = D.quest(EXAM_MARKER_DONE) or {}
            sc = int(row.get("_stepCount") or 1)
            _qstate(conn).setdefault(str(EXAM_MARKER_DONE),
                                     {"id": EXAM_MARKER_DONE}).update(
                {"status": 4, "completed_step": sc,
                 "pending_step": 0, "pending_step_data": {}})
        fired.append("done:%s" % EXAM_MARKER_DONE)
    if not started(conn, EXAM_TUTORIAL) and not done(conn, EXAM_TUTORIAL):
        # （done 保护：见函数头部修复说明——别把已完成的 9018 重置回窗口1）
        if push:
            # 触发条件 90181 = quest 9018「completed_step==1」（CheckCompletedStep
            # 精确窗口，和 101 的窄窗口同理）——光 Start 不够，必须补 530。
            start_tutorial_windowed(conn, EXAM_TUTORIAL, "クロエ実績气泡")
        else:
            _qstate(conn).setdefault(str(EXAM_TUTORIAL),
                                     {"id": EXAM_TUTORIAL}).update(
                {"status": 3, "completed_step": 1,
                 "pending_step": 0, "pending_step_data": {}})
            conn.state.setdefault("q%s" % EXAM_TUTORIAL, {})["step"] = 1
        fired.append("start:%s" % EXAM_TUTORIAL)
    if fired:
        _log("> [气泡] 考试后引导旗标：%s（9001完成=旧气泡隐藏 / 9018起始=クロエ実績气泡）"
             % fired)
        persist(conn)
    return fired


# ---------------------------------------------------------------------------
# 教学链：开课 / 级联 / 自愈（95xxx 状态机的服务器侧半边）
# ---------------------------------------------------------------------------

def start_tutorial_windowed(conn, qid, tag=""):
    """开一个"单步教学任务"并推到完成窗口 1（CheckCompletedStep 精确值）。

    教学任务（type32）的引导靠"Pending + 无 pending 步 + completed==1"的
    触发窗口显示（同 quest 102 的窗口模型）；start 只发 513，窗口要显式补
    530。幂等：已开/已完成返回 False。"""
    if started(conn, qid) or done(conn, qid):
        return False
    start(conn, qid)                        # 513（客户端 new Quest）
    _push_quest(conn, 530, qid, 1)          # 完成窗口 1
    q = _qstate(conn).setdefault(str(qid), {"id": qid})
    q.update({"completed_step": 1, "pending_step": 0, "pending_step_data": {}})
    conn.state.setdefault("q%s" % qid, {})["step"] = 1
    _log("> [教学链] 开 %s（窗口1）%s" % (qid, ("——" + tag) if tag else ""))
    persist(conn)
    return True


def _heal_tutorial_windows(conn):
    """聊天/社区教程窗口自愈：接取过（=打开动作已完成）但停在 pending1 的
    9050/9051 直接摆到"窗口 1"。初版只 Q.start（pending_step=1），客户端
    95509/95519 永不满足（实机 2026-10-16）。幂等。"""
    qs = conn.state.get("quests") or {}
    fixed = []
    for qid in sorted(TUTORIAL_WINDOW_QUESTS):
        q = qs.get(str(qid))
        if not q or int(q.get("status") or 0) != 3:
            continue
        if (int(q.get("completed_step") or 0) >= 1
                and not int(q.get("pending_step") or 0)):
            continue
        q["completed_step"] = 1
        q["pending_step"] = 0
        q["pending_step_data"] = {}
        conn.state.setdefault("q%s" % qid, {})["step"] = 1
        fixed.append(qid)
    if fixed:
        _log("> [教学链] 聊天/社区教程窗口自愈 %s → completed=1/无 pending"
             % fixed)
        persist(conn)
    return fixed


def tutorial_cascade(conn, done_qid):
    """教学任务完成后的服务器侧接续（complete() 尾部调用）。

    TUTORIAL_CASCADE 里"非客户端启动"的 95xxx 行由服务器执行——
    完成 9018 → 95461 开 9046（鑑定）；完成 9046 → 95041 开 9004（抽卡，
    气泡 6008）；完成 9004 → 95471 开 9047（训练面板教程）；完成 9047 →
    95131 开 9013（训练第二遍；客户端 95139 完成）→ 完成 9013 → 95101 开
    9010（编成教程，气泡 6028；客户端 95109 = 编成完了/跳过 完成）→
    完成 9010 → 95351 开 9035（新人訓練按钮引导；客户端 95359 完成）。
    9035 完成**不在这里**接 9021——9021（选关）要等用户打开依頼面板时由
    quickbattle_tutorial_open() 点火（原因见该函数与 TUTORIAL_CASCADE 注释）。
    ⚠️ 严格串行：同一 UI 上可能并存的教程绝不齐开，否则同屏亮多个「次へ」
    （实机踩过：9047 与 9013 在 panel_training 双次へ）。
    ⚠️ 9049「选章」整条跳过、9038「次难度」不接线：9049 在单章面板里
    点章是空操作（95499 发不出去）且其教程气泡带全屏输入锁 → 面板死锁
    （2026-10-11 实机）; 9038 的气泡文案是"全清关"时刻的，得等全训练清关
    流程实装后再挂。
    """
    tids = TUTORIAL_CASCADE.get(int(done_qid)) or ()
    fired = []
    for tid in tids:
        t = D.trigger(tid) or {}
        nq = int(t.get("_aQuestId") or 0)
        if not nq or int(t.get("_aQuestAtype") or 0) != 2 or done(conn, nq):
            continue
        if started(conn, nq) and window_of(conn, nq) == 1:
            continue                        # 已开好（重复调用幂等）
        D.exec_trigger(conn, tid)           # atype2 → start（已接过则忽略）
        if started(conn, nq) and window_of(conn, nq) != 1:
            _push_quest(conn, 530, nq, 1)   # 补窗口（重复调用/旧存档时）
            q = _qstate(conn).setdefault(str(nq), {"id": nq})
            q.update({"completed_step": 1, "pending_step": 0, "pending_step_data": {}})
            conn.state.setdefault("q%s" % nq, {})["step"] = 1
            persist(conn)
        fired.append(nq)
        _log("> [教学链] %s 完成 → trigger %s：开 %s（气泡/面板高亮随 513/530 切换）"
             % (done_qid, tid, nq))
    # 过路标记静默收尾（102 完成 → 9002/9003 考试期引导标记收掉）
    for mq in TUTORIAL_MARKER_COMPLETE.get(int(done_qid)) or ():
        if done(conn, mq):
            continue
        _push_quest(conn, 513, mq)      # 客户端 HasQuest 守卫：先 Start 再 Complete
        complete(conn, mq, run_reward=False)
        fired.append(mq)
        _log("> [教学链] %s 完成 → 静默收尾标记 %s（解锁后续主线接取）"
             % (done_qid, mq))
    return bool(fired)


def quickbattle_tutorial_open(conn):
    """用户打开依頼（快速战斗）面板 → 点火 95211 开 9021「选关」教学。

    2026-10-11 凌晨修正：95211 曾挂在 TUTORIAL_CASCADE[9035]——9035（新人訓練
    按钮引导）完成的瞬间就开 9021，用户还在新人訓練面板里，依頼一览已经出现
    9021 的指示器（和 160 的「次へ」同屏 → 用户实机"后续的引导乱套了"）。
    正确时机 = 依頼面板真正打开（training.handle cmd=1 Sync 调这里）。
    幂等：9035 未完成不开；9021 已开好（窗口1）或已完成不开。

    日志口径：`依頼面板打开 → trigger 95211：开 9021（选关引导）`。
    """
    if not done(conn, 9035) or done(conn, 9021):
        return False
    if started(conn, 9021) and window_of(conn, 9021) == 1:
        return False
    D.exec_trigger(conn, 95211)             # atype2 → start 9021
    if started(conn, 9021) and window_of(conn, 9021) != 1:
        _push_quest(conn, 530, 9021, 1)     # 补完成窗口 1（触发窗口模型）
        q = _qstate(conn).setdefault(str(9021), {"id": 9021})
        q.update({"completed_step": 1, "pending_step": 0, "pending_step_data": {}})
        conn.state.setdefault("q9021", {})["step"] = 1
        persist(conn)
    _log("> [教学链] 依頼面板打开 → trigger 95211：开 9021（选关引导；"
         "点依頼行发 95219 完成）")
    return True


def tutorial_chain_heal(conn):
    """老存档自愈：级联逻辑上线前通关的教学链补课（只改 state，登录同步下发）。

    对 TUTORIAL_CASCADE 每一环：上一环已完成但下一环缺失/没窗口 → 补开。
    运行期正常流程走 complete() 的级联推送，不走这里。"""
    changed = False
    for prev, tids in TUTORIAL_CASCADE.items():
        if not done(conn, prev):
            continue
        for tid in tids:
            t = D.trigger(tid) or {}
            nq = int(t.get("_aQuestId") or 0)
            if not nq or done(conn, nq):
                continue
            q = _qstate(conn).setdefault(str(nq), {"id": nq})
            if not started(conn, nq) or window_of(conn, nq) != 1:
                q.update({"status": 3, "completed_step": 1,
                          "pending_step": 0, "pending_step_data": {}})
                conn.state.setdefault("q%s" % nq, {})["step"] = 1
                _log("> [教学链] 自愈：%s 已完成 → 补开 %s 窗口1（登录同步下发）"
                     % (prev, nq))
                changed = True
    # 过路标记自愈（102 已完成但 9002/9003 缺 → 气泡 6002 挂死）
    for prev, mqs in TUTORIAL_MARKER_COMPLETE.items():
        if not done(conn, prev):
            continue
        for mq in mqs:
            if done(conn, mq):
                continue
            row = D.quest(mq) or {}
            sc = int(row.get("_stepCount") or 1)
            _qstate(conn).setdefault(str(mq), {"id": mq}).update(
                {"status": 4, "completed_step": sc,
                 "pending_step": 0, "pending_step_data": {}})
            _log("> [教学链] 自愈：%s 已完成 → 静默收尾标记 %s（解锁主线接取）"
                 % (prev, mq))
            changed = True
    if changed:
        persist(conn)
    return changed


# ---------------------------------------------------------------------------
# "进行中场景"（Ctype2 场景触发器）：quest 104 第 6 步的伏击等
# ---------------------------------------------------------------------------
# 机制：有的步骤在**进行中**就有剧情链（design 里 Ctype2=CheckPendingStep
# 的 AVG 触发器），链子里可能带战斗（AVG 内嵌 triggerID → _aBattleEnable）。
# 原版由客户端在合适时机自查上报；离线服务器在"进入该步"时主动推。
#
# 目前只对验证过的任务开；其他任务需逐个实测后再加（避免和已通过流程打架）。
#   302 異常事故の総合的調査(2)（③⁷⁹l，2026-10-18）：步5/6 是两连战——
#     50099/AVG 10201（伪担当員→清掃マシン襲来，尾 60301 = mob 1505 战斗）
#     50100/AVG 10202（第二波，尾 60302 = mob 1506 战斗）。旧白名单里
#     没有 302 → 两段进行中场景从没播过，步5/6 只能靠玩家连点光点硬跳
#     （用户实报"第五步卡住了点了好几次才下一步"）。
#   656 月末の金曜日（2026-10-20，用户实报 2/7、5/7 剧情没播）：
#     步2 = 165629/AVG 12527（アガット登场）→ 尾 60653（mob 1683 战斗）；
#     步4 = 165637/AVG 12530（ダン・ラッセル来访）→ 尾 60654（mob 1684）。
#     这两段必须"进入该步"就播（点光点再播会让战前剧情顺序错乱）。
#   704 晩餐会の出来事（2026-10-20，用户"先把战斗后的剧情跳出来了再进入战斗"）：
#     步3 进行中场景 170431/AVG 10617（晩餐会对话→アイリ登场→"来るぞ"）→
#     尾 60702（mob 1548 战斗1）；胜利后 check 170408/AVG 10618（战后对话
#     →魔獣出现）→ 尾 60703（mob 1549 战斗2）→ 步4。
#     旧版没开 704 → 点光点直接播了 10618（战后剧情），战斗1 被跳过。
#     步4 的进行中场景 170439 与步3 完成场景同为 AVG 10618——由
#     _fire_pending_scene 的同 AVG 去重跳过（否则重开战斗2）。
#   758 公都警察の合同訓練（2026-10-20，用户"战斗后的剧情没播"）：
#     步2 进行中 175829/AVG 12631（合同訓練开始前的对话）；
#     步2 完成场景 175830/AVG 12632 尾 60756（mob 1713 模擬戦闘）；
#     步3 进行中 175835 与步2 完成场景同 AVG 12632（跳过）；
#     步3 check 175808/AVG 12634 = 战斗后的剧情（由
#     _play_next_check_scene 在 60756 胜利后自动播）。
PENDING_SCENE_QUESTS = {104, 302, 656, 704, 758}

# 只在"点光点"时推的进行中场景（不随 set_step 自动推）：
#   曾用于 203（③⁶⁶，2026-10-15 21:47 起）——**2026-10-16 深夜全部移除**：
#   用户 23:41 实机"第 1 步就卡住"（点光点 52302 → 服务器推 [1, 120302]
#   → 客户端无任何回包、AVG 不播）。对照 21:13（旧代码、无本机制）同一步
#   骤的实机日志全部走通：
#     [32,52302] → 推"第 1 步完成（窗口期）"(530) → 客户端自查**完成场景**
#     （CheckCompletedStep=120326：AVG 10027）→ 播完上报尾 120327 →
#     [256,120327] → 第 2 步。步 2/3 同理（120328/120329、120330/120331），
#     步 4/5 无完成场景行则"再点一次光点"由 advance_after 兜底推进。
#   → 结论：**"进行中场景"（Ctype2）不是"点光点"该推的东西**（它是"步入
#   进行中"时机）；而"点光点→完成步（窗口期）→客户端自查完成场景（Ctype3）
#   →上报尾触发器"才是原版实证路径。故 203 全部移除（本集合回到空）。
#   下面 453 是新的白名单（有 Ctype2+战斗尾、且必须点光点才播的场合）。
# ★ 2026-10-19（用户实报 453「アルモリカ村の魔獣退治」"到村落以后直接完成了"）：
#   453 步2 的剧情是**进行中场景** 50107（Ctype2 步2 → AVG 12342），AVG 尾
#   60451 = 魔獣战（mob_group 1607 / scene 121）。这场戏必须**只在点村落
#   光点时播**（step2 一进入就自动播会从城里凭空开战），所以放 ON_CLICK
#   而不是 PENDING_SCENE_QUESTS。旧通用路径 scene_trigger_for_step=0 →
#   advance_after 直接把第2步完成、再连第3步一起推完（实机 19:29:30
#   "第 2 步完成/第 3 步完成/推进到最后一步"），整段魔獣登场+战斗被跳过。
# 465 導力灯の交換作業 步1：点公都前通り光点 146502 → 进行中场景
# 50113/AVG 22387（发现坏灯→魔獣出现）→ 尾 60456 开战；胜利后补
# 146506/AVG 22388（战后）→ 步2 完成。旧逻辑点光点直接火了 146506，
# 把步1剧情和整场战斗都跳过了（2026-10-20 实报"第一步没有播剧情"）。
PENDING_SCENE_ON_CLICK = {453, 465}


def pending_scene_trigger(qid, n, on_click=False):
    """第 n 步进行中该播的场景触发器（仅限开白的任务；0=没有）。

    on_click=True = 来自"点光点"的路径：再放开 PENDING_SCENE_ON_CLICK
    （453 步2——魔獣登场场景只能点村落光点时播，不能随 set_step 自动推）。"""
    if int(qid) not in PENDING_SCENE_QUESTS and not (
            on_click and int(qid) in PENDING_SCENE_ON_CLICK):
        return 0
    return D.pending_scene_trigger(qid, n)


def _fire_pending_scene(conn, qid, n, on_click=False):
    """进入第 n 步（或点光点）时推"进行中场景"（配置了且没推过才推）。

    104 第 6 步：50079 = AVG 10011（茂みに隠れて不意打ち）→ 播完客户端上报
    内嵌触发器 60102 → 服务器开剧情战（mob_group 1501 / scene 221）→
    战斗结算后 after_story_battle 补推 110411（AVG 10012 + 全部步骤完成）。

    重来规则（推过的同一步再被调用时）：
      * check 触发器已推（该步真走完了）/ 战斗进行中 / 刚推过没几秒（防连点）
        → 忽略；
      * 其余（读档、重开客户端后重新点光点、中途断了想重打）→ 允许整段重来。
    """
    tid = pending_scene_trigger(qid, n, on_click)
    if not tid:
        return False
    # ★ 2026-10-20（704 步4）：进行中场景的 AVG 若正好等于**上一步完成场景**
    #   的同一 AVG（704: 170439/AVG10618 == 170432/AVG10618），说明它已经
    #   播过——再播会把 AVG 尾的剧情战斗重开一场。直接跳过。
    _avg = int((D.trigger(tid) or {}).get("_aAvgId") or 0)
    _prev_tid = D.scene_trigger_for_step(qid, n - 1)
    _prev_avg = int((D.trigger(_prev_tid) or {}).get("_aAvgId") or 0)
    if _avg and _avg == _prev_avg:
        _log("> [任务 %s] 第 %s 步进行中场景 AVG %s 与上一步完成场景相同"
             " → 跳过（已播）" % (qid, n, _avg))
        return False
    q = _qstate(conn).setdefault(str(qid), {"id": qid})
    if q.get("pending_scene_fired") == n:
        import time as _t
        fresh = (_t.time() - float(q.get("pending_scene_at") or 0)) < RETRY_GRACE
        # ★ 2026-10-26（用户：302 异常事故调查2 剧情战斗打了两遍）：
        #   本步的进行中场景已经开过剧情战 → 结算到 after_story_battle 之间
        #   再点光点不能重播（否则 AVG 尾的战斗触发器会再开一场）。
        #   story_battle_trigger = 战斗已开未收尾（胜利后保留到收尾链开始）；
        #   story_battle_clearing = 107 结算后到收尾链结束的窗口
        #   （battle.push_end_reward 设、_after_story_battle 清）。
        #   实机 20:39:27 结算 → 20:39:32 点 53205 → 50099 重播 →
        #   20:39:34 又发 60301，就是这条路径。
        if (q.get("check_fired") == n
                or conn.state.get("battle_mobs")
                or conn.state.get("story_battle_trigger")
                or conn.state.get("story_battle_clearing")
                or fresh):
            return False
    q["pending_scene_fired"] = n
    import time as _t
    q["pending_scene_at"] = _t.time()
    D.fire_trigger(conn, tid)
    # ★ ③⁷⁹n 补修2（2026-10-18 实机 302 步1）：进行中场景与"完成场景"是
    #   同一段 AVG 时（302 步1：130202/130226 都播 AVG 10048），场景链的
    #   尾触发器是 Ctype3（CheckCompletedStep 步 n）。客户端播到尾时自查
    #   completed_step，若服务器没先完成该步 → 不发尾触发器，整条链原地
    #   卡死（实机 01:21:57 / 01:22:13 / 01:22:35 三次
    #   "OnAvgPlayComplete: can not trigger id 130227"）。
    #   顺序必须是：先 fire 场景（Ctype2 需要 pending 态才能过自查）→
    #   再 complete_step 推 530（客户端在播 AVG 期间更新状态）→ 播完
    #   尾触发器 Ctype3 即可通过。完成场景与进行中场景同 AVG，无需再补播。
    _done_tid = D.scene_trigger_for_step(qid, n)
    if _done_tid and _done_tid != tid:
        _pavg = int((D.trigger(tid) or {}).get("_aAvgId") or 0)
        _davg = int((D.trigger(_done_tid) or {}).get("_aAvgId") or 0)
        if _pavg and _pavg == _davg:
            complete_step(conn, qid, n)
            # ★ 2026-10-26（用户重玩 302 后实报"第一步的剧情动画播了2遍"）：
            #   进行中场景（130202）与完成场景（130226）是同一段 AVG 10048，
            #   这里只播进行中这一遍。必须把完成场景触发器记进"已播名单"，
            #   否则 set_step(2) 里的 _fire_done_scene_without_plate(qid, 1)
            #   会把它当成没播过再补一遍 → 同段 AVG 播两遍（实机 21:13:58）。
            #   仅 302 步1 会走到（PENDING_SCENE_QUESTS 里其它任务没有
            #   进行中/完成同 AVG 的步）。
            try:
                _fired = conn.state.setdefault("fired_interact_triggers", [])
                if _done_tid not in _fired:
                    _fired.append(_done_tid)
            except Exception:
                pass
            _log("> [任务 %s] 进行中场景与完成场景同 AVG %s → 先推完成窗口"
                 "（尾触发器需要 completed_step=%s；完成场景记已播）"
                 % (qid, _pavg, n))
    _log("> [任务 %s] 第 %s 步进行中场景：推 trigger %s（AVG 链开始）"
         % (qid, n, tid))
    persist(conn)
    return True


# "进行中场景"重来的冷却（秒）：刚推过这么久内再点视为连点，不重推
RETRY_GRACE = 20.0


# 剧情战斗（非副本内）打完后要补推 check 触发器的映射：
#   战斗触发器 id → 任务 id（该任务当前 pending 步的 _stepTriggersOnCheck
#   在战斗结算后补推）
#   104 第 6 步伏击战 60102 → 110411（AVG 10012 + 全部步骤完成）
#   151 手配魔獣 60151 → 115107（AVG 12002 + 第 3 步"報告しよう！"，2026-10-11）
#   203 水路段两连战（2026-10-16）：
#     60201（AVG 20041 尾，mob 1502 / scene 203）→ 战后补 120310
#       = AVG 20042 + 推进第 6 步（下一场＝強化猟兵）；
#     60202（AVG 20042 尾，mob 1503 / scene 203）→ 战后补 120311
#       = AVG 20043 + 推进第 7 步（尾 120333 → AVG 20044 → 回城链）。
STORY_BATTLE_CHECK = {60102: 104, 60151: 151, 60201: 203, 60202: 203,
                      # 351 古戦場の調査協力 第2步：AVG 22205（50115）尾 →
                      # 60351（mob_group 1605 / scene 219）战斗；胜利后补推
                      # 135107（AVG 22206 战后收尾 + 全部步骤完成→公会報告）。
                      60351: 351,
                      # 302 異常事故の総合的調査(2) 步5/6 两连战（③⁷⁹l）：
                      #   60301（AVG 10201 尾，mob 1505/scene 215）→ 战后补
                      #     130210 = AVG 10202 + 步6（第二波）；
                      #   60302（AVG 10202 尾，mob 1506/scene 215）→ 战后补
                      #     130211 = AVG 10203 + 步7（AVG 尾 130235→29024
                      #     「これ以上調べる必要はなさそうだな」→59922 回城）。
                      60301: 302, 60302: 302,
                      # 307 導力停止の異常事故(2) 步9（2026-10-19）：
                      #   ジオフロントＣ区画故事点 53706（pending 9）→ 50102
                      #   = AVG 20137，尾 60303（mob_group 1517 / scene 215）。
                      #   胜利后通用路径补推当前步的 check 触发器 130714
                      #   （AVG 20138 + 第 10 步）。
                      60303: 307,
                      # 453 アルモリカ村の魔獣退治 步2（2026-10-19）：
                      #   点村落光点 → 进行中场景 50107（AVG 12342：魔獣登场）
                      #   → 尾 60451（mob_group 1607 / scene 121）开战；
                      #   胜利后通用路径补推当前步的 check 触发器 145307
                      #   （AVG 12343 战后 + 第 3 步；AVG 尾 145329→29024
                      #   「街に戻る」→59922 回城，再回公会报告）。
                      60451: 453,
                      # 455 行方不明の学芸員 步6（2026-10-19）：
                      #   太陽の砦 的进行中场景 50109（AVG 12317：ジミー発見）
                      #   尾 = 60452（mob_group 1609 / scene 219）剧情战；胜利后
                      #   通用路径补推当前步的 check 145511（AVG 12318 + 第 7 步
                      #   「魔獣を撃退して…報告しよう」；AVG 尾 145534→29024
                      #   回城）。
                      60452: 455,
                      # 465 導力灯の交換作業 步1（2026-10-20）：
                      #   光点 146502 → 50113/AVG 22387（坏灯→魔獣出现）→
                      #   尾 60456（mob_group 1610 / scene 221）开战；
                      #   胜利后补推 146506（AVG 22388 战后 + 步2/全完成）。
                      60456: 465,
                      # 656 月末の金曜日 步2/步4（2026-10-20）：
                      #   165629/AVG 12527 尾 = 60653（mob 1683 / scene 103）
                      #   → 胜利后补 check 165607（AVG 12528 战后）；
                      #   165637/AVG 12530 尾 = 60654（mob 1684 / scene 103）
                      #   → 胜利后补 check 165609（AVG 12531 战后）。
                      60653: 656, 60654: 656,
                      # 704 晩餐会の出来事 步3（2026-10-20）：
                      #   进行中场景 170431/AVG 10617 尾 = 60702（mob 1548
                      #   战斗1）；胜利后通用路径补 check 170408/AVG 10618
                      #   （战后对话 → 尾 60703 战斗2）。60703 不进表：
                      #   它是 between 态战斗，由 _advance_between_after_battle
                      #   自动推进步4（重播 10618 会二次开战）。
                      60702: 704,
                      # 758 公都警察の合同訓練 步2（2026-10-20 用户实报
                      # "警察合同训练战斗后还是卡住了"）：
                      #   步2 进行中 175829/AVG 12631 尾 = 60755（mob_group 1712
                      #   的模拟战1）；胜利后通用路径补 check 175807/AVG 12632
                      #   （与完成场景 175830 同段；尾 60756 = mob 1713 模拟战2）。
                      #   60756 不进表：它是 between 态战斗，由
                      #   _advance_between_after_battle 推进步3 →
                      #   _play_next_check_scene 播 175808/AVG 12634（战后剧情）。
                      60755: 758}


# 151《メゾン・イメルダ》の手配魔獣 —— "进本打魔獣"（2026-10-11 实装）：
#   原版在 step2 点公寓入口（街区事件 115103）后进战斗，但战斗触发器没落在
#   design 表里（客户端 AVG 内嵌数据驱动）——离线服在点事件时直接开一场
#   剧情战（复刻 104 伏击战的代码路径，见 battle.trigger_mob_spec 的输出结构）：
#     怪 = スペリオルヤ・カー（booktabs 42605 → _param=role 106024，hp150/lv3）
#     场景 = 221（104 伏击同款，资源已验证）
#   打完 → after_story_battle 走 STORY_BATTLE_CHECK 通用路径补推 115107。
Q151_BATTLE = 60151


def _q151_start_battle(conn):
    """151 第 2 步点公寓入口：开魔獣战。返回 True = 认领该事件。"""
    import battle as B
    _bm = conn.state.get("battle_mobs")
    if _bm:
        # ★ 2026-10-26 用户实报「手配魔獣无限战斗循环」：普通战斗结束后
        #   battle_mobs 会残留（旧 push_end_reward 不清），这里以前只看
        #   "有没有值" → 把上一场训练战/杂鱼战的 spec 当成 151 再推，
        #   结算时又被误判成训练战（不补 115107）→ 步 2 永远不过。
        #   只有 trigger_id 正是 60151 才重推；其他残留一律丢弃重开。
        if int((_bm or {}).get("trigger_id") or 0) == Q151_BATTLE:
            B.push_start_battle(conn)
            _log("> [任务 151] 重推 StartBattle（battle_mobs 已挂，客户端可能漏收）")
            return True
        conn.state.pop("battle_mobs", None)
        _log("> [任务 151] 丢弃上一场残留的 battle_mobs（trigger=%s）→ 重开 151 战"
             % (_bm.get("trigger_id") if isinstance(_bm, dict) else "?"))
    q = _qstate(conn).setdefault("151", {"id": 151})
    if q.get("check_fired") == 2:
        return True                       # 已打赢过（after_story_battle 记的）
    # ★ 2026-10-26 用户：151 的怪改为 100 HP（原设计约 1170，前期打太久）。
    #   客户端血条上限来自 RoleData.attribute（设计表 888×等级），spec.hps
    #   只在 hp_override 时进服务器账本；只改 hps 会出现"服务器 100 / 客户端
    #   1170"的错位。所以这里走 enemy_roles（resume=true + attribute[1/2]=100），
    #   并把 client_mob_ids 置空，避免 mob_ids 再克隆出第二只。
    import training_tuning as _TT
    _er = _TT._role_data(106024, "tmob-60151-1", {}, 100, 13, 41, 15.0)
    conn.state["battle_mobs"] = {
        "roles": [106024],                # スペリオルヤ・カー
        "uids": ["tmob-60151-1"],
        # ⚠️ group 必须是客户端 DesignMobGroupRow 里存在的行（否则
        # PlayerBattle.SetBattleRole 抛 DesignException "row ID not found"，
        # 战斗静默起不来——2026-10-11 实锤）。1501 = 104 伏击战用过的组
        # （oc003_01/deployment 2），我方 CP+25、敌 CP+50。
        "group": 1501,
        "lv": 3,
        "spds": [15.0],
        "hps": [100.0],
        "strs": [13.0],
        "atss": [40.0],
        "defs": [41.0],
        "adfs": [64.0],
        "atk": 9302,                      # 106024._commonAtk
        "atk_list": [9302],
        "cls": 0,
        "scene": 221,
        "deployment": 0,
        "trigger_id": Q151_BATTLE,
        "hp_override": True,
        "client_mob_ids": [],
        "total_mob_ids": [106024],
        "enemy_roles": [_er],
    }
    B.push_start_battle(conn)
    _log("> [任务 151] 公寓入口（115103）-> 开剧情战：スペリオルヤ・カー"
         "（role 106024 / scene 221 / trigger_id 60151）")
    persist(conn)
    return True


def _prologue_scene_watchdog(conn):
    """序章剧情兜底（+360s）：AVG 10002 没送来结束触发器时把玩家救回城。

    正常路径：AVG 播完 → 客户端发回 110128 → design.exec_trigger 完成 101 +
    推 SwitchCity。这里是"剧情卡死/回包丢失"的保险——那时玩家还在黑屏上
    （战斗子场景已关、没人拉回场景），先推 SwitchCity 回城；101 的完成可以
    由玩家点公会ミシェル（街区事件 5001 的兜底链）补齐。
    若剧情其实还在正常播放（超慢读者），提前露城也只是把黑幕换成街景，
    AVG 结束时 110128 仍会完成 101（重复回城无害）。"""
    try:
        if done(conn, Q101):
            return
        import time as _t
        if _t.time() - float(conn.state.get("scene_last_ts") or 0) < 120:
            return                          # 近期刚推过场景：不打扰
        import battle as _B
        _B._send_back_to_city(conn)
        _log("> [任务 101] 序章剧情看门狗：AVG 10002 未见收尾（+6 分钟），"
             "先送玩家回城（可点公会ミシェル兜底完成）")
    except Exception:
        pass


def _play_next_check_scene(conn, qid, n):
    """第 n 步结束后，如果第 n+1 步的 check 触发器是"纯场景 AVG"，直接完成
    n+1 并播它——这类战斗后的剧情（704/758 等 7xx 章）原本要玩家再点一次，
    表现为"战斗后的剧情没播，点了没反应"。

    适用前提（保守）：
      * n+1 <= stepCount；
      * check 触发器存在、无 _cQuestMob 讨伐条件、只有 AVG 没有任务动作；
      * 第 n+1 步若另有**不同 AVG** 的进行中场景 → 不抢（先让玩家看开场）；
      * 当前状态确实是"第 n 步刚完成、n+1 待开始"。
    """
    nxt = int(n) + 1
    row = D.quest(qid) or {}
    sc = int(row.get("_stepCount") or 1)
    if nxt > sc:
        return False
    chk = _step_check_trigger(qid, nxt)
    if not chk or _mob_check_conditions(chk):
        return False
    t = D.trigger(chk) or {}
    if not (t.get("_aAvgEnabled") and not t.get("_aQuestEnabled")):
        return False
    pst = D.pending_scene_trigger(qid, nxt)
    if pst:
        pa = int((D.trigger(pst) or {}).get("_aAvgId") or 0)
        pv = int((D.trigger(D.scene_trigger_for_step(qid, n)) or {})
                 .get("_aAvgId") or 0)
        if pa and pa != pv:
            return False
    q = _qstate(conn).get(str(qid)) or {}
    if int(q.get("completed_step") or 0) != int(n):
        return False
    if int(q.get("pending_step") or 0) not in (0, nxt):
        return False
    complete_step(conn, qid, nxt)
    # ★ 2026-10-20 晚（823 アイリ再び："重复播放之后就卡住了"）：
    #   这里播的 check 场景（182307/AVG 107105）与"第 nxt 步完成场景"
    #   （182330/AVG 107105）是同一段 AVG、只是 tid 不同。旧版只把 chk
    #   记进 fired；AVG 的尾 182331 推进到步 3 后，
    #   _fire_done_scene_without_plate(823,2) 按 tid 查不到 182330 →
    #   又补播一遍 107105；第二遍尾触发器被客户端判重复（实机
    #   21:16:06 "Duplicate invoke avg complete event"）→ 任务停在步3。
    #   记 check_fired = nxt：_fire_done_scene_without_plate 头部的护栏
    #   （check_fired == done_n）会跳过兄弟完成场景（与 656 修法同源）。
    q["check_fired"] = nxt
    fired = conn.state.setdefault("fired_interact_triggers", [])
    if chk not in fired:
        fired.append(chk)
    D.fire_trigger(conn, chk)
    persist(conn)
    _log("> [任务 %s] 第 %s 步后补播下一步 check 场景 %s（AVG %s；"
         "check_fired=%s 防兄弟完成场景重复）"
         % (qid, nxt, chk, t.get("_aAvgId"), nxt))
    return True


def _advance_between_after_battle(conn, battle_tid):
    """战斗是某步"完成场景"AVG 的尾巴（between 态）→ 胜利后自动推进下一步。

    2026-10-20（704 晩餐会の出来事，用户"战斗过后的那一步点了又没反应"）：
      步3 完成场景 170432/AVG 10618 的尾 = 60703（mob 1549 战斗）。点光点时
      已经 complete_step(3) → 战斗胜利后任务停在 between（completed=3,
      pending=0）。旧逻辑要玩家再点一次光点才走 between 分支 advance_after；
      这一下没有任何演出，表现就是"点了没反应"。
    这里在战后自动推进**下一步**（只 exec 推进触发器，不重播 AVG——10618
    的尾又是 60703，重播会再开一场）。
    """
    graph = _avg_graph()
    for qk, q in list(_qstate(conn).items()):
        try:
            qid = int(qk)
        except Exception:
            continue
        if int(q.get("status") or 0) != 3:
            continue
        if int(q.get("pending_step") or 0) != 0:
            continue
        n = int(q.get("completed_step") or 0)
        if n <= 0:
            continue
        stid = D.scene_trigger_for_step(qid, n)
        st = D.trigger(stid) or {}
        avg = int(st.get("_aAvgId") or 0)
        if not avg:
            continue
        if int((graph.get(avg) or {}).get("tail") or 0) != int(battle_tid or 0):
            continue
        _log("> [任务 %s] 战斗 %s = 第 %s 步完成场景 AVG %s 的尾巴 → "
             "战后自动推进下一步" % (qid, battle_tid, n, avg))
        advance_after(conn, qid, n)
        # 下一步若正好有"战斗后剧情"（check 触发器=纯 AVG），一并播放，
        # 不再让玩家空点一次（704/758 等 7xx 章）。
        _play_next_check_scene(conn, qid, n)
        return [(qid, D.advance_trigger_id(qid, n))]
    return []


def after_story_battle(conn, battle_tid=0):
    """剧情战斗结算后补链：把当前 pending 步的 check 触发器补推给客户端。

    序章 60004：新手战斗（森林の魔獣）打完 → 101 推到"第 1 步完成"窄窗口 +
    播长剧情 AVG 10002（trigger 110127：森林善后「我要挺过这个难关……」→
    回城 → 公会 → クロエ → ミシェル「試験場に移動するわよ」）；AVG 结尾
    客户端发回 110128 → 101 完成 + クロエ入队（reward 1000101）。

    104 第 6 步：110411 = AVG 10012（战后收尾）+ 推进到第 7 步（=全部步骤
    完成，公会里出「報告」按钮）。原版靠战斗结算的隐藏检查触发，离线服务器
    在战斗奖励界面收尾（battle.push_end_reward）后主动补。每步只推一次。

    102 第 5 窗口：60101（猟兵战，mob_group 104）打完 → 110231
    （= AVG 10126 战后收尾 + 窗口 6）。"""
    # 战斗收尾链开始 → 解除"该剧情战已开"占位（点光点重入守卫，见
    # on_district_marker 的 _marker_avg）。战败路径不经过这里，由
    # battle.push_end_reward 的 battle_lost 分支清。
    conn.state.pop("story_battle_trigger", None)
    if int(battle_tid or 0) == 60004:
        # 数据考证（2026-10-10 反查）：
        #   110127 = {_aAvgId:10002, 条件=101 Pending + 第 1 步已完成
        #   (Ctype3/step1) + 体力≥3, _clientTriggerable}；
        #   AVG 10002（119 帧）结尾发回 110128（atype1 完成 + reward）。
        # 关键：客户端的 CheckCompletedStep 是**精确相等**——必须先把 101 推成
        # "无 pending + completed_step==1"的窄窗口，AVG 结尾的 110128 客户端
        # 自查（Ctype3/step1）才能通过、才会有回包。intro_fired 记账防重复
        # （q101 在 SAVE_KEYS 里，跨重启不重播）。
        if done(conn, Q101):
            return []
        st = conn.state.setdefault("q101", {})
        if st.get("intro_fired"):
            return []
        st["intro_fired"] = True
        if not started(conn, Q101):
            start(conn, Q101)                 # 513（兜底；正常流程回城时已接）
        if completed_of(conn, Q101) < 1:
            complete_step(conn, Q101, 1)      # 530：第 1 步完成（窄窗口）
        _log("> [任务 101] 新手战斗结束 -> 播序章剧情 AVG 10002（trigger 110127）")
        D.fire_scene(conn, 110127)
        import threading
        _wd = threading.Timer(360.0, _prologue_scene_watchdog, args=(conn,))
        _wd.daemon = True   # 长定时器：别拖住进程退出（离线自测全靠它）
        _wd.start()
        return [(Q101, 110127)]
    if int(battle_tid or 0) == 60101:
        if started(conn, Q102) and completed_of(conn, Q102) == WIN_BOSS:
            conn.state.setdefault("q102", {})["boss"] = True
            _log("> [任务 102] 猟兵战胜利 -> 推 110231（窗口 6）")
            D.fire_scene(conn, 110231)
            return [(Q102, 110231)]
        return []
    if int(battle_tid or 0) == 60251:
        # 251「キルシェ通り・街道灯の交換」灯下魔獣战（mob 1603/scene 171）。
        # 2026-10-13 晚全量拆解（AVG triggerID 扫描 + 文本对照，用户报"战斗
        # 胜利出来后又循环了一遍"）：
        #   * AVG 22129/22130 是同文双版本，终点都是 60251 —— **全任务唯一一战**；
        #   * 战后 AVG 22131（"敵襲、撃退成功です…修理を続ける、警戒を頼んだぞ"）
        #     是第 4 步的 check 场景（125109 = AVG 22131 + 推进步 5）；
        #   * 推进链 = 125134（步 3→4）→ 125109（场景 + 步 4→5）——原版由
        #     服务器在战斗结算时补，离线 mock 在这里补（旧行为：不补 → 玩家
        #     重点灯点被当成"第 4 步场景"又打一场，循环的根因）。
        # 幂等：只在"点灯试的窄窗口"（completed==3 且无 pending）时补。
        if started(conn, 251) and not done(conn, 251) \
                and completed_of(conn, 251) == 3 and not pending_of(conn, 251):
            D.fire_trigger(conn, 125134)          # 步 3→4
            import threading

            def _fire_125109():
                try:
                    # 晚七修护栏：2s 窗口里玩家可能已抢先点灯（pending-4 治愈
                    # 会即时补 125109），甚至已推进过步——定时器迟到时若照放，
                    # set_step(5) 会把进度倒回（实机 17:14:04 回退事故：玩家
                    # 被迫回街道重点两次灯）。只在"仍停在步 4 窗口"时才放。
                    if not done(conn, 251) and pending_of(conn, 251) == 4:
                        D.fire_scene(conn, 125109)    # AVG 22131 + 步 4→5
                except Exception:
                    pass
            threading.Timer(2.0, _fire_125109).start()
            _log("> [任务 251] 灯下魔獣战胜利 -> 125134（第 4 步）"
                 "；2s 后 125109（撃退成功场景 + 第 5 步）")
            persist(conn)
            return [(251, 125134), (251, 125109)]
        return []
    # ★ 2026-10-18（用户："温泉魔兽 退治/退治2 没有跳战斗就完成了"）：
    #   354/356 的战后收尾不在 _stepTriggersOnCheck 里（354 步2 的 check
    #   135407 是空触发器；356 步1 的 135606 虽是战后 AVG，但通用路径会
    #   在**点光点**时就把步完成掉）。这里按战斗触发器显式补播战后 AVG：
    #     354: 60352（mob 1606/scene 221）→ 135432（AVG 22211 战后）→
    #          AVG 尾 135433 推最后一步（待公会报告）。
    #     356: 60353（mob 1624/scene 221）→ 135628（AVG 12223 战后）→
    #          AVG 尾 135629 推最后一步。
    #   25227 完成档用ティオ版 135431（AVG 22212）。
    if int(battle_tid or 0) == 60352:
        q = _qstate(conn).get("354") or {}
        if int(q.get("status") or 0) != 3 or int(q.get("pending_step") or 0) != 2:
            return []
        tid = 135431 if done(conn, 25227) else 135432
        import time as _tg
        conn.state.setdefault("post_battle_guard", {})["354"] = {
            "tid": 60352, "ts": _tg.time()}
        D.fire_scene(conn, tid, force=True)
        _log("> [任务 354] 温泉魔獣战胜利 -> 播战后 AVG（trigger %s）；"
             "尾 135433 推最后一步（待公会报告）" % tid)
        persist(conn)
        return [(354, tid)]
    if int(battle_tid or 0) == 60353:
        q = _qstate(conn).get("356") or {}
        if int(q.get("status") or 0) != 3 or int(q.get("pending_step") or 0) != 1:
            return []
        # ★ 2026-10-18 16:10（用户："打完魔兽播完剧情以后任务完不成"）：
        #   135628（AVG 12223）与尾 135629 都带 **Ctype3 步1** 条件
        #   （无 pending + completed_step==1）。战斗胜利时任务还是 pending1，
        #   客户端播完 AVG 自查 135629 不过 → 不上报（日志 16:08:04 之后
        #   没有任何 135629），任务卡在第 1 步。先推完成窗口再播 AVG。
        #   ⚠️ complete_step 会清 post_battle_guard，所以守卫要在它之后设。
        complete_step(conn, 356, 1)
        import time as _tg
        conn.state.setdefault("post_battle_guard", {})["356"] = {
            "tid": 60353, "ts": _tg.time()}
        D.fire_scene(conn, 135628, force=True)
        _log("> [任务 356] 温泉魔獣战胜利 -> 推完成窗口(步1) + 播战后 AVG 12223"
             "（trigger 135628）；尾 135629 推最后一步（待公会报告）")
        persist(conn)
        return [(356, 135628)]
    # 战斗是"步骤完成场景 AVG 的尾巴"（between 态）→ 战后自动推进下一步。
    # 见 _advance_between_after_battle 的头注释（704 晩餐会）。
    _auto = _advance_between_after_battle(conn, battle_tid)
    if _auto:
        return _auto
    qid = STORY_BATTLE_CHECK.get(int(battle_tid or 0))
    if not qid:
        return []
    q = _qstate(conn).get(str(qid))
    if not q or int(q.get("status") or 0) != 3:
        return []
    n = int(q.get("pending_step") or 0)
    if not n:
        return []
    row = D.quest(qid) or {}
    arr = row.get("_stepTriggersOnCheck") or []
    tid = int(arr[n - 1]) if 1 <= n <= len(arr) and arr[n - 1] else 0
    if not tid:
        return []
    if q.get("check_fired") == n:
        return []
    q["check_fired"] = n                 # 写进持久化 q-state，重登不重推
    # ★ ③⁷⁹l（302 步5→6）：check 触发器 130210 自带的 AVG 10202 正好等于
    #   "第 6 步进行中场景" 50100 的 AVG。exec_trigger 会先 set_step(6) →
    #   _fire_pending_scene(6) 推 50100，紧接着 ACK 又让客户端播 130210 的
    #   AVG 10202 —— 同一段剧情两遍。先记账（pending_scene_fired/fresh），
    #   让 set_step 跳过；场景由 130210 这条链播。
    try:
        _tr = D.trigger(tid) or {}
        _nxt = int(_tr.get("_aQuestStep") or 0)
        _pst = D.pending_scene_trigger(qid, _nxt) if _nxt else 0
        if (_tr.get("_aAvgEnabled") and _pst
                and int((D.trigger(_pst) or {}).get("_aAvgId") or 0)
                == int(_tr.get("_aAvgId") or 0)):
            import time as _t
            q["pending_scene_fired"] = _nxt
            q["pending_scene_at"] = _t.time()
    except Exception:
        pass
    # ★ 2026-10-20（656 步2/步4 实机：AVG 12528 播完 "can not trigger 165631"）：
    #   有的 check 触发器本身只是场景（无 _aQuestEnabled），步骤推进靠 AVG 的
    #   尾触发器（165631 = Ctype3 步2）。客户端播尾触发器时要求"无 pending 且
    #   completed_step==n"，所以必须先推 530 完成窗口再放 AVG（与 356 步1 同）。
    _tr2 = D.trigger(tid) or {}
    if (_tr2.get("_aAvgEnabled") and not _tr2.get("_aQuestEnabled")
            and int(q.get("completed_step") or 0) < n):
        complete_step(conn, qid, n)
    D.fire_trigger(conn, tid)
    _log("> [任务 %s] 剧情战斗收尾补推 check 触发器 %s（第 %s 步）"
         % (qid, tid, n))
    persist(conn)
    return [(qid, tid)]


# ---------------------------------------------------------------------------
# quest 101：进城自动接；到公会找ミシェル完成
# ---------------------------------------------------------------------------

def ensure_q101_started(conn):
    """进城（exploration sync）时调：quest 101 无条件可接，自动接上。"""
    if done(conn, Q101) or started(conn, Q101):
        return
    start(conn, Q101)


def on_guild_michelle(conn):
    """街区事件 5001：ミシェル（quest 101 的公会 NPC）。

    走终版链：110126 接取（status 2→3）+ 110128 完成（status 3 step1→4，
    连带 reward 1000101 → クロエ 302 入队）。
    **同时推 trigger 5001 让客户端把 AVG 29012（ミシェル 台词）演出来** ——
    原版剧情在点 NPC 时播出；2026-10-10 用户实测"进城镇点感叹号没剧情"
    就是缺这一推。（trigger 表 5001 = {_aAvgEnabled:1,_aAvgId:29012}；
    AVG 29012 数据里 triggerID=0 = 纯演出，状态变更仍由服务器这边做。）
    """
    if done(conn, Q101):
        return False
    D.fire_trigger(conn, 5001)           # AVG 29012 演出
    if not started(conn, Q101):
        D.exec_trigger(conn, 110126)     # atype 2：接取 101
    if started(conn, Q101) and not done(conn, Q101):
        D.fire_trigger(conn, 110128)     # atype 1：完成 + reward 1000101
    return True


# ---------------------------------------------------------------------------
# quest 102：考试
# ---------------------------------------------------------------------------

def ensure_started(conn):
    """接 quest 102（街区事件 5003 或 5004 的"还没接"分支）。"""
    return start(conn, Q102)


# ---------------------------------------------------------------------------
# 第 1 步的考试魔獣（动态刷怪）
# ---------------------------------------------------------------------------

def is_quest_mob(uid):
    """这个 uid 是不是考试里动态刷的怪（緑ヒツジン 或 猟兵 boss）。"""
    try:
        u = int(uid)
    except (TypeError, ValueError):
        return False
    if u == BOSS_UID:
        return True
    return QUEST_MOB_UID_BASE <= u < QUEST_MOB_UID_BASE + EXAM_MOB_POOL


def nm006_spec(uid):
    """动态怪的战斗定义（battle.run_auto_battle 的 mobs 参数）。"""
    if int(uid) == BOSS_UID:
        return {"roles": list(BOSS_ROLES), "uids": [str(uid)], "group": BOSS_GROUP,
                "lv": 1, "spds": list(BOSS_SPD), "hps": list(BOSS_HP),
                "atk": BOSS_ATK, "cls": 2}
    return {"roles": [NM006_ROLE], "uids": [str(uid)], "group": EXAM_MOB_GROUP,
            "lv": 1, "spds": [NM006_SPD], "hps": [NM006_HP],
            "atk": NM006_ATK, "cls": 0}


def exam_dynamic_mobs(conn, floor_name):
    """进楼层时给 SectionFloorInfo 的 "6"（动态物件）。

    2026-10-10 深夜定稿：**考试已无动态物件**。
      * 第 1~4 窗口的怪/剧情 = 各层静态怪 + 窗口场景（板/蓝光点）；
      * 第 5 窗口的猟兵 = 剧情战斗 60101（mob_group 104 / scene 215），
        由 50027（AVG 10125，最后一层开门/关底球触发）的结尾拉起——
        不再在地图上刷 BOSS_UID（旧方案连动态锚点都摆不下，实机也卡死过）。
    保留函数签名（dungeon.floor_payload 的 "6" 字段继续使用 = 空表）。"""
    return []


def push_step_data(conn, qid, data):
    """UpdateStep(529)：更新 PendingStepData（任务追踪面板的进度数字）。

    客户端 HandleUpdateStepCmd：intargs[0]=任务 id，strargs[0]=JSON，
    反序列化成 QuestPendingStepData（killed_mobs / won_battles），
    然后 RaiseQuestStepUpdatedEvent —— 条件触发器（110206 的 _cQuestMob）
    就是挂在这个事件上重新判定的。
    """
    import json
    conn.push(R.C_QUEST, uint32=[[529], [qid]],
              strings=[[json.dumps(data, separators=(",", ":"))]])


def _heal_q102_first_kill(conn):
    """补记第 1 场考试魔獣的 killed_mobs（2026-10-26 回归修复）。

    旧版 push_end_reward 先 `pop("battle_mobs")` 再调 `_remove_dungeon_mob`，
    notify 里 `on_kill` 拿到 group=None → `int(None)` 抛异常被静默吞掉，
    第 1 场只走通用 `on_enemy_killed` 记 killed_mobs=1（110206 要求 2×100101）
    → 第 1 步永远不完成，后续蓝光点/第二层剧情全部不播。
    已经打过至少 1 只考试魔獣（killed_mobs[100101] >= 1）的存档：进副本/
    楼层就绪时按设计补推 2，并补 fire 110206。只在窗口 1 生效，幂等。
    """
    try:
        if not started(conn, Q102):
            return False
        q = _qstate(conn).get(str(Q102)) or {}
        if int(q.get("status") or 0) != 3:
            return False
        if int(q.get("pending_step") or 0) != WIN_INTRO:
            return False
        st = conn.state.setdefault("q102", {})
        if st.get("first_kill_healed"):
            return False
        km = ((q.get("pending_step_data") or {}).get("killed_mobs") or {})
        if int(km.get(str(EXAM_MOB_GROUP)) or 0) < 1:
            return False
        st["first_kill_healed"] = True
        data = {"killed_mobs": {str(EXAM_MOB_GROUP): 2}}
        q.setdefault("pending_step_data", {}).update(data)
        push_step_data(conn, Q102, data)
        persist(conn)
        _log("> [任务 102] 补记第 1 场考试魔獣 killed_mobs 2（旧 bug 只记 1）")
        threading.Timer(2.0, _fallback_step1, args=(conn,)).start()
        return True
    except Exception:
        return False


def _fallback_step1(conn):
    """兜底：客户端没自己触发 110206 的话，服务器 2 秒后直接 fire。

    只在第 1 步窗口（pending=1 且 completed<2）时有效 —— 防止客户端自查
    与服务器兜底同时到达把 AVG 20142 播两遍。"""
    try:
        if (started(conn, Q102) and pending_of(conn, Q102) == 1
                and completed_of(conn, Q102) < WIN_ARTS):
            # fire_scene：带场景闸门（若玩家刚触发了其它场景板，延迟到画面
            # 安静再播 AVG 20142，防止两段叠播卡死输入——实机定位过）
            D.fire_scene(conn, 110206)
            _log("> [任务 102] 第 1 场后客户端未自行触发，服务器兜底 fire 110206")
    except Exception:
        pass


def recover_exam_intro(conn):
    """考点开场 AVG 尾触发器丢失时，在玩家下一次打开迷宫/探索界面时恢复。

    2026-10-31 线上实报：点 5003 后服务器推了 110226，但客户端始终没回
    110227，玩家卡在"米歇尔开始考试的提示有了，准备面板不弹"。恢复路径：
      * 再点一次 5003（quests.on_district_event）→ 直接接 102 + 面板；
      * 玩家不点光点、而是去开探索/迷宫界面（S_DUNGEON GetList 等）→
        本函数在 h_dungeon 入口调用，同样接 102 + 面板。
    AVG 面板会挡住城镇输入；能发出迷宫请求 = 玩家已经不在 AVG 里，
    所以这里不会打断正在看的剧情。30 秒内不动（防刚点完就被误判）。
    """
    try:
        import time as _t
        if not done(conn, Q101) or started(conn, Q102) or done(conn, Q102):
            return False
        # 只在城镇空档恢复：副本/战斗中不推准备面板（避免把正在打本的人
        # 弹去考试）。h_dungeon 的请求在副本里也会走到这里，必须挡住。
        if conn.state.get("in_battle") or conn.state.get("dungeon_instance") is not None:
            return False
        intro = conn.state.get("exam_intro") or {}
        fired = float(intro.get("fired_ts") or 0)
        if not fired or (_t.time() - fired) < EXAM_INTRO_RETRY_SECONDS:
            return False
        conn.state.pop("exam_intro", None)
        D.exec_trigger(conn, 110227)
        _log("> [任务 102] 开场 AVG 未回报尾触发器 → 探索/迷宫界面请求时"
             "自动接取 102 + 推送准备面板")
        return True
    except Exception:
        return False


def fire_exam_prepare(conn):
    """推 1001：客户端弹「出击准备」面板（[12,51]），确认后自己 EnterGame。"""
    D.fire_trigger(conn, EXAM_PREPARE_TRIGGER)
    _log("> [任务 102] 推 trigger %d → panel_dungeon_prepare [%d,%d]"
         % (EXAM_PREPARE_TRIGGER, EXAM_INSTANCE, EXAM_SECTION))


def enter_exam(conn):
    """兜底：直接推 50012（客户端自己 EnterGame(11,51)），不走准备面板。"""
    push_trigger(conn, EXAM_ENTER_TRIGGER)
    _log("> [任务 102] 推 trigger %d → EnterGame(11,51)（兜底路径）"
         % EXAM_ENTER_TRIGGER)


def on_dungeon_enter(conn):
    """客户端进副本（GameStart）。quest 102 在身且还没开始阶段时保持第 1 步。

    注意（2026-10-10 窗口模型）：第 1 步是 **pending=1**（不是 completed）——
    遭遇对话板 104000219（50015 条件 CheckPendingStep(1)）靠它才能踩。"""
    if not started(conn, Q102):
        return
    _heal_q102_first_kill(conn)
    conn.state.setdefault("q102", {})["boss"] = False
    q = _qstate(conn).setdefault(str(Q102), {"id": Q102})
    if (int(q.get("completed_step") or 0) < WIN_INTRO
            and not int(q.get("pending_step") or 0)):
        q["pending_step"] = 1
        q["pending_step_data"] = {}
    st = conn.state.setdefault("q102", {})
    if int(q.get("completed_step") or 0) < 1:
        st["step"] = 1


def on_floor_ready_102(conn):
    """楼层就绪（客户端 ReplyGameStart cmd18）时补推 quest 102 的窗口内容。

    单层 mock 上没有承载板的内容在这里补（对应原版深层楼层的板）：
      * 窗口 4（救出）：进入深处（第 3 层起 = 索引 2）时补播 AVG 10124（50026）
        + 推 110230 -> 窗口 5（"踩绿板救出"的等价物）。
    ⚠️ 窗口 5（猟兵 10125）**不在这里自动播**（2026-10-10 深夜实机：进层就自动
    弹剧情+开战把玩家卡死在战斗开场——用户对照视频指出正确触发点是"开门后
    踩到指定格子"）。现在改为：**考试会场－2（20051）** 摸封门 105000225 /
    指定格子 104000108（20053 封门兜底）时触发，见 fire_boss_scene /
    dungeon.maybe_fire_boss_point。
    已经播过的（含玩家从蓝光点播的）由 fired_interact_triggers 去重。"""
    if not started(conn, Q102):
        return
    _heal_q102_first_kill(conn)
    idx = int(conn.state.get("dungeon_floor_idx") or 0)
    comp = completed_of(conn, Q102)
    # ★ 2026-10-26：窗口 2（アーツ教学）进本时补播 50017/AVG 20004。
    # 玩家在窗口 2 离开副本再进来时，原版会重新走到アーツ教学板；我们的
    # 单层 mock 没有承载板，若不补播，玩家看不到"普通攻击无效、请用アーツ"
    # 的提示，只会觉得普攻/战技坏了（实机 01:13 就是这样）。
    if (comp == WIN_ARTS
            and int(conn.state.get("dungeon_instance") or 0) in (11, 12)):
        _fire_scene_if_unplayed(conn, 50017, "（进本补播アーツ教学）")
    if comp == WIN_RESCUE and idx >= 2:
        _fire_scene_if_unplayed(conn, 50026, "（救出 10124）")
        D.fire_trigger(conn, 110230)          # 窗口 4 -> 5
        _log("> [任务 102] 救出エオリィ和リンカ！（下一目标：打倒猟兵）")


Q857 = 857
Q857_INSTANCE = 22                 # dgn_instance_info 22 = 公都地下水道


def _q857_unmark(conn, *tids):
    """把 857 故事层的触发器从"已播"账本里移除（重进副本要能重播）。

    ★ 2026-10-20 20:42 实机：用户重置 857 重玩，进入地下水道后只播了
    12724、12725 被跳过。根因：`_q857_fire` 用 `fired_interact_triggers`
    去重，而 185732（12725 的触发器）**没有 _cQuestId**，reset_quest 的
    关联表收不到它 → 上一轮留下的 185732 在重玩时命中"已播"→ 静默跳过。
    进入故事层（on_floor_ready_857）时按需要清掉这两条。"""
    fired = conn.state.get("fired_interact_triggers")
    if not isinstance(fired, list):
        return
    drop = set()
    for t in tids:
        try:
            drop.add(int(t))
        except (TypeError, ValueError):
            pass
    kept = []
    for x in fired:
        try:
            if int(x) in drop:
                continue
        except (TypeError, ValueError):
            pass
        kept.append(x)
    conn.state["fired_interact_triggers"] = kept


def _q857_fire(conn, tid):
    """在公都地下水道内推 857 的剧情触发器（AVG 12724/12725）。"""
    try:
        if int(conn.state.get("dungeon_instance") or 0) != Q857_INSTANCE:
            return False
        q = _qstate(conn).get(str(Q857)) or {}
        if int(q.get("status") or 0) != 3:
            return False
        fired = conn.state.setdefault("fired_interact_triggers", [])
        if int(tid) in fired:
            return False
        fired.append(int(tid))
        D.fire_scene(conn, tid, force=True)
        _log("> [任务 857] 地下水道剧情：推 trigger %s（AVG %s）"
             % (tid, (D.trigger(tid) or {}).get("_aAvgId")))
        persist(conn)
        return True
    except Exception:
        return False


def _q857_later(conn, tid, delay):
    import threading
    t = threading.Timer(delay, lambda: _q857_fire(conn, tid))
    t.daemon = True
    t.start()


# ⚠️ 2026-10-20 20:07 用户实机撤销：**不要自动弹 1531**
#   （panel_dungeon_prepare [22,1010]）。登录后自动推送时面板与城镇 UI
#   半叠在一起（截图：出击队伍面板只画了一半、右侧城镇按钮仍在），用户
#   明确指示"不用弹"。入口保留两条**玩家主动**路径：
#     * 公都探索地列表里的剧情 section 1010「公都地下水道」；
#     * 任务面板点 857（ex_quest_guide 85703 的 _action=1531，
#       客户端主动 SendTriggerCmd → ACK 后面板打开）。
#   服务器不再有任何自动推送准备面板的路径（_q857_open_prepare 已删）。


def on_floor_ready_857(conn, tries=0):
    """857「公都地下水道のネズミ退治」：进入地下水道（instance 22）时按
    pending 步驱动故事层 65068_00000 的剧情链。

    数据（quest_floor_map.json 65068_00000 → quests:[857]）：
      * 步3 完成场景 185730 / AVG 12724 → 尾 185731 → 步4
      * 步4 场景 185732 / AVG 12725 → 尾 185733 → 全部步骤完成（公会报告）
    离线服没有故事层入口，进探索地 10514（公都地下水道）时由服务器补推。
    """
    q = _qstate(conn).get(str(Q857)) or {}
    if int(q.get("status") or 0) != 3:
        return False
    if int(conn.state.get("dungeon_instance") or 0) != Q857_INSTANCE:
        return False
    if conn.state.get("in_battle"):
        if tries < 40:
            import threading as _th

            def _retry():
                on_floor_ready_857(conn, tries + 1)
            t = _th.Timer(3.0, _retry)
            t.daemon = True
            t.start()
        return False
    pend = int(q.get("pending_step") or 0)
    comp = int(q.get("completed_step") or 0)
    st = conn.state.setdefault("q857_story", {})
    if (pend == 3 or (pend == 0 and comp == 3)) and not st.get("s3"):
        st["s3"] = True
        _q857_unmark(conn, 185730, 185732)  # 重玩时清掉上一轮的"已播"
        if pend == 3:
            complete_step(conn, Q857, 3)   # 185730 的 Ctype3 条件需要
        _q857_later(conn, 185730, 2.0)     # AVG 12724 → 尾 185731 → 步4
        _log("> [任务 857] 进入公都地下水道：地下剧情链开始（12724）")
        persist(conn)
        return True
    if pend == 4 and not st.get("s4"):
        st["s4"] = True
        _q857_unmark(conn, 185732)
        # 185733 的 Ctype3 自查需要 completed=4（见 set_step 的 857 注释）。
        complete_step(conn, Q857, 4)
        _q857_later(conn, 185732, 2.0)     # AVG 12725 → 尾 185733 → 全完成
        _log("> [任务 857] 地下水道 步4：推 185732（12725，先推完成窗口）")
        persist(conn)
        return True
    # ★ 2026-10-20 20:42 实机补播：completed=4/pending=0（between 步4）但
    #   12725 从没播过（上一轮 fired 残留导致跳过）。重进副本时补这一段；
    #   播完尾 185733 自查通过（completed=4、无 pending）→ 全部步骤完成。
    if pend == 0 and comp == 4 and not st.get("s4"):
        st["s4"] = True
        _q857_unmark(conn, 185732)
        _q857_later(conn, 185732, 2.0)     # AVG 12725 → 尾 185733 → 全完成
        _log("> [任务 857] 地下水道 between-4：补播 185732（12725）")
        persist(conn)
        return True
    return False


def fire_boss_scene(conn):
    """窗口 5 的猟兵终局场景（50027/AVG 10125）。

    触发点（2026-10-10 深夜对照视频+楼层原始数据定稿）：**考试会场－2 =
    20051_00000** 上"开门后踩到指定格子"——dungeon 的 maybe_fire_boss_point
    接 kind5 封门 105000225 / kind4 压力板 104000108（20053 封门 105000156
    留作兜底）。已播/条件不满足返回 False（fired_interact_triggers 去重）。

    完整链（全部来自终版数据，一一对应）：
      50027（AVG 10125，42 帧：リンカ「はなせっ…この無礼者！」→ 猟兵 →
             セピス奇襲 → 開戦）→ 结尾客户端发 60101 → 剧情战（mob_group
             104 / scene 215 = 猟兵二人组）→ 胜利后 after_story_battle(60101)
             推 110231（= AVG 10126 + 窗口 6；10126 是考官揭晓/评分场景，
             结尾客户端发 110232）→ 110232 挂 AVG 29024（侧边小窗对话，
             template=1「これ以上調べる必要はなさそうだな」「街に戻る」）→
             结尾客户端发 59922（_aDgnEndType=4）→ ACK 后**客户端自己退副本
             回城**（DgnEnd 是客户端动作，见 DungeonGlobalComponent）。"""
    if not started(conn, Q102):
        return False
    if completed_of(conn, Q102) != WIN_BOSS:
        return False
    return _fire_scene_if_unplayed(conn, 50027, "（猟兵 10125）")


# ---------------------------------------------------------------------------
# quest 455 行方不明の学芸員：太陽の砦（instance 19）内的剧情链
# ---------------------------------------------------------------------------
# 数据考证（quest_floor_map.json + 终版 trigger/AVG 表，2026-10-19）：
#   故事楼层 65015/65016（fort_9xx 房间）属于 quest 455：
#       65015：压力板 50063 / 50064（Ctype3 步3 完成场景，AVG 22312 / 12314）
#       65016：压力板 50065（Ctype3 步4 完成场景，AVG 12315）
#   其余场景没有板承载，由原服务器直接推：
#       50067（Ctype3 步5，AVG 22316「赤い湖」）
#       50109（Ctype2 步6 进行中，AVG 12317「ジミー発見」→ 尾 60452 剧情战）
#   推进触发器（atype3）：145529 步3→4 / 145530 步4→5 / 145531 步5→6；
#   战后 STORY_BATTLE_CHECK[60452] → 145511（AVG 12318 + 步7），
#   尾 145534 → AVG 29024「街に戻る」→ 59922 回城。
# 离线服没有"故事楼层入口"（探索地走 5070-5084 的池图，65015/65016 不进
# 探索列表），所以由服务器在**进本楼层就绪**时按当前 pending 步驱动同一条
# 链——所有场景照播（不跳过），玩家进一次太陽の砦就能把 455 的剧情推进完。
Q455 = 455
Q455_INSTANCE = 19                  # dgn_instance_info 19 = 太陽の砦
Q455_STORY_STEPS = (3, 4, 5, 6)     # 副本内剧情步
Q455_STAGE_DELAY = 9.0              # > design.SCENE_GAP(8s)：两段 AVG 不叠播


def _q455_state(conn):
    q = _qstate(conn).get(str(Q455)) or {}
    return q


def _q455_fire_scene(conn, tid):
    """播 455 的场景（记入 fired_interact_triggers）。

    记账有两个作用：①重进本/重启后不重播同一段；②set_step 的
    _fire_done_scene_without_plate 看到同一步已有场景播过 → 不再补播兄弟
    场景（50063/50064），避免同一段剧情播两遍。"""
    fired = conn.state.setdefault("fired_interact_triggers", [])
    if tid in fired:
        return False
    t = D.trigger(tid) or {}
    if not t.get("_aAvgEnabled"):
        return False
    fired.append(tid)
    D.fire_scene(conn, tid)
    return True


def _q455_later(conn, n, delay=Q455_STAGE_DELAY):
    import threading
    t = threading.Timer(delay, lambda: _q455_stage(conn, n))
    t.daemon = True
    t.start()


def _q455_stage(conn, n, tries=0):
    """执行 455 的第 n 阶段（n = 目标步）。返回 True = 本阶段已执行。"""
    import threading
    q = _q455_state(conn)
    if int(q.get("status") or 0) != 3:
        return False
    pend = int(q.get("pending_step") or 0)
    comp = int(q.get("completed_step") or 0)
    if n == 3:
        if pend != 3:
            return False
    elif not (comp >= n - 1 and pend in (0, n - 1, n)):
        return False
    # 战斗中/已离开副本 → 稍后重试（战斗里推 AVG 客户端会丢；离开就不再推进）
    if conn.state.get("in_battle"):
        if tries < 120:
            t = threading.Timer(
                5.0, lambda: _q455_stage(conn, n, tries + 1))
            t.daemon = True
            t.start()
        return False
    if int(conn.state.get("dungeon_instance") or 0) != Q455_INSTANCE:
        _log("· [任务 455] 已离开太陽の砦，剧情链停止（第 %s 步）" % n)
        return False
    st = conn.state.setdefault("q455_story", {})
    fired = st.setdefault("fired", [])
    if n in fired:
        return False
    fired.append(n)
    if n == 3:
        # 进入太陽の砦 = 「捜索開始」：先推完成窗口，再播到场场景。
        complete_step(conn, Q455, 3)
        _q455_fire_scene(conn, 50063)
        _log("> [任务 455] 太陽の砦：捜索開始（步3完成）→ 50063/AVG 22312")
        _q455_later(conn, 4)
    elif n == 4:
        D.exec_trigger(conn, 145529)          # 步3 → 4
        complete_step(conn, Q455, 4)
        _q455_fire_scene(conn, 50065)
        _log("> [任务 455] 巨大な穴（步4完成）→ 50065/AVG 12315")
        _q455_later(conn, 5)
    elif n == 5:
        D.exec_trigger(conn, 145530)          # 步4 → 5
        complete_step(conn, Q455, 5)
        _q455_fire_scene(conn, 50067)
        _log("> [任务 455] 赤い湖（步5完成）→ 50067/AVG 22316")
        _q455_later(conn, 6)
    elif n == 6:
        # set_step(6) 自己会推 Ctype2 步6 的进行中场景 50109（AVG 12317）；
        # 播完客户端发尾 60452 → 剧情战（STORY_BATTLE_CHECK）。
        D.exec_trigger(conn, 145531)          # 步5 → 6
        _log("> [任务 455] ジミー発見（步6）→ 50109/AVG 12317 → 剧情战 60452")
    persist(conn)
    return True


def on_floor_ready_455(conn):
    """太陽の砦 楼层就绪（客户端 ReplyGameStart cmd18）：继续 455 剧情链。

    存档里 pending 可能是 3/4/5/6；也可能是"步骤窗口"（pending=0、
    completed=3/4/5，上一段计时链在换层/掉线时断了）→ 从 completed+1 接上。"""
    if not started(conn, Q455) or done(conn, Q455):
        return False
    if int(conn.state.get("dungeon_instance") or 0) != Q455_INSTANCE:
        return False
    q = _q455_state(conn)
    pend = int(q.get("pending_step") or 0)
    comp = int(q.get("completed_step") or 0)
    # ③⁸⁹d：抵达太陽の砦本身 = 步2 完成（原版没有板/AVG 承载）。
    # 旧实机里玩家在村口连点 145503 由通用路径把 2→3 跳过去了，抵达
    # 副本时 pending 已是 3；现在村里只开列表，步2→3 由进本补。
    if pend == 2 and comp <= 1:
        set_step(conn, Q455, 3)
        _log("> [任务 455] 抵达太陽の砦 -> 步2 完成（步3 捜索開始）")
        pend = 3
    if pend in Q455_STORY_STEPS:
        n = pend
    elif comp + 1 in Q455_STORY_STEPS:
        n = comp + 1
    else:
        return False
    return _q455_stage(conn, n)


def _q102_first_group(conn):
    """第 1 战那只怪的 group（101/102/103）；旧档没有 first_group 时按 uid 反查。

    2026-10-31：窗口 2 只认 group 102（100102）。如果玩家第 1 战先打了
    100102（group 102），那只已经不在了，窗口 2 允许任意アーツ击破推进，
    避免旧档/乱序打法卡死。"""
    st = conn.state.get("q102") or {}
    try:
        if st.get("first_group") is not None:
            return int(st.get("first_group"))
    except (TypeError, ValueError):
        pass
    uid = st.get("first_uid")
    if not uid:
        return 0
    try:
        import dungeon as _D
        info = (_D.FLOOR_MOBS.get(_D._cur_floor(conn)) or {}).get(str(uid))
        if info:
            return int(info.get("group") or 0)
    except Exception:
        pass
    return 0


def on_kill(conn, group, mob_class=0, is_arts=False, is_craft=False, uid=None):
    """副本战斗打赢一只怪。group = mob_group id。quest 102 按窗口模型推进
    （见模块 docstring；窗口值 = 客户端 CheckCompletedStep 的精确值）。

    战斗方式（is_arts/is_craft）来自 battle.py 记录的最后击杀手段。"""
    if not started(conn, Q102):
        return
    if conn.state.get("dungeon_floor_idx") is None:
        return                      # 只在副本里的战斗推进（副本外战斗不影响 102）
    st = conn.state.setdefault("q102", {})
    comp = completed_of(conn, Q102)
    pend = pending_of(conn, Q102)

    if pend == WIN_INTRO:
        # 第 1 场（pending=1）：把设计"2×100101"直接推满 —— 设计里这场战斗
        # 就是 2 只的量（旧动态刷怪模型遗留的 count=2），客户端凭它自查 110206。
        # 三只静态怪都算（视频里第 1 场 = 任意一只；group 101/102/103）。
        if int(group) not in EXAM_FLOOR_MOB_GROUPS \
                and int(group) != EXAM_MOB_GROUP \
                and not (uid is not None and is_quest_mob(uid)):
            _log("· [任务 102] 第 1 步：非考试魔獣（group %s uid %s）不计"
                 % (group, uid))
            return
        st["kills"] = int(st.get("kills", 0)) + 1
        # ★ 2026-10-26：记下第 1 战那只怪的 uid。窗口 2 的「普攻/战技无效」
        # 只针对真正的アーツ教学对象；离开副本/服务器重启后同一只静态怪
        # 会重新长出来，它是第 1 战的普通杂鱼，不该被弹开（见
        # battle._quest_arts_only）。uid 存在 q102（SAVE_KEYS），跨重启保留。
        if uid is not None:
            st["first_uid"] = str(uid)
        try:
            st["first_group"] = int(group)
        except (TypeError, ValueError):
            pass
        _log("> [任务 102] 第 1 场考试魔獣击破（group %s uid %s，推 killed_mobs 2）"
             % (group, uid))
        # 服务器账本也写成 2（原来只推 529，q102.pending_step_data 还是旧的
        # 1；重登/补记判断都会用到它）。2026-10-26。
        _q = _qstate(conn).get(str(Q102)) or {}
        _data = dict(_q.get("pending_step_data") or {})
        _km = dict(_data.get("killed_mobs") or {})
        _km[str(EXAM_MOB_GROUP)] = 2
        _data["killed_mobs"] = _km
        _q["pending_step_data"] = _data
        push_step_data(conn, Q102, _data)
        persist(conn)
        import threading
        threading.Timer(2.0, _fallback_step1, args=(conn,)).start()
        return

    if pend:
        return                      # 其他 pending 态不推进
    if comp == WIN_ARTS:
        # 窗口 2 = "普通攻撃が効かない魔獣"（battle._quest_arts_only 只对
        # group 102 / role 100102 生效）——アーツ击破 → 110228 → 窗口 3。
        # ★ 2026-10-31：只认 group 102（100102）；如果第 1 战先打了 100102，
        # 它已经不在了，允许任意アーツ击破推进，避免旧档/乱序打法卡死。
        try:
            _g = int(group)
        except (TypeError, ValueError):
            _g = 0
        if _q102_first_group(conn) != 102 and _g != 102:
            _log("· [任务 102] 窗口 2：不是 100102（group %s），不计" % group)
            return
        if not is_arts:
            _log("· [任务 102] 窗口 2：不是アーツ击破（group %s），不计" % group)
            return
        st["arts"] = int(st.get("arts", 0)) + 1
        _log("> [任务 102] アーツ击破（窗口 2 -> 3）")
        # ★ 2026-10-26：**不要在击破后立刻补播 50017/AVG 20004**。
        # 实机 01:35:28：窗口 2 的 20142（110206）因为战斗被客户端排队，
        # 到第二战结束后才播；服务器在这时又推 20004，两段 AVG 叠播 →
        # OnAvgPlayComplete 只走一次、画面输入锁死（用户实报「打完第二战
        # 卡住了」，13 秒后只能选「撤退しますか？」）。
        # 20004 已由 50017 教学板 / 蓝光点 / on_floor_ready_102 进本补播
        # 覆盖；这里只推进窗口，不再推场景。
        D.fire_trigger(conn, 110228)
    elif comp == WIN_CRAFT:
        # 窗口 3 = "しつこい魔獣"（クラフト推荐；不限手段，防呆）→ 110229 → 窗口 4。
        st["craft"] = int(st.get("craft", 0)) + 1
        _log("> [任务 102] クラフト窗口击破（窗口 3 -> 4，手段=%s）"
             % ("craft" if is_craft else ("arts" if is_arts else "normal")))
        _fire_scene_if_unplayed(conn, 50019, "（クラフト板没踩到，补播）")
        D.fire_trigger(conn, 110229)
    # 窗口 5 的猟兵 = 剧情战斗 60101（mob_group 104 / scene 215），不是地图怪：
    # 打进度的钩子在 after_story_battle(60101)（战斗结算后推 110231）。
    # 原先"动态刷 BOSS_UID 触摸开战"的旧方案已废弃（2026-10-10 深夜）。


def on_plate(conn, launch, floor=None):
    """玩家踩了绿色压力板。窗口 4 时 = 救出，推进到窗口 5。"""
    if not started(conn, Q102):
        return
    comp = completed_of(conn, Q102)
    _log("> [任务 102] 踩压力板 launch=%s（窗口 %s）" % (launch, comp))
    if comp == WIN_RESCUE and pending_of(conn, Q102) == 0:
        _fire_scene_if_unplayed(conn, 50026, "（救出 10124）")
        D.fire_trigger(conn, 110230)      # 窗口 4 -> 5
        _log("> [任务 102] 救出エオリィ和リンカ！（下一目标：打倒猟兵）")


def on_guild_report(conn):
    """回城后在公会光点（5002/5005）或任务面板报告。

    数据链（终版）：110233 = AVG 10004（任命式/ブレイサー手帳，49 帧）的播放
    器（条件=窗口 6）；**播完客户端发回 110234**（atype1 完成 + reward
    1000102）——与 110127→110128 同一模式：先播场景，完成由场景尾触发器收口。
    已播过 10004（fired 记账）或重复报告时直接补 110234 兜底，防卡死。"""
    if not started(conn, Q102):
        return False
    cur = max(step_of(conn, Q102), completed_of(conn, Q102))
    if cur < WIN_REPORT:
        _log("> [任务 102] 还不能报告（当前窗口 %d）" % cur)
        return False
    fired = conn.state.setdefault("fired_interact_triggers", [])
    if 110233 in fired:
        D.fire_trigger(conn, 110234)      # 场景已播过/重复报告：直接完成
        return True
    fired.append(110233)
    _log("> [任务 102] 公会报告 -> 播任命式场景 AVG 10004（trigger 110233）")
    D.fire_scene(conn, 110233)            # 播完客户端发回 110234 -> 完成
    return True


# ---------------------------------------------------------------------------
# quest 156「未認可店舗の調査協力」第 2 步：六个店铺子任务
# ---------------------------------------------------------------------------
# 客户端机制（ex_quest_guide + CheckDistrictQuest + district_event 实拆）：
#   * 依頼面板点 156 -> ex_quest_guide[156][2]（step2）-> _eventID=115603
#     （ギヨーム工房，district_event 里 _quest_id=25101）-> 切地区 110 +
#     高亮 NPC 1144；
#   * 店面光点**只在 _quest_id 的任务 Pending 且 num∈[StepEnabled,StepClosed)**
#     时才画（115603 的 enabled=1/closed=2）——25101-25106 没接就"点任务
#     没有跳出下一个地点"（2026-10-11 用户实机）。
# 原版链路：115632-644（AVG 12108+k + 接子任务）→115646-651（251xx→step2）
#   →115652-657（六店标记）→115661-663（AVG 22115 收尾）→115658（156→step3）。
# 我们服务器**直接驱动**：step2 一开始就接六个子任务；点店铺光点播对应 AVG
#   并收掉子任务；六个都完 → 播 AVG 22115 + 156 进第 3 步。不再依赖客户端
#   把中间触发器发回来（客户端的 IsTriggerable 自查会因状态窗口对不上而拒发）。
Q156_SHOPS = (25101, 25102, 25103, 25104, 25105, 25106)
# AVG 尾触发器（客户端 OnAvgPlayComplete 发回）→ 子任务
Q156_SHOP_TAILS = {115646: 25101, 115647: 25102, 115648: 25103,
                   115649: 25104, 115650: 25105, 115651: 25106}
# AVG 尾迟迟不回（玩家跳过/丢包）的兜底；必须比 AVG 本身长（店铺 AVG 约 8-12s）
Q156_SHOP_WAIT_SECONDS = 30.0


def q156_ensure_shops(conn):
    """156 第 2 步期间确保六个子任务已接（否则客户端不画店面光点）。"""
    q = _qstate(conn).get("156")
    if not q or int(q.get("status") or 0) != 3:
        return False
    _pend = int(q.get("pending_step") or 0)
    _done = int(q.get("completed_step") or 0)
    changed = False
    if _pend == 2:
        # 旧档/旧逻辑的 pending2：迁到 completed=2 窗口（店铺 AVG 尾
        # 115646-651 的 Ctype3 step2 才过得了客户端自查）。
        complete_step(conn, 156, 2)
        _pend, _done = 0, 2
        changed = True
    elif not (_pend == 0 and _done == 2):
        return False
    # ★ 2026-10-26 用户实报「重置 156 后连任务点都没了」：旧版 GM 重置
    #   只清父任务 156，六个子任务 25101-25106 仍是 Completed →
    #   q156_ensure_shops 认为都做完了、不重接，客户端也不画店面光点；
    #   而 q156_finish 只由店铺点击/尾触发器调用 → 父任务永远停在 step2。
    #   这里检测「step2 + 六子任务全 done」= 旧 reset 遗留，重开六店铺
    #   （清状态/触发器 + 重新 Start），让玩家能完整重玩。
    if (all(done(conn, s) for s in Q156_SHOPS)
            and not conn.state.get("q156_finishing")):
        drop = set()
        for sq in Q156_SHOPS:
            try:
                drop |= _quest_trigger_ids(sq)
            except Exception:
                pass
        drop |= {115632, 115634, 115636, 115638, 115641, 115642, 115644,
                 115646, 115647, 115648, 115649, 115650, 115651, 115663}
        kept = []
        for x in (conn.state.get("fired_interact_triggers") or []):
            try:
                if int(x) in drop:
                    continue
            except (TypeError, ValueError):
                pass
            kept.append(x)
        conn.state["fired_interact_triggers"] = kept
        for sq in Q156_SHOPS:
            _qstate(conn).pop(str(sq), None)
            conn.state.pop("q%s" % sq, None)
            g = conn.state.get("quest_scene_guard")
            if isinstance(g, dict):
                g.pop(str(sq), None)
            _push_quest(conn, 517, sq)      # Reset：客户端删旧条目
            qq = _qstate(conn).setdefault(str(sq), {"id": sq})
            qq.update({"status": 3, "completed_step": 0,
                       "pending_step": 1, "pending_step_data": {}})
            conn.state.setdefault("q%s" % sq, {})["step"] = 1
            _push_quest(conn, 513, sq)      # Start：重新接取，画店面光点
        conn.state.pop("q156_shop_wait", None)
        changed = True
        _log("> [任务 156] 第2步子任务全部完成但父任务未收尾（旧 reset 遗留）"
             "→ 重开六店铺（25101-25106）")
    for sq in Q156_SHOPS:
        if not started(conn, sq) and not done(conn, sq):
            start(conn, sq)
            _log("> [任务 156] 店铺调查子任务 %s 自动接取（%s）"
                 % (sq, D.quest_name(sq)))
            changed = True
    return changed


def _q156_shop_avg_trigger(conn, qid):
    """店铺调查 AVG 触发器。常规 = scene_trigger_for_step(251xx, 1)。

    25105 例外（设计表实拆）：115640 只有条件（25105 ctype3 step1）没挂 AVG，
    真正的场景行是 115641（条件=quest 160 完成，AVG 12112）和 115642
    （无条件，AVG 12113）——按 160 是否完成二选一。"""
    tid = D.scene_trigger_for_step(qid, 1)
    if tid:
        return tid
    for key in (115641, 115642):
        t = D.trigger(key) or {}
        if int(t.get("_aQuestId") or 0) != qid or not t.get("_aAvgEnabled"):
            continue
        if key == 115641 and not done(conn, 160):
            continue
        return key
    return 0


def _q156_complete_shop(conn, qid, why=""):
    """店铺调查子任务收尾（AVG 尾回来 / 超时兜底）。"""
    if not qid or done(conn, qid):
        return False
    if completed_of(conn, qid) < 1:
        complete_step(conn, qid, 1)
    # 最后一家：complete() 内部会 _push_resync -> visible_quests ->
    # q156_ensure_shops；此时六家都 done、156 还没到 step3，会被误判成
    # "旧 reset 遗留"而重开六店铺。先挂 finishing 旗标压住自愈。
    _will_all = all(done(conn, s) or int(s) == int(qid)
                    for s in Q156_SHOPS)
    if _will_all:
        conn.state["q156_finishing"] = True
    complete(conn, qid, run_reward=False)       # 子任务整体收掉（推 514）
    if not all(done(conn, s) for s in Q156_SHOPS):
        conn.state.pop("q156_finishing", None)
    _log("> [任务 156] 店铺 %s 调查完成（%s）" % (qid, why or "AVG 尾"))
    return True


def _q156_shop_wait(conn):
    return conn.state.get("q156_shop_wait") or {}


def _q156_clear_wait(conn, qid=0):
    w = _q156_shop_wait(conn)
    if not w:
        return
    if qid and int(w.get("qid") or 0) != int(qid):
        return
    conn.state.pop("q156_shop_wait", None)


def q156_shop_timeout(conn, qid, tid):
    """AVG 尾没回来（跳过/丢包）的超时兜底：收掉子任务，继续下一步。"""
    w = _q156_shop_wait(conn)
    if (int(w.get("qid") or 0) != int(qid)
            or int(w.get("tid") or 0) != int(tid)):
        return
    conn.state.pop("q156_shop_wait", None)
    _q156_complete_shop(conn, qid, "AVG 尾超时")
    persist(conn)
    if all(done(conn, s) for s in Q156_SHOPS):
        q156_finish(conn)


def q156_on_shop_avg_tail(conn, tid):
    """客户端店铺 AVG 播完的尾触发器（115646-651）。

    ★ 2026-10-26 用户实报「剧情动画弹出来太慢、整个流程出问题」：
      旧实现点完店铺立刻 complete(251xx)，并在第六家时马上把 156 推到
      step3；但六段 AVG 被 8 秒场景闸门排队（点击间隔 3-4s），真正播完时
      156 已不在 step2 → 尾触发器（条件 = quest156 Ctype3 step2）客户端
      自查失败（output_log: can not trigger 115646…），剧情与状态错位。
      现在：一次只允许一段店铺 AVG；尾触发器回来才收子任务；六家全 done
      才 q156_finish。156 始终停在 step2 直到最后一段 AVG 播完。
    """
    qid = Q156_SHOP_TAILS.get(int(tid or 0))
    if not qid:
        return False
    _q156_clear_wait(conn, qid)
    _q156_complete_shop(conn, qid, "AVG 尾 %s" % tid)
    persist(conn)
    if all(done(conn, s) for s in Q156_SHOPS):
        q156_finish(conn)
    return True


def _q156_shop_click(conn, qid, evid):
    """点六店铺光点：一次只播一段调查 AVG；尾触发器回来才收子任务。"""
    q156_ensure_shops(conn)
    import time
    w = _q156_shop_wait(conn)
    if w:
        if time.time() - float(w.get("ts") or 0) < Q156_SHOP_WAIT_SECONDS:
            _log("> [任务 156] 店铺 %s 的 AVG 还在播放（wait=%s）→ 忽略点击 %s"
                 % (qid, w.get("qid"), evid))
            return True
        # 超时：先把上一家收掉，再处理本次点击
        conn.state.pop("q156_shop_wait", None)
        _q156_complete_shop(conn, int(w.get("qid") or 0), "点击时超时")
    if done(conn, qid):
        _log("> [任务 156] 店铺 %s 已调查过，忽略重复点击" % qid)
    else:
        if completed_of(conn, qid) < 1:
            complete_step(conn, qid, 1)          # 530：AVG 触发条件窗口
        tid = _q156_shop_avg_trigger(conn, qid)
        fired = conn.state.setdefault("fired_interact_triggers", [])
        if tid and tid not in fired:
            fired.append(tid)
            # 上一段 AVG 已结束（wait 已清）→ 跳过 8 秒闸门，立即播
            D.fire_scene(conn, tid, force=True)
            conn.state["q156_shop_wait"] = {
                "qid": int(qid), "tid": int(tid), "ts": time.time()}
            import threading
            _tm = threading.Timer(Q156_SHOP_WAIT_SECONDS, q156_shop_timeout,
                                  args=(conn, int(qid), int(tid)))
            _tm.daemon = True
            _tm.start()
            _log("> [任务 156] 店铺 %s 调查：播 AVG（trigger %s），等尾触发器"
                 % (qid, tid))
        elif tid:
            # AVG 本场已播过（重启/丢尾）→ 直接结算，避免卡死
            _q156_complete_shop(conn, qid, "AVG 已播过")
        else:
            _q156_complete_shop(conn, qid, "无 AVG")
        persist(conn)
    if all(done(conn, s) for s in Q156_SHOPS):
        q156_finish(conn)
    return True


def q156_finish(conn):
    """六店铺全 done → 收尾场景（AVG 22115 / trigger 115663）+ 156 进第 3 步。"""
    conn.state.pop("q156_shop_wait", None)
    fired = conn.state.setdefault("fired_interact_triggers", [])
    if 115663 not in fired:
        fired.append(115663)
        D.fire_scene(conn, 115663)
        _log("> [任务 156] 六店铺调查完成 → 播 AVG 22115（trigger 115663）")
    _p156 = pending_of(conn, 156)
    _c156 = completed_of(conn, 156)
    if _p156 == 2 or (_p156 == 0 and _c156 == 2):
        set_step(conn, 156, 3)
        _log("> [任务 156] -> 第 3 步（回警察本部报告）")
    conn.state.pop("q156_finishing", None)
    persist(conn)


def q254_after_step3_scene(conn):
    """254 第3步场景（50125 / AVG 22144）播完后自动接回城剧情。

    2026-10-26 用户实报「安全性调查最后一步卡住了」：
      * 16:07:16 第3步完成 -> 播 50125（AVG 22144）
      * 16:07:18 AVG 尾 **125426** 自查失败（条件是 Ctype3 step4，
        但此刻任务还在 completed=3 窗口）→ 客户端不发
      * 旧逻辑只能等 30 秒场景守卫过期后再点一次 125403，才由
        complete_step(254,4) 收尾——玩家看到"最后一步卡住"。
    设计链：22144 → 125428（步3→4）→ 125426（AVG 29024
    「それじゃ、街に戻るとするか」→ 59922 DgnEnd 回王都）。
    这里在场景开播 3 秒后（AVG 22144 实测约 2 秒）由服务器补推，
    玩家不用再点第二次。
    """
    try:
        if not started(conn, 254) or done(conn, 254):
            return
        if not (completed_of(conn, 254) == 3
                and not pending_of(conn, 254)):
            return
        conn.state.get("quest_scene_guard", {}).pop("254", None)
        advance_after(conn, 254, 3)      # 125428 -> 第 4 步（报告）
        D.fire_scene(conn, 125426)       # AVG 29024 -> 59922 回王都
        _log("> [任务 254] 第3步场景 22144 播完 -> 自动推进步4 + "
             "回城 AVG 29024（125426）")
        persist(conn)
    except Exception as e:              # noqa: BLE001
        _log("! [任务 254] 自动回城失败：%s %s" % (type(e).__name__, e))


def schedule_q254_return(conn):
    """50125 开播后 3 秒补推 125428/125426（见 q254_after_step3_scene）。"""
    threading.Timer(3.0, lambda: q254_after_step3_scene(conn)).start()


# ---------------------------------------------------------------------------
# 街区事件总入口（handlers.h_exploration cmd 32 调）
# ---------------------------------------------------------------------------

def on_district_marker(conn, evid):
    """点街区光点（NPC/地图标记，客户端发的 S_EXPLORATION 32[eventId]）。

    任务步骤机（实机考证 + 终版表结构）：
      * 正在进行的任务、光点匹配当前步（enabled <= 当前步 < closed）：
          1) 推 530 CompleteStep(n) —— 客户端进入 completed=n/无 pending 窗口；
          2) 推"已完成场景触发器"（Ctype3+AVG，如 160 的 n=1→116026/AVG 12037）
             让客户端放这段剧情；
          3) AVG 播完客户端自动发回推进触发器（AVG 数据内嵌 triggerID，
             如 116027 → set_step(2)）——链条自动接上；
             没有场景的步直接兜底推进（advance_after）。
      * between 态重按（场景已完但推进触发器没回来，如 AVG 中途失败）：
        兜底推进，防卡死。
    接受光点（enabled=0, closed=1）不在这些分支里 —— 160 的接受走
    handlers 里的 qualify 反查；这里只兜底 type 1/2 的其它任务。

    返回 True 表示认这个事件（handlers 回 [4][1]）。"""
    import conditions as C
    de = D.district_event(evid)
    if not de:
        # 故事点回退（world_event 表，2026-10-13 晚）：一部分交互点只在世界表
        # （如 20513 的交付点 20527＝ホアン/クロスベル警察学校[6004]）——此前
        # 查不到表直接 return False，客户端点击表现为"没反应"（用户实机）。
        # 字段已在抽取时规范化为 district 同款，后面的步骤机逻辑通用。
        de = D.world_event(evid)
    if not de:
        return False
    qid = int(de.get("_quest_id") or 0)
    if not qid:
        return False

    # ★ 2026-10-18（用户实报"打完 356 再寻路，到地点后又触发第一步循环、
    #   再次进战斗"）：剧情战斗胜利后，after_story_battle 会先播战后 AVG，
    #   这时任务步还没推进（尾触发器要等 AVG 播完才回来）。此窗口里客户端
    #   再发同任务的光点（128/32，含任务寻路触发的世界事件检查）会被当成
    #   "战前场景"再触发一遍 → AVG 重播 + 再开一场。胜利收尾 AVG 期间
    #   一律忽略该任务的光点；尾触发器推进/完成步骤时清除（见 set_step /
    #   complete_step / complete）。180s 过期兜底（AVG 异常中断不永久卡）。
    _pb = (conn.state.get("post_battle_guard") or {}).get(str(qid))
    if isinstance(_pb, dict):
        import time as _tp
        if _tp.time() - float(_pb.get("ts") or 0) < 180.0:
            _log("> [任务 %s] 战斗胜利后的收尾剧情尚未结束（battle %s）"
                 "→ 忽略光点 %s（防战前场景/战斗重开）"
                 % (qid, _pb.get("tid"), evid))
            return True
        conn.state["post_battle_guard"].pop(str(qid), None)

    # ★ ③⁹³（2026-10-20 用户实报 455 "2 步动画没播、4/5 步播反、点两次"）：
    #   点光点 → complete_step + 播完成场景后，玩家在场景还在播放/排队时再点
    #   同一光点，会走下面的 between 分支 advance_after 直接推下一步：
    #     * 第 2 步场景 50062 还没播就被 145528 推到第 3 步 → 动画丢失；
    #     * 第 4/5 步场景 50065/50067 被插队 → 播放顺序反了；
    #     * 玩家感觉"点了没反应/要点两次"。
    #   这里在场景播放窗口内忽略同任务光点；等 AVG 尾触发器 set_step 后
    #   当前步变化，守卫自动失效（30s 过期兜底，防 AVG 异常中断卡死）。
    _sg = (conn.state.get("quest_scene_guard") or {}).get(str(qid))
    if isinstance(_sg, dict):
        import time as _tsg
        _cur = pending_of(conn, qid) or completed_of(conn, qid)
        _age = _tsg.time() - float(_sg.get("ts") or 0)
        if (int(_sg.get("step") or 0) == int(_cur or 0)
                and _age < 30.0):
            # 2026-11-01 实机（quest 104 步2 拒绝出航后）“30 秒内点光点全被
            # 忽略，玩家以为出航点永久失效”。带“拒绝分支”（某选项尾触发器=0）
            # 的确认场景：客户端选拒绝时不会回报任何包；玩家能再次点到光点，
            # 说明选项框已经关闭 → 清守卫，落到下面 between 分支重播确认。
            # 3 秒内仍按“场景播放中”忽略：AVG 刚推出去的瞬间可能还没到选项，
            # 防止窗式 AVG 下世界点击穿透造成重复排队。
            _savg = int(_sg.get("avg") or 0)
            if (_age >= 3.0 and _savg
                    and _avg_has_decline_option(_savg)):
                conn.state.get("quest_scene_guard", {}).pop(str(qid), None)
                _log("> [任务 %s] 第 %s 步确认场景 AVG %s 含拒绝分支 → "
                     "允许重按（重播确认）" % (qid, _cur, _savg))
            else:
                _log("> [任务 %s] 第 %s 步场景播放中（trigger %s）→ 忽略光点 %s"
                     "（防跳步/乱序）" % (qid, _cur, _sg.get("tid"), evid))
                return True
        else:
            conn.state.get("quest_scene_guard", {}).pop(str(qid), None)

    # ——《エインセル号》"出航"光点（2026-10-13 用户两次反馈）——
    # 全表 20 个"《エインセル号》出航"停泊点（district_event 扫描）：
    #   52107 克洛斯贝尔"出航"（stepEn 4）：201 步 4 期间的"出发"按钮——原版
    #        语义 = 乘船去王都（王都空港 52105 stepEn 4 才是"抵达"完成点）。
    #        旧 mock 把它当普通步骤点直接 complete_step(4/5)——玩家足不出户
    #        在克洛斯贝尔就能推掉"去王都"的步（用户察觉不对）。现改为：
    #        点击 = **送玩家去王都**（不推步；步 4 的完成留给王都 52105）。
    #   10007（克洛斯贝尔）/ 12006（王都）/ 9001-9015/9507/9602/9607（リーベル
    #        各停泊点）"出航"：**直接进世界地图界面**（见下面 2026-10-14 改）。
    _SAIL_LIBERL = {9001, 9002, 9003, 9004, 9005, 9006, 9007, 9008, 9009,
                    9010, 9011, 9012, 9013, 9014, 9015,
                    9507, 9602, 9607}
    if evid == 52107:
        # 四次修史（2026-10-13）：三修"剧情先、移动地图后"（52107 只 fire 剧情，
        # 120133 尾触发时送王都）；四修补 CompleteStep(4) 窄窗口（120133 的客户端
        # 自查 = Ctype3「无 pending 且 completed==4」，缺窗口客户端不回报 → 断链）；
        # 五修把"直接播到达剧情"改成"先弹确认"（见下）。
        # 步 4 期间（201 进行中且 pending/completed 在 4 附近）才有效：
        # 点"出航"= 先弹**确认**（见下晚五修），确认乘坐后再播"乗船→到达"剧情
        # （120132 → AVG 10025），AVG 尾 120133 推进步 5 + 送玩家去王都
        # （design.exec_trigger 特判）——顺序 = 确认 → 剧情 → 移动地图。
        # ⚠️⚠️ 晩五修（用户："点击任务应该弹出'是否去利贝尔'的弹窗，而不是弹
        # 一个错误的剧情对话"——直接播 10025 会一上来就 narrated 乘船/到达）：
        # 用数据原生的旅行确认链 **5003 → AVG 29015「リーベル王国ポース市行き
        # のチケットは…出発しますか？」（飞行船に搭乗/諦めるか…）→「搭乗」→
        # AVG 29016「リーベル王国に向けて出発するぞ！」→ 尾触发 20012**——
        # 20012 由 h_trigger 特判接上"播到达剧情"。注：201 专属的「出航します
        # か？」场景（AVG 20029/20030）在 11.18 版设计表里**没有可用的包装触
        # 发器**（ShowAvg 通道走不到），5003 是数据里真实可播的同类确认。
        if started(conn, 201) and not done(conn, 201):
            _n = pending_of(conn, 201) or completed_of(conn, 201)
            if 4 <= _n <= 5:
                # 防连点：确认窗/剧情播放期间重复点击忽略。
                import time as _t
                ts = conn.state.setdefault("scene_fire_ts", {})
                if _t.time() - float(ts.get("201_board") or 0) < 30.0:
                    return True
                ts["201_board"] = _t.time()
                if pending_of(conn, 201) == 4:
                    complete_step(conn, 201, 4)   # 窄窗口：无 pending + completed=4
                try:
                    D.fire_scene(conn, 5003)      # 确认弹窗（AVG 29015）
                    persist(conn)
                    _log("> [出航] 光点 52107 -> 弹确认「リーベル王国…出発しますか？」"
                         "（5003/AVG 29015）；乘船(20012)后再播到达剧情")
                    return True
                except Exception as e:
                    _log("! [出航] 52107 确认弹窗失败：%s %s" % (type(e).__name__, e))
        return False                    # 其它时机（含 201 完成后）不拦
    if evid in (10007, 12006) or evid in _SAIL_LIBERL:
        if not done(conn, 201):
            return False                # 没飞船：出航点无反应（原版同）
        # ⚠️ 2026-10-14（用户："城镇地图点出航图标不应该先连接到飞行船，而是
        # 应该直接链接世界地图"）：旧实现 fire 702（开 panel_bridge）——客户端
        # ShowPanelInExploration 判 IsPanelInAirship("panel_bridge")==true →
        # **先把子场景切到飞行船（airship）再在里面开舰桥** = 玩家先看到飞船。
        # 现改为**直接推 Exploration SwitchMap(6) [当前地图]**：
        # 客户端 HandleSwitchMap（反编译 L327794）→ UpdateLocation → 事件 80
        # → ChangeToWorld → 直接切世界地图子场景（scene_m0X，webroot 已有）。
        # 目的地选择本来就在世界地图上做（城市按钮/移動），舰桥可省。
        try:
            _mp = int(conn.state.get("last_map") or 101)
            conn.push(R.C_EXPLORATION, uint32=[[6], [_mp]], strings=[[]])
            _log("> [出航] 光点 %s -> 直接进世界地图（SwitchMap %s；"
                 "不走舰桥/飞行船）" % (evid, _mp))
        except Exception as e:
            _log("! [出航] 进世界地图失败：%s %s" % (type(e).__name__, e))
        return True

    ste = int(de.get("_step_npc_enabled") or 0)
    stc = int(de.get("_step_npc_closed") or 0)
    st = status(conn, qid)

    if st in (0, 2):                    # 未接：接受光点（兜底路径）
        row = D.quest(qid) or {}
        if (stc and ste == 0 and row.get("_type") in (1, 2)
                and C.can_start(conn, qid)):
            start(conn, qid)
            return True
        return False

    if st != 3:                         # 已完成/失败等：不处理
        return False

    n = pending_of(conn, qid)           # 0 = between 态（completed=n，无 pending）
    num = n if n else completed_of(conn, qid)
    if not (ste and ste <= num and (stc == 0 or num < stc)):
        return False                    # 不是当前步骤的光点

    # ★ ③⁸⁹e（2026-10-19 用户口径变更）：455 不再要求进副本，改成在城镇
    #   点 145503 一步步播放。缺的两段在这条通用路径前面单独处理：
    #     * 步 3 完成场景有两张板（50063/AVG 22312、50064/AVG 12314），
    #       通用路径只播第一张 → 在下面 n==3 分支里两张都播；
    #     * 步 6 的进行中场景 50109（AVG 12317，尾 60452 剧情战）没有
    #       Ctype2 板可点 → 在 n==6 分支里直接推，胜利后 145511 收尾。
    #   （on_floor_ready_455 的副本驱动保留但不再调用，见 dungeon.py）

    # ★ 2026-10-16（用户实报："巨石之岩任务没打探索地就直接跳对话完成了"）：
    # 【探索】系任务（105xx＝explore_sections.json 有条目）的"目的地"光点
    # （10503 的 40006＝巨石の砦，ste=1）原版语义 = **去该地点进探索地**
    # （弹选择/准备面板），打完由 dungeon 摸球钩子（explore_qid → complete）
    # 收尾。旧行为走通用步骤机 complete_step → 一步推完（AVG 24503 直跳），
    # 把"打探索地"整段跳过。
    if ste == 1 and _explore_section_rec(qid):
        # ③⁷⁴（Tsukamotoshio review）：把上面已解析的 qid 传进去——on_district_
        # marker 查表带 world_event 回退，而 on_exploration_quest 内部只查
        # district_event；只传 evid 时"仅存在于 world_event 表的目的地光点"
        # 会在内部重新解析失败、点光点无反应。
        return on_exploration_quest(conn, evid, qid)

    # ★ 2026-10-16（用户实报"毎日討伐 B区画接取后点击下一步直接完成"）：
    # 毎日討伐（type=16 的 20001-20019，daily_sites.json 有条目）的"目的地"
    # 光点（de 20002/20010 等，ste=1）= **进本入口**——打开对应探索地列表，
    # 不推步；完成交给 dungeon 摸球钩子（finish_daily_for_section，需清掉
    # 对应难度区段才算）。旧行为在这里 complete_step 一步推完 = "点一下就完成"。
    drec = _daily_sites_data().get(str(qid))
    if drec is not None:
        inst = int(drec.get("instance") or 0)
        if inst and _fire_explore_entry(conn, inst):
            _log("> [每日讨伐] 光点 %s -> 打开探索地列表（instance %s）；"
                 "通关【%s%s】区段才算完成"
                 % (evid, inst, drec.get("site"), drec.get("tier") or ""))
        else:
            # ③⁷⁴（Tsukamotoshio review）：这里之前静默 return True——inst=0 或
            # 没找到 panel_dungeon_select 触发器时客户端点光点毫无反应、日志也
            # 没线索。补一条失败日志，方便以后排查。
            _log("! [每日讨伐] 光点 %s 打开探索地列表失败（quest %s，instance=%s"
                 "，未找到选择面板触发器/数据）——客户端点击将无反应"
                 % (evid, qid, inst))
        return True

    # ★ ③⁷⁹k（2026-10-17 用户实报）：
    #   * 301 第15步（鉱山町マインツ，光点 53116）：设计里**没有** Ctype2/3
    #     的 AVG 触发器，场景是 130156（AVG 20078「ここが鉱山町マインツね…」），
    #     尾内置 triggerID=130157（推进第16步）。通用路径 scene_trigger_for_step
    #     返回 0 → advance_after 直接跳步，整段剧情被跳过（用户："没有播放
    #     剧情动画，点完任务点直接下一步了"）。
    #   * 351 第1步（クロスベル東口，光点 135102）：AVG 22202（触发 135127），
    #     尾 135129 → 第2步。通用路径同样直接跳步（用户："第一步没有剧情"）。
    #   * 351 第2步（太陽の砦，光点 135103）：进行中场景 50115（AVG 22205：
    #     到达古戦場→魔獣出现），尾 60351 = 战斗（mob 1605/scene 219）。
    #     胜利后 after_story_battle(60351) 补 135107（AVG 22206 + 全步完成）。
    #     旧通用路径 complete_step + advance 直接跳到第3步 → 客户端等场景/
    #     战斗却收不到 → "第二步点完卡死"。
    # 这些步骤的推进都靠 AVG 尾触发器，不要在点光点时 complete_step。
    # ⚠️ 但 130157/135129 的尾触发器条件是 **Ctype3（已完成第 n 步）**：
    #   实机 23:48:57 客户端播完 AVG 20078 后打印
    #   "OnAvgPlayComplete: can not trigger id 130157"——因为当时 pending=15/
    #   completed=14，条件不满足，客户端拒绝上报，任务卡在第15步。
    #   所以有 Ctype3 尾触发器的两步必须先 complete_step(n) 建窄窗口
    #   （completed=n、无 pending），再播 AVG；第 2 步的尾 60351 是无条件
    #   战斗触发器，必须保持 pending=2（战后 after_story_battle 靠 pending 找
    #   check 135107），不能 pre-complete。
    _marker_avg = {
        # (场景触发器, 先推完成窗口, 尾战斗触发器)
        (301, 15): (130156, True, 0),       # 尾 130157：Ctype3 step15
        (351, 1): (135127, True, 0),        # 尾 135129：Ctype3 step1
        (351, 2): (50115, False, 60351),    # 尾 60351：无条件战斗
        # 302 步2（湾岸区，光点 53203）：设计里该步没有 Ctype3 场景触发器，
        # 真正的剧情是 130230/AVG 10053（71 帧，与 130229/AVG 10052 同文；
        # 130229 的额外条件是 quest 254 已完成），尾 130231（Ctype3 step2）
        # 推进第 3 步。旧通用路径 scene_trigger_for_step=0 → 直接跳步
        # （用户实报"第二步没播放剧情就下一步了"）。同 301 步15：先
        # complete_step(2) 建窗口再播。
        (302, 2): (130230, True, 0),
        # ★ 2026-10-18 13:27 实机（用户："盗难时间第四步没有播放动画就跳过
        #   了"）：304 步4/5 的剧情**不在** Ctype3+AVG 的"完成场景"触发器里
        #   （130433 只有体力条件、无动作；130440 只做步 4→5 推进），真正的
        #   AVG 挂在入场触发器上，由 AVG 数据内嵌 triggerID 收尾。全量扫描
        #   data_avg_data_*.unity3d 的 triggerID 得到（25227=クロスベル遊撃
        #   士協会未完成时走无条件的 fallback 版）：
        #     步4→5 尾 130440：AVG 10065(Tita)/10066(Tio)/10067(Tio+)/10068
        #       (Tita+)；步3 玩家选的是ティータ（130432 推进），→ 130437 /
        #       AVG 10068。
        #     步5→6 尾 130444：AVG 10070(25227完成)/10071(无序) → 130443 /
        #       AVG 10071。
        #     步6→7 尾 130449：130447/AVG 20103；步7→8 尾 130453：
        #       130452/AVG 10073；步8→9 尾 130457：130456/AVG 10074；
        #     步9→10 尾 130461：130460/AVG 20107；步10→11 尾 130465：
        #       130464/AVG 10077。以上均为 25227 未完成版（本档实际状态）。
        #   旧通用路径在 scene_trigger_for_step()=0 时直接 advance_after，
        #   把整段剧情跳过（日志 13:27:44 步4、13:27:49 步5 都是瞬间跳步；
        #   用户实机看不到任何动画）。
        (304, 4): (130437, True, 0),
        (304, 5): (130443, True, 0),
        (304, 6): (130447, True, 0),
        (304, 7): (130452, True, 0),
        (304, 8): (130456, True, 0),
        (304, 9): (130460, True, 0),
        (304, 10): (130464, True, 0),
        # ★ 2026-10-18 傍晚（用户实报）：
        #   "温泉魔兽 退治/退治2 这两个任务没有跳战斗就完成了"
        #   354 步2 点温泉光点 135403 的原版链路 = 播 AVG 22209「あれが……
        #   魔獣……」→ AVG 尾 60352 开战（mob_group 1606 / scene 221）→
        #   胜利后播 AVG 22211（战后）→ 尾 135433 推进最后一步（待公会报告）。
        #   356 步1 点紅葉亭光点 135602 = AVG 12222（魔獣の様子を覗く）→
        #   尾 60353 开战（mob_group 1624 / scene 221 / 体力-3）→ 胜利后
        #   AVG 12223（战后）→ 尾 135629 推进最后一步。
        #   旧通用路径在点光点时直接 complete_step + 播"战后 AVG"/advance，
        #   战斗整段被跳过（日志 14:44:52 / 14:45:38 实锤）。
        #   ⚠️ 这里必须 _pre=False：步要等战斗胜利后的尾触发器再完成。
        #   quest 25227（クロスベル遊撃士協会）完成版为ティオ版（50087/
        #   135431，AVG 22210/22212）；本档未完成 → 用无条件 50088/135432。
        (354, 2): (50088, False, 60352),
        (356, 1): (135627, False, 60353),
        # ★ 2026-10-18（用户："リジョンフードの依頼 第一步没跳任何东西就
        #   跳过了"）：20520 步1 点碧苔遺跡光点 20544 -> 播 AVG 24037
        #   「『《リジョンフード》宛て』……これで間違いないな」；AVG 尾
        #   25420 推进步2（21545 交付）。旧通用路径 complete_step +
        #   advance_after 直接跳步（日志 14:42:28 无任何场景）。
        (20520, 1): (25020, False, 0),
        # ★ 2026-10-19（用户实报 307 中间步"要点两下"、第 9 步没播剧情）：
        #   ジオフロントＣ区画的故事点 53706 在 307 步 5-9 共用。步 9 的剧情
        #   trigger 50102 是 **Ctype2（进行中第 9 步）**，尾 60303 = 剧情战斗
        #   （mob_group 1517 / scene 215）。旧通用路径先 complete_step 再推
        #   50102 → Ctype2 条件已失败，AVG 20137 和整场战斗被跳过（实机
        #   15:50:16 直接从第 9 步跳到第 10 步）。这里改成点光点只播 AVG
        #   （不预完成）；战斗胜利后 after_story_battle(60303) 补推 check
        #   130714（AVG 20138 + 第 10 步）。
        (307, 9): (50102, False, 60303),
    }
    if (qid, num) == (354, 2) and done(conn, 25227):
        _marker_avg[(354, 2)] = (50087, False, 60352)
    # ★ 2026-10-20（用户实报"至高のジェラート少了好几段剧情动画"）：
    #   553 步4（world_event 155305，ミスラのジェラート店）原版 = 播玩家
    #   在步3选中的分支品尝场景 12419/12420/12421（38-43 帧，尾 155342），
    #   播完才推进第 5 步。旧通用路径直接把 155342 当"推进触发器"执行，
    #   整段剧情被跳过（实机：11:31:34 点 155305 立刻 5/5 完成；客户端
    #   11:32 才在别处看到 12419/12420）。分支对应：
    #     25322(选项1 ロイヤルリーフ) -> 155339 / AVG 12419
    #     25323(选项2 巨大ベルベリー) -> 155340 / AVG 12420
    #     25324(选项3 ワサビ)         -> 155341 / AVG 12421
    #   尾 155342 是 Ctype3(step4) → 必须 _pre=True 先建完成窗口。
    if (qid, num) == (553, 4):
        _b553 = int(conn.state.get("q553_branch") or 0)
        _t553 = {25322: 155339, 25323: 155340,
                 25324: 155341}.get(_b553)
        if not _t553:
            # 旧档没有 q553_branch：按仍处于 Pending 的分支兜底。
            for _sq553, _t553 in ((25324, 155341), (25323, 155340),
                                  (25322, 155339)):
                if started(conn, _sq553) and not done(conn, _sq553):
                    break
            else:
                _t553 = 155339          # 没有记录时退回选项1（薄荷）
        _marker_avg[(553, 4)] = (_t553, True, 0)
    _info = _marker_avg.get((qid, num))
    if _info:
        _mtid, _pre, _btid = _info
        # ★ 2026-10-18 00:02:08 实机：剧情战 60351 胜利后，after_story_battle
        #   的 5s 定时器还没跑完（任务仍 pending=2），客户端又发来
        #   S_EXPLORATION 32[135103] → 旧逻辑把 AVG 22205 又播一遍 →
        #   尾 60351 又开一场（用户："打完战斗之后又进入了一遍战斗"）。
        #   战斗一旦开过且未判负，本步光点一律忽略；打输时
        #   battle.push_end_reward 清 story_battle_trigger → 允许重新接战。
        if _btid and (conn.state.get("in_battle")
                      or int(conn.state.get("story_battle_trigger") or 0)
                      == _btid
                      or int(conn.state.get("story_battle_clearing") or 0)
                      == _btid):
            _log("> [任务 %s] 光点 %s（第 %s 步）：剧情战斗 %s 已开过，"
                 "忽略重复点击（不重播场景/不重开战斗）"
                 % (qid, evid, num, _btid))
            return True
        import time as _t
        _ts = conn.state.setdefault("scene_fire_ts", {})
        _key = "marker_avg_%s_%s" % (qid, num)
        if _t.time() - float(_ts.get(_key) or 0) < 30.0:
            return True                  # 场景/战斗期间重复点击忽略
        _ts[_key] = _t.time()
        # ★ 2026-10-18 16:00 用户最终口径（推翻之前的"进城镇再播"）：
        #   "到达任务点不要进城镇，直接播放动画然后进入战斗；
        #    战斗结束后立刻播放下一步动画"。
        # 所以 128 一到（世界地图到达任务点）就照旧立刻播 AVG 12222 →
        # 尾 60353 开战；不再 SwitchCity / 不进城镇。
        if _pre:
            complete_step(conn, qid, num)   # 窄窗口：让 Ctype3 尾触发器可过
        # force=True：能点这个光点，说明上一步的 AVG 尾触发器已经回来、
        # 画面已播完（否则步骤不会推进）。再走 8 秒场景闸门只会让本段剧情
        # 延迟 1~4 秒才弹（2026-10-18 用户实报"好几步剧情动画跳出来很慢"）。
        D.fire_scene(conn, _mtid, force=True)
        _log("> [任务 %s] 光点 %s（第 %s 步）-> 播场景 trigger %s（AVG %s）；"
             "尾触发器接后续%s"
             % (qid, evid, num, _mtid,
                (D.trigger(_mtid) or {}).get("_aAvgId"),
                "（已推完成窗口）" if _pre else ""))
        return True

    if n:
        # quest 156 六店铺：点店铺光点 = 播调查 AVG + 收子任务（见 Q156_SHOPS
        # 头注释；151 的模式同款）。
        if qid in Q156_SHOPS:
            return _q156_shop_click(conn, qid, evid)
        # 151 手配魔獣：第 2 步点公寓入口（115103）= 进本打魔獣（开剧情战，
        # 打完由 after_story_battle 补推 115107 进 step3）。见 _q151_start_battle。
        if qid == 151 and n == 2 and evid == 115103:
            return _q151_start_battle(conn)
        # "进行中场景"步骤（如 104 第 6 步的伏击）：不靠点光点完成，剧情链
        # 自己走（AVG → 战斗 → check 触发器）。点光点只负责把开场场景推出去
        # （进该步时一般已自动推过；读档后 pending=6 的场景就靠这里补），
        # 链子进行中再点不做事——防止误推进把伏击整段跳过。
        _pst = pending_scene_trigger(qid, n, on_click=True)
        if _pst:
            # ★ 2026-10-20（704 步4 实机"还是卡住"）：进行中场景与上一步完成
            #   场景是同一个 AVG 时（704: 170439 == 170432 / AVG 10618），
            #   _fire_pending_scene 会去重返回 False；旧写法无条件 return True
            #   把这下点击吞掉 → 步4 永远点不动。这种情况要落到通用完成路径
            #   （complete_step + 完成场景 170434 / AVG 10619）。
            #   其它"进行中场景"步骤（104/302/453/465/656）保持旧行为：
            #   点击只负责补播进行中场景，不推进步骤。
            _pavg = int((D.trigger(_pst) or {}).get("_aAvgId") or 0)
            _prev_t = D.scene_trigger_for_step(qid, n - 1)
            _prev_a = int((D.trigger(_prev_t) or {}).get("_aAvgId") or 0)
            if not (_pavg and _pavg == _prev_a):
                # ★ 2026-10-20（用户实报 758 步2"警察合同训练战斗后还是
                #   卡住"）：步2 的进行中场景 175829（AVG 12631 → 尾 60755
                #   模拟战1）在进入步2 时已经自动播过；之后的点击语义 =
                #   该步的 check 动作（175807/AVG 12632 = 第二场模拟战），
                #   不能再重播开场 AVG。玩家实战：模拟战1 胜利后 after_
                #   story_battle 当时没有 60755 映射（已补），任务停在
                #   pending 2；再点训练光点 175803 被这里吞掉 → "点了没反应"。
                #   这里让"进行中场景已播过、且不在战斗中"的点击继续落到
                #   下面的通用完成路径（complete_step(2) + 175830/AVG 12632）。
                #   其它纯"进行中场景"步骤（104/302/453/465/656/704）保持
                #   旧行为：点击只补播场景，不推进步骤。
                _qq58 = _qstate(conn).get(str(qid)) or {}
                if (qid == 758 and n == 2
                        and int(_qq58.get("pending_scene_fired") or 0) == 2
                        and not conn.state.get("battle_mobs")
                        and not conn.state.get("in_battle")):
                    import time as _t58
                    _fresh58 = (_t58.time() - float(
                        _qq58.get("pending_scene_at") or 0)) < RETRY_GRACE
                    if _fresh58:
                        return True          # 场景刚推过：防连点
                    # fall through：走通用完成路径
                else:
                    _fire_pending_scene(conn, qid, n, on_click=True)
                    return True
        # 251 第 4 步是"战斗胜利后的 check 场景"步骤（无点灯动作）：正常由
        # after_story_battle(60251) 直推 125109；旧档若停在 pending-4，点灯
        # 直接补 125109（AVG 22131"撃退成功" + 步 4→5），别 complete+空推。
        if qid == 251 and n == 4:
            D.fire_scene(conn, 125109)
            _log("> [任务 251] 点灯点停在 pending-4 -> 补 125109（AVG 22131 + 步 4→5）")
            return True
        # ★ 2026-10-20（用户实报 407 步3"要求击杀魔兽"）：目标
        #   スードルードミラージュ（105033）只出现在レミフェリアロッジ
        #   第二層-2，不在普通楼层表里。点 54703（シギュンの森）时改为打开
        #   レミフェリアロッジ（instance 18）的探索地列表；进本后
        #   dungeon.mob_spec_for 会把 BOSS 层替换成目标 ×5。
        if qid == 407 and num == 3:
            # ⚠️ `panel_dungeon_select` 的 ShowPanelAction 在客户端会把
            # CustomParameters 强制改成 **LastCityID 的 DungeonID**
            # （反编译 L358109-358113）——在森林里点 6015 永远只会开森林
            # 列表，触发器里的 instance 参数被忽略。这里改走数据原生的
            # **panel_dungeon_prepare（2015 = [18, 5196]）**，直接打开
            # レミフェリアロッジ・中級－１的备战面板，不再经过城市列表。
            conn.state["dungeon_instance"] = 18
            conn.state["dungeon_section"] = 5196
            D.fire_trigger(conn, 2015)
            _log("> [任务 407] 第 3 步点光点 -> 直接打开レミフェリアロッジ"
                 "备战（2015 = instance 18 / section 5196）；"
                 "目标 105033 ×5 在第二层")
            return True
        # ★ ③⁷⁹m（2026-10-18 用户实报"矿山的 手配魔獣 为什么没完成"）：
        #   讨伐计数步（check 触发器带 _cQuestMob，如 353 步1 = 击破
        #   100227 ×1）**不能靠点光点完成**——旧实现点一下就 complete_step，
        #   把整段讨伐跳过。这里只提示不推进；完成交给 on_enemy_killed
        #   （战斗胜利计入击破，满足后补推 check 触发器）。
        _chk = _step_check_trigger(qid, n)
        if _chk and _mob_check_conditions(_chk):
            _log("> [任务 %s] 第 %s 步是讨伐计数步骤 → 点光点不推进"
                 "（等击破目标；check %s）" % (qid, n, _chk))
            return True
        # ★ ③⁸⁹e（2026-10-19 用户口径：455 就在城镇一步步播）：
        #   步3 有两张完成场景板（50063/AVG 22312、50064/AVG 12314），
        #   通用路径只播第一张；步6 的进行中场景 50109（AVG 12317，
        #   尾 60452 剧情战）没有可点的 Ctype2 板。这两步单独处理。
        if qid == Q455 and n == 3:
            complete_step(conn, Q455, 3)
            _fired = conn.state.setdefault("fired_interact_triggers", [])
            for _tid in (50063, 50064):
                if _tid not in _fired:
                    _fired.append(_tid)
                    D.fire_scene(conn, _tid)   # 8 秒场景闸门自动串行
            _log("> [任务 455] 第 3 步 -> 50063/AVG 22312 + 50064/AVG 12314"
                 "（依次播放）")
            import time as _tg3
            conn.state.setdefault("quest_scene_guard", {})[str(Q455)] = {
                "step": 3, "ts": _tg3.time(), "tid": "50063+50064"}
            persist(conn)
            # 双场景都没有尾触发器：等两段排完（第二段被 8 秒闸门推迟）
            # 再推进第 4 步；期间守卫挡住重复点击，防插队/播反。
            import threading as _th3

            def _adv455_3():
                try:
                    advance_after(conn, Q455, 3)
                    persist(conn)
                    _log("> [任务 455] 第 3 步双场景排完 -> 自动推进第 4 步")
                except Exception:
                    pass

            _tm3 = _th3.Timer(18.0, _adv455_3)
            _tm3.daemon = True
            _tm3.start()
            return True
        if qid == Q455 and n == 6:
            if conn.state.get("in_battle"):
                return True
            import time as _t455
            _ts = conn.state.setdefault("scene_fire_ts", {})
            if _t455.time() - float(_ts.get("q455_50109") or 0) < 30.0:
                return True
            _ts["q455_50109"] = _t455.time()
            D.fire_scene(conn, 50109, force=True)
            conn.state.setdefault("quest_scene_guard", {})[str(Q455)] = {
                "step": 6, "ts": _t455.time(), "tid": 50109}
            _log("> [任务 455] 第 6 步 -> 50109/AVG 12317（尾 60452 剧情战）")
            persist(conn)
            return True
        # ★ ③⁸⁹d（2026-10-19 用户实报 403 防空訓練(3)"有一步没跳剧情"）：
        #   有些步骤的 _stepTriggersOnCheck 本身就是"场景 + 推进"触发器：
        #     403 步3 → 140308（AVG 10346，尾 60402 模擬戦闘，atype3 步4）
        #     403 步4 → 140309（AVG 10348，atype3 步5）
        #   设计上由客户端自查后发 S_TRIGGER；mock 客户端点光点只发 32，
        #   通用路径又找不到 Ctype3 场景 → advance_after 直接下一步，整段
        #   AVG 丢失（日志 23:03:33/38 无任何场景）。这里直接执行该 check
        #   触发器：fire_scene 先推演出、再执行 atype3 推进（顺序见
        #   design.fire_trigger 的 ③⁸⁹b 注释）。
        _ct = (D.trigger(_chk) or {}) if _chk else {}
        if (_chk and not D.scene_trigger_for_step(qid, n)
                and _ct.get("_aAvgEnabled") and _ct.get("_aQuestEnabled")
                and not _mob_check_conditions(_chk)):
            D.fire_scene(conn, _chk, force=True)
            _log("> [任务 %s] 第 %s 步点光点 -> 执行 check 场景触发器 %s"
                 "（AVG %s）" % (qid, n, _chk, _ct.get("_aAvgId")))
            persist(conn)
            return True
        complete_step(conn, qid, n)
        tid = D.scene_trigger_for_step(qid, n)
        if not tid:
            # ③⁸⁰ 続13：全主线自查——没有 Ctype3+AVG 直接场景时，按 AVG
            # 尾触发器链路自动找入场触发器（305/307/402/403/805 等）。
            tid = _auto_marker_scene(conn, qid, n)
            if tid:
                _log("> [任务 %s] 第 %s 步无直接场景 → 自动选入场触发器 %s"
                     "（AVG %s）" % (qid, n, tid,
                                    (D.trigger(tid) or {}).get("_aAvgId")))
        if tid:
            # 记账：本步完成场景已推过（fired_interact_triggers = 已播名单）。
            # ⚠️ 2026-10-10 22:21 实机修（用户报"地图作成第 1 步剧情播两遍后
            # 卡死"）：这里推 116026 后，AVG 12037 播完客户端发回 116027 →
            # set_step(2) 的 _fire_done_scene_without_plate 查账本发现没有
            # 116026（之前只有 102 的 _fire_scene_if_unplayed 会记账）→ 又补播
            # 一遍 → 客户端第二遍播完判 `_triggerID == evt.EventID` 重复，
            # 直接 return 不走 OnAvgFinish（output_log 实锤）→ 输入永久锁死。
            conn.state.setdefault("fired_interact_triggers", []).append(tid)
            persist(conn)
            D.fire_trigger(conn, tid)   # 放场景；播完客户端发推进触发器
            _avg = int((D.trigger(tid) or {}).get("_aAvgId") or 0)
            if _avg and not _avg_tail_less(_avg):
                import time as _tg2
                conn.state.setdefault("quest_scene_guard", {})[str(qid)] = {
                    "step": n, "ts": _tg2.time(), "tid": tid, "avg": _avg}
            _log("> [任务 %s] 第 %s 步完成 -> 场景触发器 %s（AVG %s）"
                 % (qid, n, tid, _avg))
            # ★ 2026-10-26 用户实报「安全性调查最后一步卡住了」：
            #   254 第3步场景 50125（AVG 22144）的尾 125426 条件 =
            #   Ctype3 step4，AVG 播完时任务还在 completed=3 窗口，
            #   客户端自查不过（can not trigger 125426）。3 秒后由
            #   服务器补 125428（步3→4）+ 125426（AVG 29024 回王都）。
            if int(qid) == 254 and int(n) == 3 and int(tid) == 50125:
                schedule_q254_return(conn)
            # ★ ③⁹³（2026-10-20 用户实报 455 "点两次才出动画"）：
            #   无尾触发器的完成场景（_avg_tail_less，如 455 的
            #   12313/12314/12315/22316）客户端播完不会回报，旧逻辑只能等
            #   玩家再点一次走 between 分支。这里推完场景后服务器补推进，
            #   一次点击播一段。带任务动作/战斗的场景不能抢推（由触发器
            #   自己的 atype/battle 链路推进）。
            _tg3 = D.trigger(tid) or {}
            if (_avg and _avg_tail_less(_avg)
                    and not _tg3.get("_aQuestEnabled")
                    and not _tg3.get("_aBattleEnable")):
                advance_after(conn, qid, n)
                persist(conn)
                _log("> [任务 %s] 第 %s 步场景 AVG %s 无尾触发器 → 自动推进"
                     % (qid, n, _avg))
        else:
            advance_after(conn, qid, n)
    else:
        # 251 步 4 的 between 兜底（2026-10-13 晚）：s4 无点灯动作，正常由
        # after_story_battle(60251) 补 125109；旧档（如 15:42 循环后停在
        # completed=4/无 pending）点灯时直接补 125109（AVG 22131"撃退成功"
        # + 步 4→5），而不是静默跳到步 5 丢剧情。
        if qid == 251 and num == 4:
            D.fire_scene(conn, 125109)
            _log("> [任务 251] 点灯点 between-4 -> 补 125109（AVG 22131 + 步 4→5）")
            return True
        # 251 步 5 的 between 兜底（晚六修，用户："交换灯任务最后一步没办法回
        # 王都，点任务应该弹出是否回王都的提示"）：s5 交换场景（AVG 22132）播完
        # 后**再点一次灯** = 推进步 6（125135）+ 播 AVG 29024「それじゃ、街に
        # 戻るとするか」（经 125131 包装）→ 尾 59922 → design 的 DgnEnd 分支
        # 送回王都グランセル。实机实证：客户端不会自己上报 125131（自查 C3 s6
        # 在 s5 时点不过），回城必须由服务器驱动——这就是"没办法回王都"的根因。
        if qid == 251 and num == 5:
            advance_after(conn, qid, num)      # 125135 → 步 6
            D.fire_scene(conn, 125131)         # 「街に戻る」（AVG 29024）→ 59922 → 回王都
            _log("> [任务 251] 点灯点 between-5 -> 推 125135（步 6）+ 播「街に戻る」"
                 "（125131），随后送王都")
            return True
        # 2026-11-01 实机（quest 104 步2 拒绝出航后只能走任务页签）：
        # 该步完成场景 110428/AVG 20014 是带「やめる」分支的确认框；
        # 拒绝后客户端不发任何包，任务停在 between(completed=2)。再点同一
        # 光点原逻辑 advance_after 直接跳步3（跳过出航），必须重播确认。
        _rtid = D.scene_trigger_for_step(qid, num)
        _ravg = (int((D.trigger(_rtid) or {}).get("_aAvgId") or 0)
                 if _rtid else 0)
        if _rtid and _ravg and _avg_has_decline_option(_ravg):
            import time as _tr
            _tsr = conn.state.setdefault("scene_fire_ts", {})
            _kr = "opt_retry_%s_%s" % (qid, num)
            if _tr.time() - float(_tsr.get(_kr) or 0) < 2.0:
                return True              # 连点保护
            _tsr[_kr] = _tr.time()
            D.fire_trigger(conn, _rtid)
            conn.state.setdefault("quest_scene_guard", {})[str(qid)] = {
                "step": num, "ts": _tr.time(), "tid": _rtid, "avg": _ravg}
            _log("> [任务 %s] between-%s 重按 -> 重播确认场景 %s（AVG %s）"
                 % (qid, num, _rtid, _ravg))
            return True
        advance_after(conn, qid, num)   # between 态重按：把链子接上
        # 战斗后的第一次点击：推进下一步后，把下一步的"战斗后剧情"
        # （check 触发器=纯 AVG）直接播出来，避免"点了没反应"。
        _play_next_check_scene(conn, qid, num)
    return True


def on_district_event(conn, evid):
    """102 的四个街区事件 + 101 的公会 NPC，全在这里分派。

    5001 ミシェル（公会上，quest101 完成）
    5002 ミシェル（quest102 报告，step>=6）
    5003 ミシェル（quest102 接取，step 0/未接）
    5004/5005 駅前通り ミシェル/公会（quest102 进行中 → 出击准备面板）
    其它事件放行（返回 False 时 handlers 回默认应答）
    """
    if evid == 5001:
        return on_guild_michelle(conn)
    if evid == 5003:
        # 考点主线光点（icon 519）——101 完成后**全城唯一**的剧情图标
        # （SubSceneDistrict.CheckDistrictQuest：quest102 处于 Startable 时
        # 只放开 "enabled=0 / closed!=0" 的 5003；101 完成前点了没用）。
        # 点击 → 播考点场景 AVG 10003（trigger 110226：条件=101 完成+体力≥3；
        # 开头就是用户截图那句「試験場ってのは……ここですか？」）；场景末尾
        # 客户端发回 110227 → 接取 102 → design.exec_trigger 接取后弹准备
        # 面板 1001（"对话结束后弹出进入副本准备界面"）。
        # ⚠️ 旧逻辑（直接 ensure_started(102) 接取、不播场景）2026-10-10 撤。
        if not done(conn, Q101):
            if not started(conn, Q101):
                # 还没做过 101：先引导去公会把 101 开出来
                ensure_q101_started(conn)
            # 101 没完成时不存在"考试开场"；清掉可能残留的恢复标记
            # （GM 回档/重置后不会误跳过 102 的开场 AVG）。
            conn.state.pop("exam_intro", None)
            return False
        if started(conn, Q102) or done(conn, Q102):
            return True                  # 已接/已完成（此光点本应已不可见）
        import time as _t
        ts = conn.state.setdefault("scene_fire_ts", {})
        if _t.time() - float(ts.get("110226") or 0) < 30.0:
            return True                  # 防连点：场景播放期间重复点击忽略
        # ★ 2026-10-31 恢复路径（见 EXAM_INTRO_RETRY_SECONDS 注释）：
        #   已经点过一次 5003 → 说明上次 110226 推过但尾触发器 110227 没回来
        #   （客户端 AVG 丢队列/卡住）。这次点击时玩家已不在 AVG 里（AVG 面板
        #   会挡住城镇点击），直接走 110227 的服务器侧动作 = 接取 102 + 2s 后
        #   弹「出击准备」面板，不再重播 AVG。
        _intro = conn.state.get("exam_intro") or {}
        if float(_intro.get("fired_ts") or 0):
            conn.state.pop("exam_intro", None)
            ts["110226"] = _t.time()
            D.exec_trigger(conn, 110227)
            _log("> [任务 102] 考点光点 5003 重试：上次 AVG 未回报尾触发器，"
                 "直接接取 102 + 推送准备面板（不重播 AVG）")
            return True
        conn.state["exam_intro"] = {"fired_ts": _t.time(), "tries": 1}
        ts["110226"] = _t.time()
        D.fire_scene(conn, 110226)
        _log("> [任务 102] 考点光点 5003 -> 播考点场景 AVG 10003"
             "（trigger 110226；结尾 110227 接取 + 弹准备面板）")
        return True
    if evid in (5004, 5005):
        # ⚠️ 2026-10-10 撤销 5005 的 AVG 推送：它推的 trigger 5005 挂着
        # AVG 29018 =「クロスベル市行きのチケットは…出発しますか？」——
        # 实为"返回克洛斯贝尔市"的移动场景（strID 1007258 全域扫描定位；
        # 29019 =「よし！クロスベルに帰ろう！」同组），出现在考试准备时
        # 完全不对（用户实机截图报"不符合的剧情对话"）。
        # 这两个事件只负责把出击准备面板推出去。
        # ⚠️⚠️ 又修（同日深夜）：101 还没完成、102 也没接时，这个光点不该
        # 有任何反应——之前会 ensure_started(102) 直接提前接下认定试验 +
        # 弹出准备面板（用户实测：开局点它 = "不该出现的任务/面板"）。
        if not done(conn, Q101) and not started(conn, Q102):
            return False
        if not started(conn, Q102):
            ensure_started(conn)
        if step_of(conn, Q102) >= 1 and step_of(conn, Q102) < 6:
            fire_exam_prepare(conn)       # ★「选择/准备」面板在这里出现
        return True
    if evid == 5002:
        return on_guild_report(conn)
    if EXPLORE_EVENT_MIN <= evid <= EXPLORE_EVENT_MAX:
        return on_exploration_quest(conn, evid)
    return False


# ---------------------------------------------------------------------------
# 45001-45021：【探索】クエスト（"場所選択"里的探索地入口）
# ---------------------------------------------------------------------------

EXPLORE_EVENT_MIN = 45001
EXPLORE_EVENT_MAX = 45021


def _select_panel_trigger(qid, inst):
    """探索地入口「列表先行」触发器（panel_dungeon_select）。

    2026-10-15（用户："城镇中点这个图标应该先弹出探索地列表而不是直接到备战
    界面"）：原版 district_event 45xxx 点开的应是**探索地列表**——trigger
    6001-6021（_aPanelName=panel_dungeon_select，params=[instance,0,0]），
    玩家在列表里选段，客户端自己 LaunchPanel("panel_dungeon_prepare") 进备战。
    mock 之前直接推 trigger 200x（panel_dungeon_prepare）= 跳过列表直达备战。
    规则：优先 6000+(qid-10500)（与 200x 同尾号约定），实例号对不上/行缺失时
    按 instance 反查 6001-6021；都没有返回 0（调用方回退旧 prepare 触发器）。

    ⚠️ ③⁵⁹ 核对：21 条里 **6013（シギュン 10513）的原版 params 是 [13,0,0]**
    （疑为原数据笔误——prepare 2013=[23,5154]、城市 509→dungeon 23、
    dgn_instance_info[23]=シギュンの森 三处都指 23）→ 该条反查必落空，
    10513 走回退（200x prepare 直达，跳过列表）。到第四章实玩时若在意，
    可给客户端 design_8 打一行参数修正（同 shopfix 机制）——先记在这。
    """
    cands = []
    tid0 = 6000 + (int(qid) - 10500)
    if tid0 > 0:
        cands.append(tid0)
    if inst:
        # 反查只在有实例号时做——没实例号时乱挑一个列表触发器会开错探索地。
        for tid in range(6001, 6022):
            if tid not in cands:
                cands.append(tid)
    for tid in cands:
        t = D.trigger(tid) or {}
        if t.get("_aPanelName") != "panel_dungeon_select":
            continue
        p = t.get("_aPanelParams") or []
        if inst and p and int(p[0] or 0) != int(inst):
            continue
        return tid
    return 0


def _explore_section_rec(qid):
    """explore_sections.json 里该 105xx 任务的配置（instance/section/trigger/
    name/ap）——不是探索系任务返回 {}。on_exploration_quest 与 on_district_marker
    的"目的地光点＝进本"分支共用。"""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "explore_sections.json"), encoding="utf-8") as f:
            return json.load(f).get(str(qid)) or {}
    except (OSError, ValueError):
        return {}


_DAILY_SITES = None


def _daily_sites_data():
    """servers/daily_sites.json（build_daily_sites.py，③⁶⁸）：毎日討伐
    （type16，quest 20001-20019）→ {instance, site, tier, sections}。"""
    global _DAILY_SITES
    if _DAILY_SITES is None:
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "daily_sites.json"), encoding="utf-8") as f:
                _DAILY_SITES = json.load(f)
        except (OSError, ValueError):
            _DAILY_SITES = {}
    return _DAILY_SITES


def finish_daily_for_section(conn, section):
    """探索地通关钩子（dungeon 摸球时调）：清掉的 section 命中某个"进行中"
    的毎日討伐范围 → 把它推进到**全部步骤完成**（但**不完成本体**）。

    ③⁶⁸（2026-10-16 用户实报"毎日討伐接取后点下一步直接完成"）：完成必须
    来自真通关——点目的地光点只打开进本入口（见 on_district_marker）。
    ③⁷⁹f：只认**已接取**的日替（started）；没接过的任务通关后不受影响。
    ③⁷⁹i（2026-10-17 用户："利塔街道的每日还是通关以后就消失了，要改成由
    玩家完成最后一步，并同步到其他同类任务里"）：与 105xx 探索委托同一模型
    （见 dungeon._finish_explore_quest）——通关只推步骤（completed=stepCount、
    无 pending、status 仍 Pending = 3）→ 公会任务列表出现「報告」按钮，
    玩家点报告（S_QUEST 258 → complete + _triggerOnReward 102000x）才真正
    完成并拿奖励。旧实现直接 complete() → 任务立刻 Completed 并从列表消失
    （等级窗口也会关），玩家没有自己收尾的机会。"""
    out = []
    for qs, rec in _daily_sites_data().items():
        try:
            qid = int(qs)
            secs = [int(x) for x in (rec.get("sections") or [])]
        except (TypeError, ValueError):
            continue
        if int(section) not in secs:
            continue
        if started(conn, qid) and not done(conn, qid):
            n = pending_of(conn, qid)
            if not n:
                continue                     # 已全部完成（等报告），不重复推
            # ★ 2026-10-18 实机（太阳の砦 20008）：通关时只杀了 1/7 只
            #   100246，旧代码无条件 complete_step → 任务直接完成。日替的
            #   完成条件 = check 触发器的 _cQuestMob 计数（17008 =
            #   100246×7），通关本身不是条件。这里只做"计数已达标时的
            #   补推"（防 2s 定时器因重启丢失），未达标绝不动任务。
            if _finish_mob_step(conn, qid, n):
                out.append(qid)
                _log("> [每日讨伐] 通关 section %s -> quest %s 讨伐计数已达标，"
                     "完成第 %s 步（等待公会報告 258）" % (section, qid, n))
            else:
                _log("> [每日讨伐] 通关 section %s -> quest %s 讨伐条件未达成，"
                     "不完成（等待计数满足 check 触发器）" % (section, qid))
    return out


# ---------------------------------------------------------------------------
# 105xx【探索】委托：没点任务光点直接进本通关的落账兜底
# ---------------------------------------------------------------------------
_EXPLORE_SITES = None


def _explore_sections_all():
    """explore_sections.json（{qid: {instance, section, name, ...}}）。"""
    global _EXPLORE_SITES
    if _EXPLORE_SITES is None:
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "explore_sections.json"), encoding="utf-8") as f:
                _EXPLORE_SITES = json.load(f)
        except (OSError, ValueError):
            _EXPLORE_SITES = {}
    return _EXPLORE_SITES


def _explore_site_name(section):
    """section -> 探索地站点名（explore_runs.json 的 site）。"""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "explore_runs.json"), encoding="utf-8") as f:
            rec = json.load(f).get(str(int(section))) or {}
        return str(rec.get("site") or "")
    except (OSError, ValueError, TypeError):
        return ""


def finish_explore_for_section(conn, section):
    """探索地摸球通关的**兜底**落账（2026-10-19）。

    用户实报：quest 10512（巨石の砦・西区画・中級－１）按要求通关了却
    没完成——根因是玩家没点任务目的地光点，直接从探索地列表进本，
    `conn.state["explore_qid"]` 没被设置，dungeon._finish_explore_quest
    整段没跑。这里按**已通关 section**反查进行中的 105xx：
      * 目标 section 精确命中（如 10512 → 5136）；
      * 目标 section 是"站点入口"（1001-1008，如 10503 → 1003 南区画）
        时按站点名匹配（玩家清的是 5013-5021 任一区段都算）。
    只推步骤（与 _finish_explore_quest 同模型：completed=stepCount、
    无 pending、status 仍 Pending → 等公会報告），不直接 complete。"""
    out = []
    sec = int(section or 0)
    if not sec:
        return out
    site = _explore_site_name(sec)
    for qs, rec in _explore_sections_all().items():
        try:
            qid = int(qs)
            target = int(rec.get("section") or 0)
        except (TypeError, ValueError):
            continue
        if not started(conn, qid) or done(conn, qid):
            continue
        if not pending_of(conn, qid):
            continue                      # 已全部完成（等報告），不重复推
        match = (target == sec)
        if not match and 0 < target < 1010 and site:
            match = (str(rec.get("name") or "") == site)
        if not match:
            continue
        sc = int((D.quest(qid) or {}).get("_stepCount") or 1)
        if advance_window(conn, qid, sc):
            out.append(qid)
            _log("> [探索] 通关 section %s -> quest %s（%s）推完全部步骤"
                 "（未点任务光点进本，兜底落账；等待公会報告）"
                 % (sec, qid, rec.get("name") or ""))
    return out


# 注：2026-10-19 曾加过"_heal_explore_clears"（登录时把 dgn_cleared 里已有
# 通关记录、但仍停在步1的 105xx 自动补完）。用户随后要求把 10512 退回"未接
# 之前"、自己重玩——自动补完会在他重接后被重启触发、跳过剧情，故**撤销**。
# 以后同类问题只保留"摸球通关时按 section 兜底落账"（finish_explore_for_section）。


# ---------------------------------------------------------------------------
# ③⁷⁹f 毎日討伐（type16・_ dateCycle>0）周期复位
# ---------------------------------------------------------------------------
# 用户实报："リッター街道的每日任务还没接就消失了，通关完利塔就没了。"
# 实证：
#   * quest 20001-20019 全是 type16（QuestType.Daily），_expirable=1、
#     _dateCycle=1440（分钟）、_dateTimeZone=9、_dateStart=201608010600
#     ——即 JST 06:00 换日、每 24h 一期；
#   * 客户端 QuestUtil.GetStatus：服务器任务表里**有**条目就用它的 status；
#     没有才按设计表 _triggerOnQualify 现算。所以日替一旦被服务器记成
#     Completed，就永远不再出现——原版是每期由服务器复位（客户端
#     PlayerQuest.HandleResetCmd=517 收到后把条目删掉，GetStatus 回到
#     设计表现算 = 重新可接）。
#   * 本服之前没做周期复位 → 20001/20002/20004/20005/20006 全被永久
#     完成，日替整批消失（用户看到的就是这个）。
# 记账：conn.state["daily_cycle"] = {str(qid): 周期序号}。首次见到某任务只
# 记基线不复位（避免上线瞬间清档）；之后序号变化就把进行中/已完成条目
# 复位（删条目 + 推 517 Reset）。
_DAILY_CYCLE_ROWS = None


def _daily_cycle_rows():
    """[(qid, cycle_seconds, start_utc)] —— type16 且 _dateCycle>0 的任务。"""
    global _DAILY_CYCLE_ROWS
    if _DAILY_CYCLE_ROWS is None:
        rows = []
        for key, q in D.table("quest").items():
            try:
                qid = int(key)
                qt = int(q.get("_type") or 0)
                # ③⁷⁹f：type16 日替討伐；③⁸²：大乱闘 43001-43069
                # （type33・_dateCycle=1440）也按日复位（原版 5 枚/日）。
                if not (qt == 16 or (qt == 33 and 43001 <= qid <= 43069)):
                    continue
                cyc = int(q.get("_dateCycle") or 0)
                if cyc <= 0:
                    continue
                tz = int(q.get("_dateTimeZone") or 0)
                start = _dt.datetime.strptime(
                    str(q.get("_dateStart") or ""), "%Y%m%d%H%M").replace(
                        tzinfo=_dt.timezone(_dt.timedelta(hours=tz)))
                rows.append((int(key), cyc * 60, start))
            except (TypeError, ValueError):
                continue
        _DAILY_CYCLE_ROWS = rows
    return _DAILY_CYCLE_ROWS


def daily_quests_rollover(conn):
    """跨周期复位日替任务。返回复位的任务数（每次任务同步/接取前调用）。"""
    rows = _daily_cycle_rows()
    if not rows:
        return 0
    now = _dt.datetime.now(_dt.timezone.utc)
    book = conn.state.setdefault("daily_cycle", {})
    quests = conn.state.get("quests") or {}
    changed = False
    n = 0
    for qid, cyc_sec, start in rows:
        if now < start:
            continue
        idx = int((now - start).total_seconds() // cyc_sec)
        k = str(qid)
        prev = book.get(k)
        if prev is None:
            book[k] = idx               # 首次记账，不复位
            changed = True
            continue
        if int(prev) >= idx:
            continue
        book[k] = idx
        changed = True
        row = quests.get(k)
        if not row:
            continue
        st = int(row.get("status") or 0)
        if st not in (2, 3, 4):
            continue
        del quests[k]
        conn.state.pop("q%s" % qid, None)
        _push_quest(conn, 517, qid)     # Reset：客户端删条目 → 重新可接
        _log("> [每日讨伐] 第 %s 期 -> quest %s 复位（原状态 %s，%s）"
             % (idx, qid, st, D.quest_name(qid)))
        n += 1
    if changed:
        persist(conn)
    return n


# ---------------------------------------------------------------------------
# ③⁹⁴ 通用任务重置（GM 工具「任务重置」按主线/支线/每日分类）
# ---------------------------------------------------------------------------
# 与日替复位同一套语义：删除 quests 条目 + 推 517 Reset（客户端删条目，
# GetStatus 回到设计表现算 = 未接取）；另外清掉该任务全链的
# fired_interact_triggers（场景/板/推进触发器只播一次的记账），否则重玩时
# 剧情会被"已播"跳过。
# 奖励领取去重（granted_giftbox_triggers）**不回收**——避免重复发奖励；
# 需要重拿奖励时另行处理。
_RESET_TRIGGER_CACHE = None

# 任务关联表收不到的剧情链触发器（数据行里没有 _cQuestId/_aQuestId，
# 只有 _cQuestStatus）。重置时必须一并清出 fired_interact_triggers，
# 否则重玩会被"已播"跳过。
#   857：185732 = AVG 12725 的触发器（实机 2026-10-20 20:42，少播一段）。
_EXTRA_RESET_TRIGGERS = {857: {185732}}


def _quest_trigger_ids(qid):
    """该任务关联的全部触发器 id（_cQuestId/_aQuestId + quest 行字段）。"""
    global _RESET_TRIGGER_CACHE
    qid = int(qid)
    if _RESET_TRIGGER_CACHE is None:
        m = {}
        for key, t in D.table("trigger").items():
            try:
                tid = int(key)
            except (TypeError, ValueError):
                continue
            for f in ("_cQuestId", "_aQuestId"):
                try:
                    q = int(t.get(f) or 0)
                except (TypeError, ValueError):
                    continue
                if q:
                    m.setdefault(q, set()).add(tid)
        for key, q in D.table("quest").items():
            try:
                qid2 = int(key)
            except (TypeError, ValueError):
                continue
            s = m.setdefault(qid2, set())
            for f in ("_triggerOnBrowse", "_triggerOnQualify",
                      "_triggerOnReward"):
                try:
                    v = int(q.get(f) or 0)
                except (TypeError, ValueError):
                    continue
                if v:
                    s.add(v)
            for v in (q.get("_stepTriggersOnCheck") or []):
                try:
                    v = int(v or 0)
                except (TypeError, ValueError):
                    continue
                if v:
                    s.add(v)
        _RESET_TRIGGER_CACHE = m
    return set(_RESET_TRIGGER_CACHE.get(qid, set())) | set(
        _EXTRA_RESET_TRIGGERS.get(qid, ()))


def reset_quest(conn, qid):
    """把任意任务重置为未接取。返回统计信息（供 GM 日志）。"""
    qid = int(qid)
    quests = conn.state.setdefault("quests", {})
    old = quests.pop(str(qid), None)
    drop = _quest_trigger_ids(qid)
    # ★ 2026-10-26：重置 156 必须连带重置六个店铺子任务 25101-25106。
    #   旧版只清父任务 → 第2步的子任务仍是 Completed，客户端不画店面光点，
    #   父任务永远停在 step2（用户实报"连任务点都没了"）。
    _child_ids = Q156_SHOPS if qid == 156 else ()
    for _cq in _child_ids:
        try:
            drop |= _quest_trigger_ids(_cq)
        except Exception:
            pass
    fired = conn.state.get("fired_interact_triggers") or []
    kept, removed = [], []
    for x in fired:
        try:
            n = int(x)
        except (TypeError, ValueError):
            kept.append(x)
            continue
        if n in drop:
            removed.append(n)
        else:
            kept.append(x)
    conn.state["fired_interact_triggers"] = kept
    # 该任务的运行时草稿键（q455_story / q101 等）
    for k in list(conn.state.keys()):
        if k == "q%s" % qid or k.startswith("q%s_" % qid):
            conn.state.pop(k, None)
    for gk in ("quest_scene_guard", "post_battle_guard"):
        g = conn.state.get(gk)
        if isinstance(g, dict):
            g.pop(str(qid), None)
    for _cq in _child_ids:
        quests.pop(str(_cq), None)
        conn.state.pop("q%s" % _cq, None)
        for gk in ("quest_scene_guard", "post_battle_guard"):
            g = conn.state.get(gk)
            if isinstance(g, dict):
                g.pop(str(_cq), None)
        _push_quest(conn, 517, _cq)  # Reset 子任务
    if qid == 156:
        conn.state.pop("q156_shop_wait", None)
    _push_quest(conn, 517, qid)     # Reset：客户端删条目 → 重新可接
    # 2026-10-20（用户"回退 606 验证 607 会不会自然出现"）：重置后立刻
    # 全量重同步，让面板按新状态重算。否则客户端手里还留着上一个 512 里
    # status=2 的后续任务，看起来像被服务器强制调出来。
    _push_resync(conn)
    persist(conn)
    info = {"qid": qid, "old": old,
            "fired": sorted(set(removed)), "triggers": len(drop)}
    _log("> [任务重置] %s（%s）：原=%s，清 fired %s 条，关联触发器 %d 个"
         % (qid, D.quest_name(qid), (old or {}).get("status"), len(info["fired"]),
            len(drop)))
    return info


def _fire_explore_entry(conn, inst):
    """打开指定实例的探索地列表（选择面板 600x；按 instance 反查）。"""
    tid = _select_panel_trigger(0, inst)
    if tid:
        D.fire_trigger(conn, tid)
    return tid


def on_exploration_quest(conn, evid, qid=0):
    """点了探索地（district_event 45xxx）：接对应 105xx 任务 + 推探索地列表。

    数据考证（终版表，v2）：
        district_event 45001-45021 的 _quest_id = 10501-10521；
        每个任务 105xx 的出击准备触发器 = trigger 2000+xx（设计表自己的编号
        约定：browse=203xx、奖励=10105xx、准备=200x 三条序列同尾号），
        params = [instance, section] —— 例 10505 -> 2005 -> [12, 5031]
        ジオフロントB区画・中級-1。**不再统一兜底考试场**（用户点名）。
    ⑮⁵（2026-10-15）：点图标改为先推 **600x（panel_dungeon_select）**——
    客户端弹出探索地列表（按 instance 全 section），选段 → 备战 → 出击。
    实例号对不上表时回退旧 prepare 触发器（行为同以前）。
    instance/section 存进 conn.state 作兜底：出击面板和进本楼层都按实际选择取。
    完成链路：dungeon._on_entrance 最后一层摸球 -> _finish_explore_quest
    （只推步骤，任务留到公会「報告」258 才 complete；2026-10-17 修）。

    ③⁷⁴（Tsukamotoshio review）：可接收调用方已解析的 qid（on_district_marker
    的查表带 world_event 回退）；未传时内部按 district_event→world_event 顺次
    回退，避免"仅存在于 world_event 表的目的地光点"解析失败。
    """
    if not qid:
        row = D.district_event(evid) or D.world_event(evid) or {}
        qid = int(row.get("_quest_id") or 0)
    if not qid:
        return False
    if not done(conn, qid):
        start(conn, qid)                 # 已接过就跳过
    conn.state["explore_qid"] = qid
    rec = _explore_section_rec(qid)
    inst = int(rec.get("instance") or 0)
    sec = int(rec.get("section") or 0)
    trig = int(rec.get("trigger") or 0)
    if inst:
        conn.state["dungeon_instance"] = inst
    if sec:
        conn.state["dungeon_section"] = sec
    # ★ 2026-10-26：客户端实例列表有缓存（HasList 为真就不再发 GetList）。
    #   点任务光点/接取 105xx 时主动推一份最新列表，见 dungeon.push_instance_list_all。
    try:
        import dungeon as _DG
        _DG.push_instance_list_all(conn, inst)
    except Exception:
        pass
    sel = _select_panel_trigger(qid, inst)
    fire = sel or trig or EXAM_PREPARE_TRIGGER
    D.fire_trigger(conn, fire)
    _log("> [探索] 事件 %s -> quest %s（%s），触发器=%s [inst %s, sec %s %s]"
         % (evid, qid, D.quest_name(qid), fire, inst, sec, rec.get("name") or ""))
    return True
