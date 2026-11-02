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
import shutil
import signal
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
import server_config as SC

BASEDIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGDIR = SC.LOG_DIR
os.makedirs(LOGDIR, exist_ok=True)
LOG_PATH = SC.LOG_PATH
RPC_LOG_PATH = SC.RPC_LOG_PATH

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


def _ensure_dev_multi_saves():
    """开发版多账号：预建 localtest2/3 测试档（缺才建，不覆盖）。

    两个客户端可用不同 --token 同时登录：localtest 用原 save_state.json，
    localtest2/3 各用一份复制档。用于本地验证好友共斗/邮件邀请。
    """
    if not SC.DEV_MULTI:
        return
    import json as _json
    try:
        os.makedirs(SC.SAVE_DIR, exist_ok=True)
        with open(SC.LEGACY_SAVE_PATH, encoding="utf-8") as f:
            data = _json.load(f)
        if not isinstance(data, dict):
            return
    except Exception as e:
        log("! [dev-multi] 读取基础存档失败：%s %s"
            % (type(e).__name__, e))
        return
    for i in (2, 3):
        name = "localtest%d" % i
        path = os.path.join(SC.SAVE_DIR, "dev-%s.json" % name)
        if os.path.exists(path):
            continue
        try:
            d = dict(data)
            d["player_name"] = "Guest%d" % i
            with open(path, "w", encoding="utf-8") as f:
                _json.dump(d, f, ensure_ascii=False, indent=1)
            log("> [dev-multi] 预建测试档 %s（玩家名 Guest%d）"
                % (path, i))
        except Exception as e:
            log("! [dev-multi] 预建测试档失败 %s: %s"
                % (path, e))


# ---- 活跃连接登记表："手动触发"用（试玩时没法点鼠标，只能从服务端推）----
ACTIVE_LOCK = threading.Lock()
ACTIVE_CONNS = []

# 登录闸门：防止 200 个客户端同时读 500KB 存档 + 首屏同步把 CPU 打满。
_LOGIN_SEM = threading.BoundedSemaphore(max(1, SC.LOGIN_CONCURRENCY))
_LOGIN_WAIT_LOCK = threading.Lock()
_LOGIN_WAITING = 0

def _trigger_candidates(name):
    """GM/试玩触发文件的候选路径。

    2026-11-02：冻结版 PyInstaller onedir 的 `__file__` 是 server/game/...，
    BASEDIR 会算成 `server`，而 GM_Tool.exe 写的是离线根 → watcher 看不到。
    同时接受 BASEDIR / 其上一级（离线根）/ 当前工作目录三处。
    """
    out = []
    for d in (BASEDIR, os.path.dirname(BASEDIR), os.getcwd()):
        p = os.path.join(d, name)
        if p not in out:
            out.append(p)
    return out


# 试玩辅助：在 stageA 目录下建这个文件，服务端就会给所有已登录连接推一场 StartBattle
TRIGGER_FILE = os.path.join(BASEDIR, "battle_now.txt")
TRIGGER_FILES = _trigger_candidates("battle_now.txt")
# 同理，推一次"进入副本"（用来验证副本入口，不用点鼠标）
DUNGEON_TRIGGER_FILE = os.path.join(BASEDIR, "dungeon_now.txt")
DUNGEON_TRIGGER_FILES = _trigger_candidates("dungeon_now.txt")
# 推一条任务命令。文件内容是命令，形如：
#     start 102      -> 把任务 102 置为已接取（发 Start 513）
#     complete 102   -> 置为已完成（发 Complete 514）
#     abort 102      -> 移除（回 Abort 516）
#     reset 102      -> 重置为未接取（删条目 + 清该任务已播场景 + 发 Reset 517）
# 空文件 = 给"下一个主线"执行 start。用来验证"主线进度解锁城镇菜单"这条假设。
QUEST_TRIGGER_FILE = os.path.join(BASEDIR, "quest_now.txt")
QUEST_TRIGGER_FILES = _trigger_candidates("quest_now.txt")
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
STORY_TRIGGER_FILES = _trigger_candidates("story_now.txt")

# GM 调试指令：文件内容是命令，形如：
#     exp 1000     -> 玩家等级经验 +1000（自动升级，推 513 实时刷新 UI/解锁条件）
#     lv 60        -> 直接设定玩家等级（经验清零）
#     mira 5000    -> 米拉设为 5000        bc 2000000 -> BC
#     sepith 1000  -> 七曜石/耀晶片(32-38) 全部设为 1000
#     friend 500   -> 友情
# 生效后文件被服务器删除；要再来一次就再写一次（支持连点）。
GM_TRIGGER_FILE = os.path.join(BASEDIR, "gm_now.txt")
GM_TRIGGER_FILES = _trigger_candidates("gm_now.txt")
# wa148：战斗工具「读取当前属性」的应答文件（GM 指令 livestats <req> 写入）。
# ⚠️ 必须放 servers/（BASEDIR 是 stageA 根，旧版写到了 stageA/live_stats.json，
# 工具在 servers/ 找不到；工具同时兼容读两处）。
LIVE_STATS_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "live_stats.json")
# 2026-10-27 卡关救援：改存档前先落一份快照，管理员误操作可回滚。
SAVE_STATE_PATH = SC.LEGACY_SAVE_PATH
RESCUE_BACKUP_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "backups_rescue")


