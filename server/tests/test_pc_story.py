"""design/pc_story.py、pc_media.py：PC 的行换成手游的列，只拿手游没有的；ogg 换封装不丢东西。"""
import os
import struct
import sys
import zlib

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from design import pc_media as M, pc_story as P  # noqa: E402

QUEST = [["_name", "i", None], ["_recommendedLv", "i", None], ["_stepDescsOnPending", "i", 2], ["_id", "i", None]]
TRIGGER = [["_clientTriggerable", "?", None], ["_aCurrVal", "i", None], ["_note", "s", None], ["_flags", "?", 2], ["_cLevelLvEnabled", "?", None], ["_cLevelLv1Val", "i", None], ["_id", "i", None]]
IMAGE = [["_bgName", "s", None], ["_id", "i", None]]
SCHEMA = {"quest_JAPAN": QUEST, "trigger_JAPAN": TRIGGER, "avg_replay": [["_unlockId", "i", None], ["_id", "i", None]], "background": IMAGE, "bgm": [["_bgmName", "s", None], ["_id", "i", None]],
          "sprite": [["_sprite", "s", None], ["_id", "i", None]], "text_jp": [["_text", "s", None], ["_id", "i", None]]}


def trigger(i, avg=0, level=0):
    return {"_id": i, "_clientTriggerable": 1, "_aAvgEnabled": int(avg > 0), "_aAvgId": avg, "_cLevelLvEnabled": int(level > 0), "_cLevelLv1Val": level}


def story(background=1, song=1, image=0, then=192127):
    frame = {"strID": 7, "character": {"charID": 0, "speaker": 3, "displayName": 0}, "expression": 0, "sfx": {"id": 0}, "avgImageID": image}
    return {"dialogueFrames": [frame], "backgrounds": [{"id": background}], "bgm": [{"id": song}], "triggerID": then}


def pc():
    quest = {q: {"_id": q, "_name": 5, "_client": 0, "_descOnQualify": 0, "_descOnPending": 0, "_descOnComplete": 0, "_descOnFail": 0, "_stepDescsOnComplete": [0, 0], "_recommendedLv": 50,
                 "_stepDescsOnPending": [6, 0], "_triggerOnReward": 1000000 + q} for q in P.QUESTS}
    return {"quest": quest, "trigger": {t["_id"]: t for t in (trigger(192126, 10845), trigger(192127), trigger(192101, level=50), trigger(192001), trigger(1000921))},
            "avg_replay": {1: {"_id": 1, "_unlockId": 921}, 2: {"_id": 2, "_unlockId": 920}},
            "background": {1: {"_id": 1, "_bgName": "a"}, 2: {"_id": 2, "_bgName": "b"}}, "bgm": {1: {"_id": 1, "_bgmName": "s.ogg"}}, "sprite": {9: {"_id": 9, "_sprite": "pic"}}, "text": {3908: {"_id": 3908, "_text": "廃坑"}}}


def mobile(**more):
    return {"background": {1: {}}, "bgm": {1: {}}, "sprite": {}, "text": {5: {}, 6: {}, 7: {}}, "avg_role_jp": {3: {}}, "avg_face": {}, "sfx": {},
            "district_event": {1: {"_quest_id": 923, "_loc_name": 3908, "_npc_name_id": 5}, 2: {"_quest_id": 1, "_loc_name": 99, "_npc_name_id": 0}},
            "trigger": {1000000 + q: {} for q in P.QUESTS}, **more}


def test_rows_take_the_mobile_columns_and_only_what_is_missing():
    rows = P.new_rows(pc(), mobile(), SCHEMA, {10845: story(background=2, image=9)})
    assert rows["quest_JAPAN"][0] == {"_name": 5, "_recommendedLv": P.LEVEL, "_stepDescsOnPending": [6, 0], "_id": 921} and len(rows["quest_JAPAN"]) == len(P.QUESTS)
    assert [(r["_id"], r["_cLevelLv1Val"]) for r in rows["trigger_JAPAN"]] == [(192101, P.LEVEL), (192126, 0), (192127, 0)]          # 前一个任务的、发奖的不拿
    assert rows["trigger_JAPAN"][1] == {"_clientTriggerable": True, "_aCurrVal": 0, "_note": "", "_flags": [False, False], "_cLevelLvEnabled": False, "_cLevelLv1Val": 0, "_id": 192126}
    assert [r["_id"] for t in ("avg_replay", "background", "bgm", "sprite") for r in rows[t]] == [1, 2, 9]
    assert (rows["text_jp"], rows["text_zh"]) == ([{"_text": "廃坑", "_id": 3908}], [{"_text": P.PLACES[3908], "_id": 3908}])
    assert P.stories(P.triggers(pc()["trigger"], P.QUESTS)) == [10845]


def test_reports_what_the_story_needs_and_nobody_has():
    data = {10845: story()}
    rows = P.new_rows(pc(), mobile(), SCHEMA, data)
    assert P.missing(pc(), mobile(), data, rows) == {}
    data = {10845: story(then=60721)}
    assert P.missing(pc(), mobile(text={5: {}, 6: {}}), data, rows) == {"text": [7], "trigger": [60721]}


