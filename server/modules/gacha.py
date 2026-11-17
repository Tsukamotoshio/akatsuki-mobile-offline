"""扭蛋（PlayerGacha）。规则和存档见 services/gacha_pools（清单、同步数据）和 services/gacha（概率）。
现在接管的：5 有效池、12 池数据、3 抽过的角色、25 次数记录；抽（1）、BOX（7 – 10）、每日 / 进度次数、预抽还在旧实现，后面几步接。

上行 PlayerGachaServerCmd(uint cmd, List<uint>, List<string>)；下行 Invoke：
  5 → 6 [0, 池号…]      有效池。不能回空（客户端会走关闭路径并空引用），清单里至少有常驻池
  12 → 13 [0, 1] + [GachaDatas JSON]
  3 → 4 [0, 1] + [GachaBoxDic JSON]
  25 → 26 [0, 1] + [TimesRecord JSON]
命令号和错误码：proto.MODULES["gacha"]（从客户端枚举生成）。
"""
from ..core.clock import JST, business_day
from ..ids import C_GACHA, S_GACHA
from ..proto import MODULES
from ..services import gacha_pools as GP

M = MODULES["gacha"]
SAVE_KEYS = ("gacha_draws", "gacha_role_draws")
VALID_IDS, DATA, HISTORY, TIMES_RECORD = 5, 12, 3, 25
VALID_IDS_REPLY, DATA_REPLY, HISTORY_REPLY, TIMES_RECORD_REPLY = 6, 13, 4, 26


def register(router):
    @router.route(S_GACHA, VALID_IDS)
    def valid_ids(ctx, rpc):
        at = ctx.clock.now()
        ids = GP.valid_ids(ctx.design, ctx.session, at.astimezone(JST).strftime("%Y%m%d%H%M"), business_day(at))
        ctx.send(C_GACHA, u32=[[VALID_IDS_REPLY], [0, *ids]], strs=[[]])

    @router.route(S_GACHA, DATA)
    def data(ctx, rpc):
        ctx.send(C_GACHA, u32=[[DATA_REPLY], [0, 1]], strs=[[GP.data_json(ctx.design, ctx.session)]])

    @router.route(S_GACHA, HISTORY)
    def history(ctx, rpc):
        ctx.send(C_GACHA, u32=[[HISTORY_REPLY], [0, 1]], strs=[[GP.history_json(ctx.session)]])

    @router.route(S_GACHA, TIMES_RECORD)
    def times_record(ctx, rpc):
        ctx.send(C_GACHA, u32=[[TIMES_RECORD_REPLY], [0, 1]], strs=[[GP.times_record_json(ctx.session)]])
