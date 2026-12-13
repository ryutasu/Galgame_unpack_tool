"""LC-ScriptEngine：用自製假資料造 .lst＋資料檔與 .SNX，走完 detect → unpack → extract → inject → repack → verify。"""
import json
import shutil
import struct
from pathlib import Path

import pytest

from galtl import engine
from galtl.engines.lcse import lst as lstf
from galtl.engines.lcse import snx

KEY = 0x02


def build_snx() -> bytes:
    """背景、旁白（含換行）、有語音的台詞、選項兩個、系統對話框（含變數位元組）、字型設定。"""
    strs = [b"bg_01a\0", "\x01一行目\x01二行目".encode("cp932") + b"\x02\x03\0", b"aiko_0001\0",
            "あい\x01こんにちは".encode("cp932") + b"\x02\x03\0", "一日目\x01学校へ".encode("cp932") + b"\0",
            "一日目\x01家へ".encode("cp932") + b"\0", "No:".encode() + b"\x04\x04\0\0\0" + "を読む".encode("cp932") + b"\0",
            "ＭＳ ゴシック".encode("cp932") + b"\0", b"_EraseCharacter\0"]
    offs, p = [], 0
    for s in strs:
        offs.append(p)
        p += 4 + len(s)
    P = lambda k: (0x11, 2, offs[k])  # noqa: E731
    funcs = [(0x0F, 1, 0), P(0), (0x0D, 18, 0), P(1), (0x0D, 44, 0), (0x11, 0, 5), P(2), P(3), (0x0D, 44, 0),
             P(4), (0x0D, 93, 0), P(5), (0x0D, 93, 0), P(6), (0x0D, 77, 0), P(7), (0x0D, 30, 0), P(8), (0x0D, 11, 0)]
    area = b"".join(struct.pack("<I", len(s)) + s for s in strs)
    return struct.pack("<II", len(funcs), len(area)) + b"".join(struct.pack("<III", *f) for f in funcs) + area


def build_pack(body: Path, files: list[tuple[str, int, bytes]]):
    """files = [(檔名, 類型, 明文)]；資料依清單順序連續排放，SNX 以 key+1 XOR。"""
    k4 = KEY * 0x01010101
    idx, data, pos = [struct.pack("<I", len(files) ^ k4)], [], 0
    for name, t, d in files:
        if t == lstf.SNX:
            d = bytes(b ^ (KEY + 1) for b in d)
        raw = bytes(b ^ KEY for b in name.encode("cp932")).ljust(0x40, b"\0")
        idx.append(struct.pack("<II", pos ^ k4, len(d) ^ k4) + raw + struct.pack("<i", t))
        data.append(d)
        pos += len(d)
    body.write_bytes(b"".join(data))
    lstf.lst_path(body).write_bytes(b"".join(idx))


