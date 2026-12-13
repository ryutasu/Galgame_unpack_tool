"""Majiro：用自製假資料造 MajiroArcV3 封包與加密 .mjo，走完 detect → unpack → extract → inject → repack → verify。"""
import json
import shutil
import struct
from pathlib import Path

from galtl import engine
from galtl.engines.majiro import arc as marc
from galtl.engines.majiro import mjo_lib


def _s(op, text):
    b = text.encode("cp932") + b"\0"
    return struct.pack("<HH", op, len(b)) + b


def build_mjo() -> bytes:
    """說話人＋台詞、往前跳過一句、switch、0x847、往回跳，第二個入口在中段。"""
    line = lambda n: struct.pack("<Hh", 0x83A, n)  # noqa: E731
    parts = [line(1), _s(0x840, "【あい】"), line(2), _s(0x840, "こんにちは"), struct.pack("<H", 0x841)]
    code = b"".join(parts)
    skip = _s(0x840, "飛ばす文")
    code += struct.pack("<Hi", 0x82C, len(skip)) + skip           # jmp 越過 skip
    mid = len(code)
    tail = line(3) + _s(0x801, "bg01") + _s(0x840, "二行目") + struct.pack("<H", 0x841)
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


def make_game(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    build_arc(game / "scenario.arc", {"start.mjo": build_mjo(), "zz.mjo": b"MjPlainBytecode\0" + bytes(16),
                                      "readme.txt": b"x" * 5})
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
    eng.inject(work, entries)
    eng.repack(work, out)
    assert eng.verify(work) == []
    assert (game / "scenario.arc").read_bytes() == orig_arc  # 遊戲目錄不動
    assert shape((work / "scripts/start.mjo").read_bytes()) == shape((work / "orig/start.mjo").read_bytes())

    cmap = json.loads((out / "galtl_charmap.json").read_text(encoding="utf-8"))
    back = str.maketrans({v: k for k, v in cmap.items()})
    game2 = tmp_path / "game2"
    shutil.copytree(game, game2)
    shutil.copy(out / "scenario.arc", game2 / "scenario.arc")
    eng2 = cls()
    eng2.unpack(game2, tmp_path / "work2")
    got = [(e.source.translate(back), e.speaker.translate(back)) for e in eng2.extract(tmp_path / "work2")]
    assert got[:3] == [("你好，这是比较长的译文", "小爱"), ("飛ばす文", ""), ("第二行", "")]
    assert {e.name: marc.read(game2 / "scenario.arc", e) for e in marc.read_index(game2 / "scenario.arc")}[
        "readme.txt"] == b"x" * 5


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
    import pytest
    with pytest.raises(ValueError):
        mjo_lib.rebuild(build_mjo(), {0: b"x"})
