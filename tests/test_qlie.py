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
PACK_KEY = bytes(RNG.randrange(256) for _ in range(0x400))


def _1pc(data: bytes) -> bytes:
    """最簡 1PC 串流：字典全為自身（跳 128、寫一筆、跳出界）。"""
    return b"1PC\xff" + struct.pack("<II", 0, len(data)) + b"\xff\x80\xff" + struct.pack("<I", len(data)) + data


def build_pack(path: Path, files: dict[str, bytes], compress=(), method=4):
    """method 4 = v3（第三作等），1 = 舊式（2009 年版，不用 key.fkey 與 exe 金鑰）。"""
    key_area = b"HashVer1.4" + bytes(RNG.randrange(256) for _ in range(0x500))
    arc_key = qp.arc_hash(key_area[-0x400:-0x300]) & 0x0FFFFFFF
    body, index, kf = bytearray(), bytearray(), KEY_FILE
    for name, plain in files.items():
        raw = name.encode("cp932")
        e = qp.PackEntry(name, raw, 0, 0, 0, 0, method, 0)
        data = _1pc(plain) if name in compress else plain
        enc = (qp._crypt_v2(data, arc_key, False) if method == 1
               else qp._crypt_v3(data, raw, arc_key, kf, GAME_KEY, False))
        if "pack_keyfile" in name and kf is KEY_FILE:
            kf = plain  # 之後的檔案改用包內金鑰加密（同遊戲）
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


FONTDATA = b"//font\r\nshow=ENABLE\r\nFont[0].List[0]=system_fix\r\nFont[1].List[0]=system_fix\r\nFont[1].List[1]=mybmp\r\n"


