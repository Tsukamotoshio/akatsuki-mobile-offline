# -*- coding: utf-8 -*-
"""公会系统（C_GUILD）——v2（2026-10-17）：v1 + 捐獻(281)/建造設置(288)/
申請列表(307)。

v2 背景（用户 00:26 实机："工会投资点了没反应，开发点了也没反应，发动也没反应"；
日志 `! [ギルド] 未处理 cmd=281/288/307`）：
  281 donate 上行 = [type, key, 材料id1, 数量1, …]（CB_BuildUpgrade：
    intargs=[currBuildType, buildInfo.group, itemID, payAmount, …]）——
    type0 = 施設（guild_level 组 1-24）捐**セピス 32-38**（每颗经验=当前等级行
    的 _XP32..38）；type1-3 = 装備開発（guild_build_equip 组 101..302）捐
    _itemIDs 里的鉱石（每颗=_itemExps）。应答 537 = [type, key, 新级, 新经验,
    本次获经验] + strings=[[uid]]（客户端按 621-624 弹"…が{0}経験値を獲得
    （し、LV{1}に…）"；key==1 时是"ギルド"措辞）。
  288 build_set 上行 = [key, open]（RequestServerBuildSet(key, open)）；
    应答 544：2 个 int → active=true；1 个 int → active=false（客户端只数
    intargs.Count）。"発動/停止"= 该设施技能启用开关（存 save）。
  307 apply_list 上行 = 自己公会的申请列表 → 应答 562 [0, 更新时刻] +
    strings=[[填充JSON,"[]"]]（离线无外人申请 → 两段空账；客户端 strargs[1]
    必须是 "[]" 才会跳过反序列化）。
设计表导出脚本 = servers/build_guild_tables.py（guild_level.json/guild_equip.json）。

背景（2026-10-16 实机）：用户报"検索和创建功能都不行"。wa56 前日志取证：
  23:14:37/23:16:04 上行 304（检索，strings=['']）、23:16:10 上行 273（创建，
  strings=['aaaaa','fdgdgdfgdfg']）——旧 h_guild 只处理 272，全部无响应。

链路（反编译 PlayerGuild.OnClientCmdReceived L331337 + RT L356522）：
  上行 PlayerGuildServerCmd：272 sync / 273 create[name,ad] / 274 apply[1][uid,name]
    / 276 check[agree][uid] / 277 kick[uid] / 278 quit / 280 set_rank / 281 donate
    / 288 build_set / 304 search[name] / 306 memberlist / 308 edit[type][text]
  下行 GuildRpcClientCmd：528 sync / 529 create / 530 apply / 532 check / 533 kick
    / 534 quit / 535 disband / 536 set_rank / 537 donate / 544 build_set
    / 545 check_target / 546 kick_target / 560 search / 562 members / 563 edit
    / 564 member_modify / 565 simple_modify / 576 msg / 580 log / 65535 error
  包形（RT build）：**uint32=[[cmd], [ints...]] + strings=[[strs...]]**，
  无 sint32 桶（p2 = pop_uint32_array(r, 1)）。

⚠️ 客户端防炸点（GuildInfo 用法）：
  * GuildInfo.Level => builds[1].level —— build "1" 必须始终存在；
  * _deserializeGuildData 遍历 builds 检查 form.BuildMap.ContainsKey(key)
    （=设计表 guild_level），不认识的 key 直接弹错窗 600 —— 只发真实 key；
  * SelfGuildRank => MyGuild.Members[自己 uid] —— Members 只由 562 填充，
    **创建/同步后必须补推 562 members**，否则面板读 SelfGuildRank 抛异常；
  * 560 search：strings 每条一个 GuildSimpleInfo JSON（客户端逐条反序列化）；
  * 562 members：intargs=[1|0(成员|申请), applysUpdateTime]，
    strargs=[fillJSON({uid:GuildMember2}), listJSON({uid:GuildMember})]。
"""
import json
import os
import re
import tempfile
import threading
import time

