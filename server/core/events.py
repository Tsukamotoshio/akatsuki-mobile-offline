"""事件：模块之间不互相 import，一个模块里发生的事要让别的模块知道，就发事件。

同步、按订阅顺序执行，和发出事件的请求在同一个事务里（订阅者经 ctx.state 改的东西跟着这次请求一起提交或丢弃）。
订阅者是普通函数 fn(ctx, **数据)。事件名和带的数据在这里登记，订阅没登记过的名字直接报错（防止拼错）。

已登记的事件：
  new_day(day, previous)      业务日变了（JST 06:00 换日）。day / previous 是 ISO 日期串，previous 可能是 None（第一次登录）。
                              每日次数、登录奖励在这里重置（成就的在 services/achievement_count）。发出点：modules/login.py 的 tick。
  story(ask, args, tell)      剧情引擎做一件事（modules/quest），没有客户端请求的时候用：打赢战斗、训练关和无限之塔的任务……ask 是 services/story.Story 的方法名，tell 假 = 只改状态不发消息。
                              发出点：net/session.py。
  count(what, best)           成就计数：{事件: 次数}，事件名见 rules/achievement_counts.json；best（可省）{计数: 值} 只记历来最高的。发出点：各玩法模块。
  arrived()                   客户端到了街区、换了城市。发出点：modules/exploration。
  quests_moved(finished)      任务有变化（接了、走了一步、完成了），或者因为任务升了级；finished 是这次完成的。发出点：services/story。
  hint_over(qid)              主界面上的提示（教学 qid）显示够了，该收起。发出点：services/story 的定时器，订阅者是 modules/quest。
  dungeon_resumed()           断线续玩回到了地城的楼层里。发出点：modules/dungeon。
  items_changed(before)       这个事务改了背包，before 是改之前的 items（没有是 None）。订阅者只发消息，不再改背包。发出点：Ctx.commit。
  gacha_drawn()               抽了一次卡。发出点：modules/gacha。
  combat(what, seen, rank)    戦闘手帳：what {计数名: 增量}，名字见 modules/monster_book.COUNTERS；seen（可省）解析过的敌人；rank（可省）武術大会的名次。发出点：各玩法模块。
  下面三个的 booked 是这一场的敌人编成（services/dungeon_battle.spec，连续战的几战合成一份），booked["source"] 是哪种来源，各玩法模块只管自己的。
  订阅者各管各的，一个出错不连累别的（Ctx.emit_each）。发出点：services/battle_flow。
  battle_opened(booked)       开战了。
  battle_over(booked, battle, how, reward)
                              分出胜负（还没给玩家看结算）：how 是 battle_flow 的 WON / LOST / FLED，battle 是最后的战斗状态，
                              reward 是结算画面的奖励（{"items", "sepiths", …}），订阅者发了东西就往里加。输了又续战的，一场会来几次。
  battle_closed(booked, result)
                              玩家点完了结算，或者输了不续战：result {"how", "damage"}。一场只来一次。
"""

KNOWN = {"new_day", "login", "battle_opened", "battle_over", "battle_closed", "count", "combat", "arrived", "gacha_drawn", "story", "quests_moved", "hint_over", "dungeon_resumed", "items_changed"}


class Events:
    def __init__(self):
        self._subs = {}

    def on(self, name, fn):
        if name not in KNOWN:
            raise ValueError("没有登记过的事件：%s（先在 core/events.py 的 KNOWN 里登记）" % name)
        self._subs.setdefault(name, []).append(fn)

    def subscribers(self, name):
        if name not in KNOWN:
            raise ValueError("没有登记过的事件：%s" % name)
        return tuple(self._subs.get(name, ()))

    def emit(self, name, ctx, **data):
        for fn in self.subscribers(name):
            fn(ctx, **data)