def test_pictures_and_songs_the_client_already_has_are_left_alone():
    tables = {"background": {1: {"_bgName": "Old"}, 2: {"_bgName": "new"}, 3: {"_bgName": "ours"}}, "bgm": {1: {"_bgmName": "ED1.ogg"}, 2: {"_bgmName": "song.ogg"}}, "sprite": {9: {"_sprite": "pic"}},
              "avg_role_jp": {1: {"_folderName": "oc001_01"}, 2: {"_folderName": "oce04_01"}, 3: {"_folderName": ""}}}
    have = {M.IMAGE_DIR + "old.prefab": "ngui/x.unity3d", M.IMAGE_DIR + "ours.prefab": M.IMAGE_KEY, "audio/bgm/ed1.ogg": "audio/bgm/audiobgm_ED1.unity3d"}
    data = {1: story(1, 1, 9), 2: story(2, 2), 3: story(3, 1)}
    have[M.BUST_DIR + "oc001_01/oc001_01_avg.prefab"] = "ngui/atlases/x.unity3d"
    for number, who in ((1, 1), (2, 2), (3, 3)):
        data[number]["dialogueFrames"][0]["character"]["charID"] = who
    assert P.art(data, tables, have) == (["new", "ours", "pic"], ["song"], ["oce04_01"])
    assert P.art(data, tables, {**have, "audio/bgm/song.ogg": M.MUSIC_KEY + "song.unity3d"})[1] == ["song"]


def ogg(packets, samples):
    """每页一个包，长的跨两页"""
    out = b""
    for p in packets:
        sizes = [255] * (len(p) // 255) + [len(p) % 255]
        for part in (sizes[:1], sizes[1:]) if len(sizes) > 1 else (sizes,):
            out += b"OggS\0\0" + struct.pack("<q", samples) + b"\0" * 12 + bytes([len(part)]) + bytes(part) + p[:sum(part)]
            p = p[sum(part):]
    return out


def test_ogg_becomes_fsb5_with_the_same_packets():
    first = b"\x01vorbis" + struct.pack("<IBI", 0, 2, 44100) + b"\0" * 14
    packets = [first, b"\x03vorbis", b"\x05vorbis codebooks", b"a" * 600, b"bc"]
    data = ogg(packets, 5000)
    assert M.ogg_packets(data) == (packets, 5000)
    bank, channels, rate, samples = M.fsb5(data)
    assert (bank[:4], channels, rate, samples) == (b"FSB5", 2, 44100, 5000)
    version, count, head, names, size, codec = struct.unpack_from("<6I", bank, 4)
    assert (version, count, names, codec, 60 + head + size) == (1, 1, 0, 15, len(bank)) and (60 + head) % 32 == 0
    word, = struct.unpack_from("<Q", bank, 60)
    assert (word & 1, word >> 1 & 15, word >> 5 & 3, word >> 34) == (1, 8, 1, 5000)
    assert struct.unpack_from("<I", bank, 72)[0] == zlib.crc32(packets[2])
    assert bank[60 + head:].rstrip(b"\0") == struct.pack("<H", 600) + b"a" * 600 + struct.pack("<H", 2) + b"bc"
    with pytest.raises(ValueError):
        M.ogg_packets(b"RIFF" + b"\0" * 40)


def test_pointers_stay_in_the_same_file():
    tree = {"a": {"m_FileID": 0, "m_PathID": 5}, "b": [{"m_FileID": 1, "m_PathID": 6}, {"m_FileID": 0, "m_PathID": 0}], "c": [("x", {"m_FileID": 0, "m_PathID": -7})]}
    assert list(M.pointers(tree)) == [5, -7]


def test_only_the_client_loses_the_dates_of_past_events():
    new = [{"_id": 5, "_dateStart": "202303080600", "_dateEnd": "202303300600", "_closeType": 0, "_closeParam": 0}]
    server, client = P.both_sides("training_event_JAPAN", [{"_id": 1}, {"_id": 5}], [{"_id": 2, "_dateEnd": ""}], new)
    assert server == [{"_id": 1}, *new] and new[0]["_dateEnd"] == "202303300600"
    assert [(r["_id"], r["_dateEnd"]) for r in client] == [(2, ""), (5, "")] and client[1]["_closeType"] == 1


def test_an_atlas_becomes_a_square_picture_and_its_transparency():
    Image = pytest.importorskip("PIL.Image")
    atlas = Image.new("RGBA", (4, 8))
    atlas.putpixel((0, 0), (100, 50, 0, 128))                                                                       # 颜色预乘过一半
    picture, alpha = M.square(atlas)
    assert picture.size == alpha.size == (8, 8) and picture.getpixel((0, 0)) == (199, 99, 0, 128)
    assert alpha.getpixel((0, 0)) == (128,) * 4 and alpha.getpixel((7, 7)) == (0,) * 4
    red, green, _, clear = picture.getpixel((1, 0))
    assert clear == 0 and red > green > 0                                                                           # 透明处是旁边的颜色


def test_a_stage_whose_story_ends_in_an_unknown_trigger_is_reported():
    link = lambda t, *options: {"_trigger": t, "_optionTriggers": list(options)}
    stages = [{"_id": i, "_type": kind, "_action": avg} for i, kind, avg in ((1, 0, 10), (2, 0, 11), (3, 0, 12), (4, 0, 13), (5, 2, 0), (6, 1, 300048003))]
    assert P.dead_ends(stages, {10: link(0), 11: link(7), 12: link(0, 0, 8)}, {7}) == [3, 4]


def test_faces_the_story_shows():
    roles, faces = {1: {"_folderName": "oc001_01"}, 2: {"_folderName": ""}}, {4: {"_faceName": "04ser"}}
    frame = lambda who, face: {"character": {"charID": who}, "expression": face}
    assert P.tiles({1: {"dialogueFrames": [frame(1, 4), frame(1, 0), frame(2, 4), frame(0, 4)]}}, roles, faces) == {"oc001_01": {"oc001_01_04ser"}}
