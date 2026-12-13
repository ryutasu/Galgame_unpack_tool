"""TOPCAT：用自製假資料造 TCD3 封包與 .TCT，走完 detect → unpack → extract → inject → repack → verify。"""
import struct
from pathlib import Path

from galtl import engine
from galtl.engines.topcat import script, tcd
from galtl.engines.topcat.engine import wrap

TAIL = bytes.fromhex("64030000 03000000 0000")


def blk(line, payload):
    return struct.pack("<HH", len(payload) + 4, line) + payload


def text(s, tail=True):
    b = s.encode("cp932")
    return blk_payload(b"\x66" + struct.pack("<H", len(b)) + b, tail)


def blk_payload(p, tail):
    return p + (TAIL if tail else b"")


def ruby(read, kanji):
    r, k = read.encode("cp932"), kanji.encode("cp932")
    return b"\x0f" + bytes([len(r) + len(k) + 7]) + b"\0\0" + r + b"\0\0" + k + b"\0"


def build_tct():
    """說話人＋兩行台詞、旁白、語音、背景、注音；標籤在第 0、第 5 個區塊；檔尾最後一塊被截短（同原檔）。"""
    bg = b"\0BG01_0_0\0" + b"\x02" * 4 + bytes.fromhex("06000100")
    voice = b"\x11" + struct.pack("<H", 13 + 5) + b"\0VO\\A\\A_0001\0" + TAIL
    t1 = "ひとこと".encode("cp932")
    t2 = "です".encode("cp932")
    rb = b"\x66" + struct.pack("<H", len(t1)) + t1 + ruby("よみ", "読") + b"\x66" + struct.pack("<H", len(t2)) + t2 + TAIL
    blocks = [blk(3, bg), blk(5, voice), blk(6, text("【あい】")), blk(7, text("「こんにちは、")),
              blk(8, text("　元気？」")), blk(10, text("ＭＥＳ")), blk(11, text("地の文。")),
              blk(13, text("【あい】")), blk(14, rb)]
    raw = b"\x0a\0\0\0" + b"".join(blocks) + struct.pack("<HH", 8, 15) + b"\x3a"
    starts = [4]
    for b in blocks[:-1]:
        starts.append(starts[-1] + len(b))
    return raw, [starts[0] - 4, starts[5] - 4]


def build_tcd(path: Path, scripts: dict[str, tuple[bytes, list[int]]], lines: list[int]):
    names = list(scripts)
    blobs = [tcd.pack_tct(scripts[n][0]) for n in names]
    data = b"".join(blobs)
    fc, fl, dl, nlen = len(names), 8, 4, 12
    key = 0x37
    enc = lambda b: bytes((x + key) & 0xFF for x in b)  # noqa: E731
    dirn = b"TXT" + bytes([0])
    dirn = enc(dirn[:-1]) + bytes([key])  # 最後一個位元組 = key（解密後為 0）
    files = enc(b"".join(n.encode().ljust(fl, b"\0") for n in names))
    offs, pos = [], tcd.DATA_START
    for b in blobs:
        offs.append(pos)
        pos += len(b)
    offs.append(pos)
    index = dirn + struct.pack("<4i", fc, 0, 0, 0) + files + struct.pack(f"<{fc + 1}I", *offs)
    labs = [o for n in names for o in scripts[n][1]]
    first = [0]
    for n in names:
        first.append(first[-1] + len(scripts[n][1]))
    pad = 0x1C
    lnames = b"".join(bytes((x + pad) & 0xFF for x in f"L{i}".encode().ljust(nlen, b"\0")) for i in range(len(labs)))
    trailer = struct.pack(f"<{fc + 1}I", *first) + struct.pack(f"<{len(labs)}I", *labs) + lnames \
        + struct.pack(f"<{fc + 1}I", *lines)
    sec0 = struct.pack("<8I", len(data), tcd.DATA_START + len(data), 1, dl, fc, fl, len(labs), nlen)
    head = b"TCD3" + struct.pack("<I", fc) + sec0 + b"\0" * 0x80
    path.write_bytes(head + data + index + trailer)


def test_lz_roundtrip():
    for data in (b"", b"a", b"abcabcabcabcabcabc" * 50, bytes(range(256)) * 20):
        assert tcd.unlz(tcd.lz(data), len(data)) == data
        assert tcd.unpack_tct(tcd.pack_tct(data)) == data


