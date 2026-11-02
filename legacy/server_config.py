# -*- coding: utf-8 -*-
"""线上/离线运行配置。

原则：**离线默认行为完全不变**。
- 不设置 AKATSUKI_ONLINE 时，所有路径/监听地址与旧版一致；
- 线上部署通过环境变量覆盖，不需要改代码。

路径约定（线上）：
    /opt/akatsuki/data/saves/<uid>.json
    /opt/akatsuki/data/accounts.sqlite3
    /opt/akatsuki/data/backups/...
    /opt/akatsuki/logs/game_server.log

开发机不设环境变量时：
    SAVE_STATE_PATH = servers/save_state.json（旧路径）
    LOG_DIR         = stageA/logs（旧路径）
"""
import os


HERE = os.path.dirname(os.path.abspath(__file__))
STAGE_DIR = os.path.dirname(HERE)
TEMPLATE_PATH = os.path.join(HERE, "save_state.fresh_newgame_template.json")


def _env(name, default=""):
    v = os.environ.get(name)
    return default if v is None or v == "" else v


def _env_bool(name, default=False):
    v = os.environ.get(name)
    if v is None or v == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name, default):
    v = os.environ.get(name)
    if v is None or v == "":
        return int(default)
    try:
        return int(v)
    except (TypeError, ValueError):
        return int(default)


def _env_ports(name, default):
    v = os.environ.get(name)
    if v is None or v == "":
        return list(default)
    out = []
    for part in v.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            p = int(part)
        except ValueError:
            continue
        if 1 <= p <= 65535:
            out.append(p)
    return out or list(default)


# 离线全局档路径；测试/多开可用 AKATSUKI_SAVE_PATH 指到临时文件。
LEGACY_SAVE_PATH = _env("AKATSUKI_SAVE_PATH",
                        os.path.join(HERE, "save_state.json"))


# ---------------------------------------------------------------------------
# 模式与网络
# ---------------------------------------------------------------------------

ONLINE = _env_bool("AKATSUKI_ONLINE", False)

# 2026-10-30 任务口径：
#   AKATSUKI_ONLINE=1        -> 线上部署模式（VPS：账号/独立存档/登录校验）
#   AKATSUKI_RULES=online    -> 开发版：在线规则 + 本地离线数据/端口/客户端
#   不设 / AKATSUKI_RULES=offline -> 离线版（冻结基线）
# 线上部署强制在线规则，避免把 VPS 配成离线规则。
if ONLINE:
    RULES = "online"
else:
    RULES = _env("AKATSUKI_RULES", "offline").strip().lower()
    if RULES not in ("online", "offline"):
        RULES = "offline"
ONLINE_RULES = (RULES == "online")
MODE = "online" if ONLINE else ("dev" if ONLINE_RULES else "offline")

# 开发版多账号测试（只允许 dev）：两个客户端用不同 --token 登录，
# 各自落到独立存档；localtest 继续使用原来的 save_state.json，保证
# 现有开发档不被迁移/覆盖。线上/离线不受影响。
DEV_MULTI = (MODE == "dev" and _env_bool("AKATSUKI_DEV_MULTI", False))

# 线上由 nginx stream 回源，所以默认仍只绑本机。
HOST = _env("AKATSUKI_HOST", "127.0.0.1")
PORTS = _env_ports("AKATSUKI_PORTS", [22700] if ONLINE else [22700, 22701])

# nginx 的 `proxy_protocol on` 会先发一行 PROXY TCP4 ...
PROXY_PROTOCOL = _env_bool("AKATSUKI_PROXY_PROTOCOL", ONLINE)

MAX_CONNS = _env_int("AKATSUKI_MAX_CONNS", 200)
MAX_CONNS_PER_IP = _env_int("AKATSUKI_MAX_CONNS_PER_IP", 8)

# 在线版每日友情点（JST 06:00 周期）。友情池 priceType=-3；
# 本服没有好友经济来源，给每日固定量让友情池可用且会实际扣除。
FRIEND_POINT_DAILY = _env_int("AKATSUKI_FRIEND_POINT_DAILY", 1000)


# ---------------------------------------------------------------------------
# 数据目录
# ---------------------------------------------------------------------------

# 线上默认放到 stageA/online_data，实际部署用环境变量指到 /opt/akatsuki/data。
_DEFAULT_DATA = os.path.join(STAGE_DIR, "online_data") if ONLINE else HERE
DATA_DIR = _env("AKATSUKI_DATA_DIR", _DEFAULT_DATA)
SAVE_DIR = _env("AKATSUKI_SAVE_DIR", os.path.join(DATA_DIR, "saves"))
BACKUP_DIR = _env("AKATSUKI_BACKUP_DIR", os.path.join(DATA_DIR, "backups"))
ACCOUNTS_DB = _env("AKATSUKI_ACCOUNTS_DB", os.path.join(DATA_DIR, "accounts.sqlite3"))
WORLD_DIR = _env("AKATSUKI_WORLD_DIR", os.path.join(DATA_DIR, "world"))
# 网页账号旁路数据（网页封禁/会话/邮箱占用）；管理台删号时同步清理。
WEB_DB = _env("AKATSUKI_WEB_DB", os.path.join(DATA_DIR, "community.sqlite3"))

