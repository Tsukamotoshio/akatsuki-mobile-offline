"""训练活动（主线 / 素材探索地、活动关卡、大乱闘、战斗训练，表 training_event）的同步内容。纯函数。

同步（Sync 1 → 17）的 JSON 是客户端 TrainingEventSyncData 的五个字典，键是关卡号、值是整数（JSON 名 hidden / reward / reset / entrance / purchase）：
  reward    已通关的关卡。客户端 IsStageCleared（反汇编）：关卡有任务（_quest）→ 看任务是不是已完成；没有任务 → 看 reward 里有没有这个关卡号，
            只判有没有这个键，值不读（这里写 1）。下一关的前置（_cStage）、「已通关」标记都靠它。
  entrance  今天已经进过几次（每天 JST 06:00 清零，旧实现 qb_entrance；客户端用 _dailyTimes 减它算剩余次数）。
  purchase  BC 买次数的购买记录 {购买组: 次数}（旧实现 qb_purchase，购买还没做，一直是空的）。
  hidden    被「激活」的关卡。只有 _closeType 不为 0 的关卡才看它，reset 同理看 _extraResetType；现有数据 4273 关这两列全是 0，
            所以这两个字典永远是空的；Activate 22 / Inactivate 23 推送是改 hidden 用的，也不会发。
存档键 training_cleared：{关卡号字符串: 1}，战斗训练胜利时由桥记下（旧实现 training.after_battle 是胜利的收尾钩子）。
entrance 的存档键（qb_entrance）归旧实现，这里只读。
"""
SAVE_KEYS = ("training_cleared",)
READ = ("qb_entrance", "qb_purchase")


def mark_cleared(s, stage):
    book = dict(s.get("training_cleared") or {})
    book[str(int(stage))] = 1
    s["training_cleared"] = book


def _ints(table):
    return {str(int(k)): int(v) for k, v in (table or {}).items()}


def sync_data(s):
    return {"hidden": {}, "reward": _ints(s.get("training_cleared")), "reset": {},
            "entrance": _ints(s.get("qb_entrance")), "purchase": _ints(s.get("qb_purchase"))}
