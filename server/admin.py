"""本机管理页（J8）：浏览器打开 http://127.0.0.1:<admin_port>/ 。普通设置按原版的开放顺序选一期，那时的卡池和活动一起开放（services/original_periods，
一次写好 gacha_limited、training_event、event_dungeon，选的是哪一期记在 period）；高级设置分开选，下面说的都在高级设置里，在那里保存过就不再算某一期（period 清空）。
用下拉菜单选哪些历史限定卡池开放，保存就写 config/schedule.json 的 gacha_limited；
另有「历史活动关卡」一栏选开放哪一期训练活动（写 training_event：活动键 → 开放日，立即保存），大乱闘的当周轮换是自动的；
「活动副本」一栏勾选开放哪些一次性活动副本（写 event_dungeon），按星期轮换的秘境照原版排期表。两栏共用一个按原版档期筛选的日期范围。

下拉菜单里是 services/gacha_catalog 的目录：每个组一行，带 UP 角色、属性 / 职业、日期、核对状态、封面图；
上面一排筛选（UP 名字、属性、职业、池类型、核对状态、组号区间、合并 UP 相同的、隐藏多出来的）。
只列有卡池行的、限定的池（没有卡池行的开不了；常驻池不用选）。每个组的卡池号：补出来的池 = 组号，现有的限定池可能不同（按 gacha_box 的 _gachaGroupId 找）。
改动对客户端在重新登录后生效（客户端登录时拉有效池清单）；服务器每次用到时按文件修改时间重读，不用重启。

只听 127.0.0.1（和游戏服的 bind 无关）；请求头的 Host 必须是本机或 config/server.json 的 game_host（模拟器经 10.0.2.2 连进来时，到这里还是本机连接，
只是 Host 头不同：游戏内的小圆点按钮用 WebView 打开这一页，见 patch_apk.py）、POST 的内容类型（分号前的部分）必须是 application/json、带 Origin 的同样只认这些地址
（浏览器里别的网页发 text/plain 的跨站请求不预检，所以光看类型不够，还要看 Origin / Sec-Fetch-Site）。
目录要的核对数据（data/gacha_wiki.json、gacha_banners.json）和封面图（data/covers/）是本机才有的，没有也能用，只是核对栏全是「无法核对」、没有缩略图。
依据见本地 docs/mobile/07-进度与实施手册.md 附录 B.9。
"""
import json
import logging
import os
import re
import shutil
import threading
import time
from datetime import date, datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from . import release as RELEASE
from .accounts import FIRST
from .core.clock import business_day
from .services import gacha_catalog as CATALOG
from .services import gacha_pools as POOLS
from .services import event_dungeon as ED
from .services import original_periods as PERIODS
from .services import schedule
from .services import training_event as TE

log = logging.getLogger(__name__)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
RULES = os.path.join(ROOT, "rules")
CHINESE_COVER = "tc_%d.jpg"                # 组的繁中横幅（design/covers_tc.py 从台服客户端裁出来的），多数组没有
PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "admin_page.html")
RESTART_CODE = 75                         # 管理页要求重启时游戏服进程的退出码；由 run_servers.py 拉起（环境变量 AKATSUKI_SUPERVISED）
SAVE_KEYS = {"currencies": dict, "items": dict, "roles_owned": list}     # 拿来认导入的文件：有就得是这个类型（新号可能没有）；quests 一定有
BACKUP_NAME = re.compile(r"^(save|before_restore|daily)_\d{8}_\d{6}\.json$")
MAX_ROWS = 600
MAX_BODY = 64 * 1024
MAX_SAVE = 32 * 1024 * 1024                # 导入的存档
LOCAL = ("127.0.0.1", "localhost", "::1")
POSTS = ("/api/period", "/api/active", "/api/events/active", "/api/dungeons/active", "/api/saves/backup", "/api/saves/restore", "/api/saves/import", "/api/accounts/register", "/api/accounts/reset", "/api/accounts/rename", "/api/restart")


def _json_file(name):
    try:
        with open(os.path.join(DATA, name), encoding="utf-8") as f:
            return json.load(f)
    except OSError:
        return []                                         # 没有这个文件（本机才有的数据）：正常
    except ValueError as e:
        log.warning("%s 不是有效的 JSON（%s），当没有", name, e)
        return []


