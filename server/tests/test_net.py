"""net/ 的测试：帧、RPC 编解码。FIXED 里的字节是原作者的 titan.py（和客户端通过的编码器）算出来的，确认线格式不变。"""
import os
import sys

import pytest
from hypothesis import given, settings, strategies as st

JPM = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # tools/jp_mobile
sys.path.insert(0, JPM)
from server.net import frame as F                                    # noqa: E402
from server.net import rpc as P                                      # noqa: E402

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


def test_rc4_output():
    assert F.RC4(F.KEY_C2S).crypt(bytes(range(16))).hex() == "1bc430bc7908dacb7fe31fbdc50fbabd"


@settings(deadline=None)
@given(rpcs)
def test_rpc_roundtrip(r):
    assert P.Rpc.decode(r.encode()) == r


R = P.Rpc.make(-1643874574, u32=[[18], [0, 300]], u64=[[505]], s32=[[-6, 7]], strs=[["", "あ"]])
SMALL = P.Rpc.make(5, u32=[[1]])


@pytest.mark.parametrize("got,want", [
    (R.encode(), "089ba4dc9f0c5a030a01125a050a0300ac0262040a02f9037a040a020b0e72070a000a03e38182"),
    (P.Rpc.make(5, u32=[[-750, 3]], u64=[[-1]]).encode(), "080a5a080a0692faffff0f03620c0a0affffffffffffffffff01"),       # 负数按无符号写
    (P.encode_rpcs([SMALL]), "fa0107080a5a030a0101"),
    (P.encode_login_reply(True, 0), "620408011000"), (P.encode_queue_reply(1, 2, 3), "6a06080110021803")])
def test_wire_format(got, want):
    assert got.hex() == want


def test_negative_unsigned_reads_back_as_unsigned():
    assert P.Rpc.decode(P.Rpc.make(5, u32=[[-750, 3]]).encode()).u32 == ((2**32 - 750, 3),)


def test_decodes_client_style_rpc():
    """客户端（TitanProtoRT）逐个元素写数值，可能带 2 uid、13 double 桶；后面的桶不能错位。"""
    body = bytes.fromhex("08ffffffff0f12037569645a08080508ffffffff0f5a006a090900000000000000007a04080b080e72070a000a03e38182")
    assert P.Rpc.decode(body) == P.Rpc.make(-2**31, u32=[[5, 2**32 - 1], []], s32=[[-6, 7]], strs=[["", "あ"]])


def test_client_message():
    assert P.decode_client(bytes.fromhex("08045a120a08756a746573743233120270771a027b7d")).login == P.Login("ujtest23", b"pw", "{}")
    assert P.decode_client(bytes.fromhex("0803fa0107080a5a030a0101fa0107080a5a030a0101")).rpcs == (SMALL, SMALL)
