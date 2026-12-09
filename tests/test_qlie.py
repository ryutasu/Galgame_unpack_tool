"""QLIE：用自製假資料造 FilePackVer3.0 封包，走完 detect → unpack → extract → inject → repack → verify。"""
import json
import os
import random
import shutil
import struct
import zlib
from pathlib import Path

import pytest

from galtl import engine
from galtl.engines.qlie import pack as qp
from galtl.engines.qlie.engine import parse

RNG = random.Random(7)
KEY_FILE = bytes(RNG.randrange(256) for _ in range(0x1000))
GAME_KEY = bytes(RNG.randrange(256) for _ in range(0x100))


def _1pc(data: bytes) -> bytes:
    """最簡 1PC 串流：字典全為自身（跳 128、寫一筆、跳出界）。"""
    return b"1PC\xff" + struct.pack("<II", 0, len(data)) + b"\xff\x80\xff" + struct.pack("<I", len(data)) + data


def build_pack(path: Path, files: dict[str, bytes], compress=()):
    key_area = b"HashVer1.4" + bytes(RNG.randrange(256) for _ in range(0x500))
    arc_key = qp.arc_hash(key_area[-0x400:-0x300]) & 0x0FFFFFFF
    body, index = bytearray(), bytearray()
    for name, plain in files.items():
        raw = name.encode("cp932")
        e = qp.PackEntry(name, raw, 0, 0, 0, 0, 1, 0)
        data = _1pc(plain) if name in compress else plain
        enc = qp._crypt_v3(data, raw, arc_key, KEY_FILE, GAME_KEY, False)
        n = len(raw)
        key = n + (arc_key ^ 0x3E)
        ename = bytes(b ^ ((((k + 1) ^ key) + k + 1) & 0xFF) for k, b in enumerate(raw))
        index += struct.pack("<H", n) + ename + struct.pack(
            "<QIIIII", len(body), len(enc), len(plain), int(name in compress), e.method, qp.arc_hash(enc))
        body += enc
    off = len(body)
    path.write_bytes(bytes(body + index + key_area) + b"FilePackVer3.0\0\0" + struct.pack("<IQ", len(files), off))


def _png(w, h, px, filters):
    """RGBA 像素 → PNG，逐列套指定濾波（測去濾波用）。"""
    def paeth(a, b, c):
        p = a + b - c
        pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
        return a if pa <= pb and pa <= pc else b if pb <= pc else c
    rows, prev, s = bytearray(), bytes(w * 4), w * 4
    for r in range(h):
        line, f = px[r * s:(r + 1) * s], filters[r % len(filters)]
        out = bytearray()
        for i, x in enumerate(line):
            a = line[i - 4] if i >= 4 else 0
            b, c = prev[i], (prev[i - 4] if i >= 4 else 0)
            out.append((x - (0, a, b, (a + b) >> 1, paeth(a, b, c))[f]) & 0xFF)
        rows += bytes([f]) + out
        prev = line
    return (b"\x89PNG\r\n\x1a\n" + qp._chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + qp._chunk(b"IDAT", zlib.compress(bytes(rows))) + qp._chunk(b"IEND", b""))


def _dpng(w, h, tiles):
    out = bytearray(b"DPNG" + struct.pack("<IiII", 1, len(tiles), w, h))
    for x, y, tw, th, png in tiles:
        out += struct.pack("<iiiiI", x, y, tw, th, len(png)) + bytes(8) + png
    return bytes(out)


SCRIPT = "\r\n".join([
    "@@@ライブラリ\\header.s",
    "@@MAIN",
    '^voicedir,"ボイス\\"',
    "^bg0,BG01_0",
    "\t^chara,あい,通常,笑顔,,,left",
    "",
    "AAA_0001,あい,「おはよう」",
    "",
    "地の文その一",
    "地の文その二[n]続き",
    "",
    "^mbg0,揺れ,BG02_1:キャプチャ",
    "none,あい,「声なし」",
    "^chara",
    "^select,はい,いいえ",
    "",
]).encode("cp932")


