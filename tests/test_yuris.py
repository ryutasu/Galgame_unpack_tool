"""YU-RIS：用自製假資料造 ysbin.ypf，走完 detect → unpack → extract → inject → repack → verify。"""
import json
import os
import shutil
import struct
import zlib
from pathlib import Path

import pytest

from galtl import engine
from galtl.engines.yuris import ybn, ypf

NAMES = ["CG", "ELSE", "GOSUB", "IF", "LOOP", "RETURNCODE", "WORD", "LET"]
C = {n: i for i, n in enumerate(NAMES)}
KEY = bytes.fromhex("5a6fac96")  # 非預設金鑰：測行號猜金鑰


def yscm():
    body = b"".join(n.encode() + b"\0\x01" + b"A\0\x03\x00" for n in NAMES)
    return struct.pack("<4sIII", b"YSCM", 479, len(NAMES), 0) + body


def ystl(scripts):
    out = struct.pack("<4sII", b"YSTL", 479, len(scripts))
    for i, path in scripts.items():
        p = path.encode("cp932")
        out += struct.pack("<II", i, len(p)) + p + struct.pack("<Q3i", 0, 0, 0, 0)
    return out


def sstr(s, q=b'"'):
    return ybn.make_str(q, s.encode("cp932"))


def ystb(cmds, key=KEY):
    """cmds：[(指令名, [(id, 資料位元組), ...])]。IF、LOOP 只有第一個參數佔資料段。"""
    c, a, e, lno = bytearray(), bytearray(), bytearray(), bytearray()
    for n, (name, args) in enumerate(cmds):
        c += struct.pack("<BBH", C[name], len(args), 0)
        lno += struct.pack("<I", n + 3)
        for k, (aid, data) in enumerate(args):
            if name == "RETURNCODE" or (name in ("IF", "LOOP") and k > 0):
                a += struct.pack("<HBBII", aid, 0, 0, 7, 99)
                continue
            a += struct.pack("<HBBII", aid, 3, 0, len(data), len(e))
            e += data
    x = lambda b: ybn._xor(bytes(b), key)  # noqa: E731
    return struct.pack("<4s7I", b"YSTB", 479, len(cmds), len(c), len(a), len(e), len(lno), 0) + x(c) + x(a) + x(e) + x(lno)


def build_ypf(path, files, pad=b"\x5a" * 7):
    index, body = bytearray(), bytearray()
    entries = []
    for name, data in files.items():
        packed = name.endswith(".ybn")
        stored = zlib.compress(data) if packed else data
        entries.append((name, packed, data, stored))
    raw_names = [n.encode("cp932") for n, *_ in entries]
    head = 0x20 + sum(5 + len(r) + 22 for r in raw_names)
    for (name, packed, data, stored), raw in zip(entries, raw_names):
        off = head + len(body)
        index += struct.pack("<IB", ypf.murmur2(raw), ypf.NAME_LEN.index(len(raw)) ^ 0xFF)
        index += bytes(b ^ 0xFF for b in raw)
        index += struct.pack("<BBIIQI", 0, int(packed), len(data), len(stored), off, ypf.murmur2(stored))
        body += stored + pad  # 實檔資料間有填充
    path.write_bytes(struct.pack("<4sIII", b"YPF\0", 479, len(entries), head) + bytes(16) + index + body)


SCENE = [
    ("GOSUB", [(0, sstr("MAC.BG")), (21, sstr("bg001"))]),
    ("WORD", [(0, "彩陽「おはよう」".encode("cp932"))]),
    ("RETURNCODE", [(1, b"")]),
    ("WORD", [(0, "朝の教室は静かだった。".encode("cp932"))]),
    ("RETURNCODE", [(2, b"")]),
    ("IF", [(0, b"\x42\x01\x00\x01"), (1, b""), (2, b"")]),
    ("WORD", [(0, "彩陽『秘密』".encode("cp932"))]),
    ("RETURNCODE", [(3, b"")]),
    ("GOSUB", [(0, sstr("ES.SEL.SET")), (21, sstr("追う")), (22, sstr("帰る", b"'")), (23, sstr("", b"'"))]),
    ("LOOP", [(0, b"\x42\x01\x00\x02"), (1, b"")]),
    ("WORD", [(0, "『本』を開く".encode("cp932"))]),
]


