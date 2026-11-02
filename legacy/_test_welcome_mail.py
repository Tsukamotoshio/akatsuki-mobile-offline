# -*- coding: utf-8 -*-
"""wa283 自测：开服新人礼包邮件（礼盒 990001）。

用户 2026-10-26 指定：
  * 标题「2026復活記念」；
  * 正文不出现 new01；
  * 每个存档第一次登录时发一封（幂等，删/领后不重发）。

覆盖：
  W1 首次调用 → 发一封，字段正确（uid/subject/content/giftbox/未读）；
  W2 再次调用 → 不重复发；
  W3 未读计数请求（h_mail cmd3）→ 未读 1；
  W4 删除邮件后再次调用 → 仍不重发（welcome_mail_sent 标记）；
  W5 旧档异常（有同 uid 邮件但无标记）→ 只补标记，不重复加。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import handlers as H


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


# W1 首次发放
c = FakeConn({})
assert H.ensure_welcome_mail(c) is True
mails = c.state["mails"]
assert len(mails) == 1, mails
m = mails[0]
assert m["uid"] == H.WELCOME_MAIL_UID, m
assert m["subject"] == "2026復活記念", m
assert "new01" not in m["content"], m
assert m["content"] == "ギフトボックスをお届けします。受取ボタンで開封できます。", m
assert int(m["giftbox"]) == 990001 and m["read"] is False, m
assert c.state.get("welcome_mail_sent") is True, c.state
print("W1 OK：首次发放（标题/正文/礼盒/未读）")

# W2 幂等
assert H.ensure_welcome_mail(c) is False
assert len(c.state["mails"]) == 1
print("W2 OK：再次调用不重复发")

# W3 未读计数
c.pushes.clear()
H.h_mail(c, [[3]], [[123]], [], [[]])
last = c.pushes[-1]
assert last[1] == [[4], [0, 1]], last
print("W3 OK：未读计数 = 1")

# W4 删除后不重发
c.pushes.clear()
H.h_mail(c, [[9]], [[124]], [], [[H.WELCOME_MAIL_UID]])
assert c.state["mails"] == [], c.state["mails"]
assert H.ensure_welcome_mail(c) is False
assert c.state["mails"] == []
print("W4 OK：邮件删除后不再重发（标记持久）")

# W5 旧档：有同 uid 邮件但无标记 → 只补标记
legacy = {"mails": [{
    "uid": H.WELCOME_MAIL_UID, "format": 1, "read": False, "ts": 1,
    "subject": "2026復活記念", "sender": "運営チーム",
    "content": H.WELCOME_MAIL_CONTENT, "giftbox": 990001}]}
c2 = FakeConn(legacy)
assert H.ensure_welcome_mail(c2) is True
assert len(c2.state["mails"]) == 1, c2.state["mails"]
assert c2.state.get("welcome_mail_sent") is True
print("W5 OK：旧档同 uid 邮件不重复加，只补标记")

print("ALL OK")