def _backup_save(reason="rescue"):
    """复制当前 save_state.json；保留最近 30 份，返回路径或 None。

    线上不使用全局单档，改由 save_store 按账号备份。
    """
    if SC.ONLINE:
        return None
    if not os.path.exists(SAVE_STATE_PATH):
        return None
    try:
        os.makedirs(RESCUE_BACKUP_DIR, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        dst = os.path.join(RESCUE_BACKUP_DIR,
                           "save_state.%s.%s.json" % (reason, stamp))
        shutil.copy2(SAVE_STATE_PATH, dst)
        files = sorted(os.listdir(RESCUE_BACKUP_DIR))
        for old in files[:-30]:
            try:
                os.remove(os.path.join(RESCUE_BACKUP_DIR, old))
            except OSError:
                pass
        return dst
    except OSError as e:
        log("! [救援] 存档备份失败：%s" % e)
        return None

HOST = SC.HOST
PORTS = list(SC.PORTS)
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
    if not SC.RPC_LOG:
        return
    with RPC_LOG_LOCK:
        with open(RPC_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(text + "\n")


def _test_lineup_mq_snapshot(conn, rids, pd):
    """testlineup 开启前快照每个角色的原核心回路（只记第一次）。"""
    snap = conn.state.setdefault("_test_lineup_mq_snapshot", {})
    for rid in rids:
        key = str(int(rid))
        if key in snap:
            continue
        uid = pd.base_uid_of(conn, int(rid))
        om = ((conn.state.get("orbments") or {}).get(uid) or {})
        snap[key] = {
            "uid": uid,
            "iid": (int(om.get("master_iid") or 0)
                    if "master_iid" in om else None),
            "sid": (int(om.get("master_sid") or 0)
                    if "master_sid" in om else None),
        }
    return snap


def _test_lineup_mq_restore(conn, pd):
    """testlineupoff：把核心回路恢复到开启前的快照；返回是否有快照。"""
    snap = conn.state.pop("_test_lineup_mq_snapshot", {}) or {}
    if not snap:
        return False
    orb = conn.state.setdefault("orbments", {})
    for rid_s, rec in snap.items():
        try:
            rid = int(rid_s)
        except (TypeError, ValueError):
            continue
        uid = rec.get("uid") or pd.base_uid_of(conn, rid)
        mine = orb.setdefault(uid, {})
        if rec.get("iid") is None:
            mine.pop("master_iid", None)
        else:
            mine["master_iid"] = int(rec["iid"])
        if rec.get("sid") is None:
            mine.pop("master_sid", None)
        else:
            mine["master_sid"] = int(rec["sid"])
        if not mine:
            orb.pop(uid, None)
    return True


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
        # 线上账号/会话（离线模式保持 None）
        self.account_uid = None
        self.username = None
        # 开发版多账号测试（AKATSUKI_DEV_MULTI=1）：按 --token 分存档
        self.dev_multi = False
        self.last_recv = time.time()
        self.closing = False
        self.session_epoch = 0
        self.real_ip = ""
        self.real_port = 0
        # 2026-10-25 实机：Studio 的 roledel/testlineup 与周期推送同时到达时，
        # 两个线程并发调用 send() → RC4 出流密钥流与 sendall 字节流交错，
        # 客户端刷 "invalid header checksum"（output_log 实锤 138 条）且整条
        # 流从此错位。RC4 加密和 sendall 必须在**同一把锁**里顺序执行。
        self._send_lock = threading.Lock()
        with ACTIVE_LOCK:
            ACTIVE_CONNS.append(self)

    # ---------- 发送 ----------
    def send(self, msg_type: int, body: bytes):
        with self._send_lock:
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
        if SC.PROXY_PROTOCOL:
            try:
                from proxy_protocol import read_header
                _ip, _port, _extra, _used = read_header(self.sock)
                if _ip:
                    self.real_ip = _ip
                    self.real_port = _port
                    log(f"PROXY 真实地址 {_ip}:{_port}"
                        f"（nginx {self.addr[0] if self.addr else '-'}）")
                if _extra:
                    # PROXY 头和第一帧登录包可能在同一 TCP 段里；
                    # 这里必须立刻 drain，否则要等客户端下一次发包才处理，
                    # 客户端却在等登录应答 → 登录卡住（实测）。
                    self.buf += self.rc4_in.crypt(_extra)
                    self.drain()
            except Exception as e:
                log(f"! PROXY 头解析失败 {self.addr}: "
                    f"{type(e).__name__} {e}")
        try:
            while True:
                data = self.sock.recv(65536)
                if not data:
                    break
                self.last_recv = time.time()
                self.buf += self.rc4_in.crypt(data)
                self.drain()
        except Exception as e:
            log(f"连接异常 {self.addr}: {type(e).__name__} {e}")
        finally:
            log(f"连接关闭 {self.addr}")
            if SC.ONLINE or getattr(self, "dev_multi", False):
                # 先落盘再注销：flush_save 会检查 sessions.is_current，
                # 被新登录接管的旧连接不能覆盖新会话的存档。
                self.flush_save()
                try:
                    import sessions as _S
                    _S.unregister(self)
                except Exception:
                    pass
            with ACTIVE_LOCK:
                if self in ACTIVE_CONNS:
                    ACTIVE_CONNS.remove(self)
            try:
                self.sock.close()
            except Exception:
                pass

    def client_ip(self):
        if self.real_ip:
            return str(self.real_ip)
        return str(self.addr[0]) if self.addr else ""

    def flush_save(self):
        """在线/开发多账号断线、停机落盘；被接管的旧连接禁止回写。"""
        if not (SC.ONLINE or getattr(self, "dev_multi", False)) \
                or not self.account_uid:
            return False
        try:
            import sessions as _S
            if not _S.is_current(self):
                return False
        except Exception:
            pass
        try:
            import quests as _Q
            _Q.persist(self)
            return True
        except Exception as e:
            log(f"! 断线落盘失败 {self.account_uid}: "
                f"{type(e).__name__} {e}")
            return False

    def kick(self, reason=6):
        """NotifySessionClosed + 关闭 socket（reason=LogoutReason）。"""
        self.closing = True
        try:
            self.push(R.C_SESSION,
                      uint32=[[2], []],
                      uint64=[[0]],
                      sint32=[[int(reason)]],
                      strings=[[]])
            log(f"> 会话关闭 user={self.username or '-'} reason={int(reason)}"
                f" -> {self.addr}")
        except Exception:
            pass
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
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
            if login is None:
                log("< 登录包缺少 login 字段")
                self._reject_login(16, "malformed")
                return
            log(f"< 登录请求 cmd={cmd} user={login['username']!r}"
                f" pass_len={len(login['password'])} json={login['json_data']!r}")
            if SC.ONLINE:
                self._login_online(login)
            else:
                self._login_offline(login)
        elif mtype == T.MSG_QUEUE:
            log(f"< 排队消息 {body.hex()}")
        elif mtype == T.MSG_RPC:
            _, _, rpcs = T.parse_client(body)
            for r in rpcs:
                self.on_rpc(r)
        else:
            log(f"< 未知消息类型 {mtype}: {body[:64].hex()}")

    def _reject_login(self, errno, why=""):
        try:
            self.send(T.MSG_LOGIN,
                      T.encode_client_login_reply(False, int(errno)))
        except Exception:
            pass
        log(f"> 登录拒绝 errno={int(errno)} ({why}) -> {self.addr}")
        # 不要立刻 shutdown/close：客户端要先读到 LoginReply(errno) 才会显示
        # 「ID或密码错误」(104)；立即断开会被它当成“服务器连接中断”，
        # 弹成通信错误。让它自己关连接，或由 reaper 超时清理。
        # （2026-10-29 实机：空密码登录时立即断 → 客户端弹
        #   「サーバーとの接続が中断されました。」而不是 104。）

    def _login_offline(self, login):
        # 开发版多账号测试：--token 当 username，按 token 分存档。
        if SC.DEV_MULTI:
            self._login_dev_multi(login)
            return
        self.send(T.MSG_LOGIN, T.encode_client_login_reply(True, 0))
        log("> 登录应答 success=True")
        self.logged_in = True
        self._after_login()

    def _login_dev_multi(self, login):
        """开发版双账号：localtest 继续用 save_state.json，其余用独立档。

        只用于本地验证好友共斗/邮件；不涉及线上账号库。第二个客户端用
        `--token localtest2` 启动即可，服务端会自动复制一份初始存档。
        """
        import json as _json
        import types
        import save_store as SS
        import sessions as S
        username = str(login.get("username") or "localtest").strip() \
            or "localtest"
        username = SS._safe_dev_name(username)
        self.dev_multi = True
        self.account_uid = "dev-" + username
        self.username = username
        self.state["account_uid"] = self.account_uid
        # 客户端 PlayerGeneral.Uid 来自 player_uid；不设会落到默认
        # "uid-local-1"，导致私设房间成员表 playerUid 与客户端自身 UID
        # 不匹配 → UICampaignFriend._isMaster=false → 邀请位(+)点不动。
        self.state["player_uid"] = self.account_uid
        self.state["dev_multi"] = True
        self.state["_account_ready"] = True
        if username == "localtest":
            # 保留用户原有开发档，不迁移、不复制。
            pass
        else:
            path = SS.dev_save_path(username)
            if not os.path.exists(path):
                try:
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(SC.LEGACY_SAVE_PATH, encoding="utf-8") as f:
                        data = _json.load(f)
                    data["player_name"] = "Guest%s" % username[-1]
                    with open(path, "w", encoding="utf-8") as f:
                        _json.dump(data, f, ensure_ascii=False, indent=1)
                    log("> [dev-multi] 新建测试档 %s（复制 save_state.json）"
                        % path)
                except Exception as e:
                    log("! [dev-multi] 新建测试档失败 %s: %s"
                        % (path, e))
        try:
            acc = types.SimpleNamespace(uid=self.account_uid,
                                        username=username)
            ok, serr = S.register(self, acc)
            if not ok:
                self._reject_login(serr or 4, "dev_multi_session")
                return
        except Exception as e:
            log("! [dev-multi] 会话注册失败：%s %s"
                % (type(e).__name__, e))
        self.logged_in = True
        self.last_recv = time.time()
        self.send(T.MSG_LOGIN, T.encode_client_login_reply(True, 0))
        log("> 登录应答 success=True [dev-multi] user=%r uid=%s"
            % (username, self.account_uid))
        self._after_login()

    def _login_online(self, login):
        """登录闸门：只允许少量连接同时读档/首屏同步，其余排队。"""
        global _LOGIN_WAITING
        with _LOGIN_WAIT_LOCK:
            if _LOGIN_WAITING >= max(1, SC.LOGIN_QUEUE_MAX):
                self._reject_login(5, "login_queue_full")
                return
            _LOGIN_WAITING += 1
        try:
            got = _LOGIN_SEM.acquire(timeout=max(0, SC.LOGIN_WAIT_SECONDS))
        finally:
            with _LOGIN_WAIT_LOCK:
                _LOGIN_WAITING -= 1
        if not got:
            self._reject_login(5, "login_busy")
            return
        try:
            self._login_online_inner(login)
        finally:
            _LOGIN_SEM.release()

    def _login_online_inner(self, login):
        try:
            import accounts as A
            import sessions as S
            import save_store as SS
        except Exception as e:
            log(f"! 线上模块加载失败: {type(e).__name__} {e}")
            self._reject_login(5, "import")
            return
        username = login.get("username") or ""
        password = login.get("password") or b""
        ip = self.client_ip()
        # 每 IP 已登录连接数限制（PROXY 模式下 listener 看到的是 nginx IP，
        # 真实 IP 只有解析 PROXY 头后才知道，所以放在登录时检查）。
        try:
            with ACTIVE_LOCK:
                same_ip = sum(
                    1 for c in ACTIVE_CONNS
                    if c is not self and getattr(c, "logged_in", False)
                    and c.client_ip() == ip)
            if same_ip >= SC.MAX_CONNS_PER_IP:
                log(f"! 每 IP 登录数限制：{ip} 已有 {same_ip} 个在线")
                self._reject_login(5, "ip_limit")
                return
        except Exception:
            pass
        try:
            acct, err = A.authenticate_or_register(username, password, ip)
        except Exception as e:
            log(f"! 账号认证异常 user={username!r}: {type(e).__name__} {e}")
            self._reject_login(5, "auth_exception")
            return
        if err != 0 or acct is None:
            self._reject_login(err or 16, "auth")
            return
        ok, serr = S.register(self, acct)
        if not ok:
            log(f"! 并发登录拒绝 user={acct.username!r} uid={acct.uid}")
            self._reject_login(serr or 4, "session")
            return
        self.account_uid = acct.uid
        self.username = acct.username
        self.state["account_uid"] = acct.uid
        self.state["player_uid"] = acct.uid
        if not self.state.get("player_name"):
            self.state["player_name"] = acct.username
        self.state["_account_ready"] = True
        self.logged_in = True
        self.last_recv = time.time()
        self.send(T.MSG_LOGIN, T.encode_client_login_reply(True, 0))
        log(f"> 登录应答 success=True user={acct.username!r} uid={acct.uid}"
            f" ip={ip}")
        try:
            SS.ensure(self, acct)
        except Exception as e:
            log(f"! 新账号存档初始化失败 {acct.uid}: "
                f"{type(e).__name__} {e}")
        self._after_login()

    def _after_login(self):
        # 把上次的任务进度装回来（线上按账号，离线走全局档）
        try:
            import quests as Q2
            Q2.restore(self)
        except Exception as e:
            log(f"! 恢复任务存档失败: {type(e).__name__} {e}")
        # 2026-10-30 用户：开局模板误发 100 万 BC / 1000 友情 → 首次登录回收。
        # 只在线上服执行；标记写入存档，回收后不会重复扣。
        try:
            import currency as _CUR
            if SC.ONLINE and _CUR.reclaim_starter_grant(self):
                log("> [货币] 已回收开局误发的 100 万 BC / 1000 友情")
        except Exception as e:
            log(f"! 开局货币回收失败: {type(e).__name__} {e}")
        # 2026-10-26 用户：开服新人礼包（礼盒 990001）在每个存档第一次
        # 登录时发到信箱（当前无联网账号，按存档一人一份；幂等标记在
        # 存档 welcome_mail_sent，删信/领取后不重发）。
        try:
            H.ensure_welcome_mail(self)
        except Exception as e:
            log(f"! 新人礼包邮件失败: {type(e).__name__} {e}")
        # P0-1：旧存档装备补套装标签（不重滚词条；新装备在 items.grant
        # 时已带词条/标签）。只补一次有变化的记录，随后落盘。
        try:
            import equip_affix as _EA
            _n_tag = _EA.heal_set_tags(self)
            if _n_tag:
                import quests as _Qtag
                _Qtag.persist(self)
                log(f"> [装备] 补套装标签：{_n_tag} 件")
        except Exception as e:
            log(f"! 装备套装标签自愈失败: {type(e).__name__} {e}")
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
        # 2026-11-01 究极觉醒自愈：旧 `_transform_role` 在
        # special_next == 自己时会把 rid 从 roles_owned 删掉但不加回，
        # 导致 role_dupes 里的实例全部从客户端 RolePool 消失。
        # 修复代码已阻止新发生；这里修复已经踩中的存档。
        try:
            import player_data as PDh2
            _added, _dedup = PDh2.heal_role_ownership(self)
            if _added or _dedup:
                log("> [角色] 自愈角色归属：补回 %s，去重 %s 个实例 uid"
                    % (_added, _dedup))
                import quests as _Qown
                _Qown.persist(self)
        except Exception as e:
            log(f"! 角色归属自愈失败: {type(e).__name__} {e}")
        # 2026-11-01 用户第 3 条：男女主默认普通石英（201 HP1 / 302 攻撃1）
        # 实物化。老档里 302 的默认值从未发过实物，槽1 已被 273 写成 0；
        # 这里一次性补物品 + 装回槽1（default_quartz_done 防重复）。
        try:
            import player_data as PDq
            _dq = PDq.ensure_default_quartz(self)
            if _dq:
                log("> [角色] 默认石英已补：%s" % (_dq,))
        except Exception as e:
            log(f"! 默认石英补发失败: {type(e).__name__} {e}")
        self.push(R.C_SESSION,
                  uint32=[[1], []],
                  uint64=[[0]],
                  strings=[[SERVER_VERSION]])
        log(f"> RPC PlayerSessionClientCmd(NotifySessionEstablished) ver={SERVER_VERSION}")
        if SC.ONLINE and self.account_uid:
            try:
                import quests as _Qp
                _Qp.persist(self)
            except Exception as e:
                log(f"! 初始存档落盘失败 {self.account_uid}: "
                    f"{type(e).__name__} {e}")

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
    srv.listen(max(16, min(128, SC.MAX_CONNS)))
    log(f"游戏服监听 {HOST}:{port}")
    while True:
        try:
            s, a = srv.accept()
        except OSError:
            break
        if SC.ONLINE:
            with ACTIVE_LOCK:
                total = len(ACTIVE_CONNS)
            if total >= SC.MAX_CONNS:
                log(f"! 连接数限制：{a}（总 {total}）")
                try:
                    s.close()
                except Exception:
                    pass
                continue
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


def _gm_start_battle(c, mobs):
    """GM 测试战统一入口：标记 gm_test_battle 后开战。

    ★ 2026-10-26：GM 世界BOSS 测试一进战斗就卡死（客户端
      `RPCStartStatus.HandleCmd → GetAttackData` NRE）。正式挑战战
      （battle_type=2）同一套 225/218 开场没问题，GM 测试战不走挑战面板，
      客户端此时对 MASTER ARTS 开场演出处理不完整。测试战不需要开场特效，
      直接跳过（battle.on_battle_ready 看到标记就回 211 放行）。
    """
    c.state["gm_test_battle"] = True
    B.run_auto_battle(c, mobs)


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
        _battle_file = next((p for p in TRIGGER_FILES
                             if os.path.exists(p)), None)
        if _battle_file:
            try:
                os.remove(_battle_file)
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
                    _gm_start_battle(c, _mobs)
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

        _dungeon_file = next((p for p in DUNGEON_TRIGGER_FILES
                              if os.path.exists(p)), None)
        if _dungeon_file:
            try:
                os.remove(_dungeon_file)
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

        _quest_file = next((p for p in QUEST_TRIGGER_FILES
                            if os.path.exists(p)), None)
        if _quest_file:
            try:
                with open(_quest_file, encoding="utf-8") as f:
                    text = f.read().strip()
            except OSError:
                text = ""
            try:
                os.remove(_quest_file)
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

        _story_file = next((p for p in STORY_TRIGGER_FILES
                            if os.path.exists(p)), None)
        if _story_file:
            try:
                with open(_story_file, encoding="utf-8") as f:
                    # lstrip(BOM)：PowerShell Set-Content -Encoding UTF8 会带
                    # BOM，verb 变成 "﻿report" 不匹配任何分支（实机踩过）。
                    text = f.read().strip().lstrip("\ufeff").strip()
            except OSError:
                text = ""
            try:
                os.remove(_story_file)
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

        _gm_file = next((p for p in GM_TRIGGER_FILES
                         if os.path.exists(p)), None)
        if _gm_file:
            try:
                with open(_gm_file, encoding="utf-8") as f:
                    text = f.read().strip().lstrip("\ufeff").strip()
            except OSError:
                text = ""
            try:
                os.remove(_gm_file)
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
                    elif verb in ("questaudit", "qaudit"):
                        import quests as Q4
                        rows = Q4.audit(c)
                        if not rows:
                            log(f"> GM: 进行中任务审计：无 -> {c.addr}")
                        for row in rows:
                            log("> GM: 任务审计 %(qid)s %(name)s "
                                "completed=%(step)s pending=%(pending)s "
                                "input=%(step_input)s/%(step_count)s" % row)
                    elif verb in ("questrescue", "qrescue") and len(parts) > 1:
                        import quests as Q4
                        if parts[1].lower() in ("list", "audit"):
                            for row in Q4.audit(c):
                                log("> GM: 任务审计 %(qid)s %(name)s "
                                    "completed=%(step)s pending=%(pending)s "
                                    "input=%(step_input)s/%(step_count)s" % row)
                        else:
                            # questrescue <qid> [soft|step|quest|reset|start] [name]
                            qid = int(parts[1])
                            mode = parts[2].lower() if len(parts) > 2 else "step"
                            target = parts[3] if len(parts) > 3 else ""
                            if target and (c.state.get("player_name") or "") != target:
                                continue
                            bkp = _backup_save("rescue")
                            info = Q4.rescue(c, qid, mode)
                            log(f"> GM: 任务救援 qid={qid} mode={mode} "
                                f"target={target or '*'} backup={bkp} "
                                f"-> {info} -> {c.addr}")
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
                    elif verb in ("affix", "eqaffix"):
                        # P0-1 spike：发一件带原生 eq_extra_attr 的测试装备。
                        # `affix [itemId]`，默认 410000 緋紅丸。
                        import items as IT4
                        iid = int(parts[1]) if len(parts) > 1 else 410000
                        test_attr = {
                            "eq_extra_attr": {"attrs": {
                                "0": {"id": 6, "value_type": 2, "value": 10},
                                "1": {"id": 2, "value_type": 2, "value": 10},
                                "2": {"id": 24, "value_type": 2, "value": 10},
                                "3": {"id": 26, "value_type": 1, "value": 5},
                                "4": {"id": 10, "value_type": 1, "value": 3},
                            }},
                            "eq_set_id": 1,
                        }
                        IT4.grant(c, iid, 1, attr=test_attr)
                        log(f"> GM: 发放词条测试装备 {iid}（STR+10% / HP+10% / "
                            f"伤害+10% / 减伤+5 / SPD+3）-> {c.addr}")
                    elif verb in ("settest", "eqset"):
                        # P0-1 套装 spike：发同套 1 的武器/防具/饰品各 1 件，
                        # 方便一次穿满 3 件看 3/3 tooltip / 属性。
                        import items as IT5
                        for _iid in (410000, 706001, 65002):
                            IT5.grant(c, _iid, 1, attr={
                                "eq_set_id": 1,
                                "eq_set_text": "セット：紅蓮の剣士",
                                "eq_extra_attr": {"attrs": {
                                    "0": {"id": 6, "value_type": 2,
                                          "value": 5},
                                }},
                            })
                        log(f"> GM: 发放套装测试 3 件（紅蓮の剣士："
                            f"410000/706001/65002）-> {c.addr}")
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
                        _gm_start_battle(c, _gm_test_mobs(spec))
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
                        _gm_start_battle(c, _gm_test_mobs(spec))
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
                            _gm_start_battle(c, _gm_test_mobs(_spec))
                            log(f"> GM: 测试战斗 背景 {parts[1]}（scene {_scen}，"
                                f"敌人 role={_spec.get('role')} HP{TEST_BATTLE_HP} x1）"
                                + ("（该场景设计表 normal_music=0，原版无战斗 BGM）"
                                   if _scen in BSCENE_NO_BATTLE_BGM else "")
                                + f" -> {c.addr}")
                    elif verb in ("worldbossx", "wbtest", "wbx"):
                        # 自定义世界BOSS测试（2026-10-25 用户要求）：
                        #   Studio「世界BOSS测试」页写 servers/worldboss_test.json，
                        #   这里按配置直传 enemy_roles（HP/STR/ATS/DEF/ADF/SPD/
                        #   MOV/DEX/AGL/RNG + 异常抗性百分比），不读写
                        #   battle_spec.json，也不进挑战/排行榜账本。
                        import json as _jx
                        import os as _ox
                        import challenge as _CHX
                        _wp = _ox.path.join(
                            _ox.path.dirname(_ox.path.abspath(__file__)),
                            "worldboss_test.json")
                        try:
                            with open(_wp, encoding="utf-8") as _wf:
                                _cfg = _jx.load(_wf) or {}
                        except Exception as _we:
                            log(f"! GM: 读 worldboss_test.json 失败：{_we}")
                            _cfg = {}
                        try:
                            _role = int(_cfg.get("role") or 990305)
                        except (TypeError, ValueError):
                            _role = 990305
                        _name = str(_cfg.get("name") or ("role %d" % _role))
                        try:
                            _lv = max(1, int(_cfg.get("lv") or 1))
                        except (TypeError, ValueError):
                            _lv = 1
                        try:
                            _hp = max(1.0, float(_cfg.get("hp") or 10000000))
                        except (TypeError, ValueError):
                            _hp = 10000000.0
                        try:
                            _hpmax = max(_hp, float(_cfg.get("hp_max") or _hp))
                        except (TypeError, ValueError):
                            _hpmax = _hp
                        _atk = int(_cfg.get("atk") or 0)
                        if not _atk:
                            _rbx = _CHX._rb_info(_role)
                            _atk = int(_rbx.get("atk") or 24601)
                        _stats = {}
                        _keys = (("str", 6), ("def", 7), ("ats", 8), ("adf", 9),
                                 ("spd", 10), ("mov", 11), ("dex", 12),
                                 ("agl", 13), ("rng", 14))
                        for _k, _a in _keys:
                            if _cfg.get(_k) is None:
                                continue
                            try:
                                _stats[_a] = float(_cfg[_k])
                            except (TypeError, ValueError):
                                pass
                        _spd = float(_stats.get(10) or _cfg.get("spd") or 100.0)
                        _resist = {}
                        # 界面抗性 == 内置新BOSS模板（一阶段）时，月曜不发送
                        # 绝对覆盖值，交给 battle._monday_boss_resist 按阶段
                        # 处理（否则二阶段会被一阶段的 85% 等覆盖掉）。
                        # 用户改过任意一项 → resist_auto=False → 按填写值覆盖。
                        if not (_cfg.get("resist_auto")
                                and int(_role) == int(B.MONDAY_BOSS_ROLE)):
                            for _k, _v in (_cfg.get("resist") or {}).items():
                                try:
                                    _resist[str(int(_k))] = max(
                                        0.0, min(100.0, float(_v)))
                                except (TypeError, ValueError):
                                    continue
                        _er = _CHX._enemy_role_data(
                            _role, _hp, _hpmax, lv=_lv, attrs=_stats)
                        _er["uid"] = "wbx-%d" % _role
                        _mobs = {
                            "roles": [_role], "uids": ["wbx-%d" % _role],
                            "group": 1, "lv": _lv, "spds": [_spd],
                            "hps": [float(_hp)], "hp_override": True,
                            "atk": int(_atk), "atk_list": [int(_atk)],
                            "scrafts": [0],
                            "client_mob_ids": [],
                            "total_mob_ids": [int(_role)],
                            "enemy_roles": [_er],
                            "enemy_art_rate": float(
                                _cfg.get("art_rate") or 0),
                            "resist": _resist,
                            # 2026-10-25：自定义世界BOSS测试也按 role 对应
                            # 曜日背景（不在七只内 → 当前曜日）。
                            "scene": _CHX.scene_for_role(_role),
                            "world_boss_role": int(_role)
                            if B.WB.is_boss_role(_role) else 0,
                            "world_boss_hp_max": float(_hpmax),
                            "monday_boss": int(_role) == int(
                                B.MONDAY_BOSS_ROLE),
                            "monday_hp_max": float(_hpmax),
                        }
                        for _k, _a in _keys:
                            if _a in _stats:
                                _mobs[_k + "s"] = [_stats[_a]]
                        # 2026-10-28：未填写 DEF/ADF 的世界BOSS也按基础值 0
                        # 交给 player_damage（否则回落 _mob_attrs 4587/1800）。
                        if B.WB.is_boss_role(_role):
                            _mobs.setdefault("defs", [0.0])
                            _mobs.setdefault("adfs", [0.0])
                        c.state.pop("battle_type", None)
                        _gm_start_battle(c, _mobs)
                        log(f"> GM: 世界BOSS自定义测试 {_name}"
                            f"（role {_role} / lv {_lv} / HP{int(_hp)}"
                            f" / STR{_stats.get(6)} DEF{_stats.get(7)}"
                            f" ATS{_stats.get(8)} ADF{_stats.get(9)}"
                            f" SPD{_spd} / 抗性{len(_resist)} 项）"
                            f" -> {c.addr}")
                    elif verb in ("dummy", "traitsdummy", "mock"):
                        # 2026-10-29 用户要求：改造词条测试木桩。
                        # 6 只高 HP、低攻、无战技/アーツ、即死免疫（8244 +
                        # 141 抗性 100%）。6 只用于测延焼扩散。
                        # 指令 = dummy（不读写 battle_spec.json）。
                        _dspec = {
                            "role": 100017,      # 咪西猫：模型/技能客户端都有
                            "count": 6,
                            "hp": 50000000,      # 5000 万，够吃很多次词条 tick
                            "hp_override": True,
                            "lv": 80,
                            "spd": 20,
                            "atk": 1,            # 不还手
                            "def": 1000,
                            "adf": 1000,
                            "enemy_cp": 0,
                            "enemy_art_rate": 0,
                            "enemy_craft_rate": 0,
                            "enemy_role_data": True,
                            "enemy_statuses": [8244],
                            "resist": {"141": 100},
                        }
                        _mobs = _gm_test_mobs(_dspec)
                        if not _mobs:
                            log("! GM: dummy 木桩生成失败")
                        else:
                            _gm_start_battle(c, _mobs)
                            log("> GM: 词条木桩 ×6（HP 5000万，ATK 1，"
                                "即死免疫 8244/141）-> %s" % c.addr)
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
                            # 战斗设置工具的世界BOSS覆盖（只取角色/Lv/SPD/
                            # 普攻/DEF/ADF；GM 测试的 HP 固定 999999 不变）。
                            _ov = _CH._boss_override(_role)
                            _ov2 = {k: v for k, v in (_ov or {}).items()
                                    if k not in ("hp", "hp_max")}
                            _cfg = _CH._apply_boss_override(
                                _role, _atk, _spd, TEST_BATTLE_HP, _name, _ov2)
                            _role = _cfg["role"]
                            _atk = _cfg["atk"]
                            _spd = _cfg["spd"]
                            _lv = _cfg["lv"]
                            _attrs = {}
                            if _cfg["def"] is not None:
                                _attrs[7] = _cfg["def"]
                            if _cfg["adf"] is not None:
                                _attrs[9] = _cfg["adf"]
                            if (_ov or {}).get("spd") is not None:
                                _attrs[10] = _spd
                            _mobs = {
                                "roles": [_role],
                                "uids": ["wbt-%d" % _role],
                                "group": 1,
                                "lv": _lv,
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
                                    _role, TEST_BATTLE_HP, TEST_BATTLE_HP,
                                    lv=_lv, attrs=_attrs)],
                                # 2026-10-25：测试战斗也按曜日背景
                                # （worldboss 1-7 → 月 b08 … 日 b14）
                                "scene": _CH.WORLD_BOSS_SCENES[_idx - 1],
                                "world_boss_role": int(_role)
                                if B.WB.is_boss_role(_role) else 0,
                                "world_boss_hp_max": float(TEST_BATTLE_HP),
                                "monday_boss": int(_role) == int(
                                    B.MONDAY_BOSS_ROLE),
                                "monday_hp_max": float(TEST_BATTLE_HP),
                            }
                            if _cfg["def"] is not None:
                                _mobs["defs"] = [float(_cfg["def"])]
                            if _cfg["adf"] is not None:
                                _mobs["adfs"] = [float(_cfg["adf"])]
                            # 2026-10-28：世界BOSS 基础 DEF/ADF=0；GM 测试
                            # 没覆盖时也要显式写 0，否则 player_damage 回落到
                            # _mob_attrs（4587/1800）。
                            if B.WB.is_boss_role(_role):
                                _mobs.setdefault("defs", [0.0])
                                _mobs.setdefault("adfs", [0.0])
                            c.state.pop("battle_type", None)
                            _gm_start_battle(c, _mobs)
                            log(f"> GM: 世界BOSS测试 {_idx} {_name}"
                                f"（role {_role} / lv {_lv} / "
                                f"HP{TEST_BATTLE_HP} x1）"
                                + (f"　[战斗设置覆盖 {_ov}]" if _ov else "")
                                + f" -> {c.addr}")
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
                        # 直接入包：`item <id> [n] [lv]`（n 默认 1；lv 给装备
                        # 强化等级，如 +5 测试装；147/145 推送带出）
                        import items as IT4
                        iid = int(parts[1])
                        n = int(parts[2]) if len(parts) > 2 else 1
                        lv = int(parts[3]) if len(parts) > 3 else 0
                        attr = None
                        if lv > 0:
                            import equip as EQ4
                            import equip_affix as EA4
                            lg = EQ4._level_group(iid)
                            attr = EA4.new_item_attr(iid)
                            if lg:
                                attr["enhancement"] = {
                                    "level": {"id": lg, "lv": lv, "xp": 0},
                                    "equipped_times": -1,
                                    "max_equipped_times": -1,
                                }
                            EA4.refresh_texts(attr)
                        got = IT4.grant(c, iid, n, attr=attr)
                        log(f"> GM: 物品 {iid} x{n} lv{lv} 直接入包（现有 {got}）-> {c.addr}")
                    elif verb in ("clearwarehouse", "clearstorage", "clearitems"):
                        # GM 工具「清空仓库道具」：只清仓库页，保留任务/リュック/
                        # 已穿装备/已装备回路/已镶嵌星石（items.clear_warehouse）。
                        import items as ITW
                        _rm, _left, _st = ITW.clear_warehouse(c)
                        import quests as QC
                        QC.persist(c)
                        log(f"> GM: 清理仓库 {_rm} 条（剩余 {_left} 条，"
                            f"星石 {_st} 颗）-> {c.addr}")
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
                    elif verb in ("rolebulk", "grantroles") \
                            and len(parts) > 1:
                        # 批量直接入角色仓库：`rolebulk 62106,2505,...`
                        # （计算器「发送阵容到仓库」用；已拥有跳过）
                        import player_data as _PDb
                        _raw = " ".join(parts[1:]).replace("，", ",") \
                            .replace(";", ",")
                        _ids = [int(x) for x in
                                _raw.replace(" ", ",").split(",")
                                if x.strip().isdigit()]
                        _add3 = _PDb.grant_roles_bulk(c, _ids)
                        if _add3:
                            H.push_role_sync(c)
                            H.push_level_sync(c)
                            import quests as _Qb
                            _Qb.persist(c)
                        log(f"> GM: 批量角色 {len(_ids)} 只 → 新增 "
                            f"{len(_add3)}，角色总数 "
                            f"{len(_PDb.roles_owned(c))} -> {c.addr}")
                    elif verb in ("roledel", "revokerole") \
                            and len(parts) > 1:
                        # 从角色仓库删除：`roledel 62106,2505,...`
                        # （计算器「从仓库删除阵容」用；同时移出出战/替补）
                        import player_data as _PDd
                        _raw = " ".join(parts[1:]).replace("，", ",") \
                            .replace(";", ",")
                        _ids = [int(x) for x in
                                _raw.replace(" ", ",").split(",")
                                if x.strip().isdigit()]
                        _rem = _PDd.revoke_roles_bulk(c, _ids)
                        if _rem:
                            # 同时清掉这些角色的测试阵容覆盖，避免残留
                            _tl = c.state.get("test_lineup") or {}
                            _tlm = _tl.get("members") or {}
                            for _r in _rem:
                                _tlm.pop(str(_r), None)
                            if not _tlm:
                                c.state.pop("test_lineup", None)
                            H.push_role_sync(c)
                            H.push_level_sync(c)
                            import quests as _Qd
                            _Qd.persist(c)
                        log(f"> GM: 删除角色 {len(_rem)} 只（请求 "
                            f"{len(_ids)}），角色总数 "
                            f"{len(_PDd.roles_owned(c))} -> {c.addr}")
                    elif verb in ("testlineup", "testparty"):
                        # 计算器「发送测试阵容」：读 servers/test_lineup.json，
                        # 给这些 role 临时套 Lv80/满技能/自定义属性。
                        # 只写 conn.state["test_lineup"]，不动 role_lv/
                        # role_attr_bonus/设计表；testlineupoff 即恢复。
                        import json as _jtl
                        import os as _otl
                        import player_data as _PDtl
                        _p = _otl.path.join(
                            _otl.path.dirname(_otl.path.abspath(__file__)),
                            "test_lineup.json")
                        try:
                            with open(_p, encoding="utf-8") as _f:
                                _cfg = _jtl.load(_f) or {}
                        except Exception as _e:
                            log(f"! GM: 读 test_lineup.json 失败：{_e}")
                            _cfg = {}
                        _members, _ids = {}, []
                        for _m in (_cfg.get("members") or []):
                            try:
                                _rid = int(_m.get("role") or 0)
                            except (TypeError, ValueError):
                                continue
                            if _rid <= 0:
                                continue
                            _attrs = {}
                            for _k, _v in (_m.get("attrs") or {}).items():
                                try:
                                    _attrs[str(int(_k))] = float(_v)
                                except (TypeError, ValueError):
                                    continue
                            _skills = []
                            for _s in (_m.get("skills") or []):
                                try:
                                    _si = int(_s)
                                except (TypeError, ValueError):
                                    continue
                                if _si > 0 and _si not in _skills:
                                    _skills.append(_si)
                            _members[str(_rid)] = {
                                "level": 80,
                                "attrs": _attrs,
                                "skills": _skills,
                                "crit": float(_m.get("crit") or 0),
                                "crit_extra": float(
                                    _m.get("crit_extra") or 0),
                                "dmg_pct": float(_m.get("dmg_pct") or 0),
                                "receive_pct": float(
                                    _m.get("receive_pct") or 0),
                                "receive_point": float(
                                    _m.get("receive_point") or 0),
                            }
                            _ids.append(_rid)
                        if _members:
                            c.state["test_lineup"] = {
                                "active": True, "members": _members}
                            _add = _PDtl.grant_roles_bulk(c, _ids)
                            # 2026-10-31 PR #23 复审：testlineup 会改角色
                            # master_iid/master_sid 并持久化；关闭时必须恢复
                            # 玩家原来的核心回路。快照只记第一次，重复
                            # testlineup 不覆盖原始值。
                            _test_lineup_mq_snapshot(c, _ids, _PDtl)
                            # 2026-10-25 用户第 3 条：测试阵容角色自带
                            # 92016 大无敌核心回路（每人一份实例）。
                            _mq_n = 0
                            for _rid in _ids:
                                _mi, _ms = _PDtl.equip_test_master_quartz(
                                    c, _rid)
                                if _mi:
                                    _mq_n += 1
                            H.push_role_sync(c)
                            H.push_level_sync(c)
                            if _mq_n:
                                # 导力器面板也立即刷新（master_quartz_sid）
                                try:
                                    H._data_segment(
                                        c, R.C_ORBMENT, 512,
                                        H._orbment_payload(c))
                                except Exception:
                                    pass
                            import quests as _Qtl
                            _Qtl.persist(c)
                            log(f"> GM: 测试阵容 {len(_members)} 人"
                                f"（Lv80/满技能/自定义属性，新增 {len(_add)}，"
                                f"大无敌核心回路 {_mq_n} 人）"
                                f" -> {c.addr}")
                        else:
                            log("! GM: test_lineup.json 没有有效成员")
                    elif verb in ("testlineupoff", "testclear"):
                        # 关闭测试阵容：角色恢复原等级/属性（不删数据），
                        # 并把 testlineup 改过的核心回路恢复到开启前的快照。
                        c.state.pop("test_lineup", None)
                        import player_data as _PDoff
                        if _test_lineup_mq_restore(c, _PDoff):
                            try:
                                H._data_segment(
                                    c, R.C_ORBMENT, 512,
                                    H._orbment_payload(c))
                            except Exception:
                                pass
                        H.push_role_sync(c)
                        H.push_level_sync(c)
                        try:
                            import quests as _Qoff
                            _Qoff.persist(c)
                        except Exception:
                            pass
                        log(f"> GM: 关闭测试阵容覆盖（核心回路已恢复）"
                            f" -> {c.addr}")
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
                        # 角色栏位：显示当前值（基础 50 + 购买扩充）。
                        _curmax = H._ROLE_BASE_MAX + int(
                            c.state.get("role_max_extra") or 0)
                        c.push(R.C_ROLE, uint32=[[520],
                                                 [_curmax - H._ROLE_CLIENT_ADDITIONAL]],
                               strings=[[]])
                        log(f"> GM: 指名召集[{_page}] {len(_rids)} 只 → 新增 "
                            f"{len(_add2)}，角色总数 "
                            f"{len(_PDr2.roles_owned(c))}，栏位 "
                            f"{_curmax} -> {c.addr}")
                    elif verb in ("rolemax", "rolelimit"):
                        # 角色栏位上限：`rolemax [N]`；不写 N = 当前值。
                        # N 会写进存档 role_max_extra（N - 基础 50），
                        # 避免下次登录被重置回基础值。上限 1000。
                        _curmax = H._ROLE_BASE_MAX + int(
                            c.state.get("role_max_extra") or 0)
                        _n = int(parts[1]) if len(parts) > 1 else _curmax
                        _n = max(H._ROLE_BASE_MAX,
                                 min(H.ROLE_MAX_NUMBER, int(_n)))
                        c.state["role_max_extra"] = max(
                            0, _n - H._ROLE_BASE_MAX)
                        import quests as _Qrm
                        _Qrm.persist(c)
                        c.push(R.C_ROLE, uint32=[[520],
                                                 [_n - H._ROLE_CLIENT_ADDITIONAL]],
                               strings=[[]])
                        log(f"> GM: 角色栏位 {_n} -> {c.addr}")
                    elif verb in ("bpexpand", "capacity") and len(parts) > 1:
                        # GM 直接扩背包容量：`bpexpand <bp> [n]`
                        # bp: 1=リュック / 2=倉庫 / 6=鑑定袋；免费、不走 BC。
                        # 客户端鉴定面板没有扩容按钮，用这条给鉴定袋加格。
                        _bp = int(parts[1])
                        _n = int(parts[2]) if len(parts) > 2 else 1
                        _caps = c.state.setdefault("backpack_caps", {})
                        _buys = c.state.setdefault("backpack_buys", {})
                        _base = H._BACKPACK_CAPS[_bp - 1] if 1 <= _bp <= 8 else 0
                        _cur = int(_caps.get(str(_bp)) or _base)
                        _step = int(H._BP_BUY_STEP.get(_bp, 1))
                        _caps[str(_bp)] = _cur + _step * max(0, _n)
                        _buys[str(_bp)] = int(_buys.get(str(_bp)) or 0) + max(0, _n)
                        import quests as _Qbp
                        _Qbp.persist(c)
                        c.push(R.C_BACKPACK,
                               uint32=[[146], [0, 1]], uint64=[[0]],
                               strings=[[H.backpack_info_json(c)]])
                        log(f"> GM: 背包扩张 bp={_bp} {_cur} -> "
                            f"{_caps[str(_bp)]} -> {c.addr}")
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
                        # 附件摘要：模板有 {summary} 就替换，没有就换行追加
                        # （2026-10-31 用户：GM 邮件正文看不到附件）
                        try:
                            rec["content"] = H.mail_content_with_summary(
                                rec["content"], rec)
                        except Exception:
                            pass
                        mails.append(rec)
                        import quests as Q5
                        Q5.persist(c)
                        H.h_mail(c, [[3]], [[0]], [], [[]])   # 未读数即时推（图标亮）
                        log(f"> GM: 邮件发放 {verb} {mid} x{n}"
                            f"（uid {uid}，信箱共 {len(mails)} 封）-> {c.addr}")
                    elif verb in ("mailbox", "mailgift") and len(parts) > 1:
                        # 以邮件发放**礼盒**：`mailbox <giftboxId> [subject]`
                        # 客户端按本地 design giftbox 行显示内容/附件图标；
                        # 服务器领取时 rewards.resolve_group 展开（box_overrides
                        # 可覆盖内容）。礼盒 id 必须在客户端 design_2 有行，
                        # 否则 hasAttachment=false，领不了。
                        import time as _t
                        mails = c.state.setdefault("mails", [])
                        gid = int(parts[1])
                        subject = " ".join(parts[2:]) if len(parts) > 2 \
                            else ("2026復活記念" if gid == 990001
                                  else "ギフトボックス")
                        uid = "gm-box-%d-%d" % (int(_t.time() * 1000), gid)
                        tpl = mail_template()
                        rec = {"uid": uid,
                               "format": int(tpl.get("format") or 1),
                               "read": False, "ts": int(_t.time()),
                               "subject": subject,
                               "sender": tpl["sender"],
                               # 2026-10-26 用户：正文不再带礼盒名/new01
                               "content": "ギフトボックスをお届けします。"
                                          "受取ボタンで開封できます。",
                               "giftbox": gid}
                        mails.append(rec)
                        import quests as Q6
                        Q6.persist(c)
                        H.h_mail(c, [[3]], [[0]], [], [[]])
                        log(f"> GM: 礼盒邮件 {gid}「{subject}」"
                            f"（uid {uid}，信箱共 {len(mails)} 封）-> {c.addr}")
                    else:
                        log(f"! GM 指令无法识别: {text!r}（支持: exp <N> / lv <N> /"
                            f" mira <N> / bc <N> / sepith <N> / friend <N> / ap [<N>] /"
                            f" bubble / achv <id[,id]> / achvclaim <id[,id]> /"
                            f" trig <id[,id]> / item <id> [n] [lv] / qxpmax /"
                            f" clearwarehouse /"
                            f" role <id> / roleall [general|avatar|special] /"
                            f" rolemax [N] / bpexpand <1|2|6> [n] /"
                            f" mailitem <id> [n] / mailcur <t> [n] / mailrole <id> [n] /"
                            f" mailbox <giftboxId> [subject] /"
                            f" worldboss <1-7> / wbdmg [<N>]（默认 50 亿）/"
                            f" dummy（词条木桩×6：HP5000万/免即死/不还手）/"
                            f" mobstat <属性...> / testbattle /"
                            f" estatus <状态id> [回合] [params...] /"
                            f" gstatus <enemy|ally|all|Order> <状态id> "
                            f"[回合] [params...] /"
                            f" fixdmg <phys|mag> <X> [enemy|self] /"
                            f" fixmode <self|enemy|off> [<X>]）")
                except Exception as e:
                    log(f"! GM 指令失败: {type(e).__name__} {e}")
        time.sleep(0.4)