import game_server as GS
import rpc_ids as R
import server_config as SC

PLAYER_UID = "uid-local-1"       # 与 handlers._general_sync_data 一致

# 设计表 guild_level（106 行；2026-10-16 导出核对）：build key -> lv1 行的 lockLV。
# 1 = 公会本部（8 级）；其余为设施。key 8/11/16-22 不存在于表。
BUILD_LOCK_LV = {1: 0, 2: 1, 3: 1, 4: 4, 5: 2, 6: 3, 7: 2, 9: 5, 10: 5,
                 12: 4, 13: 2, 14: 3, 15: 2, 23: 3, 24: 3}
# 设计表 guild_build_equip（40 行，各 5 级）：装备设施四类（lv1 lockLV=99）。
EQUIP_KEYS = ((("build_weapon"), (101, 102, 103)),
              (("build_armor"), (201, 202, 203)),
              (("build_quartz"), (301, 302)))


def _now():
    return int(time.time())


# ---- 公会唯一 ID（g-0001 / g-0002 …）-------------------------------------
# 旧版所有公会都写死 "g-local-1"，排行榜第二行会显示成
# "g-local-1 []"（guildId [PSN ID]）。现在用 world/guild_serial.json
# 持久化全局序号；旧 g-local-* 在公会 sync / 排行榜读取时自动迁移。
_GUILD_SERIAL_LOCK = threading.RLock()
_GUILD_UID_RE = re.compile(r"^g-\d{4,}$")


def _serial_path():
    return os.path.join(SC.WORLD_DIR, "guild_serial.json")


def _next_guild_uid():
    """返回下一个 g-0001 形式的公会 ID，并原子推进序号。"""
    path = _serial_path()
    with _GUILD_SERIAL_LOCK:
        n = 1
        try:
            with open(path, encoding="utf-8") as f:
                obj = json.load(f)
            if isinstance(obj, dict):
                n = max(1, int(obj.get("next") or 1))
        except (OSError, ValueError, TypeError):
            n = 1
        uid = "g-%04d" % n
        obj = {"next": n + 1}
        try:
            d = os.path.dirname(os.path.abspath(path))
            os.makedirs(d, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".guild_serial.", dir=d)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(obj, f, ensure_ascii=False, indent=1)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, path)
            finally:
                if os.path.exists(tmp):
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
        except OSError as e:
            GS.log("! [ギルド] 写入公会序号失败：%s" % e)
        return uid


def heal_guild_uid(conn):
    """把旧 g-local-1 等非 g-NNNN 公会 ID 迁移成唯一 ID；返回是否迁移。"""
    g = conn.state.get("guild")
    if not isinstance(g, dict):
        return False
    uid = str(g.get("uid") or "")
    if _GUILD_UID_RE.match(uid):
        return False
    g["uid"] = _next_guild_uid()
    try:
        _persist(conn)
    except Exception:
        pass
    GS.log("> [ギルド] 公会 ID 迁移：%s -> %s" % (uid or "(空)", g["uid"]))
    return True


# ---- 设计表缓存（build_guild_tables.py 导出）--------------------------------
_GL = None          # guild_level.json
_GE = None          # guild_equip.json


def _guild_level():
    global _GL
    if _GL is None:
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "guild_level.json"), encoding="utf-8") as f:
                _GL = json.load(f)
        except (OSError, ValueError):
            _GL = {}
    return _GL


def _guild_equip():
    global _GE
    if _GE is None:
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "guild_equip.json"), encoding="utf-8") as f:
                _GE = json.load(f)
        except (OSError, ValueError):
            _GE = {}
    return _GE


