"""Majiro：用自製假資料造 MajiroArcV3 封包與加密 .mjo，走完 detect → unpack → extract → inject → repack → verify。"""
import json
import shutil
import struct
from pathlib import Path

import pytest

from galtl import engine
from galtl.engines.majiro import arc as marc
from galtl.engines.majiro import mjo_lib


def _s(op, text):
    b = text.encode("cp932") + b"\0"
    return struct.pack("<HH", op, len(b)) + b


def build_mjo() -> bytes:
    """說話人＋台詞、往前跳過一句、switch、0x847、往回跳，第二個入口在中段。"""
    line = lambda n: struct.pack("<Hh", 0x83A, n)  # noqa: E731
    voice = _s(0x801, "v001") + struct.pack("<HIIh", 0x810, 0x812AFDF0, 0, 1)
    parts = [voice, line(1), _s(0x840, "【あい】"), line(2), _s(0x840, "こんにちは"), struct.pack("<H", 0x841)]
    code = b"".join(parts)
    skip = _s(0x840, "飛ばす文")
    code += struct.pack("<Hi", 0x82C, len(skip)) + skip           # jmp 越過 skip
    mid = len(code)
    tail = line(3) + _s(0x801, "bg01") + struct.pack("<HIIh", 0x810, 0xA4EB1E4C, 0, 1) + _s(0x840, "二行目") + struct.pack("<H", 0x841)
    code += struct.pack("<Hhi", 0x850, 1, len(tail)) + tail        # switch：跳到 tail 結尾
    code += struct.pack("<Hi", 0x847, 6) + struct.pack("<Hi", 0x82C, 0)
    back = len(code) + 6
    code += struct.pack("<Hi", 0x82C, mid - back) + struct.pack("<H", 0x82B)  # jmp 回 mid
    head = b"MajiroObjX1.000\0" + struct.pack("<III", 0, 3, 2) + struct.pack("<IIII", 0x1111, 0, 0x2222, mid)
    return head + struct.pack("<I", len(code)) + mjo_lib.crypt(code)


def build_arc(path: Path, files: dict[str, bytes]):
    """索引依（假）雜湊排序、資料依檔名排序，和真檔一樣兩種順序不同。"""
    names = list(files)
    order = sorted(range(len(names)), key=lambda i: -i)  # 索引倒序
    blob = b"".join(names[i].encode("cp932") + b"\0" for i in order)
    data_off = 0x1C + 16 * len(names) + len(blob)
    pos, offs = data_off, {}
    for n in sorted(names):
        offs[n] = pos
        pos += len(files[n])
    table = b"".join(struct.pack("<QII", 1000 - k, offs[names[i]], len(files[names[i]])) for k, i in enumerate(order))
    path.write_bytes(marc.MAGIC + struct.pack("<III", len(names), 0x1C + 16 * len(names), data_off) + table + blob
                     + b"".join(files[n] for n in sorted(names)))


def shape(raw):
    """指令種類與跳轉目標（以指令序號表示），字串長度變了也應該相同。"""
    m = mjo_lib.Mjo(raw=raw)
    ins = mjo_lib.decode(m.code)
    idx = {x[0]: i for i, x in enumerate(ins)}
    idx[len(m.code)] = len(ins)
    out = []
    for off, op, k, *r in ins:
        if op in mjo_lib.JUMPS:
            out.append(("j", idx[off + 6 + mjo_lib.i32(m.code, off + 2)]))
        elif k == "switch":
            out.append(("s", tuple(idx[off + 8 + 4 * j + v] for j, v in enumerate(r[0]))))
        else:
            out.append(k)
    return out, [idx[o] for _, o in m.entrypoints], idx[m.primary]


PIXELS = [bytes((10 * i, 20, 255 - i)) for i in range(7)]  # BGR，4×2，最後一格靠回溯複製


def rct(pixels, w=4, h=2, base=None):
    """最小 .rct：首像素原樣、中間一段原樣、最後一格「往回 1 像素複製 1 個」。"""
    body = pixels[0] + bytes([len(pixels) - 2]) + b"".join(pixels[1:]) + b"\x80"
    head = "六丁TC".encode("cp932") + (b"01" if base else b"00") + struct.pack("<III", w, h, len(body))
    if base:
        name = base.encode("cp932") + b"\0"
        head += struct.pack("<H", len(name)) + name
    return head + body


def rc8(values, w=4, h=2):
    body = bytes(values[:1]) + bytes([len(values) - 5]) + bytes(values[1:-3]) + b"\x80"  # 最後 3 格：往回 1 複製 3
    pal = b"".join(bytes((i, i, i)) for i in range(256))
    return "六丁8_00".encode("cp932") + struct.pack("<III", w, h, len(body)) + pal + body


