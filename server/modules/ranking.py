"""排行榜（PlayerRanking）：单机不做，榜是空的。

272 → 528：[名次, 分数] 每条一对（sint32 桶）+ 每条一个 RankingSyncData JSON。
第 1 条只拿来显示「最上位」的分数，从第 2 条起才是榜上的人。客户端固定读第 1 条，读不到面板就锁住，所以要发一条空的。
"""
from ..ids import C_RANKING, S_RANKING
from ..proto import MODULES

M = MODULES["ranking"]
SAVE_KEYS = ()


def register(router):
    @router.route(S_RANKING, M.up["ranking_board"])
    def board(ctx, rpc):
        ctx.send(C_RANKING, u32=[[M.down["board_reply"]]], s32=[[0, 0]], strs=[["{}"]])