@pytest.fixture
def game(tmp_path):
    g = tmp_path / "game"
    (g / "GameData").mkdir(parents=True)
    (g / "DLL").mkdir()
    (g / "DLL" / "key.fkey").write_bytes(KEY_FILE)
    (g / "game.exe").write_bytes(b"MZ..IconKeyImage\x0cPicture.Data\x0a\x00\x01\x00\x00\x05TIcon" + GAME_KEY + b"..")
    build_pack(g / "GameData" / "data0.pack", {"senario\\a01.s": SCRIPT, "system\\x.dat": b"x" * 37},
               compress={"senario\\a01.s"})
    px = bytes(RNG.randrange(256) for _ in range(6 * 5 * 4))
    sprite = _dpng(8, 5, [(2, 0, 6, 3, _png(6, 3, px[:72], [4, 1, 3])), (2, 3, 6, 2, _png(6, 2, px[72:], [2, 4]))])
    build_pack(g / "GameData" / "data1.pack", {
        "画像\\bg01_0.png": b"\x89PNG fake", "立ち絵\\あい_中_笑顔_通常_1_通常_制服.png": sprite,
        "ボイス\\aaa_0001.ogg": b"OggS fake",
        "misc\\ConfigDefault.txt": "//設定\r\nFontName0=ＭＳ ゴシック\r\nFontName1=ＭＳ ゴシック\r\nFontAA0=2\r\n".encode("cp932")})
    return g, px


def test_crypt_and_1pc_roundtrip():
    data = bytes(RNG.randrange(256) for _ in range(203))
    enc = qp._crypt_v3(data, b"a.s", 123, KEY_FILE, GAME_KEY, False)
    assert enc != data and qp._crypt_v3(enc, b"a.s", 123, KEY_FILE, GAME_KEY, True) == data
    assert qp.decompress(_1pc(data)) == data
    assert qp.find_game_key_bytes(b"..IconKeyImage..Picture.Data..\x05TIcon" + GAME_KEY) == GAME_KEY


def test_pack_rebuild_identical(game, tmp_path):
    g, _ = game
    src = g / "GameData" / "data0.pack"
    p = qp.Pack(src, KEY_FILE, GAME_KEY)
    assert [e.name for e in p.entries] == ["senario\\a01.s", "system\\x.dat"]
    assert p.read(p.entries[0]) == SCRIPT
    qp.write_pack(p, {}, tmp_path / "same.pack")
    assert (tmp_path / "same.pack").read_bytes() == src.read_bytes()
    qp.write_pack(p, {"senario\\a01.s": b"new"}, tmp_path / "new.pack")
    q = qp.Pack(tmp_path / "new.pack", KEY_FILE, GAME_KEY)
    assert q.read(q.entries[0]) == b"new" and q.read(q.entries[1]) == b"x" * 37
    assert q.entries[0].hash == qp.arc_hash(q.raw(q.entries[0]))


def test_dpng_to_png(game):
    _, px = game
    from galtl.engines.qlie.engine import QlieEngine  # noqa: F401
    p = qp.Pack(game[0] / "GameData" / "data1.pack", KEY_FILE, GAME_KEY)
    png = qp.dpng_to_png(p.read(p.entries[1]))
    w, h, out = qp._png_pixels(png)
    assert (w, h) == (8, 5)
    for r in range(5):
        assert out[r * 32:r * 32 + 8] == bytes(8)  # 左邊兩格透明
        assert out[r * 32 + 8:(r + 1) * 32] == px[r * 24:(r + 1) * 24]


def test_parse_units():
    units, _ = parse(SCRIPT.decode("cp932"))
    kinds = [(u["kind"], u["text"]) for u in units]
    assert kinds == [("dialogue", "「おはよう」"), ("narration", "地の文その一\n地の文その二[n]続き"),
                     ("dialogue", "「声なし」"), ("choice", "はい"), ("choice", "いいえ")]
    assert units[0]["meta"]["voice"] == "ボイス\\AAA_0001"
    assert units[2]["meta"]["bg"] == "画像\\BG02_1" and "voice" not in units[2]["meta"]


