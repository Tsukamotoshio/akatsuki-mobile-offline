"""事件：模块之间不互相 import，一个模块里发生的事要让别的模块知道，就发事件。

同步、按订阅顺序执行，和发出事件的请求在同一个事务里（订阅者经 ctx.state 改的东西跟着这次请求一起提交或丢弃）。
订阅者是普通函数 fn(ctx, **数据)。事件名和带的数据在这里登记，订阅没登记过的名字直接报错（防止拼错）。

已登记的事件：
  new_day(day, previous)      业务日变了（JST 06:00 换日）。day / previous 是 ISO 日期串，previous 可能是 None（第一次登录）。
                              每日次数、登录奖励在这里重置（成就的在 services/achievement_count）。发出点：modules/login.py 的 tick。
  story(ask, args, tell)      剧情引擎做一件事（modules/quest），没有客户端请求的时候用：打赢战斗、训练关和无限之塔的任务……ask 是 services/story.Story 的方法名，tell 假 = 只改状态不发消息。
                              发出点：net/session.py，旧实现那边。
  count(what, best)           成就计数：{事件: 次数}，事件名见 rules/achievement_counts.json；best（可省）{计数: 值} 只记历来最高的。发出点：各玩法模块。
  arrived()                   客户端到了街区、换了城市。发出点：modules/exploration。
  gacha_drawn()               抽了一次卡。发出点：modules/gacha。
  combat(what)                戦闘手帳的计数：{计数名: 增量}，名字见 modules/monster_book.COUNTERS。发出点：各玩法模块。
  battle_open(spec, side)     重写的战斗开场（modules/battle）。spec 敌人编成，side 我方名单和站位。发出点：net/session.py，旧实现开战时。
"""

KNOWN = {"new_day", "login", "battle_open", "count", "combat", "arrived", "gacha_drawn", "story"}


class Events:
    def __init__(self):
        self._subs = {}

    def on(self, name, fn):
        if name not in KNOWN:
            raise ValueError("没有登记过的事件：%s（先在 core/events.py 的 KNOWN 里登记）" % name)
        self._subs.setdefault(name, []).append(fn)

    def emit(self, name, ctx, **data):
        if name not in KNOWN:
            raise ValueError("没有登记过的事件：%s" % name)
        for fn in self._subs.get(name, ()):
            fn(ctx, **data)
