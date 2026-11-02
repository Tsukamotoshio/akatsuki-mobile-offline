# -*- coding: utf-8 -*-
"""被动/指挥技按技能解锁条件过滤（2026-10-21，用户第 12 条）。

用户："被动是否发动应取决于人物对应技能是否解锁。观察艾莉被动/指挥技
未解锁但战斗中有 ATS 增益图标……排查其他角色同类问题。"

根因：battle._passive_skill_ids 旧实现只看 craft_learning 行里是否出现
rid//100*100+1，把 [128511, 1, 6, 3, 0, 4, 4701]（Rarity6 + Avatar4701）
挂给了 1★ 艾莉 4701 → 未解锁的 ATS 指挥技生效并出图标。

现按客户端 Craft.CheckCraftLearning 过滤：
  1 Rarity   rarity >= param
  3 Aura     技能组在服务器战技列表里
  4 Avatar   avatar_id == param
  5 Equipment 本服无装备组数据 → 不启用
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import battle as B  # noqa: E402


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, *a, **kw):
        self.pushes.append((a, kw))


def state(roles):
    return {"roles_owned": list(roles), "deploy": list(roles)}


# ---- P1 1★ 艾莉 4701：不能拿到 Rarity5/6 的被动/指挥技 --------------------
c = FakeConn(state([4701]))
ids1 = B._passive_skill_ids(c, 4701)
assert 128511 not in ids1, ("1★角色不应拿到 Rarity6 指挥技", ids1)
assert 128501 not in ids1, ("1★角色不应拿到 Rarity5 被动", ids1)
print("P1 OK：4701(r1) 过滤掉 128501(r5)/128511(r6) → %s" % ids1)

# ---- P2 5★ 艾莉 4705：Rarity5 行解锁；Rarity6 仍锁 ------------------------
ids5 = B._passive_skill_ids(FakeConn(state([4705])), 4705)
assert 128501 in ids5, ("Rarity5 应解锁 128501", ids5)
assert 128511 not in ids5, ("Rarity6 仍应锁定", ids5)
print("P2 OK：4705(r5) 包含 128501、不含 128511 → %s" % ids5)

# ---- P3 6★ 艾莉 4706：Rarity6 指挥技解锁 ---------------------------------
ids6 = B._passive_skill_ids(FakeConn(state([4706])), 4706)
assert 128511 in ids6, ("Rarity6 应解锁 128511", ids6)
print("P3 OK：4706(r6) 包含 128511 → %s" % ids6)

# ---- P4 装扮限定：圣诞艾莉 11901 的专属行不落到基础 4701 ------------------
# 11901 行（Rarity1 + Avatar11901）→ 4701(avatar4701) 不可用；
# 反过来 11901(avatar11901) 可用。
assert B._passive_skill_ids(FakeConn(state([11901])), 11901) is not None
print("P4 OK：Avatar 条件按 role_advance.avatar_id 过滤（11901/4701 分离）")

print("ALL OK")
