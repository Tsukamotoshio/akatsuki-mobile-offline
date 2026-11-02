# -*- coding: utf-8 -*-
"""好友系统 A 方案测试（2026-11-02）。

覆盖：
  F1  申请：发起方记 friend_apply_out，对方存档记 friend_apply_in
  F2  273 同步：apply / waiting 两种 tag 正确下发
  F3  同意：双方互为好友、申请清空、547 ["1"]
  F4  删除：双方好友清空、544
  F5  按名字查询：593 Friend JSON / "NIL"
  F6  好友上限 50：申请回 65535 ["135"]
  F7  拒绝：申请双向清空、548
  F8  取消申请：申请双向清空
  F9  屏蔽：黑名单 + 解除好友，530 带 JSON
  F10 离线/单人开发：enabled() False（走旧逻辑）
  F11 SAVE_KEYS 含四个好友键

运行：在 servers 目录下 `uv run --offline python _test_friend.py`
"""
import json
import os
import shutil
import sys
import tempfile

os.environ["AKATSUKI_RULES"] = "online"
os.environ["AKATSUKI_DEV_MULTI"] = "1"
os.environ.pop("AKATSUKI_ONLINE", None)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import friends as FR          # noqa: E402
import helpers as HP          # noqa: E402
import quests as Q            # noqa: E402
import server_config as SC    # noqa: E402

FAIL = []
TMP = tempfile.mkdtemp(prefix="akatsuki_friend_")


class FakeConn:
    def __init__(self, uid, username, state=None):
        self.account_uid = uid
        self.username = username
        self.dev_multi = True
        self.addr = ("test", 0)
        self.real_port = 0
        self.state = dict(state or {})
        self.state.setdefault("player_name", username)
        self.state.setdefault("deploy", [302])
        self.state.setdefault("_account_ready", True)
        self.packets = []

    def push(self, rpc_id, **kw):
        self.packets.append((rpc_id, kw))
        return True

    def client_ip(self):
        return "127.0.0.1"

    def flush_save(self):
        Q.persist(self)
        return True


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


def last(conn):
    if not conn.packets:
        return None, None, None
    _rpc, kw = conn.packets[-1]
    cmd = int(kw["uint32"][0][0])
    strings = kw.get("strings") or [[], []]
    return cmd, strings[0], strings[1]


def packet(conn, want):
    """取最后一次指定 cmd 的 strings（529 后会再推 530/528）。"""
    for _rpc, kw in reversed(conn.packets):
        if int(kw["uint32"][0][0]) == want:
            strings = kw.get("strings") or [[], []]
            return strings[0], strings[1]
    return None, None


def load(conn):
    st = HP.load_state(conn.account_uid) or {}
    # _account_ready 不进 SAVE_KEYS；模拟登录时的会话标记
    st.setdefault("_account_ready", True)
    conn.state = st
    return st


