"""日服手游离线服务器入口。

用法（在 tools/jp_mobile 下）：
  python -m server.main [--config 配置文件]
监听地址和端口在 config/server.json（首次运行生成，见 config.py）；local_server.py 下发给客户端的端口默认就是 22710。
运行数据（PC 版导出的 json）现在还放在 legacy/ 里，见 legacy/FORK.md。
"""
import argparse
import asyncio
import logging
import os

from . import admin, config, legacy_bridge, modules
from .accounts import Accounts
from .core.clock import SystemClock
from .core.dispatch import Router
from .core.events import Events
from .data import Design
from .net.session import Session


async def serve(cfg):
    router, clock, events = Router(), SystemClock(), Events()
    modules.register_all(router)                      # 重写过的模块；没有路由的请求交给旧实现桥
    modules.subscribe_all(events)
    design = Design()
    design.lang = cfg["lang"]
    store = legacy_bridge.start(design, skip_tutorials=cfg["skip_tutorials"])
    legacy_bridge.add_save_keys(store, modules.save_keys())
    accounts = Accounts(os.path.join(admin.DATA, "accounts.json"), store, os.path.join(admin.DATA, "saves"))
    admin.start(cfg, design, accounts)
    srv = await asyncio.start_server(
        lambda r, w: Session(r, w, router, clock, accounts.open_save, design, legacy_bridge.LegacyConn,
                             modules.login.enter, events, modules.login.tick).run(), cfg["bind"], cfg["port"])
    logging.info("监听 %s:%d", cfg["bind"], cfg["port"])
    async with srv:
        await srv.serve_forever()


def main():
    ap = argparse.ArgumentParser(description="日服手游离线服务器")
    ap.add_argument("--config", default=config.DEFAULT_PATH)
    cfg = config.load(ap.parse_args().config)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", datefmt="%H:%M:%S")
    asyncio.run(serve(cfg))


if __name__ == "__main__":
    main()