def _rules(name):
    with open(os.path.join(RULES, name), encoding="utf-8") as f:
        return json.load(f)


def _read(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


class Pools:
    """目录 + 现在开着的池。目录第一次用到时才建（几秒），建好缓存。"""

    def __init__(self, design, config_path=None, covers_dir=None, wiki=None, banners=None):
        """wiki、banners：核对数据（不给就读 data/ 里本机的文件；测试给假的，不读本机数据）。"""
        self.design = design
        self.wiki, self.banners = wiki, banners
        self.config_path = config_path or schedule.CONFIG_PATH
        self.covers_dir = covers_dir or os.path.join(DATA, "covers")
        self._items = None
        self._periods = self._names = None
        self._lock = threading.Lock()

    def items(self):
        with self._lock:
            if self._items is None:
                boxes = {}
                for box in self.design.table("gacha_box").values():
                    if POOLS.is_limited(box):
                        boxes.setdefault(box["_gachaGroupId"], []).append(box["_id"])
                wiki = _json_file("gacha_wiki.json") if self.wiki is None else self.wiki
                built = CATALOG.build(self.design, wiki, self._banners())
                # 同一组既有按日历自己开的池、又有别的池时，选的是别的那个
                boxes = {g: [b for b in ids if not schedule.by_calendar(b)] or ids for g, ids in boxes.items()}
                self._items = [dict(it, boxes=sorted(boxes[it["group"]])) for it in built if it["group"] in boxes]
            return self._items

    def _banners(self):
        return _json_file("gacha_banners.json") if self.banners is None else self.banners

    def periods(self, activities):
        """原版的每一期；第一次用到时才排（一两秒），排好缓存（活动的候选来自设计表，不会变）。"""
        items = self.items()
        with self._lock:
            if self._periods is None:
                self._periods = PERIODS.build(items, self._banners(), activities)
            return self._periods

    def names(self):
        """{日文名: 繁中名}：卡池里的角色和活动。查不到译名的不在里面。"""
        with self._lock:
            if self._names is None:
                design, given = self.design, _rules("names_zh.json")
                roles = {r for row in design.table("gacha").values() for r in row["_role"] if r}
                pairs = [(CATALOG.role_name(design, r), CATALOG.role_name(design, r, "text_zh")) for r in sorted(roles)]
                pairs += Events(design).chinese()
                self._names = {**given["others"], **{ja: zh for ja, zh in reversed(pairs) if ja and zh}, **given["activities"]}
            return self._names

    def box_ids(self):
        return {b for it in self.items() for b in it["boxes"]}

    def active(self):
        return [int(i) for i in schedule.config()["gacha_limited"]]      # 读全局配置（schedule.CONFIG_PATH）：服务器用的就是它

    def cover_files(self):
        return {f for it in self.items() for f in (it["cover"], CHINESE_COVER % it["id"]) if f}

    def view(self, it, active):
        has_cover = bool(it["cover"]) and os.path.exists(os.path.join(self.covers_dir, it["cover"]))
        chinese = CHINESE_COVER % it["id"]
        keep = {k: it[k] for k in ("id", "boxes", "up_names", "element", "klass", "kind", "status", "date", "column", "extra", "merged", "size")}
        head = it["pool_names"][0] if not it["up_names"] and len(it["pool_names"]) == 1 else None       # 没有 UP、最高稀有度只有一个角色：BOX 池的头奖
        return dict(keep, head=head, cover=it["cover"] if has_cover else None,
                    cover_zh=chinese if os.path.exists(os.path.join(self.covers_dir, chinese)) else None, active=any(b in active for b in it["boxes"]))

    def search(self, query):
        """query 是 parse_qs 的结果。返回 (总数, 前 MAX_ROWS 个)；合并默认开。"""
        def one(key):
            return (query.get(key) or [""])[0]

        def number(key):
            return int(one(key)) if one(key).isdecimal() and one(key).isascii() else None

        items = self.items()
        if one("merge") != "0":
            items = CATALOG.dedupe(items)
        found = CATALOG.filter_items(items, None, number("element"), number("klass"), one("kind") or None, number("from"), number("to"),
                                     one("status") or None, one("hide_extra") == "1")
        if one("name"):                                                         # 日文名、繁中名都能搜
            found = [it for it in found if any(one("name") in n or one("name") in self.names().get(n, "") for n in it["up_names"] or it["pool_names"])]
        active = set(self.active())
        return len(found), [self.view(it, active) for it in found[:MAX_ROWS]]

    def state(self):
        """现在开着的池：目录里有的给全信息，不在目录里的（配置里留着的别的卡池号）只给号。"""
        active = set(self.active())
        by_box = {}
        for it in self.items():
            for b in it["boxes"]:
                by_box.setdefault(b, it)
        shown = list({by_box[b]["id"]: self.view(by_box[b], active) for b in sorted(active) if b in by_box}.values())
        return {"active": shown, "unknown": sorted(b for b in active if b not in by_box)}

    def save(self, ids):
        """ids：要开放的卡池号。不是限定卡池号的拒绝。"""
        if not isinstance(ids, list) or any(isinstance(i, bool) or not isinstance(i, int) for i in ids):
            raise ValueError("要整数卡池号的列表")
        bad = sorted(set(ids) - self.box_ids() - set(self.active()))          # 配置里原来就留着的号（目录里没有的）原样保留，不拒
        if bad:
            raise ValueError("不是可开放的限定卡池：%s" % bad)
        write_config(self.config_path, {"gacha_limited": sorted(set(ids)), "period": ""})


CONFIG_LOCK = threading.Lock()                                  # 卡池和活动两处保存共用：都是读 → 改 → 写同一个文件


def write_config(path, values):
    """改 config/schedule.json 的几项，别的项原样保留；文件读不了就拒绝（不能当空的写回，别的项会丢）。"""
    with CONFIG_LOCK:
        data = {}
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8-sig") as f:
                    data = json.load(f)
            except (OSError, ValueError) as e:
                raise ValueError("%s 读不了（%s），先修好它再保存" % (path, e)) from None
            if not isinstance(data, dict):
                raise ValueError("%s 顶层要是对象，先修好它再保存" % path)
        data.update(values)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)