LOG_DIR = _env("AKATSUKI_LOG_DIR", os.path.join(STAGE_DIR, "logs"))
LOG_PATH = os.path.join(LOG_DIR, "game_server.log")
RPC_LOG_PATH = os.path.join(LOG_DIR, "rpc_received.log")
AUTH_LOG_PATH = os.path.join(LOG_DIR, "auth.jsonl")
ADMIN_LOG_PATH = os.path.join(LOG_DIR, "admin.log")

# GM / 调试文件触发通道；线上默认关闭。
ENABLE_FILE_TRIGGERS = _env_bool("AKATSUKI_ENABLE_FILE_TRIGGERS", not ONLINE)
ALLOW_BROADCAST_GM = _env_bool("AKATSUKI_ALLOW_BROADCAST_GM", not ONLINE)
DEBUG_TOOLS = _env_bool("AKATSUKI_DEBUG_TOOLS", not ONLINE)
RPC_LOG = _env_bool("AKATSUKI_RPC_LOG", not ONLINE)


# ---------------------------------------------------------------------------
# 账号 / 认证
# ---------------------------------------------------------------------------

REGISTRATION_OPEN = _env_bool("AKATSUKI_REGISTRATION_OPEN", True)

AUTH_ITERATIONS = _env_int("AKATSUKI_AUTH_ITERATIONS", 210000)
AUTH_SALT_BYTES = _env_int("AKATSUKI_AUTH_SALT_BYTES", 16)
AUTH_HASH_BYTES = _env_int("AKATSUKI_AUTH_HASH_BYTES", 32)
AUTH_CONCURRENCY = _env_int("AKATSUKI_AUTH_CONCURRENCY", 4)
# 新账号/改密最短长度；老账号仍按 4 位登录（迁移期）。
PASSWORD_MIN_NEW = _env_int("AKATSUKI_PASSWORD_MIN_NEW", 8 if ONLINE else 4)

LOGIN_FAIL_WINDOW = _env_int("AKATSUKI_LOGIN_FAIL_WINDOW", 900)
LOGIN_FAIL_LIMIT = _env_int("AKATSUKI_LOGIN_FAIL_LIMIT", 10)
LOGIN_LOCK_SECONDS = _env_int("AKATSUKI_LOGIN_LOCK_SECONDS", 900)
REGISTER_PER_IP_HOURLY = _env_int("AKATSUKI_REGISTER_PER_IP_HOURLY", 5)

STALE_SESSION_SECONDS = _env_int("AKATSUKI_STALE_SESSION_SECONDS", 45)
# 登录闸门：同时完整处理多少个登录（认证 + 读档 + 首屏同步）。
# 其余登录在内存里排队；超过等待时间回 errno 5，客户端显示“人数已达上限”。
LOGIN_CONCURRENCY = _env_int("AKATSUKI_LOGIN_CONCURRENCY", 8)
LOGIN_QUEUE_MAX = _env_int("AKATSUKI_LOGIN_QUEUE_MAX", 200)
LOGIN_WAIT_SECONDS = _env_int("AKATSUKI_LOGIN_WAIT_SECONDS", 20)
REAP_INTERVAL = _env_int("AKATSUKI_REAP_INTERVAL", 10)
SESSION_LOCK_SECONDS = _env_int("AKATSUKI_SESSION_LOCK_SECONDS", 5)


# ---------------------------------------------------------------------------
# 管理控制台（只监听本机）
# ---------------------------------------------------------------------------

ADMIN_HOST = _env("AKATSUKI_ADMIN_HOST", "127.0.0.1")
ADMIN_PORT = _env_int("AKATSUKI_ADMIN_PORT", 22799)
ADMIN_TOKEN = _env("AKATSUKI_ADMIN_TOKEN", "")
ADMIN_TOKEN_PATH = _env("AKATSUKI_ADMIN_TOKEN_PATH",
                        os.path.join(DATA_DIR, "admin.token"))


# ---------------------------------------------------------------------------
# B2：大陆游戏服 → 香港网页的账号 API
# ---------------------------------------------------------------------------
# 0 = 不启动（单机/香港整套部署保持原样）。B2 时大陆游戏服设成 WireGuard
# 内网端口（例如 22880），香港网页用 AKATSUKI_ACCOUNT_API_URL 调用。
ACCOUNT_API_HOST = _env("AKATSUKI_ACCOUNT_API_HOST", "127.0.0.1")
ACCOUNT_API_PORT = _env_int("AKATSUKI_ACCOUNT_API_PORT", 0)
ACCOUNT_API_TOKEN = _env("AKATSUKI_ACCOUNT_API_TOKEN", "")
ACCOUNT_API_TOKEN_PATH = _env(
    "AKATSUKI_ACCOUNT_API_TOKEN_PATH",
    os.path.join(DATA_DIR, "account_api.token"))


def ensure_dirs():
    """线上启动时创建目录；离线调用也无害。"""
    for p in (DATA_DIR, SAVE_DIR, BACKUP_DIR, WORLD_DIR, LOG_DIR):
        try:
            os.makedirs(p, exist_ok=True)
        except OSError:
            pass