def test_engine_roundtrip(game, tmp_path):
    g, _ = game
    work, out = tmp_path / "work", tmp_path / "out"
    work.mkdir()
    (score, cls), *_ = engine.detect(g)
    assert cls.name == "qlie" and score > 0.9
    eng = cls()
    eng.unpack(g, work)
    entries = eng.extract(work)
    assert eng.verify(work) == []
    by = {e.source: e for e in entries}
    assert by["「おはよう」"].speaker == "あい"
    assert by["「おはよう」"].meta["sprites"] == ["立ち絵\\あい_中_笑顔_通常_1_通常_制服"]
    assert eng.resource(work, by["「おはよう」"].meta["voice"]).read_bytes() == b"OggS fake"
    assert eng.resource(work, by["「おはよう」"].meta["sprites"][0]).read_bytes()[:4] == b"\x89PNG"
    assert eng.resource(work, by["「声なし」"].meta["bg"]) is None  # 包裡沒有 bg02_1

    with pytest.raises(ValueError):
        eng.repack(work, out)  # 還沒 inject
    by["「おはよう」"].target = "「早安,好」"
    by["地の文その一\n地の文その二[n]続き"].target = "旁白一\n旁白二[n]接續\n\n^多一行"  # 空行要被丟掉
    by["はい"].target = "是"
    by["あい"].target = "小愛"
    by["「声なし」"].target = "这"  # CP932 沒有
    eng.inject(work, entries)
    eng.repack(work, out)
    assert sorted(p.relative_to(out).as_posix() for p in out.rglob("*.pack")) == ["GameData/data0.pack"]
    q = qp.Pack(out / "GameData" / "data0.pack", KEY_FILE, GAME_KEY)
    text = q.read(q.entries[0]).decode("cp932").split("\r\n")
    q.close()  # Windows：mmap 沒關，下一次 repack 就覆寫不了
    assert "AAA_0001,小愛,「早安，好」" in text
    assert "none,小愛,「声なし」" in text
    assert text[8:11] == ["旁白一", "旁白二[n]接續", "　^多一行"]
    assert "^select,是,いいえ" in text
    assert any("这" in p for p in eng.verify(work))

    eng.options["charmap"] = {"这": "這"}
    eng.inject(work, entries)
    assert eng.verify(work) == []
    eng.repack(work, out)
    assert json.loads((out / "galtl_charmap.json").read_text(encoding="utf-8")) == {"这": "這"}
    assert cls.out_extras == ("galtl_charmap.json",)

    # 漢化後的遊戲資料夾重抽：條目數、順序、id 與原版一致（多人合併靠這個）
    done = tmp_path / "done"
    shutil.copytree(g, done)
    shutil.copy(out / "GameData" / "data0.pack", done / "GameData" / "data0.pack")
    work2 = tmp_path / "work2"
    work2.mkdir()
    eng2 = cls()
    eng2.unpack(done, work2)
    again = eng2.extract(work2)
    assert [e.id for e in again] == [e.id for e in entries]
    assert {e.id: e.source for e in again}[by["はい"].id] == "是"
    assert {e.id: e.source for e in again}[by["あい"].id] == "小愛"


REAL = os.environ.get("QLIE_GAME_DIR")


@pytest.mark.skipif(not REAL or not os.path.isdir(REAL), reason="未設定 QLIE_GAME_DIR")
def test_real_game(tmp_path):
    eng = engine.get("qlie")()
    eng.unpack(Path(REAL), tmp_path)
    entries = eng.extract(tmp_path)
    assert entries and eng.verify(tmp_path) == []
    for i, e in enumerate(entries):
        e.target = f"測試{i}\n二行目"
    eng.inject(tmp_path, entries)
    assert eng.verify(tmp_path) == []
    out = tmp_path / "out"
    eng.repack(tmp_path, out)
    done = tmp_path / "done"
    (done / "GameData").mkdir(parents=True)
    for f in Path(REAL).rglob("*"):  # 大封包用連結，不複製
        if f.is_file() and f.parent.name != "GameData":
            (done / f.relative_to(REAL)).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(f, done / f.relative_to(REAL))
    for f in Path(REAL, "GameData").glob("*.pack"):
        new = out / "GameData" / f.name
        shutil.copy(new, done / "GameData" / f.name) if new.exists() else (done / "GameData" / f.name).symlink_to(f)
    eng2 = engine.get("qlie")()
    (tmp_path / "w2").mkdir()
    eng2.unpack(done, tmp_path / "w2")
    assert [e.id for e in eng2.extract(tmp_path / "w2")] == [e.id for e in entries]


def test_font_name_rewrites_config(game, tmp_path):
    g, _ = game
    work, out = tmp_path / "work", tmp_path / "out"
    work.mkdir()
    eng = engine.get("qlie")({"font_name": "GalTL Gothic"})
    eng.unpack(g, work)
    eng.inject(work, eng.extract(work))
    eng.repack(work, out)  # 沒改腳本、只改字型：只重建含設定檔的封包
    assert sorted(p.name for p in (out / "GameData").iterdir()) == ["data1.pack"]
    q = qp.Pack(out / "GameData" / "data1.pack", KEY_FILE, GAME_KEY)
    cfg = q.read(next(e for e in q.entries if e.name.endswith("ConfigDefault.txt"))).decode("cp932")
    q.close()
    assert cfg == "//設定\r\nFontName0=GalTL Gothic\r\nFontName1=GalTL Gothic\r\nFontAA0=2\r\n"
    eng.options["font_name"] = "这"  # CP932 沒有，遊戲無法指定
    with pytest.raises(ValueError):
        eng.repack(work, out)