class Events:
    """历史活动关卡（训练活动里日期窗已过的活动）的开放：每一期一个「书-章」键，开放日写进 schedule.json 的 training_event。
    大乱闘当周的内容是自动轮换的（services/training_event.open_rows），不在这里选。"""

    def __init__(self, design, config_path=None):
        self.design = design
        self.config_path = config_path or schedule.CONFIG_PATH

    def _name(self, text_id):
        for table in ("text_jp", "text"):
            row = self.design.row(table, text_id)
            if row and row["_text"] and not row["_text"].startswith("字符串编号错误"):
                return row["_text"]
        return None

    def chinese(self):
        """[(日文名, 官方繁中名)]：活动关卡和活动副本。"""
        ids = [a["name"] for a in TE.catalog(self.design).activities.values()] + [ED.name_id(self.design, row) for row, _ in ED.candidates(self.design)]
        return [(self._name(i), (self.design.row("text_zh", i) or {}).get("_text")) for i in ids]

    def items(self):
        out = []
        for key, a in TE.catalog(self.design).activities.items():
            name = self._name(a["name"]) or "（没有名字）"
            out.append({"key": key, "book": a["book"], "chapter": a["chapter"], "name": name, "start": a["start"], "end": a["end"],
                        "stages": len(a["rows"]), "days": max(a["rows"].values())})
        return sorted(out, key=lambda it: (it["start"], it["key"]))

    def state(self):
        active = schedule.config()["training_event"]
        today = business_day(datetime.now(timezone.utc))                      # 游戏里的「今天」（日本时间 06:00 换日），开放日要和它比
        return {"active": dict(active), "items": self.items(), "brawl_week": TE.brawl_week(today) + 1, "today": today.isoformat(),
                "dungeons": self.dungeons()}

    def dungeons(self):
        """活动副本：一次性的候选（管理页勾选），带原版档期（cron 里的日期，没有就空）和开没开。按星期轮换的秘境不在这里。"""
        dates = ED.original_dates(self.design)
        active = set(schedule.config()["event_dungeon"])
        return [{"id": row["_id"], "name": text, "start": dates.get(row["_id"], ("", ""))[0], "end": dates.get(row["_id"], ("", ""))[1],
                 "active": row["_id"] in active} for row, text in ED.candidates(self.design)]

    def save_dungeons(self, ids):
        known = {row["_id"] for row, _ in ED.candidates(self.design)}
        if not isinstance(ids, list) or any(isinstance(i, bool) or not isinstance(i, int) for i in ids):
            raise ValueError("要整数副本号的列表")
        bad = sorted(set(ids) - known - set(schedule.config()["event_dungeon"]))
        if bad:
            raise ValueError("不是可开放的活动副本：%s" % bad)
        write_config(self.config_path, {"event_dungeon": sorted(set(ids)), "period": ""})

    def save(self, active):
        known = TE.catalog(self.design).activities
        if not isinstance(active, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in active.items()):
            raise ValueError("要 {活动键: 开放日} 的对象")
        bad = sorted(set(active) - set(known) - set(schedule.config()["training_event"]))      # 配置里原来就留着的键原样保留，不拒
        if bad:
            raise ValueError("不是可开放的活动：%s" % bad)
        for v in active.values():
            try:
                date.fromisoformat(v)
            except ValueError:
                raise ValueError("开放日要是 YYYY-MM-DD：%s" % v) from None
        write_config(self.config_path, {"training_event": dict(sorted(active.items())), "period": ""})


