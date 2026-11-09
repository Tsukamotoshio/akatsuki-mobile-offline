"""net/ 的测试：帧、RPC 编解码。和原作者 titan.py 的对照只在测试里用（确认线格式一致）。"""
import os
import sys

import pytest
from hypothesis import given, settings, strategies as st

JPM = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # tools/jp_mobile
sys.path.insert(0, JPM)
sys.path.insert(0, os.path.join(JPM, "legacy"))
from server.net import frame as F                                    # noqa: E402
from server.net import rpc as P                                      # noqa: E402
import titan as T                                                    # noqa: E402

buckets = lambda el: st.lists(st.lists(el, max_size=5), max_size=4)
rpcs = st.builds(P.Rpc.make, st.integers(-2**31, 2**31 - 1), buckets(st.integers(0, 2**32 - 1)),
                 buckets(st.integers(0, 2**64 - 1)), buckets(st.integers(-2**31, 2**31 - 1)),
                 buckets(st.text(max_size=20)))


@settings(deadline=None)            # 整套测试一起跑、机器忙时单次会超过默认的 200ms，偶发失败
@given(st.lists(st.tuples(st.sampled_from([121, 122, 131]), st.binary(max_size=300)), max_size=8),
       st.integers(1, 50))
def test_frame_roundtrip_any_chunking(msgs, chunk):
    enc, dec = F.FrameEncoder(F.KEY_C2S), F.FrameDecoder(F.KEY_C2S)
    stream = b"".join(enc.encode(t, b) for t, b in msgs)
    got = []
    for i in range(0, len(stream), chunk):                          # 任意切块喂进去
        got += dec.feed(stream[i:i + chunk])
    assert got == msgs


def test_frame_header_layout():
    plain = F.RC4(F.KEY_S2C).crypt(F.FrameEncoder(F.KEY_S2C).encode(131, b"abc"))     # RC4 再做一次即解密
    assert plain == bytes([F.checksum(131, 3), 131, 0, 0, 0, 3]) + b"abc"


def test_frame_bad_checksum_raises():
    with pytest.raises(F.FrameError):
        F.FrameDecoder(F.KEY_C2S).feed(F.RC4(F.KEY_C2S).crypt(bytes([0, 131, 0, 0, 0, 0])))


def test_rc4_matches_legacy():
    data = bytes(range(256)) * 3
    assert F.RC4(F.KEY_C2S).crypt(data) == T.RC4(T.KEY_C2S).crypt(data)


@settings(deadline=None)
@given(rpcs)
def test_rpc_roundtrip_and_matches_legacy(r):
    body = r.encode()
    assert P.Rpc.decode(body) == r
    assert body == T.encode_rpc(r.index, uint32=r.u32, uint64=r.u64, sint32=r.s32, strings=r.strs)


def test_negative_unsigned_encodes_like_legacy():
    r = P.Rpc.make(5, u32=[[-750, 3]], u64=[[-1]])
    assert r.encode() == T.encode_rpc(5, uint32=[[-750, 3]], uint64=[[-1]])
    assert P.Rpc.decode(r.encode()).u32 == ((2**32 - 750, 3),)


def test_decodes_client_style_rpc():
    """客户端（TitanProtoRT）逐个元素写数值，可能带 2 uid、13 double 桶；后面的桶不能错位。"""
    each = lambda vals, f=int: b"".join(T.f_varint(1, f(v)) for v in vals)
    body = (T.f_varint(1, T.zz32(-2**31)) + T.f_bytes(2, b"uid")
            + T.f_bytes(11, each([5, 2**32 - 1])) + T.f_bytes(11, b"")
            + T.f_bytes(13, T.tag(1, 1) + b"\0" * 8)
            + T.f_bytes(15, each([-6, 7], T.zz32))
            + T.f_bytes(14, T.f_bytes(1, b"") + T.f_bytes(1, "あ".encode())))
    assert P.Rpc.decode(body) == P.Rpc.make(-2**31, u32=[[5, 2**32 - 1], []], s32=[[-6, 7]], strs=[["", "あ"]])


def test_client_message_and_replies_match_legacy():
    login = T.f_bytes(11, T.f_bytes(1, b"ujtest23") + T.f_bytes(2, b"pw") + T.f_bytes(3, b"{}"))
    assert P.decode_client(T.f_varint(1, 4) + login).login == P.Login("ujtest23", b"pw", "{}")
    r = P.Rpc.make(-1643874574, u32=[[18], [0]], u64=[[505]])
    m = P.decode_client(T.f_varint(1, 3) + T.encode_client_rpc(r.encode()) * 2)
    assert m.rpcs == (r, r)
    assert P.encode_rpcs([r]) == T.encode_client_rpc(r.encode())
    assert P.encode_login_reply(True, 0) == T.encode_client_login_reply(True, 0)
    assert P.encode_queue_reply(1, 2, 3) == T.encode_client_queue_reply(1, 2, 3)