def make_game(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    build_arc(game / "scenario.arc", {"start.mjo": build_mjo(), "zz.mjo": b"MjPlainBytecode\0" + bytes(16),
                                      "readme.txt": b"x" * 5})
    build_arc(game / "data.arc", {"bg01.rct": rct(PIXELS), "bg01_.rc8": rc8([255, 0, 0, 0, 9, 9, 9, 9]),
                                  "v001.ogg": b"OggS"})
    return game


def test_roundtrip(tmp_path):
    game = make_game(tmp_path)
    work, out = tmp_path / "work", tmp_path / "out"
    work.mkdir()
    orig_arc = (game / "scenario.arc").read_bytes()
    cls = engine.get("majiro")
    assert engine.detect(game)[0][1] is cls
    eng = cls()
    eng.unpack(game, work)
    entries = eng.extract(work)
    assert [(e.id, e.source, e.speaker) for e in entries] == [
        ("start.mjo#0", "こんにちは", "あい"), ("start.mjo#1", "飛ばす文", ""), ("start.mjo#2", "二行目", ""),
        ("_names#0", "あい", "")]
    assert eng.verify(work) == []

    marc.write(game / "scenario.arc", {}, tmp_path / "same.arc")
    assert (tmp_path / "same.arc").read_bytes() == orig_arc  # 不改時逐位元組相同

    entries[0].target = "你好，这是比较长的译文"   # 含 CP932 沒有的簡體字 → 借字
    entries[2].target = "第二\n行"
    entries[3].target = "小爱"
    with pytest.raises(ValueError, match="沒有任何譯文"):
        eng.repack(work, out)
    entries[0].target = "你好，这是比较长的译文"   # 含 CP932 沒有的簡體字 → 借字
    entries[2].target = "第二\n行"
    entries[3].target = "小爱"
    eng.inject(work, entries)
    eng.repack(work, out)
    assert eng.verify(work) == []
    assert sorted(p.name for p in out.iterdir()) == ["galtl_charmap.json", "update.arc"]  # 補丁，原封包不動
    assert (game / "scenario.arc").read_bytes() == orig_arc
    assert shape((work / "scripts/start.mjo").read_bytes()) == shape((work / "orig/start.mjo").read_bytes())
    patch = marc.read_index(out / "update.arc")
    assert [(e.name, e.hash) for e in patch] == [("start.mjo", 998)] and marc.is_patched(out / "update.arc")

    cmap = json.loads((out / "galtl_charmap.json").read_text(encoding="utf-8"))
    back = str.maketrans({v: k for k, v in cmap.items()})
    game2 = tmp_path / "game2"
    shutil.copytree(game, game2)
    shutil.copy(out / "update.arc", game2 / "update.arc")
    # 漢化後的遊戲：預設略過自家補丁（讀到的還是原文），allow_patched 時讀得回譯文
    cls().unpack(game2, tmp_path / "w2")
    assert [e.source for e in cls().extract(tmp_path / "w2")][0] == "こんにちは"
    eng2 = cls({"allow_patched": True})
    eng2.unpack(game2, tmp_path / "w3")
    got = [(e.source.translate(back), e.speaker.translate(back)) for e in eng2.extract(tmp_path / "w3")]
    assert got[:3] == [("你好，这是比较长的译文", "小爱"), ("飛ばす文", ""), ("第二行", "")]
    assert eng2.verify(tmp_path / "w3") == []


def test_existing_update_arc(tmp_path):
    """遊戲自己有 update.arc：腳本以它為準（exe 先找 update），補丁取更高編號 update1.arc。"""
    game = make_game(tmp_path)
    build_arc(game / "update.arc", {"start.mjo": build_mjo()})
    build_arc(game / "voice13.arc", {"start.mjo": b"junk"})  # exe 不會載入的檔名
    work = tmp_path / "work"
    eng = engine.get("majiro")()
    eng.unpack(game, work)
    assert eng._state(work)["scripts"] == {"start.mjo": "update.arc"}
    entries = eng.extract(work)
    entries[0].target = "早安"
    eng.inject(work, entries)
    eng.repack(work, tmp_path / "out")
    assert [p.name for p in (tmp_path / "out").iterdir()] == ["update1.arc"]


def test_missing_char_kept(tmp_path):
    game = make_game(tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    eng = engine.get("majiro")(options={"charmap": {}})
    eng.unpack(game, work)
    entries = eng.extract(work)
    entries[0].target = "这"
    eng.inject(work, entries)
    assert any("無法編碼" in p for p in eng.verify(work))
    assert (work / "scripts/start.mjo").read_bytes() == (work / "orig/start.mjo").read_bytes()


def test_rebuild_rejects_non_string(tmp_path):
    with pytest.raises(ValueError):
        mjo_lib.rebuild(build_mjo(), {1: b"x"})


def test_preview(tmp_path):
    from galtl.engines.majiro import image
    w, h, px = image.rct(rct(PIXELS))
    assert px == b"".join(PIXELS) + PIXELS[-1]
    key = image.KEY_COLOR
    diff = rct([key, key, key, PIXELS[3], key, key, key], base="BG01.rct")
    _, _, px2 = image.rct(diff, lambda n: rct(PIXELS) if n.lower() == "bg01.rct" else None)
    assert px2 == px  # 純紅的地方用底圖
    assert image.rc8(rc8([255, 0, 0, 0, 9, 9, 9, 9]))[3] == bytes([255, 0, 0, 0, 9, 9, 9, 9])

    game = make_game(tmp_path)
    work = tmp_path / "work"
    cls = engine.get("majiro")
    eng = cls(next(iter(cls.presets().values())))  # 3つの催眠 的設定檔：函式雜湊 → 背景/立繪/語音
    eng.unpack(game, work)
    e = eng.extract(work)
    assert e[0].meta["voice"] == "v001" and "voice" not in e[1].meta and e[2].meta["bg"] == "bg01"
    assert eng.resource(work, "v001").read_bytes() == b"OggS"
    png = eng.resource(work, "bg01").read_bytes()
    assert png.startswith(b"\x89PNG") and png[25] == 6  # 有遮罩 → RGBA
    assert eng.resource(work, "nope") is None