class Periods:
    """普通设置：原版的每一期，选一期就把那时的卡池和活动一起开放。"""

    def __init__(self, pools, events):
        self.pools, self.events = pools, events

    def _all(self):
        return self.pools.periods([dict(it, kind="training") for it in self.events.items()] + [dict(it, kind="dungeon") for it in self.events.dungeons()])

    def state(self):
        """current：现在开的是哪一期（空 = 在高级设置里自己选的）；pools：各期用到的卡池，按组号放一份。"""
        active = set(self.pools.active())
        periods = self._all()
        return {"current": schedule.config()["period"], "pools": {it["id"]: self.pools.view(it, active) for p in periods for it in p["pools"]},
                "periods": [{"start": p["start"], "end": p["end"], "pools": [it["id"] for it in p["pools"]], "missing": p["missing"],
                             "activities": [{k: a[k] for k in ("kind", "name", "start", "end")} for a in p["activities"]]} for p in periods]}

    def save(self, start):
        chosen = next((p for p in self._all() if p["start"] == start), None)
        if chosen is None:
            raise ValueError("没有这一期")
        today = business_day(datetime.now(timezone.utc))
        write_config(self.pools.config_path, {
            "period": start, "gacha_limited": sorted({b for it in chosen["pools"] for b in it["boxes"]}),
            "training_event": {a["key"]: PERIODS.open_day(a["start"], start, today) for a in chosen["activities"] if a["kind"] == "training"},
            "event_dungeon": sorted(a["id"] for a in chosen["activities"] if a["kind"] == "dungeon")})