@pytest.fixture
def game(tmp_path):
    g = tmp_path / "game"
    (g / "GameData").mkdir(parents=True)
    (g / "DLL").mkdir()
    (g / "DLL" / "key.fkey").write_bytes(KEY_FILE)
    (g / "game.exe").write_bytes(b"MZ..IconKeyImage\x0cPicture.Data\x0a\x00\x01\x00\x00\x05TIcon" + GAME_KEY + b"..")
    build_pack(g / "GameData" / "data0.pack", {"pack_keyfile_t.key": PACK_KEY, "senario\\a01.s": SCRIPT,
                                               "system\\x.dat": b"x" * 37,
                                               "system\\font\\fontdata.dat": FONTDATA},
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


def test_1pc_dictionary_and_bad_input():
    # 兩塊：第一塊 32 位元計數、0x80 → "ab"；第二塊 16 位元計數旗標下的字典為自身
    pair = b"\xff\x61\x62\xff" + struct.pack("<I", 3) + b"\x80\x80\x80"
    ident = b"\xff\x80\xff" + struct.pack("<I", 2) + b"xy"
    assert qp.decompress(b"1PC\xff" + struct.pack("<II", 0, 8) + pair + ident) == b"abababxy"
    wide = b"\xff\x61\x62\xff" + struct.pack("<H", 2) + b"\x80z"
    assert qp.decompress(b"1PC\xff" + struct.pack("<II", 1, 3) + wide) == b"abz"
    loop = bytes([1, 1, 0, 0, 0, 0xFF, 130, 0xFF]) + struct.pack("<I", 1) + b"\x00"  # 0→1→0 循環
    with pytest.raises(ValueError):
        qp.decompress(b"1PC\xff" + struct.pack("<II", 0, 10) + loop)
    with pytest.raises(ValueError):  # 超過宣告長度
        qp.decompress(b"1PC\xff" + struct.pack("<II", 0, 2) + pair + ident)


def test_pack_rebuild_identical(game, tmp_path):
    g, _ = game
    src = g / "GameData" / "data0.pack"
    p = qp.Pack(src, KEY_FILE, GAME_KEY)
    assert [e.name for e in p.entries][:3] == ["pack_keyfile_t.key", "senario\\a01.s", "system\\x.dat"]
    assert p.read(p.entries[0]) == PACK_KEY and p.entries[1].key_file == PACK_KEY  # 換成包內金鑰
    assert p.read(p.entries[1]) == SCRIPT and not p.patched
    qp.write_pack(p, {}, tmp_path / "same.pack")
    assert (tmp_path / "same.pack").read_bytes() == src.read_bytes()
    qp.write_pack(p, {"senario\\a01.s": b"new"}, tmp_path / "new.pack")
    q = qp.Pack(tmp_path / "new.pack", KEY_FILE, GAME_KEY)
    assert q.read(q.entries[1]) == b"new" and q.read(q.entries[2]) == b"x" * 37
    assert q.entries[1].hash == qp.arc_hash(q.raw(q.entries[1])) and not q.patched  # 封包不加標記
    q.close()
    assert qp.exe_problems(p, tmp_path / "new.pack") == []
    # v0.1.4 以前的成品：資料區與索引之間有 MARK，仍要認得
    b = (tmp_path / "new.pack").read_bytes()
    idx = q.index_offset
    old = b[:idx] + qp.MARK + b[idx:-0x1C] + q.version + struct.pack("<IQ", len(q.entries), idx + len(qp.MARK))
    (tmp_path / "old.pack").write_bytes(old)
    o = qp.Pack(tmp_path / "old.pack", KEY_FILE, GAME_KEY)
    assert o.patched and o.read(o.entries[1]) == b"new"
    o.close()
    assert qp.exe_problems(p, tmp_path / "old.pack") == []  # exe 也讀得到（不檢查總長）
    # exe 會擋的情況：key 區被改、索引雜湊不符
    bad = bytearray(b)
    bad[-0x41C] ^= 1
    (tmp_path / "bad.pack").write_bytes(bad)
    assert any("key 區" in x for x in qp.exe_problems(p, tmp_path / "bad.pack"))
    bad = bytearray(b)
    bad[q.entries[2].offset] ^= 1  # arc_hash 只算 8 位元組倍數，b"new" 太短
    (tmp_path / "bad2.pack").write_bytes(bad)
    assert any("雜湊不符" in x for x in qp.exe_problems(p, tmp_path / "bad2.pack"))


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


NAMED = "\r\n".join([
    "@@MAIN", "^bg01,file:bg/x", "",
    "％kaa_0001", "【あい】", "「おはよう」", "",
    "地の文",  "",
    "【うえ】", "「声なし」", "続きの行", "【あい】", "「同じ段落」", "",
    "^select,はい,いいえ", "^select,s[0],s[1]", ""]).encode("cp932")
NAMED_OPTS = {"name_line": "^【(.+)】$", "voice_line": "^％(\\S+)$"}


def test_named_dialect_roundtrip(game, tmp_path):
    """名字獨立一行的寫法（％語音／【名字】／台詞），加上舊式加密（method 1、沒有 exe 金鑰）的封包。"""
    g, _ = game
    (g / "game.exe").write_bytes(b"MZ no key")
    for f in (g / "GameData").glob("*.pack"):
        f.unlink()
    build_pack(g / "GameData" / "data0.pack", {"pack_keyfile_t.key": PACK_KEY, "scenario\\a.s": NAMED},
               compress={"scenario\\a.s"}, method=1)
    eng = engine.get("qlie")(dict(NAMED_OPTS))
    eng.unpack(g, tmp_path / "w")
    entries = eng.extract(tmp_path / "w")
    got = [(e.meta["kind"], e.speaker, e.source) for e in entries]
    assert got == [("dialogue", "あい", "「おはよう」"), ("narration", "", "地の文"),
                   ("dialogue", "うえ", "「声なし」\n続きの行"), ("dialogue", "あい", "「同じ段落」"),
                   ("choice", "", "はい"), ("choice", "", "いいえ"),
                   ("name", "", "あい"), ("name", "", "うえ")]  # ^select,s[0],s[1] 是變數，不抽
    assert entries[0].meta["voice"] == "kaa_0001" and "voice" not in entries[2].meta
    assert eng.verify(tmp_path / "w") == []
    for e in entries:
        e.target = {"あい": "甲", "「おはよう」": "「早安」", "「声なし」\n続きの行": "「一」\n「二」\n「三」"}.get(e.source, "")
    eng.inject(tmp_path / "w", entries)
    eng.repack(tmp_path / "w", tmp_path / "out")
    text = qp.Pack(tmp_path / "out" / "GameData" / "data0.pack", KEY_FILE, None)
    body = text.read(next(e for e in text.entries if e.name.endswith("a.s"))).decode("cp932")
    text.close()
    assert "％kaa_0001\r\n【甲】\r\n「早安」" in body and "【うえ】\r\n「一」\r\n「二」\r\n「三」\r\n【甲】" in body
    done = tmp_path / "done"  # 另拷一份：eng 還快取著原封包的 mmap，Windows 上覆寫不了
    shutil.copytree(g, done)
    shutil.copy(tmp_path / "out" / "GameData" / "data0.pack", done / "GameData" / "data0.pack")
    again = engine.get("qlie")(dict(NAMED_OPTS, allow_patched=True))
    again.unpack(done, tmp_path / "w2")
    assert [e.id for e in again.extract(tmp_path / "w2")] == [e.id for e in entries]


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
    by["「声なし」"].target = "这"  # CP932 沒有：預設 auto 借字
    eng.inject(work, entries)
    eng.repack(work, out)
    assert sorted(p.relative_to(out).as_posix() for p in out.rglob("*.pack")) == ["GameData/data0.pack"]
    q = qp.Pack(out / "GameData" / "data0.pack", KEY_FILE, GAME_KEY)
    text = q.read(q.entries[1]).decode("cp932").split("\r\n")
    q.close()  # Windows：mmap 沒關，下一次 repack 就覆寫不了
    assert "AAA_0001,小愛,「早安，好」" in text
    cmap = json.loads((out / "galtl_charmap.json").read_text(encoding="utf-8"))
    assert list(cmap) == ["这"] and f"none,小愛,{cmap['这']}" in text
    assert text[8:11] == ["旁白一", "旁白二[n]接續", "　^多一行"]
    assert "^select,是,いいえ" in text
    assert eng.verify(work) == []
    assert "galtl_charmap.json" not in cls.out_extras  # 免轉區元件要讀它，隨成品放
    assert cls.compat_proxy == "version.dll" and "GetACP" in cls.compat_ini["locale"]["skip"]

    eng.options["charmap"] = {}  # 關掉自動借字：缺字的句子保留原文並列出
    eng.inject(work, entries)
    assert any("这" in p for p in eng.verify(work))
    eng.options["charmap"] = {"这": "這"}
    eng.inject(work, entries)
    assert eng.verify(work) == []
    eng.repack(work, out)
    assert json.loads((out / "galtl_charmap.json").read_text(encoding="utf-8")) == {"这": "這"}

    # 漢化後的遊戲資料夾重抽：條目數、順序、id 與原版一致（多人合併靠這個）
    done = tmp_path / "done"
    shutil.copytree(g, done)
    shutil.copy(out / "GameData" / "data0.pack", done / "GameData" / "data0.pack")
    work2 = tmp_path / "work2"
    work2.mkdir()
    cls().unpack(done, work2)  # 封包本身沒有標記：沒附清單就當原版
    shutil.copy(out / "galtl_patched.json", done / "galtl_patched.json")
    assert list(json.loads((done / "galtl_patched.json").read_text(encoding="utf-8"))["files"]) == ["GameData/data0.pack"]
    with pytest.raises(ValueError, match="漢化後"):
        cls().unpack(done, work2)  # 成品不能當原版解包
    eng2 = cls({"allow_patched": True})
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
    eng2 = engine.get("qlie")({"allow_patched": True})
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
    eng.repack(work, out)  # 沒改腳本、只改字型：只重建含設定檔、字型清單的封包
    assert sorted(p.name for p in (out / "GameData").iterdir()) == ["data0.pack", "data1.pack"]
    q = qp.Pack(out / "GameData" / "data1.pack", KEY_FILE, GAME_KEY)
    cfg = q.read(next(e for e in q.entries if e.name.endswith("ConfigDefault.txt"))).decode("cp932")
    q.close()
    assert cfg == "//設定\r\nFontName0=GalTL Gothic\r\nFontName1=GalTL Gothic\r\nFontAA0=2\r\n"
    q = qp.Pack(out / "GameData" / "data0.pack", KEY_FILE, GAME_KEY)
    fontdata = q.read(next(e for e in q.entries if e.name.endswith("fontdata.dat")))
    q.close()
    assert fontdata == FONTDATA.replace(b"=system_fix", b"=system")  # 比例字型也收；點陣字型項目不動
    assert not any("英數" in p for p in eng.verify(work))
    eng.options["font_name"] = "漢化字型"  # CP932 有，但中文 Windows 對不到
    assert any("非英數" in p for p in eng.verify(work))
    eng.options["font_name"] = "这"  # CP932 沒有，遊戲無法指定
    with pytest.raises(ValueError):
        eng.repack(work, out)


def test_rejects_bad_packs_and_inputs(game, tmp_path):
    g, _ = game
    eng = engine.get("qlie")()
    (g / "GameData" / "a.pack").write_bytes(b"tiny")  # 排在最前、太小：偵測不可丟例外
    assert eng.detect(g) == 0.0
    (g / "GameData" / "a.pack").unlink()

    build_pack(g / "GameData" / "data9.pack", {"senario\\..\\..\\evil.s": b"x"})
    with pytest.raises(ValueError, match="不合法"):
        eng.unpack(g, tmp_path)
    assert not (tmp_path.parent / "evil.s").exists()
    (g / "GameData" / "data9.pack").unlink()

    assert qp.dpng_to_png(b"DPNG" + struct.pack("<IiII", 1, 1, 0xFFFFFF, 0xFFFFFF)) is None  # 尺寸離譜


def test_newlines_font_skip_and_scene_names(game, tmp_path):
    g, _ = game
    build_pack(g / "GameData" / "data2.pack", {"senario\\sub\\a01.s": "^select,x,y\r\n".encode("cp932")})
    eng = engine.get("qlie")({"font_name": "Foo"})
    eng.unpack(g, tmp_path)
    entries = eng.extract(tmp_path)
    scenes = {e.scene for e in entries}
    assert {"senario/a01", "senario/sub/a01"} <= scenes  # 同名腳本不併成一個場景
    for e in entries:
        if e.source in ("はい", "あい"):
            e.target = "換\n行"
    eng.inject(tmp_path, entries)
    text = (tmp_path / "scripts" / "senario" / "a01.s").read_bytes().decode("cp932")
    assert "^select,換行,いいえ" in text and "AAA_0001,換行,「おはよう」" in text
    assert [e.id for e in engine.get("qlie")().extract(tmp_path)] == [e.id for e in entries]

    (tmp_path / "res").mkdir()
    voice = next(e.meta["voice"] for e in entries if e.meta.get("voice"))
    (tmp_path / "res" / "ボイス_aaa_0001.ogg.tmp").write_bytes(b"half")  # 上次沒寫完的殘檔
    # 用臨時實例：resource 會快取封包的 mmap，Windows 上之後就改寫不了遊戲檔
    assert engine.get("qlie")().resource(tmp_path, voice).read_bytes() == b"OggS fake"

    # 這個假遊戲有 ConfigDefault.txt；拿掉後 font_name 只警告、照樣打包
    build_pack(g / "GameData" / "data1.pack", {"ボイス\\aaa_0001.ogg": b"OggS fake"})
    eng.unpack(g, tmp_path)
    eng.inject(tmp_path, entries)
    eng.repack(tmp_path, tmp_path / "out")
    assert any("Foo" in p for p in eng.verify(tmp_path))
