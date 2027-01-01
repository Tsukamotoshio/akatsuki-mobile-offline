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
import re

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


# 邮件存的是日文，客户端是繁中时发出去之前换；整句对，数字原样带过去
CAMPAIGNS = (("メリークリスマス", "聖誕節"), ("年末年始", "歲末年初"), ("2023お正月", "新年"), ("2023バレンタイン", "情人節"), ("2023ヒナホワイト", "女兒節與白色情人節"),
             ("2023サクラ祭り", "櫻花祭"), ("GWも暁の軌跡M！", "黃金週"), ("DMM版3周年", "3週年"), ("ジューンブライド", "六月新娘"))
ZH = (("運営チーム", "營運團隊"), ("プレゼント", "禮物"),
      ("累計ログインボーナス", "累計登入獎勵"), ("累計ログインボーナスの報酬として、以下のアイテムをお贈りします。", "贈送以下道具，作為累計登入獎勵。"),
      (r"(\d+)月ログインキャンペーン", r"\1月登入活動"), (r"本日の(\d+)月ログインボーナスとして以下のアイテムを配布させて頂きます。", r"以下為今日的\1月登入獎勵。"),
      *((ja + "ログインキャンペーン", zh + "登入活動") for ja, zh in CAMPAIGNS),
      *(("本日の" + ja + "ログインキャンペーンとして以下のアイテムを配布させて頂きます。", "以下為今日的" + zh + "登入活動獎勵。") for ja, zh in CAMPAIGNS),
      ("カムバックボーナス", "回歸獎勵"),
      ("初回チャージ特典", "初次儲值獎勵"), ("初回チャージ特典としまして以下のアイテムをお贈りします。", "作為初次儲值的獎勵，您將獲贈以下道具。"),
      (r"親愛なる遊撃士様、おかえりなさい\nささやかですがカムバックボーナスをお受け取りください\nカムバック特別ログインボーナスは全部で7日分ございますので、お見逃しなく！",
       "親愛的遊擊士，歡迎回來\n請收下這份小小的回歸獎勵\n回歸特別登入獎勵共有7天份，請勿錯過！"),
      ("遠征の獲得アイテム", "遠征獲得道具"), ("リュックに空きがなかったため、遠征で獲得したアイテムをお送りします。", "由於背包空間不足，遠征獲得的道具以郵件送達。"),
      ("放置ボーナス", "放置獎勵"), ("所持品がいっぱいのため、放置ボーナスをメールでお送りします。", "由於背包已滿，放置獎勵以郵件送達。"),
      ("高級放置ボーナス配信", "高級放置獎勵"), ("お受け取りならなかった高級放置ボーナスを配信させていただきます", "以下為尚未領取的高級放置獎勵。"),
      ("武術大会の報酬", "武術大會獎勵"),
      (r"武術大会（(.+)）の報酬をお送りします。\n順位：(\d+)位　スコア：(\d+)　挑戦回数：(\d+)回", r"贈送武術大會（\1）的獎勵。\n名次：第\2名　積分：\3　挑戰次數：\4次"))


def _words(text, lang):
    if lang == "zh":
        for ja, zh in ZH:
            if m := re.fullmatch(ja, text):
                return m.expand(zh)
    return text


def list_item(m, lang="jp"):
    attach = {"7": int(m.get("giftbox") or 0),
              "8": json.dumps({str(k): int(v) for k, v in (m.get("currencies") or {}).items()}),
              "9": json.dumps({str(k): int(v) for k, v in (m.get("items") or {}).items()}),
              "13": json.dumps({str(k): int(v) for k, v in (m.get("role") or {}).items()}), "11": 0, "14": 0}
    return {"1": int(m.get("format", 1)), "2": m.get("uid", ""), "3": bool(m.get("read", False)), "4": [_words(m.get("content", ""), lang)],
            "5": int(m.get("ts", 0)), "10": _words(m.get("subject", "プレゼント"), lang), "12": _words(m.get("sender", "運営チーム"), lang),
            "6": json.dumps(attach, ensure_ascii=False)}