class Saves:
    """存档备份和回档。备份 = 把存档文件拷一份（只备份已经落盘的，在线玩家内存里还没落盘的不在内）；
    回档 = 先把现在的存档备份成 before_restore_*，再用选中的备份覆盖，调用者随后重启游戏服。"""

    def __init__(self, store, folder):
        self.store, self.path, self.folder = store, store.path, folder

    def list(self):
        try:
            names = sorted((n for n in os.listdir(self.folder) if BACKUP_NAME.match(n)), reverse=True)
        except OSError:
            return []
        return [{"name": n, "size": os.path.getsize(os.path.join(self.folder, n))} for n in names]

    def _copy(self, src, dst):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        tmp = dst + ".tmp"
        shutil.copyfile(src, tmp)
        os.replace(tmp, dst)

    def backup(self, prefix="save"):
        if not os.path.exists(self.path):
            raise ValueError("还没有存档文件")
        name = "%s_%s.json" % (prefix, time.strftime("%Y%m%d_%H%M%S"))
        self._copy(self.path, os.path.join(self.folder, name))
        return name

    def restore(self, name):
        if not isinstance(name, str) or name not in {b["name"] for b in self.list()}:
            raise ValueError("没有这个备份")
        src = os.path.join(self.folder, name)
        try:
            with open(src, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            raise ValueError("备份读不了（%s）" % e) from None
        if not isinstance(data, dict):
            raise ValueError("备份不是存档（顶层要是对象）")
        self._keep_current()
        self.store.overwrite(data)

    def _keep_current(self):
        if os.path.exists(self.path):
            self.backup("before_restore")

    def export(self):
        """存档文件的内容，给玩家下载（换手机、重装前带走）。"""
        data = _read(self.path)
        if not data:
            raise ValueError("还没有存档文件")
        return data

    def load(self, data):
        """用玩家选的文件（export 出来的，或 backups/ 里的）换掉现在的存档。"""
        if not isinstance(data, dict) or not data.get("quests") or not isinstance(data["quests"], dict) \
                or any(not isinstance(data.get(k, kind()), kind) for k, kind in SAVE_KEYS.items()):
            raise ValueError("这个文件不是存档")
        self._keep_current()
        self.store.overwrite(data)


def default_restart():
    threading.Timer(0.5, os._exit, [RESTART_CODE]).start()                   # 不走正常退出：不会把内存里的旧状态写回刚换掉的存档


def handler(pools, saves=None, restart=default_restart, supervised=None, hosts=LOCAL, accounts=None):
    """saves：1 号账号的存档；别的账号的备份放在它的备份目录下以编号命名的子目录里。
    hosts：Host / Origin 可以是哪些地址（本机，加上模拟器里看到的电脑地址：游戏内的小圆点用 WebView 从模拟器里打开这一页）。"""
    supervised = bool(os.environ.get("AKATSUKI_SUPERVISED")) if supervised is None else supervised
    release = RELEASE.read(ROOT)

    def events():
        return Events(pools.design, pools.config_path)

    def saves_of(number):
        if saves is None:
            raise ValueError("没有存档路径")
        if number in (None, FIRST):
            return saves
        if accounts is None or type(number) is not int or number not in {a["id"] for a in accounts.list()}:
            raise ValueError("没有这个账号")
        return Saves(accounts.store(number), accounts.backups(number))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            log.debug(fmt, *args)

        def _reply(self, code, body, kind="application/json; charset=utf-8", headers=None):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def _local(self):
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
            if host not in hosts:
                self._reply(403, {"error": "只接受本机访问"})
                return False
            return True

        def do_GET(self):
            if not self._local():
                return
            url = urlparse(self.path)
            if url.path == "/":
                with open(PAGE, "rb") as f:
                    return self._reply(200, f.read(), "text/html; charset=utf-8")
            if url.path == "/api/pools":
                total, rows = pools.search(parse_qs(url.query))
                return self._reply(200, {"total": total, "rows": rows})
            if url.path == "/api/state":
                return self._reply(200, pools.state())
            if url.path == "/api/events":
                return self._reply(200, events().state())
            if url.path == "/api/periods":
                return self._reply(200, Periods(pools, events()).state())
            if url.path == "/api/info":
                return self._reply(200, {"supervised": supervised, "saves": saves is not None, "lang": pools.design.lang, "release": release})
            if url.path == "/api/names":
                return self._reply(200, pools.names())
            if url.path == "/api/saves" and saves:
                number = parse_qs(url.query).get("account", [str(FIRST)])[0]
                try:
                    return self._reply(200, {"saves": saves_of(int(number) if number.isdecimal() else 0).list()})
                except ValueError as e:
                    return self._reply(400, {"error": str(e)})
            if url.path == "/api/saves/export" and saves:
                number = parse_qs(url.query).get("account", [str(FIRST)])[0]
                try:
                    data = saves_of(int(number) if number.isdecimal() else 0).export()
                except ValueError as e:
                    return self._reply(400, {"error": str(e)})
                return self._reply(200, data, headers={"Content-Disposition": 'attachment; filename="akatsuki_save_%s.json"' % time.strftime("%Y%m%d_%H%M")})
            if url.path == "/api/accounts" and accounts:
                try:
                    return self._reply(200, {"accounts": accounts.list()})
                except ValueError as e:
                    return self._reply(400, {"error": "账号文件读不了：%s" % e})
            if url.path.startswith("/cover/"):
                name = unquote(url.path[len("/cover/"):])
                data = _read(os.path.join(pools.covers_dir, name)) if name in pools.cover_files() else None
                if data:
                    return self._reply(200, data, "image/png" if name.endswith(".png") else "image/jpeg")
            self._reply(404, {"error": "没有这个页面"})

        def do_POST(self):
            if not self._local():
                return
            kind = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            origin = urlparse(self.headers.get("Origin") or "").hostname
            path = urlparse(self.path).path
            if path not in POSTS or kind != "application/json" or self.headers.get("Sec-Fetch-Site") == "cross-site" or origin not in (None, *hosts):
                return self._reply(400, {"error": "只收本机页面发的 JSON POST（%s）" % "、".join(POSTS)})
            size = self.headers.get("Content-Length") or ""
            if not size.isdecimal() or int(size) > (MAX_SAVE if path == "/api/saves/import" else MAX_BODY):
                return self._reply(400, {"error": "请求体长度不对"})
            try:
                body = json.loads(self.rfile.read(int(size)) or b"null")
                body = body if isinstance(body, dict) else {}
                if path == "/api/active":
                    pools.save(body.get("active"))
                    return self._reply(200, pools.state())
                if path == "/api/period":
                    Periods(pools, events()).save(body.get("start"))
                    return self._reply(200, Periods(pools, events()).state())
                if path == "/api/dungeons/active":
                    events().save_dungeons(body.get("active"))
                    return self._reply(200, events().state())
                if path == "/api/events/active":
                    events().save(body.get("active"))
                    return self._reply(200, events().state())
                if path.startswith("/api/accounts/"):
                    if accounts is None:
                        raise ValueError("没有账号库")
                    if path.endswith("register"):
                        accounts.register(body.get("name"), body.get("password"), int(time.time()))
                    elif path.endswith("reset"):
                        accounts.reset_password(body.get("account"))
                    else:
                        accounts.rename(body.get("account"), body.get("name"))
                    return self._reply(200, {"accounts": accounts.list()})
                chosen = saves_of(body.get("account"))
                if path == "/api/saves/backup":
                    return self._reply(200, {"name": chosen.backup(), "saves": chosen.list()})
                if path == "/api/saves/restore":
                    chosen.restore(body.get("name"))
                if path == "/api/saves/import":
                    chosen.load(body.get("save"))
                if not supervised:
                    raise ValueError("服务器不是由 run_servers.py 启动的，不能自己重启：请手动重启游戏服" +
                                     {"/api/saves/restore": "（回档已经完成，重启后生效）", "/api/saves/import": "（导入已经完成，重启后生效）"}.get(path, ""))
                restart()
                return self._reply(200, {"restarting": True})
            except ValueError as e:
                return self._reply(400, {"error": str(e)})
            except OSError as e:                                              # 文件正被别的程序占用之类
                log.warning("管理页写文件失败：%s", e)
                return self._reply(500, {"error": "文件写不了：%s" % e})

    return Handler


def start(cfg, design, accounts=None):
    """起管理页（后台线程）。admin_port 为 0 不起。accounts 给了才有账号和存档备份 / 回档。返回 HTTP 服务器或 None。"""
    port = cfg.get("admin_port") or 0
    if not port:
        return None
    try:
        saves = Saves(accounts.store(FIRST), accounts.backups(FIRST)) if accounts else None
        hosts = (*LOCAL, cfg["game_host"]) if cfg.get("game_host") else LOCAL
        server = ThreadingHTTPServer(("127.0.0.1", port), handler(Pools(design), saves, hosts=hosts, accounts=accounts))
    except OSError as e:                                   # 可选功能，不能拖垮游戏服
        log.error("管理页起不来（端口 %d：%s），游戏服照常；要用就在 config/server.json 改 admin_port", port, e)
        return None
    threading.Thread(target=server.serve_forever, daemon=True, name="admin").start()
    log.info("管理页 http://127.0.0.1:%d/", port)
    return server