try:
    SC.LEGACY_SAVE_PATH = os.path.join(TMP, "save_state.json")
    SC.SAVE_DIR = os.path.join(TMP, "saves")
    SC.BACKUP_DIR = os.path.join(TMP, "backups")
    os.makedirs(SC.SAVE_DIR, exist_ok=True)
    os.makedirs(SC.BACKUP_DIR, exist_ok=True)
    with open(SC.LEGACY_SAVE_PATH, "w", encoding="utf-8") as f:
        json.dump({"player_name": "Host", "deploy": [302]}, f)
    for name, pname in (("alpha", "Alpha"), ("beta", "Beta")):
        with open(os.path.join(SC.SAVE_DIR, "dev-%s.json" % name),
                  "w", encoding="utf-8") as f:
            json.dump({"player_name": pname, "deploy": [302]}, f)

    alpha = FakeConn("dev-alpha", "alpha")
    beta = FakeConn("dev-beta", "beta")
    load(alpha)
    load(beta)

    # F1 申请
    FR.handle(alpha, 338, [["dev-beta"]])
    a = load(alpha)
    b = load(beta)
    chk(a.get("friend_apply_out") == ["dev-beta"], "F1a 发起方 out 记 dev-beta")
    chk(b.get("friend_apply_in") == ["dev-alpha"], "F1b 对方 in 记 dev-alpha")
    cmd, js, tags = last(alpha)
    chk(cmd == 529 and tags == ["waiting"], "F1c 发起方收到 529 waiting：%s" % (tags,))

    # F2 双方 273 同步
    FR.handle(beta, 273, [])
    js, tags = packet(beta, 529)
    chk(tags == ["apply"], "F2a 对方 529 tag=apply：%s" % (tags,))
    FR.handle(alpha, 273, [])
    js, tags = packet(alpha, 529)
    chk(tags == ["waiting"], "F2b 发起方 529 tag=waiting：%s" % (tags,))

    # F3 同意
    FR.handle(beta, 339, [["dev-alpha"]])
    a = load(alpha)
    b = load(beta)
    chk(a.get("friends") == ["dev-beta"], "F3a alpha friends=[dev-beta]")
    chk(b.get("friends") == ["dev-alpha"], "F3b beta friends=[dev-alpha]")
    chk(not a.get("friend_apply_out") and not b.get("friend_apply_in"),
        "F3c 申请双向清空")
    cmd, strings, _ = last(beta)
    chk(cmd == 547 and strings == ["1"], "F3d 同意回 547 [\"1\"]：%s" % (strings,))

    # F4 删除
    FR.handle(alpha, 341, [["dev-beta"]])
    a = load(alpha)
    b = load(beta)
    chk(not a.get("friends") and not b.get("friends"), "F4a 双方好友清空")
    _s, _t = packet(alpha, 544)
    chk(_s is not None, "F4b 删除回 544")

    # F5 按名字查询
    FR.handle(alpha, 342, [["Beta"]])
    cmd, js, _t = last(alpha)
    ok = False
    if cmd == 593 and js and js[0] != "NIL":
        try:
            ok = json.loads(js[0]).get("playername") == "Beta"
        except ValueError:
            ok = False
    chk(ok, "F5a 查询 Beta 回 593 JSON")
    FR.handle(alpha, 342, [["Nobody"]])
    cmd, js, _t = last(alpha)
    chk(cmd == 593 and js == ["NIL"], "F5b 查无此人回 NIL")

    # F6 好友上限
    alpha.state["friends"] = ["u%03d" % i for i in range(50)]
    FR.handle(alpha, 338, [["dev-beta"]])
    cmd, js, _t = last(alpha)
    chk(cmd == 65535 and js == ["135"], "F6 满 50 回 error 135：%s" % (js,))
    alpha.state["friends"] = []

    # F7 拒绝
    FR.handle(beta, 338, [["dev-alpha"]])
    load(beta)
    # beta 的申请写进了 alpha 存档；alpha 需要先读盘
    load(alpha)
    FR.handle(alpha, 340, [["dev-beta"]])
    a = load(alpha)
    b = load(beta)
    chk(not a.get("friend_apply_in") and not b.get("friend_apply_out"),
        "F7a 拒绝后申请双向清空")
    _s, _t = packet(alpha, 548)
    chk(_s is not None, "F7b 拒绝回 548")

    # F8 取消申请
    FR.handle(beta, 338, [["dev-alpha"]])
    load(beta)
    load(alpha)
    FR.handle(beta, 355, [["dev-alpha"]])
    a = load(alpha)
    b = load(beta)
    chk(not a.get("friend_apply_in") and not b.get("friend_apply_out"),
        "F8 取消后申请双向清空")

    # F9 屏蔽
    alpha.state["friends"] = ["dev-beta"]
    beta.state["friends"] = ["dev-alpha"]
    Q.persist(alpha)
    Q.persist(beta)
    FR.handle(alpha, 353, [["dev-beta"]])
    a = load(alpha)
    b = load(beta)
    chk(a.get("friend_block") == ["dev-beta"], "F9a 黑名单记 dev-beta")
    chk(not a.get("friends") and not b.get("friends"), "F9b 屏蔽解除双方好友")
    cmd, js, _t = last(alpha)
    ok = False
    if cmd == 530 and js:
        try:
            ok = json.loads(js[0]).get("playername") == "Beta"
        except ValueError:
            ok = False
    chk(ok, "F9c 530 下发黑名单 JSON")

    # F12 探索地雇佣列表：好友优先 + 好友不在前 50 也补进来
    import handlers as HD
    for i in range(55):
        with open(os.path.join(SC.SAVE_DIR, "dev-p%02d.json" % i),
                  "w", encoding="utf-8") as f:
            json.dump({"player_name": "P%02d" % i, "deploy": [302]}, f)
    with open(os.path.join(SC.SAVE_DIR, "dev-zeta.json"),
              "w", encoding="utf-8") as f:
        json.dump({"player_name": "Zeta", "deploy": [302]}, f)
    alpha.state["friends"] = ["dev-zeta"]
    jsons = HD._helper_friend_json_list(alpha)
    names = [json.loads(j).get("playername") for j in jsons]
    chk(names and names[0] == "Zeta", "F12a 雇佣列表好友排第一：%s" % (names[:3],))
    chk("Zeta" in names and len(names) <= 50, "F12b 好友不在前 50 也补进来")

    # F10 离线/单人开发不启用
    SC.DEV_MULTI = False
    off = FR.enabled()
    SC.DEV_MULTI = True
    chk(off is False, "F10 离线/单人开发 enabled()=False")

    # F11 存档键
    chk(all(k in Q.SAVE_KEYS for k in
            ("friends", "friend_apply_in", "friend_apply_out", "friend_block")),
        "F11 SAVE_KEYS 含四个好友键")
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print("ALL OK" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
