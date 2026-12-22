"""客户端按单精度算能力值，每一步都舍入；双精度直接算会有约 3% 的数值差 1。"""
import struct


def f32(x):
    return struct.unpack("<f", struct.pack("<f", x))[0]


def mul(a, b):
    return f32(f32(a) * f32(b))


def add(a, b):
    return f32(f32(a) + f32(b))