@pytest.fixture
def game(tmp_path):
    g = tmp_path / "game"
    (g / "pac").mkdir(parents=True)
    files = {
        "ysbin\\ysc.ybn": yscm(),
        "ysbin\\yst_list.ybn": ystl({0: "data\\script\\eris\\macro.yst", 1: "data\\script\\eris\\sys.yst",
                                     2: "data\\script\\userscript\\scenario\\s01.txt"}),
        "ysbin\\yst00001.ybn": ystb([("LET", [(0, b"\x42\x01\x00\x05")])]),
        "ysbin\\yst00002.ybn": ystb(SCENE),
        "se\\短い名前.ogg": b"OggS" + bytes(30),
    }
    build_ypf(g / "pac" / "ysbin.ypf", files)
    (g / "game.exe").write_bytes(b"MZ")
    return g


def test_murmur2_known_values():
    assert ypf.murmur2(b"") == 0
    assert ypf.murmur2(b"a") == 0x92685F5E
    assert ypf.murmur2(b"abc") == 0x13577C9B
    assert ypf.murmur2(b"abcd") == 0x26873021  # 對照 murmurhash2 套件


def test_name_length_table_is_involution():
    assert all(ypf.NAME_LEN[ypf.NAME_LEN[i]] == i for i in range(256))


def test_full_cycle(game, tmp_path):
    hits = engine.detect(game)
    assert hits[0][1].name == "yuris"
    eng = hits[0][1]()
    work, out = tmp_path / "work", tmp_path / "out"
    work.mkdir()
    eng.unpack(game, work)
    state = json.loads((work / "yuris.json").read_text(encoding="utf-8"))
    assert list(state["scripts"]) == ["ysbin\\yst00002.ybn"]  # 沒台詞的腳本不收
    assert state["scripts"]["ysbin\\yst00002.ybn"]["key"] == KEY.hex()
    entries = eng.extract(work)
    got = [(e.id.split("#")[1], e.speaker, e.source, e.meta["kind"]) for e in entries]
    assert got == [
        ("0", "彩陽", "「おはよう」", "dialogue"),
        ("1", "", "朝の教室は静かだった。", "narration"),
        ("2", "彩陽", "『秘密』", "dialogue"),
        ("3", "", "追う", "choice"),
        ("4", "", "帰る", "choice"),
        ("5", "", "『本』を開く", "narration"),
        ("0", "", "彩陽", "name"),
    ]
    assert entries[0].id == "data/script/userscript/scenario/s01.txt#0" and entries[0].scene == "s01"
    assert eng.verify(work) == []

    by = {e.source: e for e in entries}
    by["「おはよう」"].target = "「早安」"
    by["朝の教室は静かだった。"].target = "早上的教室很安靜。\n（第二行）"
    by["追う"].target = '去"追"'
    by["帰る"].target = "回'家'"
    by["彩陽"].target = "彩陽醬"
    eng.inject(work, entries)
    eng.repack(work, out)
    assert (out / "pac" / "ysbin.ypf").is_file()
    assert eng.verify(work) == []

    # 從輸出的封包重抽：id 一樣、譯文寫進去了
    g2 = tmp_path / "g2"
    shutil.copytree(game, g2)
    shutil.copy(out / "pac" / "ysbin.ypf", g2 / "pac" / "ysbin.ypf")
    assert ypf.exe_problem(g2 / "pac" / "ysbin.ypf") is None
    assert not (g2 / "pac" / "ysbin.ypf").read_bytes().endswith(ypf.LEGACY_MARK)  # 封包不加標記
    type(eng)().unpack(g2, tmp_path / "w_nomark")  # 沒有清單時不認得（使用者自己換了封包也照常解包）
    shutil.copy(out / "galtl_patched.json", g2 / "galtl_patched.json")
    with pytest.raises(ValueError, match="漢化後"):
        type(eng)().unpack(g2, tmp_path / "w2")
    w2 = tmp_path / "w2"
    w2.mkdir(exist_ok=True)
    e2 = type(eng)({"allow_patched": True})
    e2.unpack(g2, w2)
    cmap = {v: k for k, v in json.loads((out / "galtl_charmap.json").read_text(encoding="utf-8")).items()} \
        if (out / "galtl_charmap.json").exists() else {}
    un = lambda s: "".join(cmap.get(c, c) for c in s)  # noqa: E731
    again = {e.id: e for e in e2.extract(w2)}
    assert [i for i in again if not i.startswith("_")] == [e.id for e in entries if not e.id.startswith("_")]
    sid = "data/script/userscript/scenario/s01.txt#"
    assert un(again[sid + "0"].speaker) == "彩陽醬" and un(again[sid + "0"].source) == "「早安」"
    assert un(again[sid + "1"].source) == "早上的教室很安靜。（第二行）"
    assert un(again[sid + "2"].speaker) == "彩陽醬" and again[sid + "2"].source == "『秘密』"
    assert un(again[sid + "3"].source) == "去＂追＂" and un(again[sid + "4"].source) == "回＇家＇"
    # 其他檔原樣保留
    p1, p2 = ypf.Ypf(game / "pac" / "ysbin.ypf"), ypf.Ypf(g2 / "pac" / "ysbin.ypf")
    for e in p1.entries:
        if e.name != "ysbin\\yst00002.ybn":
            assert p2.read(p2.by_name[e.name.lower()]) == p1.read(e)


