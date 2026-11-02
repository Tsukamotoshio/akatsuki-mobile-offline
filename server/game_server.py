"""
Mock 游戏服务器（Titan 协议）。

已实现：
  - type 121 登录 -> login_reply(success)
  - 推送 PlayerSessionClientCmd(1) NotifySessionEstablished
  - 心跳 PlayerSessionServerCmd(16) -> PlayerSessionClientCmd(17)
  - 登录后 sync 场景的 28 个同步请求应答（见 handlers.py）

运行： python game_server.py
"""
import os
import socket
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# 2026-10-16：stdout 重定向到日志文件时按系统编码（cp936）编码，含 '・'
# 等非 GBK 字符的日志行会 UnicodeEncodeError **打断整个 RPC 处理器**
# （21:53 版在 S_DUNGEON GetList 上连崩 3 次：探索列表响应后的日志行把
# 处理器炸了）。统一切 UTF-8 + 编码错误用替代字符——日志永不再炸流程。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import titan as T
import rpc_ids as R
import handlers as H
import battle as B

BASEDIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGDIR = os.path.join(BASEDIR, "logs")
os.makedirs(LOGDIR, exist_ok=True)
LOG_PATH = os.path.join(LOGDIR, "game_server.log")
RPC_LOG_PATH = os.path.join(LOGDIR, "rpc_received.log")

# GM 邮件模板（2026-10-21 用户第 2 条）：
#   servers/mail_template.json，可随时改；**下一次 GM 发邮件即生效**（无需重启）。
#   字段 format / subject / sender / content；format = 设计表 mail 行 id，
#   决定客户端 Mail.Type 与发件人显示（1-4=Type1 角色 / 5=Type3 運営チーム /
#   6=Type4 自定义但不可领取）；sender 仅 Type4 使用。
#   content 里的 {summary} 会替换成附件摘要（如「物品{...}」「角色{...}」）。
MAIL_TEMPLATE_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "mail_template.json")


def mail_template():
    import json as _json
    default = {"subject": "プレゼント", "sender": "運営チーム",
               "content": "GM からのプレゼントです。", "format": 1}
    try:
        with open(MAIL_TEMPLATE_PATH, encoding="utf-8") as f:
            d = _json.load(f)
    except (OSError, ValueError):
        return default
    for k in ("subject", "sender", "content"):
        v = d.get(k)
        if isinstance(v, str) and v:
            default[k] = v
    # format = 设计表 mail 行 id：决定客户端 Mail.Type 与发件人显示
    # （1-4=Type1 角色发件人 / 5=Type3 運営チーム / 6=Type4 自定义）。
    try:
        fmt = int(d.get("format") or 1)
    except (TypeError, ValueError):
        fmt = 1
    if fmt > 0:
        default["format"] = fmt
    return default

# ---- 活跃连接登记表："手动触发"用（试玩时没法点鼠标，只能从服务端推）----
ACTIVE_LOCK = threading.Lock()
ACTIVE_CONNS = []

# 试玩辅助：在 stageA 目录下建这个文件，服务端就会给所有已登录连接推一场 StartBattle
TRIGGER_FILE = os.path.join(BASEDIR, "battle_now.txt")
# 同理，推一次"进入副本"（用来验证副本入口，不用点鼠标）
DUNGEON_TRIGGER_FILE = os.path.join(BASEDIR, "dungeon_now.txt")
# 推一条任务命令。文件内容是命令，形如：
#     start 102      -> 把任务 102 置为已接取（发 Start 513）
#     complete 102   -> 置为已完成（发 Complete 514）
#     abort 102      -> 移除（回 Abort 516）
#     reset 102      -> 重置为未接取（删条目 + 清该任务已播场景 + 发 Reset 517）
# 空文件 = 给"下一个主线"执行 start。用来验证"主线进度解锁城镇菜单"这条假设。
QUEST_TRIGGER_FILE = os.path.join(BASEDIR, "quest_now.txt")
# 剧情机（quests.py）调试触发器。文件内容是命令：
#     michelle         -> 完成 101 + クロエ入队（= 玩家在公会点了ミシェル）
#     accept102        -> 接任务 102（= start；录像演示用）
#     start            -> 接任务 102
#     enter            -> 发 trigger 50012（客户端自己进考试场）
#     kill [group]     -> 模拟打赢一只怪（默认 3661 杂兵）
#     killboss         -> 模拟打赢猟兵 Boss（3664, cls=2）
#     plate [launch]   -> 模拟踩绿板（默认 5004）
#     report           -> 模拟回协会报告（第 6 步才生效）
#     nextfloor        -> 发 257 + GM dgn next：不摸球直接切下一层（调试）
#     finish           -> 直接推副本结算（259 Complete -> 回城，调试）
#     step             -> 只打印当前剧情步骤
STORY_TRIGGER_FILE = os.path.join(BASEDIR, "story_now.txt")

# GM 调试指令：文件内容是命令，形如：
#     exp 1000     -> 玩家等级经验 +1000（自动升级，推 513 实时刷新 UI/解锁条件）
#     lv 60        -> 直接设定玩家等级（经验清零）
#     mira 5000    -> 米拉设为 5000        bc 2000000 -> BC
#     sepith 1000  -> 七曜石/耀晶片(32-38) 全部设为 1000
#     friend 500   -> 友情
# 生效后文件被服务器删除；要再来一次就再写一次（支持连点）。
GM_TRIGGER_FILE = os.path.join(BASEDIR, "gm_now.txt")
# wa148：战斗工具「读取当前属性」的应答文件（GM 指令 livestats <req> 写入）。
# ⚠️ 必须放 servers/（BASEDIR 是 stageA 根，旧版写到了 stageA/live_stats.json，
# 工具在 servers/ 找不到；工具同时兼容读两处）。
LIVE_STATS_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "live_stats.json")

HOST = "127.0.0.1"
PORTS = [22700, 22701]
# 客户端升级到终版 1.9.6-213839 后，版本串必须一致（info.txt 里是
# Server Compatibility: ExactVersion）。旧客户端时期是 1.9.6-106293。
SERVER_VERSION = "1.9.6-213839"

_print_lock = threading.Lock()


def log(line: str, also_file=LOG_PATH):
    stamp = time.strftime("%H:%M:%S")
    text = f"[{stamp}] {line}"
    with _print_lock:
        print(text, flush=True)
        with open(also_file, "a", encoding="utf-8") as f:
            f.write(text + "\n")


RPC_LOG_LOCK = threading.Lock()


