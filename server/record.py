"""录制（回放对照用）：设环境变量 JPM_RECORD=<目录>，每条连接写一个 JSONL，每个上行消息一行
  {"t": 时间, "in": 手游发来的, "out": [发回手游的], "state": {变了的会话状态键: [之前, 之后]}}
不在处理请求时发出的消息（旧代码定时器、GM 线程推的）单独一行 {"t", "push"}。
新路由和旧实现桥处理的都录；登录那行的状态变化包含读回的全部存档键，回放从它开始累加就能还原完整状态。
两边都是手游格式；登录只记用户名。录制只是辅助：出错记日志、跳过这一条，不影响连接。
"""
import copy
import json
import logging
import os
import threading
import time

from .net.frame import MSG_LOGIN, MSG_RPC
from .net.rpc import decode_client

log = logging.getLogger(__name__)
DIR = os.environ.get("JPM_RECORD")


def describe(mtype, body, upstream=True):
    if mtype == MSG_RPC:
        return [{"index": r.index, "u32": r.u32, "u64": r.u64, "s32": r.s32, "strs": r.strs}
                for r in decode_client(body).rpcs]
    if mtype == MSG_LOGIN and upstream:                # 上行的登录请求只记用户名（不记密码）
        m = decode_client(body)
        return {"login": m.login.username if m.login else None}
    return {"type": mtype, "hex": body.hex()}


def jsonable(v):
    """JSON 的键只能是字符串：旧存档里有元组作键的字典（开战时的 passive_fx）。"""
    if isinstance(v, dict):
        return {k if isinstance(k, str) else repr(k): jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    return v


class Recorder:
    def __init__(self, addr):
        os.makedirs(DIR, exist_ok=True)
        name = "%s_%d.jsonl" % (time.strftime("%Y%m%d_%H%M%S"), addr[1])
        self._f = open(os.path.join(DIR, name), "a", encoding="utf-8")
        self._lock = threading.Lock()                # 旧代码的定时器、GM 线程也会发消息
        self._sent = None                            # 处理请求期间发出的消息

    def request(self, mtype, body, state, handle):
        try:
            t, before = time.time(), copy.deepcopy(state)
        except Exception:                            # 别的线程正在改状态：这一条不录
            log.exception("录制失败，跳过这一条")
            return handle()
        with self._lock:
            self._sent = []
        try:
            handle()
        finally:
            with self._lock:
                sent, self._sent = self._sent, None
            self._write(lambda: {
                "t": t, "in": describe(mtype, body), "out": [describe(*m, upstream=False) for m in sent],
                "state": {k: [before.get(k), state.get(k)]
                          for k in before.keys() | state.keys() if before.get(k) != state.get(k)}})

    def sent(self, msgs):
        with self._lock:
            if self._sent is not None:
                self._sent += msgs
                return
        self._write(lambda: {"t": time.time(), "push": [describe(*m, upstream=False) for m in msgs]})

    def _write(self, entry):
        with self._lock:
            if not self._f:                          # 断线后旧代码的定时器还会推消息
                return
            try:
                self._f.write(json.dumps(jsonable(entry()), ensure_ascii=False, default=repr) + "\n")
                self._f.flush()
            except Exception:
                log.exception("录制失败，跳过这一条")

    def close(self):
        with self._lock:
            f, self._f = self._f, None
        f.close()