def _builds(conn, g):
    """施設建造账本 {key(str): {"lv","xp","active"}}——guild_level 的 15 组。

    lockLV<=公会等级 的设施自动开放到 lv1（客户端 _check_build_open 同语义）。"""
    b = g.setdefault("builds", {})
    glv = int(g.get("lv") or 1)
    for k, lock in sorted(BUILD_LOCK_LV.items()):
        it = b.setdefault(str(k), {"lv": 0, "xp": 0, "active": False})
        if int(it.get("lv") or 0) == 0 and lock <= glv:
            it["lv"] = 1
    return b


def _equip_builds(g):
    """装备开发账本 {key(str): {"lv","xp","active"}}——guild_build_equip 8 组。"""
    e = g.setdefault("equip_builds", {})
    for _f, keys in EQUIP_KEYS:
        for k in keys:
            e.setdefault(str(k), {"lv": 0, "xp": 0, "active": False})
    return e


def _player_uid(conn):
    """线上用账号 UID；离线/FakeConn 回退旧常量。"""
    try:
        uid = conn.state.get("player_uid")
        if uid:
            return str(uid)
    except Exception:
        pass
    return PLAYER_UID


def _player(conn):
    """(uid, name, alv, rbp) —— alv=玩家等级，rbp=总战力（面板显示用）。"""
    name = str(conn.state.get("player_name") or "Player")
    try:
        import leveling as LV
        alv = int(LV.level_of(conn))
    except Exception:
        alv = 1
    rbp = 0
    try:
        import arena as A
        rbp = int(A._my_tbp(conn))
    except Exception:
        rbp = 0
    return _player_uid(conn), name, alv, rbp


# ---- 机器人公会池（离线单机：検索列表全用 NPC）------------------------------
# (name, owner_name, ad_text, member_count, lv)
_NPCS = [
    ("遊撃士協会応援団", "エステル・ブライト", "新人歓迎！一緒に頑張ろう", 15, 4),
    ("導力器同好会", "ティオ・プラトー", "石英とオーブメントの研究", 8, 2),
    ("ボース商店連合", "ミシェル", "商売繁盛・取引歓迎", 20, 5),
    ("月光の剣", "クルト・ヴァンダール", "剣の道を極めん", 6, 2),
    ("七曜巡礼の旅", "オリヴァルト・レイズ", "世界各地を巡ります", 9, 3),
    ("クロスベル商会", "マリアベル・クロイス", "何でも揃います", 25, 6),
    ("釣り師の集い", "フィッシャー", "大物狙い募集中", 4, 1),
    ("リベール通信社", "ナイアル・バーンズ", "情報求ム", 11, 3),
]

_T0 = 1700000000          # 固定基准时间（机器人公会 updatetime，排序稳定）


def _npcs():
    out = []
    for i, (name, owner, ad, mc, lv) in enumerate(_NPCS):
        out.append({"uid": "npc-guild-%d" % (i + 1), "name": name,
                    "owner_name": owner, "ad_text": ad, "member_count": mc,
                    "lv": lv, "updatetime": _T0 + (len(_NPCS) - i) * 600})
    return out


def _simple_json(g):
    return json.dumps({
        "uid": g["uid"], "name": g["name"], "owner_name": g.get("owner_name") or "",
        "owner_pid": g.get("owner_pid") or "", "owner_ptype": 0,
        "ad_text": g.get("ad_text") or "", "member_count": int(g.get("member_count") or 1),
        "updatetime": int(g.get("updatetime") or _now()), "lv": int(g.get("lv") or 1),
    }, ensure_ascii=False)