def make_game(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    build_pack(game / "lcsebody1", [("START", 1, build_snx()), ("NECEMEM", 1, b"\x2b\x02\0\0" + bytes(20)),
                                    ("BG_01A", 3, b"\x89PNG fake"), ("ZZZ", 1, build_snx())])
    build_pack(game / "SoundPackSEVo", [("AIKO_0001", 5, b"OggS fake")])
    return game


def test_snx_roundtrip_and_relocation():
    raw = build_snx()
    us = snx.units(raw)
    assert [(u["kind"], u["head"], u["text"]) for u in us] == [
        ("message", "", "一行目\n二行目"), ("message", "あい", "こんにちは"), ("choice", "一日目", "学校へ"),
        ("choice", "一日目", "家へ"), ("dialog", "", "No:<04><04><00><00><00>を読む"), ("font", "", "ＭＳ ゴシック")]
    assert us[1]["voice"] == "aiko_0001" and us[0]["bg"] == "bg_01a"
    enc = lambda s: s.encode("cp932")  # noqa: E731
    assert snx.rebuild(raw, {u["i"]: snx.make(u, raw, u["text"], u["head"] or None, enc) for u in us}) == raw
    new = snx.rebuild(raw, {us[0]["i"]: snx.make(us[0], raw, "長い長い長い長い\n文", None, enc)})
    assert [u["text"] for u in snx.units(new)][:2] == ["長い長い長い長い\n文", "こんにちは"]
    assert snx.parse(new)[2][8] == b"_EraseCharacter\0"  # 後面的字串偏移跟著移
    with pytest.raises(ValueError):
        snx.rebuild(raw, {0: b"no-nul"})


def test_roundtrip(tmp_path):
    game = make_game(tmp_path)
    work, out = tmp_path / "work", tmp_path / "out"
    work.mkdir()
    orig = (game / "lcsebody1").read_bytes(), (game / "lcsebody1.lst").read_bytes()
    cls = engine.get("lcse")
    assert engine.detect(game)[0][1] is cls
    eng = cls()
    eng.unpack(game, work)
    entries = eng.extract(work)
    assert [(e.id, e.source, e.speaker) for e in entries][:5] == [
        ("START.SNX#0", "一行目\n二行目", ""), ("START.SNX#1", "こんにちは", "あい"), ("START.SNX#2", "学校へ", ""),
        ("START.SNX#3", "家へ", ""), ("START.SNX#4", "No:<04><04><00><00><00>を読む", "")]
    assert [(e.id, e.source) for e in entries if e.scene.startswith("_")] == [("_names#0", "あい"), ("_menus#0", "一日目")]
    assert sorted(p.name for p in (work / "orig").iterdir()) == ["START.SNX", "ZZZ.SNX"]  # NECEMEM 不是劇本
    assert entries[1].meta["voice"] == "aiko_0001"
    assert eng.resource(work, entries[1].meta["voice"]).read_bytes() == b"OggS fake"
    assert eng.resource(work, entries[0].meta["bg"]).suffix == ".png"
    assert eng.verify(work) == []

    lstf.write(game / "lcsebody1", {}, tmp_path / "same")
    assert ((tmp_path / "same").read_bytes(), (tmp_path / "same.lst").read_bytes()) == orig  # 不改時逐位元組相同

    by_id = {e.id: e for e in entries}
    by_id["START.SNX#0"].target = "你好，这是比较长的译文\n第二行"  # 含 CP932 沒有的簡體字 → 借字
    by_id["START.SNX#2"].target = "去学校"
    by_id["_names#0"].target = "小爱"
    by_id["_menus#0"].target = "第一天"
    eng = cls(options={"font_name": "SimHei"})
    eng.inject(work, entries)
    eng.repack(work, out)
    assert eng.verify(work) == []
    assert ((game / "lcsebody1").read_bytes(), (game / "lcsebody1.lst").read_bytes()) == orig  # 遊戲目錄不動
    assert sorted(p.name for p in out.iterdir()) == ["galtl_charmap.json", "lcsebody1", "lcsebody1.lst"]

    cmap = json.loads((out / "galtl_charmap.json").read_text(encoding="utf-8"))
    back = str.maketrans({v: k for k, v in cmap.items()})
    game2 = tmp_path / "game2"
    shutil.copytree(game, game2)
    for f in ("lcsebody1", "lcsebody1.lst"):
        shutil.copy(out / f, game2 / f)
    eng2 = cls()
    eng2.unpack(game2, tmp_path / "work2")
    got = {e.id: (e.source.translate(back), e.speaker.translate(back)) for e in eng2.extract(tmp_path / "work2")}
    assert got["START.SNX#0"] == ("你好，这是比较长的译文\n第二行", "")
    assert got["START.SNX#1"] == ("こんにちは", "小爱") and got["ZZZ.SNX#1"][1] == "小爱"
    assert got["START.SNX#2"] == ("去学校", "") and got["_menus#0"][0] == "第一天"
    assert [u["text"] for u in snx.units((tmp_path / "work2/orig/START.SNX").read_bytes()) if u["kind"] == "font"] == ["SimHei"]
    _, ents = lstf.read_index(game2 / "lcsebody1")
    assert lstf.read(game2 / "lcsebody1", [e for e in ents if e.name == "BG_01A"][0], KEY) == b"\x89PNG fake"


def test_missing_char_kept(tmp_path):
    game = make_game(tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    eng = engine.get("lcse")(options={"charmap": {}})
    eng.unpack(game, work)
    entries = eng.extract(work)
    entries[1].target = "这"
    eng.inject(work, entries)
    assert any("無法編碼" in p for p in eng.verify(work))
    assert (work / "scripts/START.SNX").read_bytes() == (work / "orig/START.SNX").read_bytes()


def test_not_lcse(tmp_path):
    (tmp_path / "data").write_bytes(b"x" * 10)
    (tmp_path / "data.lst").write_bytes(b"\0\0\0\0")
    assert engine.get("lcse").detect(tmp_path) == 0.0
