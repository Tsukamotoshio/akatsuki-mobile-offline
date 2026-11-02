# -*- coding: utf-8 -*-
"""PROXY v1 头解析。"""
import os
import socket
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import proxy_protocol as P

FAIL = []


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


class Sock:
    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.timeout = None

    def gettimeout(self):
        return self.timeout

    def settimeout(self, v):
        self.timeout = v

    def recv(self, n):
        if not self.chunks:
            return b""
        c = self.chunks.pop(0)
        if c is None:
            raise socket.timeout()
        return c[:n]


ip, port, extra, used = P.read_header(
    Sock([b"PROXY TCP4 203.0.113.5 127.0.0.1 54321 22700\r\nGAME"]))
chk(ip == "203.0.113.5" and port == 54321 and extra == b"GAME" and used,
    "T1 PROXY TCP4 解析")

ip, port, extra, used = P.read_header(Sock([b"PROXY UNKNOWN\r\nDATA"]))
chk(ip is None and port == 0 and extra == b"DATA" and used,
    "T2 PROXY UNKNOWN 兼容")

ip, port, extra, used = P.read_header(Sock([b"GAMEDATA"]))
chk(ip is None and port == 0 and extra == b"GAMEDATA" and not used,
    "T3 无头直连")

ip, port, extra, used = P.read_header(Sock([None]))
chk(ip is None and port == 0 and extra == b"" and not used,
    "T4 超时无数据")

print("ALL OK — PROXY 头" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