def _guild_info_json(conn, g):
    """529/528(member) 的 GuildInfo JSON。builds 用对象形（key 不连续，不能数组形）。

    GuildBuild JSON 只认 "lv"/"xp"（active 无 JsonProperty，客户端本地态）。
    v2：lv/xp 读建造账本（捐獻累计/升级持久化——重登不丢）。"""
    _, name, _, _ = _player(conn)
    b = _builds(conn, g)
    builds = {k: {"lv": int(v.get("lv") or 0), "xp": int(v.get("xp") or 0)}
              for k, v in sorted(b.items(), key=lambda kv: int(kv[0]))}
    info = {
        "uid": g["uid"], "name": g["name"], "owner_name": name,
        "owner_uid": _player_uid(conn), "owner_pid": "", "owner_ptype": 0,
        "ad_text": g.get("ad_text") or "", "comment": g.get("comment") or "",
        "editTime": int(g.get("editTime") or 0), "member_count": 1,
        "updatetime": int(g.get("updatetime") or _now()),
        "build": builds, "log": {},
    }
    e = _equip_builds(g)
    for field, keys in EQUIP_KEYS:
        info[field] = {str(k): {"lv": int(e[str(k)].get("lv") or 0),
                                "xp": int(e[str(k)].get("xp") or 0)}
                       for k in keys}
    return json.dumps(info, ensure_ascii=False)


def push_members(conn):
    """562 members —— 同发两条：填充账（rank/contribution/ol_time）+ 成员实体。

    ③⁷⁹o：`contribution` = レイド挑战累计分数（挑战面板「ギルドメンバー」
    排名读的就是 GuildMember.Contribution）；以前恒发 0 → 工会个人排名
    里自己的分数一直是 0。分数单位见 challenge.SCORE_DIV。"""
    uid, name, alv, rbp = _player(conn)
    contrib = 0
    try:
        import challenge as _C
        contrib = int(_C._st(conn).get("total") or 0)
    except Exception:
        contrib = 0
    fill = {uid: {"rank": 5, "contribution": contrib, "ol_time": _now()}}   # 会长=Director
    lst = {uid: {"uid": uid, "playername": name, "pid": "", "ptype": 0,
                 "alv": alv, "rbp": rbp}}
    conn.push(R.C_GUILD, uint32=[[562], [1, 0]],
              strings=[[json.dumps(fill, ensure_ascii=False),
                        json.dumps(lst, ensure_ascii=False)]])


def _err(conn, errno, *ints):
    """65535 error：intargs[0]=errno（607=name_len → 客户端弹窗回创建界面）。"""
    conn.push(R.C_GUILD, uint32=[[65535], [int(errno)] + list(ints)],
              strings=[[]])


def _persist(conn):
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass


