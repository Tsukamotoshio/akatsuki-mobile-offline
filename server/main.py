"""日服手游离线服务器入口。

用法（在 tools/jp_mobile 下）：
  python -m server.main [--config 配置文件]
监听地址和端口在 config/server.json（首次运行生成，见 config.py）；local_server.py 下发给客户端的端口默认就是 22710。
运行数据在 data/（build_all.py 生成），存档在 data/saves/。
"""
import argparse
import asyncio
import logging
import os

from . import admin, config, modules
from .accounts import Accounts
from .core.clock import SystemClock
from .core.dispatch import Router
from .core.events import Events
from .data import Design
from .net.session import Session
from .save import adopt
from .services import tutorial


async def serve(cfg):
    router, clock, events = Router(), SystemClock(), Events()
    modules.register_all(router)                      
    modules.subscribe_all(events)
    design = Design()
    design.lang = cfg["lang"]
    if cfg["skip_tutorials"]:
        design.skip_quests = tutorial.guides(design)
    saves = os.path.join(admin.DATA, "saves")
    adopt(os.path.join(admin.ROOT, "legacy", "save_state.json"), os.path.join(saves, "1.json"))          # 以前 1 号账号的存档在那里
    accounts = Accounts(os.path.join(admin.DATA, "accounts.json"), saves, modules.save_keys(), os.path.join(admin.DATA, "backups"))
    admin.start(cfg, design, accounts)
    srv = await asyncio.start_server(
        lambda r, w: Session(r, w, router, clock, accounts.open_save, design,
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
