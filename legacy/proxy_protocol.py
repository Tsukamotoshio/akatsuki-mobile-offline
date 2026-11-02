# -*- coding: utf-8 -*-
"""nginx stream `proxy_protocol on` 的 PROXY v1 头解析。

nginx 在 TLS 终止后、向本机游戏服转发前会先发一行：
    PROXY TCP4 203.0.113.5 127.0.0.1 54321 22700\r\n
随后才是解密后的游戏数据（客户端 RC4 流）。

返回 (real_ip, real_port, extra_bytes, had_header)：
- extra_bytes 是头后面已经 recv 到的游戏数据，调用方要按 RC4 解密；
- 没有头（本地直连/开发）时 had_header=False，extra_bytes 是已读到的游戏数据。
"""
import socket


def read_header(sock, timeout=1.0):
    old = None
    try:
        old = sock.gettimeout()
    except OSError:
        old = None
    try:
        sock.settimeout(timeout)
        buf = b""
        while b"\r\n" not in buf and len(buf) < 108:
            try:
                chunk = sock.recv(108 - len(buf))
            except socket.timeout:
                break
            if not chunk:
                break
            buf += chunk
    finally:
        try:
            sock.settimeout(old)
        except OSError:
            pass
    if not buf.startswith(b"PROXY "):
        return None, 0, buf, False
    line, _sep, rest = buf.partition(b"\r\n")
    parts = line.split()
    ip = None
    port = 0
    if len(parts) >= 6 and parts[1] in (b"TCP4", b"TCP6"):
        try:
            ip = parts[2].decode("ascii", "ignore")
        except Exception:
            ip = None
        try:
            port = int(parts[4])
        except (ValueError, IndexError):
            port = 0
    return ip, port, rest, True
