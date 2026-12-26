"""体力（PlayerEnergy）的同步请求。规则和存档格式见 services/energy（买 AP、用 AP 药等别的模块也要动体力，所以规则放在服务层）；
这里重新导出那些名字（测试按 modules.energy 调）。

上行 PlayerEnergyServerCmd(uint cmd)；下行 Invoke(uint cmd, List<uint>, List<string>)：512 同步全部、513 更新一种。
"""
from ..ids import C_ENERGY, S_ENERGY
from ..services.energy import (ACTION, KEYS, SYNC, SYNC_REPLY, TYPES, UPDATE, Rules, ap_cap, cap, fill_all, get, grant, level_up,  # noqa: F401
                               set_energy, spend, sync_payload)

SAVE_KEYS = ("energy_fill_day",)                     # energies、energy_cycle 在 save.SHARED_KEYS

def register(router):
    @router.route(S_ENERGY, SYNC)
    def sync(ctx, rpc):
        s = {k: ctx.state(k, {}) for k in KEYS}
        s["player_lv"] = ctx.state("player_lv")
        payload = sync_payload(s, Rules(ctx.design), ctx.clock.now().timestamp())
        for k in KEYS:
            ctx.put(k, s[k])
        ctx.send(C_ENERGY, u32=[[SYNC_REPLY], []], strs=[[payload]])