def handle(conn, u32, u64, s32, strs):
    cmd = u32[0][0] if u32 and u32[0] else 0
    s0 = (strs[0] if strs and strs[0] else [])
    if SC.ONLINE_RULES:
        try:
            heal_guild_uid(conn)
        except Exception:
            pass

    if cmd == 272:                                    # sync
        g = conn.state.get("guild")
        ap = conn.state.get("guild_apply")
        if g:
            conn.push(R.C_GUILD, uint32=[[528], [1]],
                      strings=[[_guild_info_json(conn, g)]])
            push_members(conn)
        elif ap:
            conn.push(R.C_GUILD, uint32=[[528], [2]],
                      strings=[[_simple_json(ap)]])
        else:
            conn.push(R.C_GUILD, uint32=[[528], [0]], strings=[[]])
        return

    if cmd == 304:                                    # search（strings=[关键词]）
        kw = s0[0] if s0 else ""
        hits = [g for g in _npcs() if (not kw or kw in g["name"]
                                       or kw in g.get("ad_text", ""))]
        conn.push(R.C_GUILD, uint32=[[560], []],
                  strings=[[_simple_json(g) for g in hits]])
        GS.log("> [ギルド] 検索 %r → %d 件" % (kw, len(hits)))
        return

    if cmd == 273:                                    # create（strings=[name, ad]）
        name = s0[0] if s0 else ""
        ad = s0[1] if len(s0) > 1 else ""
        if not name or len(name) > 12:
            _err(conn, 607)                           # name_len
            GS.log("> [ギルド] 创建被拒（名字长度非法 %r）" % name)
            return
        # 离线版保持旧 g-local-1（冻结基线）；dev/online 才用唯一 g-NNNN。
        _gid = _next_guild_uid() if SC.ONLINE_RULES else "g-local-1"
        g = {"uid": _gid, "name": name, "ad_text": ad,
             "updatetime": _now(), "editTime": 0, "lv": 1}
        conn.state["guild"] = g
        conn.state.pop("guild_apply", None)
        conn.push(R.C_GUILD, uint32=[[529], []],
                  strings=[[_guild_info_json(conn, g)]])
        push_members(conn)                            # SelfGuildRank 依赖 Members
        _persist(conn)
        GS.log("> [ギルド] 创建成功：%r（%r）" % (name, ad))
        return

    if cmd == 274:                                    # apply（intargs=[1], strings=[uid,name]）
        uid = s0[0] if s0 else ""
        name = s0[1] if len(s0) > 1 else ""
        src = next((g for g in _npcs() if g["uid"] == uid), None)
        ap = dict(src or {"uid": uid, "name": name, "member_count": 1, "lv": 1})
        ap["updatetime"] = _now()
        conn.state["guild_apply"] = ap
        conn.push(R.C_GUILD, uint32=[[530], [1]], strings=[[uid, name]])
        _persist(conn)
        GS.log("> [ギルド] 申请加入 %r" % name)
        return

    if cmd == 278:                                    # quit
        conn.state.pop("guild", None)
        conn.state.pop("guild_apply", None)
        conn.push(R.C_GUILD, uint32=[[534], []], strings=[[]])
        _persist(conn)
        GS.log("> [ギルド] 退出/解散")
        return

    if cmd == 306:                                    # memberlist → 562
        if conn.state.get("guild"):
            push_members(conn)
        return

    if cmd == 308:                                    # edit（intargs=[type], strings=[text]）
        g = conn.state.get("guild")
        if not g or not s0:
            return
        t = int((u32[1][0] if u32 and len(u32) > 1 and u32[1] else 0))
        text = s0[0]
        if t == 2:                                    # 公告（ADText）
            g["ad_text"] = text
            conn.push(R.C_GUILD, uint32=[[563], [2, 0]], strings=[[text]])
        elif t == 3:                                  # 会内评论（Comment）
            g["editTime"] = _now()
            g["comment"] = text
            conn.push(R.C_GUILD, uint32=[[563], [3, _now()]], strings=[[text]])
        else:
            return
        _persist(conn)
        GS.log("> [ギルド] 编辑 type=%s %r" % (t, text))
        return

    if cmd == 281:                                    # donate（投资/开发）
        g = conn.state.get("guild")
        if not g or len(u32) < 2 or len(u32[1]) < 2:
            return
        args = [int(x) for x in u32[1]]
        btype, key = args[0], args[1]
        pairs = args[2:]
        if btype == 0:
            grp = _guild_level().get(str(key))
            it = _builds(conn, g).get(str(key)) if grp else None
            store = "cur"
        else:
            grp = _guild_equip().get(str(key))
            it = _equip_builds(g).get(str(key)) if grp else None
            store = "item"
        if not grp or it is None:
            _err(conn, 606)                            # cost_fail（未知建造）
            GS.log("> [ギルド] 捐獻：未知建造 type=%s key=%s" % (btype, key))
            return
        lv = max(1, int(it.get("lv") or 1))
        row = grp.get(str(lv)) or grp.get("1") or {}
        if btype == 0:
            xps = row.get("xp") or [0] * 7
        else:
            row_ids = row.get("itemIDs") or []
            row_exps = row.get("itemExps") or []

        def _exp_per(mid):
            if btype == 0:
                if 32 <= mid <= 38 and (mid - 32) < len(xps):
                    return int(xps[mid - 32])
                return 0
            if mid in row_ids:
                return int(row_exps[row_ids.index(mid)] or 0)
            return 0

        plan, gained = [], 0
        for i in range(0, len(pairs) - 1, 2):
            mid, amt = int(pairs[i]), int(pairs[i + 1])
            if not mid or amt <= 0:
                continue
            per = _exp_per(mid)
            if per <= 0:
                continue                               # 不认识的材料：不收
            plan.append((mid, amt, per))
            gained += amt * per
        if not plan:
            GS.log("> [ギルド] 捐獻：材料表空（type=%s key=%s args=%s）"
                   % (btype, key, args))
            return
        # 先校验库存
        import currency as C
        import items as IT
        for mid, amt, _per in plan:
            if btype == 0:
                if int(C.get(conn, mid) or 0) < amt:
                    _err(conn, 606)
                    GS.log("> [ギルド] 捐獻：セピス %s 不足（%s<%s）"
                           % (mid, C.get(conn, mid), amt))
                    return
            else:
                if int(IT.count(conn, mid) or 0) < amt:
                    _err(conn, 606)
                    GS.log("> [ギルド] 捐獻：道具 %s 不足（%s<%s）"
                           % (mid, IT.count(conn, mid), amt))
                    return
        # 扣材料
        for mid, amt, _per in plan:
            if btype == 0:
                C.spend(conn, [(mid, amt)])
            else:
                IT.take(conn, mid, amt)
        # 加经验 + 升级（needXP=0=顶级行，停）
        xp = int(it.get("xp") or 0) + gained
        need = int(row.get("needXP") or 0)
        while need > 0 and xp >= need and str(lv + 1) in grp:
            xp -= need
            lv += 1
            need = int((grp.get(str(lv)) or {}).get("needXP") or 0)
        it["lv"], it["xp"] = lv, xp
        if str(key) == "1":                            # 公會本部 = 公会等级
            g["lv"] = lv
            _builds(conn, g)                           # 重开新解锁设施
        # 应答 537：[type, key, 新级, 新经验, 本次获得经验] + [uid]
        conn.push(R.C_GUILD, uint32=[[537], [btype, key, lv, xp, gained]],
                  strings=[[_player_uid(conn)]])
        _persist(conn)
        GS.log("> [ギルド] 捐獻 type=%s key=%s +%s exp → Lv%s(%s/%s)；材料 %s"
               % (btype, key, gained, lv, xp, need or "-",
                  [(m, a) for m, a, _e in plan]))
        return

    if cmd == 288:                                    # build_set（発動/停止）
        g = conn.state.get("guild")
        if not g:
            return
        args = [int(x) for x in (u32[1] if len(u32) > 1 else [])]
        key = args[0] if args else 0
        open_flag = args[1] if len(args) > 1 else 0
        target = None
        b = _builds(conn, g)
        if str(key) in b:
            target = b[str(key)]
        else:
            e = _equip_builds(g)
            if str(key) in e:
                target = e[str(key)]
        if target is None or int(target.get("lv") or 0) < 1:
            _err(conn, 606)                            # 未解锁设施不能発動
            GS.log("> [ギルド] 発動被拒：key=%s lv=%s"
                   % (key, (target or {}).get("lv")))
            return
        target["active"] = bool(open_flag)
        # 应答 544：2 个 int → active=true；1 个 int → active=false（客户端只数个数）
        if open_flag:
            conn.push(R.C_GUILD, uint32=[[544], [key, 1]], strings=[[]])
        else:
            conn.push(R.C_GUILD, uint32=[[544], [key]], strings=[[]])
        _persist(conn)
        GS.log("> [ギルド] 建造 %s %s" % (key, "発動" if open_flag else "停止"))
        return

    if cmd == 307:                                    # apply_list（申请列表）
        if conn.state.get("guild"):
            # 562 [0, 更新时刻] + [[填充JSON,"[]"]]（离线无外人申请 → 空账）
            conn.push(R.C_GUILD, uint32=[[562], [0, 0]],
                      strings=[["[]", "[]"]])
        return

    GS.log("! [ギルド] 未处理 cmd=%s" % cmd)