def test_write_ypf_without_changes_is_identical(game, tmp_path):
    src = ypf.Ypf(game / "pac" / "ysbin.ypf")
    ypf.write_ypf(src, {}, tmp_path / "same.ypf")
    assert (tmp_path / "same.ypf").read_bytes() == (game / "pac" / "ysbin.ypf").read_bytes()
    with pytest.raises(KeyError):
        ypf.write_ypf(src, {"nope.ybn": b""}, tmp_path / "x.ypf")


def test_legacy_mark_still_recognized(game, tmp_path):
    p = game / "pac" / "ysbin.ypf"
    p.write_bytes(p.read_bytes() + ypf.LEGACY_MARK)
    assert ypf.exe_problem(p) is None  # exe 不在意檔尾多出的位元組
    w = tmp_path / "w"
    w.mkdir()
    with pytest.raises(ValueError, match="漢化後"):
        engine.get("yuris")().unpack(game, w)
    src = ypf.Ypf(p)
    ypf.write_ypf(src, {"ysbin\\yst00001.ybn": b"new"}, tmp_path / "re.ypf")  # 重建時拿掉舊標記
    assert not (tmp_path / "re.ypf").read_bytes().endswith(ypf.LEGACY_MARK)
    assert ypf.Ypf(tmp_path / "re.ypf").read(ypf.Ypf(tmp_path / "re.ypf").by_name["ysbin\\yst00001.ybn"]) == b"new"


def test_exe_problem_catches_bad_hash(game, tmp_path):
    src = ypf.Ypf(game / "pac" / "ysbin.ypf")
    e = src.by_name["se\\短い名前.ogg"]
    raw = bytearray((game / "pac" / "ysbin.ypf").read_bytes())
    raw[e.offset] ^= 1
    (tmp_path / "bad.ypf").write_bytes(bytes(raw))
    assert "雜湊" in ypf.exe_problem(tmp_path / "bad.ypf")


def test_rebuild_shifts_offsets():
    raw = ystb(SCENE)
    names = ybn.command_names(yscm())
    y = ybn.parse(raw, {n: i for i, n in enumerate(names)})
    assert y.key == KEY and y.rebuild({}) == raw
    word = next(c.args[0] for c in y.cmds if c.code == C["WORD"])
    y2 = ybn.Ystb(y.rebuild({word: b"x" * 50}), y.codes, KEY)
    assert y2.data(word) == b"x" * 50
    assert [y2.data(a) for a in y.refs if a != word] == [y.data(a) for a in y.refs if a != word]


def test_unsupported_version(tmp_path):
    g = tmp_path / "old"
    g.mkdir()
    (g / "ysbin.ypf").write_bytes(b"YPF\0" + struct.pack("<III", 0xDE, 0, 0x20) + bytes(16))
    assert engine.get("yuris").detect(g) == 0.2
    with pytest.raises(ValueError, match="尚未支援"):
        ypf.Ypf(g / "ysbin.ypf")


@pytest.mark.skipif(not os.environ.get("GALTL_YURIS_GAME"), reason="需要真實遊戲：設 GALTL_YURIS_GAME")
def test_real_game(tmp_path):
    eng = engine.get("yuris")()
    eng.unpack(Path(os.environ["GALTL_YURIS_GAME"]), tmp_path)
    assert eng.extract(tmp_path)
    assert eng.verify(tmp_path) == []