AUTOSAVE_SECONDS = int(os.environ.get("AKATSUKI_AUTOSAVE_SECONDS", "300"))


def autosave_loop(stop_event):
    """在线服每 5 分钟给已登录连接落一次盘（事件驱动写档的兜底）。

    正常操作（任务/奖励/抽卡/商店/邮件/战斗结算/进出本等）本来就会
    quests.persist；这个定时器保证「某条路径忘了 persist」时最多丢 5 分钟。
    断线/停机还会在 flush_save 再存一次。
    """
    while not stop_event.wait(AUTOSAVE_SECONDS):
        with ACTIVE_LOCK:
            targets = [c for c in ACTIVE_CONNS
                       if getattr(c, "logged_in", False)]
        n = 0
        for c in targets:
            try:
                if c.flush_save():
                    n += 1
            except Exception as e:
                log(f"! 自动存档失败 {getattr(c, 'username', '-')}: "
                    f"{type(e).__name__} {e}")
        if n:
            log(f"> 自动存档：{n} 个在线账号")


def main():
    log("=" * 60)
    log(f"Mock 游戏服务器启动，版本串 {SERVER_VERSION}"
        f"，已注册 {len(H.HANDLERS)} 个处理器")
    log(f"> 运行模式：{SC.MODE}（规则={SC.RULES}，线上部署={SC.ONLINE}）")
    sessions_mod = None
    if SC.DEV_MULTI:
        try:
            SC.ensure_dirs()
            _ensure_dev_multi_saves()
            import sessions as sessions_mod
            log(f"> 开发版多账号：存档目录 {SC.SAVE_DIR}"
                f"（localtest 仍用 {SC.LEGACY_SAVE_PATH}）")
        except Exception as e:
            log(f"! 开发版多账号初始化失败: {type(e).__name__} {e}")
    if SC.ONLINE:
        try:
            SC.ensure_dirs()
            import accounts as _A
            _A.init_db()
            import save_store as _SS
            _SS.cleanup_tmp()
            import sessions as sessions_mod
            log(f"> 线上模式：账号库 {_A.db_path()}，"
                f"存档目录 {SC.SAVE_DIR}，连接上限 {SC.MAX_CONNS}")
            log(f"> 登录闸门：并发 {SC.LOGIN_CONCURRENCY}，"
                f"队列 {SC.LOGIN_QUEUE_MAX}，等待 {SC.LOGIN_WAIT_SECONDS}s；"
                f"单 IP 上限 {SC.MAX_CONNS_PER_IP}")
        except Exception as e:
            log(f"! 线上初始化失败: {type(e).__name__} {e}")
            return 2
    else:
        # 2026-10-27：每次启动先留一份存档（卡关救援/误操作可回滚）。
        _backup_save("startup")
    for p in PORTS:
        threading.Thread(target=listener, args=(p,), daemon=True).start()
    stop_event = threading.Event()
    if SC.ENABLE_FILE_TRIGGERS and (not SC.ONLINE
                                    or SC.ALLOW_BROADCAST_GM):
        threading.Thread(target=command_watcher, daemon=True).start()
        log("试玩触发：在该目录放一个文件 battle_now.txt 即推 StartBattle")
    else:
        log("GM/试玩文件触发通道已关闭")
    if sessions_mod is not None:
        threading.Thread(target=sessions_mod.reap_loop,
                         args=(stop_event,), daemon=True).start()
        try:
            import admin_console as _AC
            threading.Thread(target=_AC.serve, args=(stop_event,),
                             daemon=True).start()
        except Exception as e:
            log(f"! 管理控制台启动失败: {type(e).__name__} {e}")
    # B2：账号 API 与游戏服同进程，香港网页通过 WireGuard 调它。
    if int(getattr(SC, "ACCOUNT_API_PORT", 0) or 0) > 0:
        try:
            import account_api as _AA
            _AA.start_background(stop_event)
        except Exception as e:
            log(f"! 账号 API 启动失败: {type(e).__name__} {e}")
    if SC.ONLINE or SC.DEV_MULTI:
        threading.Thread(target=autosave_loop, args=(stop_event,),
                         daemon=True).start()
        log(f"自动存档间隔：{AUTOSAVE_SECONDS} 秒（在线/开发多账号兜底落盘）")

    def _stop(signum, frame):
        log(f"> 收到信号 {signum}，准备停止")
        stop_event.set()

    try:
        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)
    except Exception:
        pass
    try:
        while not stop_event.is_set():
            stop_event.wait(1)
    except KeyboardInterrupt:
        stop_event.set()
    if sessions_mod is not None:
        try:
            n = sessions_mod.shutdown_all(2)   # ServerInShutdown
            log(f"> 已通知 {n} 个在线会话下线")
        except Exception as e:
            log(f"! 关闭在线会话失败: {type(e).__name__} {e}")
    log("停止")
    return 0


if __name__ == "__main__":
    sys.exit(main())