def log_rpc(text: str):
    with RPC_LOG_LOCK:
        with open(RPC_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(text + "\n")


class Conn(threading.Thread):
    def __init__(self, sock: socket.socket, addr):
        super().__init__(daemon=True)
        self.sock = sock
        self.addr = addr
        self.rc4_in = T.RC4(T.KEY_C2S)
        self.rc4_out = T.RC4(T.KEY_S2C)
        self.buf = bytearray()
        self.logged_in = False
        self.state = {}                 # 这个连接上的会话状态
        with ACTIVE_LOCK:
            ACTIVE_CONNS.append(self)

    # ---------- 发送 ----------
    def send(self, msg_type: int, body: bytes):
        self.sock.sendall(T.frame(msg_type, body, self.rc4_out))

    def push(self, index: int, uint32=None, uint64=None, sint32=None, strings=None):
        """推送一条 RPC。uint32/uint64/sint32/strings 都是"桶列表"，
参数个数必须和客户端的 ClientCmdRT 里的形状一一对应（空桶也要占位）。"""
        rpc = T.encode_rpc(index, uint32=uint32, uint64=uint64,
                           sint32=sint32, strings=strings)
        self.send(T.MSG_RPC, T.encode_client_rpc(rpc))

    # ---------- 接收 ----------
    def run(self):
        log(f"连接建立 {self.addr}")
        try:
            while True:
                data = self.sock.recv(65536)
                if not data:
                    break
                self.buf += self.rc4_in.crypt(data)
                self.drain()
        except Exception as e:
            log(f"连接异常 {self.addr}: {type(e).__name__} {e}")
        finally:
            log(f"连接关闭 {self.addr}")
            with ACTIVE_LOCK:
                if self in ACTIVE_CONNS:
                    ACTIVE_CONNS.remove(self)
            try:
                self.sock.close()
            except Exception:
                pass

    def drain(self):
        while len(self.buf) >= 4:
            chk, mtype = self.buf[0], self.buf[1]
            size = (self.buf[2] << 8) | self.buf[3]
            expect = (((mtype * 3 + size) % T.CHKSUM_MOD) ^ T.CHKSUM_KEY) & 0xFF
            if chk != expect:
                log(f"帧头校验失败: got 0x{chk:02x} expect 0x{expect:02x}")
                self.sock.close()
                return
            if len(self.buf) < 4 + size:
                return
            body = bytes(self.buf[4:4 + size])
            del self.buf[:4 + size]
            self.handle(mtype, body)

    def handle(self, mtype: int, body: bytes):
        if mtype == T.MSG_LOGIN:
            cmd, login, _ = T.parse_client(body)
            log(f"< 登录请求 cmd={cmd} user={login['username']!r}"
                f" pass_len={len(login['password'])} json={login['json_data']!r}")
            self.send(T.MSG_LOGIN, T.encode_client_login_reply(True, 0))
            log("> 登录应答 success=True")
            self.logged_in = True
            # 把上次的任务进度装回来（save_state.json；没有就全新开始）
            try:
                import quests as Q2
                Q2.restore(self)
            except Exception as e:
                log(f"! 恢复任务存档失败: {type(e).__name__} {e}")
            # 2026-10-22：历史残留的角色等级/潜在力/旧回路一次性自愈
            # （抽到 62105 显示 Lv30 / 潜在力+8 / 旧 M 石英效果）。
            try:
                import player_data as PDh
                _healed = PDh.heal_stale_role_state(self)
                if _healed:
                    log("> [角色] 修复历史残留进度：%d 个角色重置为初始状态"
                        % _healed)
            except Exception as e:
                log(f"! 角色进度自愈失败: {type(e).__name__} {e}")
            self.push(R.C_SESSION,
                      uint32=[[1], []],
                      uint64=[[0]],
                      strings=[[SERVER_VERSION]])
            log(f"> RPC PlayerSessionClientCmd(NotifySessionEstablished) ver={SERVER_VERSION}")
        elif mtype == T.MSG_QUEUE:
            log(f"< 排队消息 {body.hex()}")
        elif mtype == T.MSG_RPC:
            _, _, rpcs = T.parse_client(body)
            for r in rpcs:
                self.on_rpc(r)
        else:
            log(f"< 未知消息类型 {mtype}: {body[:64].hex()}")

    def on_rpc(self, r):
        u32, u64, s32, strs = T.rpc_buckets(r)
        idx = r["index"]
        desc = (f"idx={idx} ({R.send_name(idx)}) u32={u32} u64={u64} "
                f"s32={s32} str={strs}")
        log(f"< RPC {desc}")
        log_rpc(desc)

        fn = H.HANDLERS.get(idx)
        if fn is None:
            return
        try:
            fn(self, u32, u64, s32, strs)
        except Exception as e:
            log(f"! 处理 {R.send_name(idx)} 出错: {type(e).__name__} {e}")


def listener(port: int):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((HOST, port))
    srv.listen(16)
    log(f"游戏服监听 {HOST}:{port}")
    while True:
        try:
            s, a = srv.accept()
        except OSError:
            break
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        Conn(s, a).start()


# GM 测试战斗参数（2026-10-12 深夜12）：battle_now.txt 触发时如果这个文件
# 存在，就按它组敌人（battle <role> [hp] [cp] [count] [art_rate] 指令也会写它）。
#     {"role": 7507, "hp": 99999, "enemy_cp": 95, "count": 1}
#     art_rate（③⁶³，可省）= 敌方アーツ概率覆盖：1.0 = 每回合都咏唱
BATTLE_SPEC_FILE = os.path.join(BASEDIR, "battle_spec.json")
# 测试战斗（GM 背景下拉 battlescene 推送）固定血量。
# 2026-10-17 用户要求 20000 → 999999：用于验证爆雷符即死（一下打不死才看得到 fx）。
TEST_BATTLE_HP = 999999
# battle_scene 设计表里 normal_music=0 的场景（实读 design_1：246 行只有这一个）。
# 用这些背景测试时"战斗音乐不变"是原版数据如此（环境音延续），不是 GM 通道问题。
BSCENE_NO_BATTLE_BGM = {10}     # scene 10 = bb_scene_b03


def _load_battle_spec():
    import json as _j
    try:
        with open(BATTLE_SPEC_FILE, encoding="utf-8") as f:
            spec = _j.load(f)
            return spec if isinstance(spec, dict) else {}
    except (OSError, ValueError):
        return {}


def _test_enemy_role_data(spec, rid, index=1):
    """测试战斗用完整 RoleData（enemy_roles）。

    走 enemy_roles 才能让客户端 HP 条显示自定义 MaxHp（普通 mob_ids 克隆
    会用设计表 HP）。attribute 必须给全：LuaTableConverter 会替换整个字典，
    缺键会在 SetBattleRole/属性 getter 里 KeyNotFoundException。

    index：同 role 多只敌人时的序号（从 1 起）；uid 必须唯一，否则
    客户端状态池/血条会把多只怪当成同一个单位。
    """
    import challenge as CH
    hp = float(spec.get("hp") or 1000.0)
    data = CH._enemy_role_data(int(rid), hp, hp)
    data["level"] = int(spec.get("lv") or 40)
    data["uid"] = ("test-enemy-%d" % int(rid) if int(index) <= 1
                   else "test-enemy-%d-%d" % (int(rid), int(index)))
    attr = data["attribute"]
    attr["3"] = float(spec.get("ep") or 0)          # Ep
    attr["4"] = float(spec.get("max_ep") or spec.get("ep") or 0)
    for k, key in ((6, "str"), (7, "def"), (8, "ats"), (9, "adf"),
                   (10, "spd"), (11, "mov"), (12, "dex"), (13, "agl"),
                   (14, "rng")):
        v = spec.get(key)
        if v is not None:
            attr[str(k)] = float(v)
    attr["5"] = float(spec.get("enemy_cp") or 100)
    data["crafts"] = [int(x) for x in (spec.get("enemy_crafts") or [])]
    data["arts"] = []
    sc = int(spec.get("enemy_scraft") or 0)
    if sc:
        data["defaultScraft"] = sc
    return data


def _gm_test_mobs(spec):
    """把 battle_spec.json 变成 mobs 定义；没 spec 返回 None（默认组）。

    role 的普攻/速度/S技从 battle.role_battle_info()（离线导表）取，
    spec 里显式给了就优先。hp_override 让 99999 直接进敌人血量账本。
    """
    if not spec or not spec.get("role"):
        return None
    rid = int(spec["role"])
    n = max(1, int(spec.get("count") or 1))
    tab = B.role_battle_info().get(str(rid)) or {}
    spd = float(spec.get("spd") or tab.get("spd") or B.DEFAULT_ROLE_SPD)
    atk = int(spec.get("atk") or tab.get("atk") or B.MOB_ATK_SKILL)
    sc = spec.get("scraft")
    if sc is None:
        # 测试战斗工具写的是 enemy_scraft；旧版只认 scraft → mobs["scrafts"]
        # 变成 [0]，敌方抢S/連撃池排除 S技都会失效。
        sc = spec.get("enemy_scraft")
    sc = int(sc) if sc is not None else int(tab.get("scraft") or 0)
    hp = float(spec.get("hp") or tab.get("hp") or 100.0)
    mobs = {
        "roles": [rid] * n,
        "uids": ["gmt-%d-%d" % (rid, i + 1) for i in range(n)],
        "group": int(spec.get("group") or 1),
        "lv": int(spec.get("lv") or 1),
        "spds": [spd] * n,
        # ③⁸⁸：GM 测试战斗的 SPD 是**写死覆盖**（battle._client_base_spd
        # 优先读它；普通战斗仍走客户端怪物公式）
        "spd_override": True,
        "hps": [hp] * n,
        "atk": atk,
        "atk_list": [atk] * n,
        "scrafts": [sc] * n,
        "hp_override": bool(spec.get("hp_override", True)),
    }
    # ③⁸⁶（2026-10-21 用户："gm工具增加测试战斗怪物属性设定"）：
    # DEF/ADF 是**每只怪**的覆盖数组（battle.player_damage 会优先读
    # spec["defs"]/["adfs"]）。GM 工具写 battle_spec.json 的 def/adf 后，
    # 玩家对这只怪的伤害就用写死的防御值计算。
    if spec.get("def") is not None:
        mobs["defs"] = [float(spec["def"])] * n
    if spec.get("adf") is not None:
        mobs["adfs"] = [float(spec["adf"])] * n
    # ③⁸⁷：STR/ATS 也进 spec（当前敌方伤害仍是百分比模型，这两个值先供
    # 测试工具展示/后续公式使用；不会影响现有敌方伤害）。
    if spec.get("str") is not None:
        mobs["strs"] = [float(spec["str"])] * n
    if spec.get("ats") is not None:
        mobs["atss"] = [float(spec["ats"])] * n
    # 2026-10-22 用户第 2 条：测试战斗怪物属性补 AGL/DEX/RNG/MOV。
    # 数组名与 _hit_attr 的读取键对应（12/13/14/11）。
    for _key, _arr in (("dex", "dexs"), ("agl", "agls"),
                       ("rng", "rngs"), ("mov", "movs")):
        if spec.get(_key) is not None:
            mobs[_arr] = [float(spec[_key])] * n
    if spec.get("enemy_cp") is not None:
        mobs["enemy_cp"] = int(spec["enemy_cp"])
    if spec.get("enemy_art_rate") is not None:
        # ③⁶³：测试战斗可强制アーツ概率（缺省 0.35 → 1.0 = 每回合都咏唱）
        mobs["enemy_art_rate"] = float(spec["enemy_art_rate"])
    if spec.get("enemy_craft_rate") is not None:
        # ③⁸⁹：战技倾向（与アーツ率对应）；1.0 = 有可用战技时必定使用
        mobs["enemy_craft_rate"] = float(spec["enemy_craft_rate"])
    if spec.get("rengeki_rounds") is not None:
        # 2026-10-22：連撃演出预算（0=全部 Hit 逐轮演；默认 2）
        mobs["rengeki_rounds"] = int(spec["rengeki_rounds"])
    if isinstance(spec.get("resist"), dict):
        # ③⁹¹：测试工具勾选的异常抗性 {status_id: 概率%}（绝对覆盖）
        mobs["resist"] = {str(int(k)): float(v)
                          for k, v in spec["resist"].items()}
    if spec.get("scene"):
        # 测试战斗·背景预览（battlescene bNN，2026-10-16）：battle_scene id 覆盖。
        mobs["scene"] = int(spec["scene"])
    # 2026-10-22 用户第 2 条：敌方 AI 也要能用到 RoleData 的战技组。
    # mob_skills.json 里 62112 的 crafts 是空的（玩家角色），以前只把列表
    # 塞进 RoleData（客户端菜单/预载），AI 永远选不到战技。
    if spec.get("enemy_crafts"):
        mobs["enemy_crafts"] = [int(x) for x in spec["enemy_crafts"]]
    # 2026-10-22：测试战斗工具给敌人挂被动 / 完整 RoleData
    if spec.get("enemy_passives"):
        mobs["enemy_passives"] = [int(x) for x in spec["enemy_passives"]]
    if spec.get("enemy_statuses"):
        mobs["enemy_statuses"] = list(spec["enemy_statuses"])
    if spec.get("enemy_role_data"):
        mobs["client_mob_ids"] = []
        mobs["total_mob_ids"] = [int(rid)]
        # 2026-10-22 用户第 3 条：count>1 时每只敌人都要一份 RoleData
        # （uid 唯一），旧版只发 1 份 → 客户端永远只有 1 只敌人。
        mobs["enemy_roles"] = [
            _test_enemy_role_data(spec, int(rid), i + 1)
            for i in range(n)]
    return mobs


def command_watcher():
    """盯住两个触发文件，文件一出现就给所有已登录连接推一次对应流程。

    打一场战斗：      echo x > battle_now.txt
    直接进一个副本：  echo x > dungeon_now.txt

合成鼠标输入不稳定（见 README 的"试玩记录"），所以这两条路都得能
从服务端直接发起，不然没法无人值守地验证。
"""
    while True:
        if os.path.exists(TRIGGER_FILE):
            try:
                os.remove(TRIGGER_FILE)
            except OSError:
                pass
            _spec = _load_battle_spec()
            _mobs = _gm_test_mobs(_spec)
            with ACTIVE_LOCK:
                targets = [c for c in ACTIVE_CONNS if c.logged_in]
            if not targets:
                log("! 收到战斗触发，但没有已登录的连接")
            for c in targets:
                try:
                    B.run_auto_battle(c, _mobs)
                    if _mobs:
                        log(f"> 推送 StartBattle(测试spec) -> {c.addr}"
                            f"  role={_spec.get('role')} hp={_spec.get('hp')}"
                            f" cp={_spec.get('enemy_cp')} n={_spec.get('count', 1)}")
                    else:
                        log(f"> 推送 StartBattle -> {c.addr}  (scene_id={B.BATTLE_SCENE_ID},"
                            f" mob_group={B.MOB_GROUP_ID}, mobs={B.DEFAULT_MOB_IDS})"
                            f"  [自动接 StartTurn/EndBattle/EndReward]")
                except Exception as e:
                    log(f"! 推送 StartBattle 失败: {type(e).__name__} {e}")

        if os.path.exists(DUNGEON_TRIGGER_FILE):
            try:
                os.remove(DUNGEON_TRIGGER_FILE)
            except OSError:
                pass
            import dungeon as D
            with ACTIVE_LOCK:
                targets = [c for c in ACTIVE_CONNS if c.logged_in]
            if not targets:
                log("! 收到副本触发，但没有已登录的连接")
            for c in targets:
                try:
                    inst = D.DEFAULT_INSTANCE
                    sec = D.DEFAULT_FLOOR["section"]
                    # 先补一份实例列表，再发 GM 命令让客户端自己发 EnterGame
                    # （它会注册事件监听，之后 EnterGame 发的 cmd 0 才接得上 256）
                    D.push_instance_list(c, inst)
                    D.push_gm_enter(c, inst, sec)
                    log(f"> 推送 GM 命令 dgn enter {inst} {sec} -> {c.addr}"
                        f"  (floorName={D.DEFAULT_FLOOR['name']})")
                except Exception as e:
                    log(f"! 推送 EnterDungeon 失败: {type(e).__name__} {e}")

        if os.path.exists(QUEST_TRIGGER_FILE):
            try:
                with open(QUEST_TRIGGER_FILE, encoding="utf-8") as f:
                    text = f.read().strip()
            except OSError:
                text = ""
            try:
                os.remove(QUEST_TRIGGER_FILE)
            except OSError:
                pass
            parts = text.split()
            verb = parts[0].lower() if parts else "start"
            qid = int(parts[1]) if len(parts) > 1 else 102
            with ACTIVE_LOCK:
                targets = [c for c in ACTIVE_CONNS if c.logged_in]
            for c in targets:
                try:
                    if verb == "start":
                        H.push_quest_start(c, qid)
                    elif verb == "complete":
                        H.push_quest_complete(c, qid)
                    elif verb == "abort":
                        H.push_quest_abort(c, qid)
                    elif verb == "reset":
                        import quests as Q2
                        _info = Q2.reset_quest(c, qid)
                        log(f"> 任务命令 reset {qid} -> {c.addr}：{_info}")
                        continue
                    log(f"> 任务命令 {verb} {qid} -> {c.addr}")
                except Exception as e:
                    log(f"! 任务命令失败: {type(e).__name__} {e}")

        if os.path.exists(STORY_TRIGGER_FILE):
            try:
                with open(STORY_TRIGGER_FILE, encoding="utf-8") as f:
                    # lstrip(BOM)：PowerShell Set-Content -Encoding UTF8 会带
                    # BOM，verb 变成 "﻿report" 不匹配任何分支（实机踩过）。
                    text = f.read().strip().lstrip("\ufeff").strip()
            except OSError:
                text = ""
            try:
                os.remove(STORY_TRIGGER_FILE)
            except OSError:
                pass
            parts = text.split()
            verb = parts[0].lower() if parts else "step"
            arg = parts[1] if len(parts) > 1 else ""
            import quests as Q2
            with ACTIVE_LOCK:
                targets = [c for c in ACTIVE_CONNS if c.logged_in]
            for c in targets:
                try:
                    if verb == "start" or verb == "accept102":
                        Q2.ensure_started(c)
                    elif verb == "michelle":
                        # = 玩家去公会找ミシェル：接 101（若没接）→ 完成 101 + クロエ入队
                        Q2.on_guild_michelle(c)
                    elif verb == "prepare":
                        Q2.fire_exam_prepare(c)
                    elif verb == "enter":
                        Q2.enter_exam(c)
                    elif verb == "kill":
                        Q2.on_kill(c, int(arg) if arg else 3661, 0)
                    elif verb == "killboss":
                        Q2.on_kill(c, 3664, 2)
                    elif verb == "plate":
                        Q2.on_plate(c, int(arg) if arg else 5004)
                    elif verb == "report":
                        Q2.on_guild_report(c)
                    elif verb == "avg":
                        # 调试：直接播某个触发器挂的 AVG，例如 `avg 50015`
                        # 回放考试场遭遇对话（AVG 20003）。不做条件检查，
                        # 专门用来回看已经错过的场景。
                        import design as D3
                        D3.fire_trigger(c, int(arg) if arg else 0)
                        log(f"> 直接播触发器 {arg}（AVG 回放）")
                    elif verb == "nextfloor":
                        # 调试：不摸关底球，直接切下一层（发 257 + GM dgn next）
                        import dungeon as D
                        idx = c.state.get("dungeon_floor_idx", 0)
                        nxt = D.floor_at(idx + 1)
                        if nxt:
                            c.state["dungeon_floor_idx"] = idx + 1
                            D.push_next_floor(c, nxt)
                            D.push_gm_next(c)
                        else:
                            log("! 已经是最后一层")
                    elif verb == "finish":
                        # 调试：直接推副本结算（259 Complete -> 回城）
                        import dungeon as D
                        D.push_reward(c, D.GAME_COMPLETE)
                    log(f"> 剧情命令 {verb} {arg} -> {c.addr}（现在第 {Q2.step(c)} 步）")
                except Exception as e:
                    log(f"! 剧情命令失败: {type(e).__name__} {e}")

        if os.path.exists(GM_TRIGGER_FILE):
            try:
                with open(GM_TRIGGER_FILE, encoding="utf-8") as f:
                    text = f.read().strip().lstrip("\ufeff").strip()
            except OSError:
                text = ""
            try:
                os.remove(GM_TRIGGER_FILE)
            except OSError:
                pass
            parts = text.split()
            verb = parts[0].lower() if parts else ""
            import leveling as LV
            with ACTIVE_LOCK:
                targets = [c for c in ACTIVE_CONNS if c.logged_in]
            if not targets:
                log("! 收到 GM 指令，但没有已登录的连接")
            for c in targets:
                try:
                    if verb in ("exp", "addxp") and len(parts) > 1:
                        n = int(parts[1])
                        ups = LV.grant(c, n)
                        extra = f"，升级 {ups} 次" if ups else ""
                        log(f"> GM: 玩家经验 +{n} -> Lv{LV.level_of(c)}"
                            f"（xp {LV.xp_of(c)}{extra}）-> {c.addr}")
                    elif verb in ("lv", "setlv") and len(parts) > 1:
                        LV.set_level(c, int(parts[1]))
                        log(f"> GM: 玩家等级设为 Lv{LV.level_of(c)} -> {c.addr}")
                    elif verb in ("mira", "bc", "friend", "sepith") and len(parts) > 1:
                        import currency as C
                        n = int(parts[1])
                        if verb == "sepith":
                            for t in range(32, 39):
                                C.set_value(c, t, n)
                            log(f"> GM: 七曜石/耀晶片(32-38) 全设为 {n} -> {c.addr}")
                        else:
                            t = {"bc": 1, "mira": 16, "friend": 48}[verb]
                            C.set_value(c, t, n)
                            log(f"> GM: 货币 {t} 设为 {n} -> {c.addr}")
                    elif verb == "ap":
                        # 体力/AP 补满：`ap` 无参 = 每类补到**自己的上限**
                        # （2026-10-13 晚⑦：各类型上限不同了——イベントの鍵=3、
                        #   Arena=8…，不再统一 100）；`ap <N>` = 全部设为 N。
                        import energy as E
                        n = int(parts[1]) if len(parts) > 1 else None
                        E.fill_all(c, n)
                        log(f"> GM: 体力(AP) {'全部补满' if n is None else '全部设为 %s' % n} -> {c.addr}")
                    elif verb == "bubble":
                        import quests as Q3
                        got = Q3.exam_flags_apply(c, push=True)
                        if not got:
                            # 旗标已在——强制重推一次（客户端幂等，方便实机复看气泡）
                            Q3._push_quest(c, 513, Q3.EXAM_TUTORIAL)
                            Q3._push_quest(c, 530, Q3.EXAM_MARKER_DONE, 1)
                            Q3._push_quest(c, 514, Q3.EXAM_MARKER_DONE)
                            log(f"> GM: 气泡旗标已存在，强制重推（513/530/514）-> {c.addr}")
                        else:
                            log(f"> GM: 气泡旗标已推送 {got} -> {c.addr}")
                    elif verb == "achv" and len(parts) > 1:
                        import achv as A
                        ids = [int(x) for x in parts[1].replace("，", ",").split(",") if x]
                        A.grant(c, ids)
                        log(f"> GM: 授予成就 {ids}（客户端轮询取走后可领）-> {c.addr}")
                    elif verb == "achvclaim" and len(parts) > 1:
                        import achv as A
                        ids = [int(x) for x in parts[1].replace("，", ",").split(",") if x]
                        for i in ids:
                            A.claim(c, i)
                        log(f"> GM: 领取成就奖励 {ids} -> {c.addr}")
                    elif verb == "trig" and len(parts) > 1:
                        # 执行触发器的服务器侧动作（教学链调试：trig 95189/95469）
                        import design as D2
                        ids = [int(x) for x in parts[1].replace("，", ",").split(",") if x]
                        for i in ids:
                            D2.exec_trigger(c, i, fired_by="server")
                        log(f"> GM: 执行触发器 {ids}（服务器侧动作）-> {c.addr}")
                    elif verb == "qxpmax":
                        # 大师石英 XP 拉满（放行强化按钮；战斗每胜 +30 是常态积累）
                        n_chg, n_push = H.gm_max_master_quartz_xp(c)
                        log(f"> GM: 大师石英 XP 拉满（改 {n_chg} 个物品，"
                            f"530 x{n_push}）-> {c.addr}")
                    elif verb == "battle":
                        # GM 测试战斗：`battle <role> [hp] [cp] [count]` →
                        # 写 battle_spec.json（GUI"推送测试战斗"按钮也用它），
                        # 然后立即给这条连接推一场；`battle none` = 恢复默认组。
                        import json as _jb
                        if len(parts) > 1 and parts[1].lower() in ("none", "default", "默认"):
                            spec = {}
                        else:
                            spec = {}
                            if len(parts) > 1:
                                spec["role"] = int(parts[1])
                            if len(parts) > 2:
                                spec["hp"] = float(parts[2])
                            if len(parts) > 3:
                                spec["enemy_cp"] = int(parts[3])
                            if len(parts) > 4:
                                spec["count"] = int(parts[4])
                            if len(parts) > 5:
                                # ③⁶³：アーツ概率覆盖（例 battle 100286 999999 0 4 1.0）
                                spec["enemy_art_rate"] = float(parts[5])
                        try:
                            with open(BATTLE_SPEC_FILE, "w", encoding="utf-8") as _f:
                                _jb.dump(spec, _f, ensure_ascii=False, indent=1)
                        except OSError:
                            pass
                        B.run_auto_battle(c, _gm_test_mobs(spec))
                        log(f"> GM: 测试战斗 spec={spec or '默认组'} -> {c.addr}")
                    elif verb in ("mobstat", "mobset", "monsterset"):
                        # ③⁸⁶（2026-10-21 用户："测试战斗怪物属性设定"）：
                        #   mobstat role 7507 hp 999999 spd 40 def 120 adf 80
                        #           atk 9301 scraft 0 lv 10 count 1 cp 95 art 0.35
                        # 只是写 battle_spec.json，不开战；之后用 testbattle 推送。
                        # `mobstat clear` = 清空 spec（回到默认杂鱼组）。
                        import json as _jm
                        spec = _load_battle_spec()
                        if len(parts) > 1 and parts[1].lower() in ("clear", "none", "reset"):
                            spec = {}
                        else:
                            _alias = {
                                "role": "role", "hp": "hp", "spd": "spd",
                                "def": "def", "adf": "adf", "atk": "atk",
                                "str": "str", "ats": "ats",
                                "dex": "dex", "agl": "agl",
                                "rng": "rng", "mov": "mov",
                                "scraft": "scraft", "lv": "lv",
                                "count": "count", "cp": "enemy_cp",
                                "enemy_cp": "enemy_cp", "art": "enemy_art_rate",
                                "enemy_art_rate": "enemy_art_rate",
                                "craft": "enemy_craft_rate",
                                "enemy_craft_rate": "enemy_craft_rate",
                                "rengeki": "rengeki_rounds",
                                "rengeki_rounds": "rengeki_rounds",
                                "resist": "resist",
                                "scene": "scene", "group": "group",
                            }
                            _intkeys = {"role", "atk", "scraft", "lv", "count",
                                        "scene", "group", "enemy_cp",
                                        "rengeki_rounds"}
                            i = 1
                            changed = {}
                            while i + 1 < len(parts):
                                k = parts[i].lower()
                                v = parts[i + 1]
                                i += 2
                                key = _alias.get(k)
                                if not key:
                                    log(f"! GM: mobstat 未知属性 {k!r}"
                                        f"（可用 role/hp/spd/def/adf/dex/agl/"
                                        f"rng/mov/atk/scraft/lv/count/cp/art/"
                                        f"craft/rengeki/resist/scene/group）")
                                    continue
                                if key == "resist":
                                    # ③⁹¹：resist 101:100,102:0,200001:100
                                    rd = {}
                                    for item in v.replace(";", ",").split(","):
                                        item = item.strip()
                                        if not item:
                                            continue
                                        sep = ":" if ":" in item else "="
                                        if sep not in item:
                                            continue
                                        kk, vv = item.split(sep, 1)
                                        try:
                                            rd[str(int(float(kk)))] = float(vv)
                                        except ValueError:
                                            continue
                                    if not rd:
                                        log(f"! GM: mobstat resist 格式应为 "
                                            f"101:100,102:0：{v!r}")
                                        continue
                                    spec["resist"] = rd
                                    changed["resist"] = rd
                                    continue
                                try:
                                    spec[key] = (int(float(v)) if key in _intkeys
                                                 else float(v))
                                except ValueError:
                                    log(f"! GM: mobstat {k} 值不是数字：{v!r}")
                                    continue
                                changed[key] = spec[key]
                            if "role" in changed and "scraft" not in changed:
                                # 2026-10-22 用户实报"黎恩放S却是莉夏的S"：
                                # 换 role 时旧的 enemy_scraft 会留在 spec 里。
                                # 本次没显式给 scraft → 清掉，让 _gm_test_mobs
                                # 回落到新 role 的 role_battle_info.scraft。
                                spec.pop("scraft", None)
                                spec.pop("enemy_scraft", None)
                            if not changed:
                                log("! GM: mobstat 没有可写属性")
                                continue
                        try:
                            with open(BATTLE_SPEC_FILE, "w",
                                      encoding="utf-8") as _fms:
                                _jm.dump(spec, _fms, ensure_ascii=False,
                                         indent=1)
                        except OSError as _ems:
                            log(f"! GM: 写 battle_spec.json 失败：{_ems}")
                        log(f"> GM: 测试战斗怪物属性已保存 spec={spec or '默认组'}"
                            f" -> {c.addr}（用 testbattle 推送）")
                    elif verb in ("estatus", "enemystatus", "mobstatus"):
                        # 2026-10-22 用户：「战斗测试工具能否给敌方实时附加异常状态」
                        #   estatus <statusId> [turns] [param1 param2 ...]
                        #   例：estatus 102 99          → 炎伤 99 回合
                        #       estatus 120 99 2 20    → DEF -20% 99 回合
                        if len(parts) < 2:
                            log("! GM: estatus 用法 estatus <statusId> "
                                "[turns] [params...]")
                            continue
                        try:
                            _sid = int(parts[1])
                            _turns = int(parts[2]) if len(parts) > 2 else 3
                            _extra = ([int(x) for x in parts[3:]]
                                      if len(parts) > 3 else None)
                        except ValueError:
                            log("! GM: estatus 参数必须是数字")
                            continue
                        _orders = B.gm_apply_enemy_status(
                            c, _sid, _turns, _extra)
                        if _orders:
                            log(f"> GM: 敌方实时状态 {_sid} "
                                f"（{_turns} 回合，params={_extra}）→ "
                                f"Order {_orders} -> {c.addr}")
                        else:
                            log(f"! GM: estatus {_sid} 未生效"
                                f"（无存活敌人/状态无 case）-> {c.addr}")
                    elif verb in ("gwho", "targets", "battlewho"):
                        # 独立状态工具刷新名单：把当前敌我 Order/名字/HP 写文件
                        #   servers/gm_battle_targets.json
                        import json as _jw
                        _tdata = B.gm_battle_targets(c)
                        _tpath = os.path.join(
                            os.path.dirname(os.path.abspath(__file__)),
                            "gm_battle_targets.json")
                        try:
                            with open(_tpath, "w", encoding="utf-8") as _tf:
                                _jw.dump(_tdata, _tf, ensure_ascii=False)
                            log(f"> GM: 战斗名单刷新 {len(_tdata.get('targets') or [])} "
                                f"人 -> {c.addr}")
                        except OSError as _te:
                            log(f"! GM: 写战斗名单失败：{_te}")
                    elif verb in ("gstatus", "status", "targetstatus"):
                        # 2026-10-22 用户：给敌我任意一人实时附加状态/护盾
                        #   gstatus <enemy|ally|all|Order> <statusId>
                        #           [turns] [params...]
                        if len(parts) < 3:
                            log("! GM: gstatus 用法 gstatus <enemy|ally|all|"
                                "Order> <statusId> [turns] [params...]")
                            continue
                        _tgt = parts[1].lower()
                        try:
                            _sid = int(parts[2])
                            _turns = int(parts[3]) if len(parts) > 3 else 3
                            _extra = ([int(x) for x in parts[4:]]
                                      if len(parts) > 4 else None)
                            _orders = (None if _tgt in ("enemy", "ally", "all")
                                       else [int(_tgt)])
                        except ValueError:
                            log("! GM: gstatus 参数必须是数字")
                            continue
                        _orders2 = B.gm_apply_status(
                            c, _sid, _turns, _extra,
                            orders=_orders, side=_tgt)
                        log(f"> GM: 实时状态 {_sid}（{_turns} 回合，"
                            f"params={_extra}，target={_tgt}）→ "
                            f"Order {_orders2} -> {c.addr}")
                    elif verb in ("testbattle", "battletest", "specbattle"):
                        # 用当前 battle_spec.json 的完整属性开一场测试战斗
                        # （保留背景 scene / 数量 / 防御等，不被 battlescene 覆盖）。
                        spec = _load_battle_spec()
                        if not spec.get("role"):
                            log("! GM: battle_spec.json 没有 role——先 mobstat "
                                "role <id> ... 保存属性，或 battle <role> 设置")
                            continue
                        B.run_auto_battle(c, _gm_test_mobs(spec))
                        log(f"> GM: 属性测试战斗 spec={spec} -> {c.addr}")
                    elif verb in ("fixdmg", "fixeddmg", "gmfxdmg"):
                        # ③⁸⁶：造成 X 点固定物理/魔法伤害
                        #   fixdmg <phys|mag> <X> [enemy|self]
                        import battle as _BF
                        _typ = parts[1].lower() if len(parts) > 1 else "phys"
                        _magic = _typ in ("mag", "magic", "m", "魔法")
                        try:
                            _amt = int(float(parts[2])) if len(parts) > 2 else 1000
                        except ValueError:
                            _amt = 1000
                        _tgt = parts[3].lower() if len(parts) > 3 else "enemy"
                        _okd, _det = _BF.gm_fixed_damage(
                            c, _amt, magic=_magic, target=_tgt)
                        log(f"> GM: 固定{('魔法' if _magic else '物理')}伤害 "
                            f"{_amt} -> {_det}（ok={_okd}）-> {c.addr}")
                    elif verb in ("fixmode", "fixedmode"):
                        # ③⁸⁷：固定伤害**模式**（不是一次性伤害）：
                        #   fixmode self 1000   我方所有攻击固定 1000
                        #   fixmode enemy 500   敌方所有攻击固定 500
                        #   fixmode self off    取消我方
                        #   fixmode off         全取消
                        # 只改 conn.state，不写存档；开战/跨战斗保留，直到 off。
                        _side = parts[1].lower() if len(parts) > 1 else "show"
                        _st = c.state.get("fixed_damage")
                        if not isinstance(_st, dict):
                            _st = {}
                        if _side in ("off", "none", "clear"):
                            _st = {}
                        elif _side in ("self", "ally", "me", "我方"):
                            _v = parts[2].lower() if len(parts) > 2 else ""
                            if _v in ("off", "none", "clear"):
                                _st.pop("self", None)
                            else:
                                try:
                                    _st["self"] = max(1, int(float(_v)))
                                except ValueError:
                                    log("! GM: fixmode self 需要数值")
                                    continue
                        elif _side in ("enemy", "mob", "敌方"):
                            _v = parts[2].lower() if len(parts) > 2 else ""
                            if _v in ("off", "none", "clear"):
                                _st.pop("enemy", None)
                            else:
                                try:
                                    _st["enemy"] = max(1, int(float(_v)))
                                except ValueError:
                                    log("! GM: fixmode enemy 需要数值")
                                    continue
                        if _st:
                            c.state["fixed_damage"] = _st
                        else:
                            c.state.pop("fixed_damage", None)
                        log(f"> GM: 固定伤害模式 = {_st or '关闭'}"
                            f"（self=我方攻击 / enemy=敌方攻击）-> {c.addr}")
                    elif verb in ("battlescene", "bscene") and len(parts) > 1:
                        # 测试战斗·背景预览（2026-10-16 重写版）：GUI 下拉 b01-b32。
                        # 敌人沿用当前测试单位（battle_spec.json 的 role/参数），
                        # 只覆写 背景 + HP=TEST_BATTLE_HP（999999）+ 1 只。
                        import json as _jbg
                        _tok = parts[1].strip().lower()
                        _scen = 0
                        try:
                            if _tok.startswith("b"):
                                with open(os.path.join(
                                        os.path.dirname(os.path.abspath(__file__)),
                                        "battle_bg_scenes.json"),
                                        encoding="utf-8") as _fbg:
                                    _scen = int((_jbg.load(_fbg) or {}).get(_tok) or 0)
                            else:
                                _scen = int(_tok)
                        except (OSError, ValueError):
                            _scen = 0
                        if not _scen:
                            log(f"! GM: battlescene 未知背景 {parts[1]!r}")
                        else:
                            _spec = _load_battle_spec()
                            if not _spec.get("role"):
                                log("! GM: battle_spec.json 没有 role——先发一次 "
                                    "battle <role> 设置测试单位（本次按默认组跑）")
                            _spec["scene"] = _scen
                            _spec["hp"] = TEST_BATTLE_HP
                            _spec["count"] = 1
                            try:
                                with open(BATTLE_SPEC_FILE, "w",
                                          encoding="utf-8") as _fsb:
                                    _jbg.dump(_spec, _fsb, ensure_ascii=False,
                                              indent=1)
                            except OSError:
                                pass
                            B.run_auto_battle(c, _gm_test_mobs(_spec))
                            log(f"> GM: 测试战斗 背景 {parts[1]}（scene {_scen}，"
                                f"敌人 role={_spec.get('role')} HP{TEST_BATTLE_HP} x1）"
                                + ("（该场景设计表 normal_music=0，原版无战斗 BGM）"
                                   if _scen in BSCENE_NO_BATTLE_BGM else "")
                                + f" -> {c.addr}")
                    elif verb in ("worldboss", "wboss", "raidboss"):
                        # 世界BOSS 单独测试战斗（2026-10-17 用户要求）：
                        #   worldboss <1-7>（1=月 … 7=日）
                        # 与 battlescene 的「场景测试战斗」完全独立——**不读也不写
                        # battle_spec.json**，不会覆盖当前测试单位/背景。
                        import challenge as _CH
                        try:
                            _idx = int(parts[1]) if len(parts) > 1 else 0
                        except (ValueError, IndexError):
                            _idx = 0
                        if not (1 <= _idx <= len(_CH.WEEKDAY_BOSSES)):
                            log("! GM: worldboss 参数应为 1-%d"
                                % len(_CH.WEEKDAY_BOSSES))
                        else:
                            _role, _atk, _spd, _name = _CH.WEEKDAY_BOSSES[_idx - 1]
                            _mobs = {
                                "roles": [_role],
                                "uids": ["wbt-%d" % _role],
                                "group": 1,
                                "lv": 1,
                                "spds": [_spd],
                                "hps": [float(TEST_BATTLE_HP)],
                                "hp_override": True,
                                # 普攻必须用该 BOSS 的 _commonAtk（24601…），
                                # 否则客户端 "Skill doesn't preload" 卡演出。
                                "atk": int(_atk),
                                "atk_list": [int(_atk)],
                                "scrafts": [0],
                                # ★ 客户端血条也要显示 999999：走 enemy_roles
                                # （RoleData 直传）。普通 mob_ids 克隆会用设计表
                                # 的 250 万血（10:43 实测 client HP=2500000）。
                                "client_mob_ids": [],
                                "total_mob_ids": [int(_role)],
                                "enemy_roles": [_CH._enemy_role_data(
                                    _role, TEST_BATTLE_HP, TEST_BATTLE_HP)],
                            }
                            c.state.pop("battle_type", None)
                            B.run_auto_battle(c, _mobs)
                            log(f"> GM: 世界BOSS测试 {_idx} {_name}"
                                f"（role {_role} / HP{TEST_BATTLE_HP} x1）"
                                f" -> {c.addr}")
                    elif verb in ("wbdmg", "wbadd", "wbprogress"):
                        # 世界BOSS 进度条 +N 伤害（默认 50 亿 = 5000000000）：
                        # 全服 total 与工会 guild_total **同时**增加。
                        # 客户端 GetChallengeTotalDamageText 按 ×1000 显示，
                        # 所以存储层（784 的 totalDamage/guildTotal）加 N//1000：
                        #   50亿 / 1000 = 5000000。
                        import challenge as _CH6
                        try:
                            _add = int(parts[1]) if len(parts) > 1 \
                                else 5000000000
                        except (ValueError, IndexError):
                            _add = 5000000000
                        _tot6, _gld6 = _CH6.add_progress(c, _add)
                        log(f"> GM: 世界BOSS进度 +{_add}"
                            f"（全服/工会各 +{_add // 1000} 存储单位；"
                            f"total={_tot6} guild={_gld6}）-> {c.addr}")
                    elif verb in ("fullhp", "heal", "hpfull"):
                        # 全队满血（2026-10-17 用户报"卡在 1 血不死"）：
                        # 战斗里玩家血量下限 PLAYER_MIN_HP=1（败北流程未实现），
                        # 战后客户端会把 1 HP 带回城镇。重新同步角色（257）会让
                        # 客户端重建 RoleData（resume=false → ConstructRole），
                        # HP/EP 回到最大。
                        import handlers as _Hhp
                        _Hhp.push_role_sync(c)
                        log(f"> GM: 全队满血（角色重同步）-> {c.addr}")
                    elif verb in ("backcity", "tocity", "city"):
                        # 强制返回城镇（GM 工具按钮；探索/副本里秒回主城）
                        B._send_back_to_city(c)
                        log(f"> GM: 强制返回城镇 -> {c.addr}")
                    elif verb in ("fullcp", "cpfull"):
                        # 全队 +CP（默认 100；战斗中用 224 AttrUpdate 直推显示）
                        _g = int(parts[1]) if len(parts) > 1 else 100
                        _n = B.gm_full_cp(c, _g)
                        log(f"> GM: 全队 +{_g}CP（{_n} 人）-> {c.addr}")
                    elif verb in ("livestats", "live_stats", "battlestats"):
                        # wa148：战斗工具「读取当前属性」——把**战场实时账本**
                        # 写成 JSON 应答（req 供工具校验是否本次请求）。
                        import json as _jls
                        _req = parts[1] if len(parts) > 1 else ""
                        try:
                            _snap = B.build_live_stats(c)
                            _snap["req"] = _req
                            _snap["addr"] = c.addr
                            _tmp = LIVE_STATS_FILE + ".tmp"
                            with open(_tmp, "w", encoding="utf-8") as _fls:
                                _jls.dump(_snap, _fls, ensure_ascii=False,
                                          indent=1)
                            os.replace(_tmp, LIVE_STATS_FILE)
                            log(f"> GM: 实时属性快照 req={_req}"
                                f"（在战斗={_snap.get('in_battle')}，"
                                f"{len(_snap.get('party') or [])} 人）"
                                f" -> {c.addr}")
                        except Exception as _els:
                            log(f"! GM: 实时属性快照失败："
                                f"{type(_els).__name__} {_els}")
                    elif verb in ("testatk", "atk") and len(parts) > 1:
                        # 注入一次玩家攻击（2026-10-13）：走和真实 101 完全相同的
                        # on_player_attack 链路（含敌方抢S拦截+210+225），用于
                        # 无人值守复现抢S演出——合成鼠标点击不可靠，此路最稳。
                        #   testatk <order> [skill]
                        import battle as _B4
                        import json as _ja
                        _o = int(parts[1])
                        _sk = int(parts[2]) if len(parts) > 2 else 8013
                        _efo = _B4.enemy_first_order(c)
                        _e0 = _B4.enemy_slot0()
                        _strs = [_ja.dumps([_o + 1]),
                                 _ja.dumps([_efo + 1]),
                                 _ja.dumps(_sk),
                                 _ja.dumps({"x": _e0[0], "y": _e0[1]})]
                        _ok = _B4.on_player_attack(c, _strs, False)
                        log(f"> GM: 注入玩家攻击 order={_o} skill={_sk} ok={_ok} -> {c.addr}")
                    elif verb in ("q151b", "battle151"):
                        # 151 手配魔獣：服务器直接开战（地图点击不灵时的保底通道）。
                        # 151 第 2 步点公寓入口(115103)的正规入口见 quests._q151_start_battle。
                        import quests as Q4
                        Q4._q151_start_battle(c)
                        log(f"> GM: 直接开 151 魔獣战（スペリオルヤ・カー scene 221）-> {c.addr}")
                    elif verb == "item" and len(parts) > 1:
                        # 直接入包：`item <id> [n]`（n 默认 1；147/145 推送带出）
                        import items as IT4
                        iid = int(parts[1])
                        n = int(parts[2]) if len(parts) > 2 else 1
                        got = IT4.grant(c, iid, n)
                        log(f"> GM: 物品 {iid} x{n} 直接入包（现有 {got}）-> {c.addr}")
                    elif verb in ("role", "grantrole") and len(parts) > 1:
                        # 直接入角色仓库（不走邮件）：`role <roleId>`
                        import player_data as _PDr
                        _rid = int(parts[1])
                        _add = _PDr.grant_roles_bulk(c, [_rid])
                        if _add:
                            H.push_role_sync(c)
                            H.push_level_sync(c)
                            import quests as _Qr
                            _Qr.persist(c)
                        log(f"> GM: 角色 {_rid} "
                            f"{'入仓库' if _add else '已拥有'} -> {c.addr}")
                    elif verb in ("roleall", "roles"):
                        # 指名召集整页角色各发 1 只（直接入角色仓库，不走邮件）：
                        #   roleall [general|avatar|special]（默认 general）
                        import player_data as _PDr2
                        _page = parts[1].lower() if len(parts) > 1 else "general"
                        _rids = H.role_shop_page_roles(_page)
                        _add2 = _PDr2.grant_roles_bulk(c, _rids)
                        if _add2:
                            H.push_role_sync(c)
                            H.push_level_sync(c)
                            import quests as _Qr2
                            _Qr2.persist(c)
                        # 角色栏位 1000（客户端 cmd 520 Expand 直接设
                        # PlayerRole._maxNumber；登录时由 h_role 发同值）。
                        c.push(R.C_ROLE, uint32=[[520], [H.ROLE_MAX_NUMBER]],
                               strings=[[]])
                        log(f"> GM: 指名召集[{_page}] {len(_rids)} 只 → 新增 "
                            f"{len(_add2)}，角色总数 "
                            f"{len(_PDr2.roles_owned(c))}，栏位 "
                            f"{H.ROLE_MAX_NUMBER} -> {c.addr}")
                    elif verb in ("rolemax", "rolelimit"):
                        # 角色栏位上限：`rolemax [N]`（只改本次在线显示；
                        # 登录时固定发 H.ROLE_MAX_NUMBER=1000）
                        _n = int(parts[1]) if len(parts) > 1 \
                            else H.ROLE_MAX_NUMBER
                        c.push(R.C_ROLE, uint32=[[520], [_n]], strings=[[]])
                        log(f"> GM: 角色栏位 {_n} -> {c.addr}")
                    elif verb in ("mailitem", "mailcur", "mailrole") \
                            and len(parts) > 1:
                        # 以邮件发放（GM 工具"物品邮件发放"用这条）：
                        #   mailitem <itemId> [n]   道具/回路
                        #   mailcur  <curType> [n]  货币（1=BC 16=ミラ 32-38=耀晶片 48=友情）
                        #   mailrole <roleId> [n]   角色
                        # 邮件只入队 + 推未读数；玩家在游戏信箱「受取」时由
                        # h_mail 的 _mail_grant 实际发奖（物品/货币/礼盒/角色）。
                        import time as _t
                        mails = c.state.setdefault("mails", [])
                        mid = int(parts[1])
                        n = int(parts[2]) if len(parts) > 2 else 1
                        uid = "gm-%d-%d" % (int(_t.time() * 1000), mid)
                        tpl = mail_template()
                        rec = {"uid": uid,
                               "format": int(tpl.get("format") or 1),
                               "read": False, "ts": int(_t.time()),
                               "subject": tpl["subject"],
                               "sender": tpl["sender"],
                               "content": tpl["content"]}
                        if verb == "mailitem":
                            rec["items"] = {str(mid): n}
                        elif verb == "mailcur":
                            rec["currencies"] = {str(mid): n}
                        else:
                            rec["role"] = {str(mid): n}
                        # {summary} = 附件摘要（物品/货币/礼盒/角色）
                        try:
                            rec["content"] = rec["content"].replace(
                                "{summary}", H._mail_summary(rec))
                        except Exception:
                            pass
                        mails.append(rec)
                        import quests as Q5
                        Q5.persist(c)
                        H.h_mail(c, [[3]], [[0]], [], [[]])   # 未读数即时推（图标亮）
                        log(f"> GM: 邮件发放 {verb} {mid} x{n}"
                            f"（uid {uid}，信箱共 {len(mails)} 封）-> {c.addr}")
                    else:
                        log(f"! GM 指令无法识别: {text!r}（支持: exp <N> / lv <N> /"
                            f" mira <N> / bc <N> / sepith <N> / friend <N> / ap [<N>] /"
                            f" bubble / achv <id[,id]> / achvclaim <id[,id]> /"
                            f" trig <id[,id]> / item <id> [n] / qxpmax /"
                            f" role <id> / roleall [general|avatar|special] /"
                            f" rolemax [N] /"
                            f" mailitem <id> [n] / mailcur <t> [n] / mailrole <id> [n] /"
                            f" worldboss <1-7> / wbdmg [<N>]（默认 50 亿）/"
                            f" mobstat <属性...> / testbattle /"
                            f" estatus <状态id> [回合] [params...] /"
                            f" gstatus <enemy|ally|all|Order> <状态id> "
                            f"[回合] [params...] /"
                            f" fixdmg <phys|mag> <X> [enemy|self] /"
                            f" fixmode <self|enemy|off> [<X>]）")
                except Exception as e:
                    log(f"! GM 指令失败: {type(e).__name__} {e}")
        time.sleep(0.4)


def main():
    log("=" * 60)
    log(f"Mock 游戏服务器启动，版本串 {SERVER_VERSION}"
        f"，已注册 {len(H.HANDLERS)} 个处理器")
    for p in PORTS:
        threading.Thread(target=listener, args=(p,), daemon=True).start()
    threading.Thread(target=command_watcher, daemon=True).start()
    log(f"试玩触发：在该目录放一个文件 battle_now.txt 即推 StartBattle")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        log("停止")
    return 0


if __name__ == "__main__":
    sys.exit(main())