def test_ogg_crc():
    page = bytearray(b"OggS" + b"\0" * 22 + b"\x01\x03abc")
    fixed = tcd.restore_ogg(bytes(page))
    assert fixed[22:26] != b"\0\0\0\0"
    assert tcd.restore_ogg(fixed) == fixed


def test_wrap():
    assert wrap("短い", 26) == "短い"
    assert wrap("一二三四。五六", 4) == "一二三四。\n五六"  # 句號不放行首
    assert wrap("a\nb", 1) == "a\nb"


def test_roundtrip(tmp_path):
    game, work, out = tmp_path / "game", tmp_path / "work", tmp_path / "out"
    game.mkdir()
    raw, labs = build_tct()
    other = b"\x0a\0\0\0" + blk(1, text("別のファイル")) + struct.pack("<HH", 8, 2)
    build_tcd(game / "DATA2.TCD", {"EP1": (raw, labs), "EP2": (other, [0])}, [0, 15, 17])
    (game / "DATA3.TCD").write_bytes(b"TCD2" + b"\0" * 200)  # 舊版封包不影響

    assert engine.detect(game)[0][1].name == "topcat"
    eng = engine.get("topcat")()
    eng.unpack(game, work)
    entries = eng.extract(work)
    by_id = {e.id: e for e in entries}
    e0 = by_id["EP1.TCT#0"]
    assert (e0.source, e0.speaker) == ("「こんにちは、\n　元気？」", "あい")
    assert e0.meta["voice"] == "VO\\A\\A_0001" and e0.meta["bg"] == "BG01_0_0"
    assert by_id["EP1.TCT#1"].source == "地の文。" and by_id["EP1.TCT#1"].speaker == ""
    assert by_id["EP1.TCT#2"].source == "ひとこと読です" and by_id["EP1.TCT#2"].note
    names = [e for e in entries if e.meta.get("kind") == "name"]
    assert [e.source for e in names] == ["あい"]
    assert eng.verify(work) == []

    # 沒改譯文：封包原樣重建逐位元組相同
    t = tcd.read_index(game / "DATA2.TCD")
    tcd.write(t, {}, tmp_path / "same.TCD")
    assert (tmp_path / "same.TCD").read_bytes() == (game / "DATA2.TCD").read_bytes()

    e0.target = "「好的，」"                     # 比原文少一行 → 補全形空白
    by_id["EP1.TCT#1"].target = "敘述文字。" * 3     # 沒換行、太長 → 折行；原文只有一行 → 併回並列出
    by_id["EP1.TCT#2"].target = "一句話"             # 有注音的行整段換掉
    names[0].target = "小愛"
    eng.options["line_width"] = 10
    eng.inject(work, entries)
    problems = eng.verify(work)
    assert problems == ["EP1.TCT#1：譯文行數比原文多，多的行已併到最後一行（對話框可能放不下，請縮短）"]
    eng.repack(work, out)

    t2 = tcd.read_index(out / "DATA2.TCD")
    new = tcd.unpack_tct(tcd.read(t2, t2.items[0]))
    sc = script.parse(new)
    assert [u.text for u in sc.units] == ["「好的，」\n　", "敘述文字。敘述文字。敘述文字。", "一句話"]
    assert set(sc.tags.values()) == {"小愛"}
    starts = {b[0] for b in script.blocks(new)}
    assert all(o + 4 in starts for o in t2.labels.offsets[:2])
    assert t2.labels.offsets[1] != labs[1]          # 標籤跟著區塊移動
    assert new.endswith(struct.pack("<HH", 8, 15) + b"\x3a")  # 截短的檔尾原樣保留
    other2 = tcd.unpack_tct(tcd.read(t2, t2.items[1]))
    assert other2 == other and t2.labels.lines == t.labels.lines


def test_old_format_message(tmp_path):
    (tmp_path / "DATA.TCD").write_bytes(b"TCD2" + b"\0" * 64)
    assert engine.detect(tmp_path)[0][0] == 0.2
    try:
        engine.get("topcat")().unpack(tmp_path, tmp_path / "w")
    except ValueError as e:
        assert "TCD3" in str(e)
    else:
        raise AssertionError("舊版封包應該說明不支援")
