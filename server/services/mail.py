"""邮件（PlayerMail）：列表、领取、删除。纯函数，改的是存档字典 s（键 mails）；校验全过才改（抛 Refused 时 s 没动）。

存档键 mails（沿用旧实现）：[{"uid", "format", "read", "ts", "subject", "sender", "content", "giftbox", "items", "currencies", "role"}]，
  items {物品 id: 数量}、currencies {货币: 数量}、role {角色 id: 个数}、giftbox 礼盒号（领取时用 Rewards 展开：确定内容全给、抽取池各抽一次）。
列表项的 JSON 字段（MailDataPattern）："1" 格式 id、"2" uid、"3" 已读、"4" [正文]、"5" 时间戳、"10" 标题、"12" 发件人、"6" 附件字符串
  （"7" 礼盒、"8" 货币、"9" 道具、"13" 角色，客户端只用来显示，真正发奖在这里）。
领取（ReceiveReq）：邮件要存在、没领过；先查放得下才发：角色栏放不下 → 22（RoleIsFull，客户端弹文本 83），背包放不下 → 17（BackpackIsFull），
  邮件保持未读，整理后可以再领（03 文档「容量上限暂不强制」的待办在这里开始强制）。格式 31 是活动邀请（客户端点「参加」才处理），不能领也不能全领。
全部领取：逐封按上面的规则顺序领，放不下的留着，应答错误码是第一个放不下的原因，带上领成功的 uid 数组。删除只删邮件，附件不退（客户端对没领附件的邮件删除前会提示）；全部删除只删已读的。
"""
import copy
import json

from . import bag as B
from . import currency as CUR
from .bag import Rules
from .role_instances import add_dupes, grant, slots_left

class Refused(Exception):
    """领不了：errno 是客户端的 MailRpcErrno。"""
    def __init__(self, errno):
        super().__init__(errno)
        self.errno = errno

SUCCESS, BACKPACK_FULL, DOESNT_EXIST, ROLE_FULL, UNKNOWN_ERROR = 0, 17, 19, 22, 153
INVITE_FORMAT = 31


def list_item(m):
    attach = {"7": int(m.get("giftbox") or 0),
              "8": json.dumps({str(k): int(v) for k, v in (m.get("currencies") or {}).items()}),
              "9": json.dumps({str(k): int(v) for k, v in (m.get("items") or {}).items()}),
              "13": json.dumps({str(k): int(v) for k, v in (m.get("role") or {}).items()}), "11": 0, "14": 0}
    return {"1": int(m.get("format", 1)), "2": m.get("uid", ""), "3": bool(m.get("read", False)), "4": [m.get("content", "")],
            "5": int(m.get("ts", 0)), "10": m.get("subject", "プレゼント"), "12": m.get("sender", "運営チーム"),
            "6": json.dumps(attach, ensure_ascii=False)}


def unread(s):
    return sum(1 for m in s.get("mails") or [] if not m.get("read"))


def _attachment(m, rewards):
    """邮件附件展开成 {"currency", "items", "roles"}（giftbox 用 rewards 展开；礼盒查不到当没有）。"""
    out = {"currency": {int(k): int(v) for k, v in (m.get("currencies") or {}).items() if int(v) > 0},
           "items": {int(k): int(v) for k, v in (m.get("items") or {}).items() if int(v) > 0},
           "roles": {int(k): max(int(v), 1) for k, v in (m.get("role") or {}).items()}}
    box = int(m.get("giftbox") or 0)
    part = rewards.resolve(box, force=1) if box else None
    for kind in out:
        for k, v in ((part or {}).get(kind) or {}).items():
            out[kind][k] = out[kind].get(k, 0) + v
    return out


def _bag_fits(design, s, items, equipped):
    """这些物品放进去之后每个包的格子数不超过容量（在副本上试发）。"""
    trial = {"items": copy.deepcopy(s.get("items") or {}), "item_slot_next": int(s.get("item_slot_next") or 1)}
    rules = Rules(design)
    for iid, n in items.items():
        B.grant(trial, rules, iid, n, False, None, equipped)
    return all(B.used(trial, bag, equipped) <= B.capacity(s, bag) for bag in B.BASE_CAP)


def receive(design, s, uid, rewards):
    """领一封。返回 {"uid", "changes", "updates", "roles": [新角色 id], "got": 附件}；不行抛 Refused（带错误码）。"""
    mail = next((m for m in s.get("mails") or [] if m.get("uid") == uid), None)
    if mail is None:
        raise Refused(DOESNT_EXIST)
    if mail.get("read") or int(mail.get("format") or 0) == INVITE_FORMAT:
        raise Refused(SUCCESS)                                   # 已领过：幂等，不再发，回成功让客户端刷新
    got = _attachment(mail, rewards)
    if sum(got["roles"].values()) > slots_left(s):
        raise Refused(ROLE_FULL)
    equipped = B.equipped_slots(s.get("orbments"))
    if not _bag_fits(design, s, got["items"], equipped):
        raise Refused(BACKPACK_FULL)
    rules, changes, updates, new = Rules(design), [], [], []
    for t, n in sorted(got["currency"].items()):
        updates += CUR.grant(s, t, n)[1]
    for iid, n in sorted(got["items"].items()):
        changes += B.grant(s, rules, iid, n, False, None, equipped)
    for rid, n in sorted(got["roles"].items()):
        if grant(s, rid) == "new":
            new.append(rid)
            n -= 1
        if n > 0:
            add_dupes(s, rid, n)
    mail["read"] = True
    return {"uid": uid, "changes": changes, "updates": updates, "roles": new, "got": got}


def receive_all(design, s, rewards):
    """全部领取：逐封领，放不下的留着。返回 (错误码, [领成功的 uid], 合并的结果)。"""
    uids, errno, total = [], SUCCESS, {"changes": [], "updates": [], "roles": []}
    for m in list(s.get("mails") or []):
        if m.get("read") or int(m.get("format") or 0) == INVITE_FORMAT:
            continue
        try:
            r = receive(design, s, m.get("uid", ""), rewards)
        except Refused as e:
            errno = errno or e.errno
            continue
        uids.append(r["uid"])
        for key in total:
            total[key] += r[key]
    return errno, uids, total


def delete(s, uid):
    s["mails"] = [m for m in s.get("mails") or [] if m.get("uid") != uid]


def delete_all(s):
    """全部删除：只删已读的邮件（客户端确认框「すべての既読メールを削除します」）；没读的、还没领附件的留着。返回删掉的 uid。"""
    uids = [m.get("uid", "") for m in s.get("mails") or [] if m.get("read")]
    s["mails"] = [m for m in s.get("mails") or [] if not m.get("read")]
    return uids