MAILBOX_CAP = 100                                              # 客户端 PlayerMail.IsMailFull：满了登录奖励等不再往里放


def full(s):
    return len(s.get("mails") or []) >= MAILBOX_CAP


def unread(s):
    return sum(1 for m in s.get("mails") or [] if not m.get("read"))


def notice(s):
    """未读数变了要推的 C_MAIL 4。"""
    return {"u32": [[4], [0, unread(s)]], "u64": [[0]], "strs": [[]]}


def deliver(s, owed, ts):
    """把欠着的邮件（没有 ts）寄出去，信箱满了的留在 owed。返回寄了几封。"""
    sent = 0
    while owed and not full(s):
        s.setdefault("mails", []).append({**owed.pop(0), "ts": int(ts)})
        sent += 1
    return sent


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


def bag_fits(design, s, items, equipped):
    """这些物品放进去之后，占格数增加的包不超过容量（在副本上试发）。没有物品、或只叠进已有格的不拦：
    旧存档里有早先不查容量时发出来的超容的包（容量上限之前不强制），不能因此什么邮件都领不了。"""
    if not items:
        return True
    trial = {"items": copy.deepcopy(s.get("items") or {}), "item_slot_next": int(s.get("item_slot_next") or 1)}
    rules = Rules(design)
    for iid, n in items.items():
        B.grant(trial, rules, iid, n, False, None, equipped)
    return all(B.used(trial, bag, equipped) <= max(B.capacity(s, bag), B.used(s, bag, equipped)) for bag in B.BASE_CAP)


def receive(design, s, uid, rewards):
    """领一封。返回 {"uid", "changes", "updates", "roles": [新角色 id], "gave_roles": 发过角色（新的或複製体，要重推角色同步）, "got": 附件}；不行抛 Refused（带错误码）。"""
    mail = next((m for m in s.get("mails") or [] if m.get("uid") == uid), None)
    if mail is None:
        raise Refused(DOESNT_EXIST)
    if mail.get("read") or int(mail.get("format") or 0) == INVITE_FORMAT:
        raise Refused(SUCCESS)                                   # 已领过：幂等，不再发，回成功让客户端刷新
    got = _attachment(mail, rewards)
    if sum(got["roles"].values()) > slots_left(s):
        raise Refused(ROLE_FULL)
    equipped = B.equipped_slots(s.get("orbments"))
    if not bag_fits(design, s, got["items"], equipped):
        raise Refused(BACKPACK_FULL)
    rules, changes, updates, new, gave = Rules(design), [], [], [], False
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
        gave = True
    mail["read"] = True
    return {"uid": uid, "changes": changes, "updates": updates, "roles": new, "gave_roles": gave, "got": got}


def receive_all(design, s, rewards):
    """全部领取：逐封领，放不下的留着。返回 (错误码, [领成功的 uid], 合并的结果)。"""
    uids, errno, total = [], SUCCESS, {"changes": [], "updates": [], "roles": [], "gave_roles": False}
    for m in list(s.get("mails") or []):
        if m.get("read") or int(m.get("format") or 0) == INVITE_FORMAT:
            continue
        try:
            r = receive(design, s, m.get("uid", ""), rewards)
        except Refused as e:
            errno = errno or e.errno
            continue
        uids.append(r["uid"])
        for key in ("changes", "updates", "roles"):
            total[key] += r[key]
        total["gave_roles"] = total["gave_roles"] or r["gave_roles"]
    return errno, uids, total


def delete(s, uid):
    s["mails"] = [m for m in s.get("mails") or [] if m.get("uid") != uid]


def delete_all(s):
    """全部删除：只删已读的邮件（客户端确认框「すべての既読メールを削除します」）；没读的、还没领附件的留着。返回删掉的 uid。"""
    uids = [m.get("uid", "") for m in s.get("mails") or [] if m.get("read")]
    s["mails"] = [m for m in s.get("mails") or [] if not m.get("read")]
    return uids
