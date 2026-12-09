# -*- coding: utf-8 -*-
"""BGI 合成資料往返測試（尚未用真實遊戲檔驗證）。"""
import os
import struct

import pytest
import unittest

from galtl import engine
from galtl.engines.bgi import BgiEngine, bgi_arc, bgi_bcs, bgi_inject
from galtl.project import Entry


def make_bcs():
    """main.bsb：带说话人台词 + 旁白 + 一条跳转（操作数是代码偏移，回写后必须不变）。"""
    strs = ["main.bsb", "【太郎】", "こんにちは。", "message", "静かな夜だった。"]
    pool, offs = b"", []
    code_len = 4 * 22
    for s in strs:
        offs.append(code_len + len(pool))
        pool += s.encode("cp932") + b"\x00"
    st, (fn, name, t1, msg, t2) = code_len, offs
    code = [0x7F, st, 1, 0x03, name, 0x03, t1, 0x03, msg,
            0x7F, st, 2, 0x03, t2, 0x03, msg,
            0x30, 0x04, 0x00, 3, 0xF9, 0xF4]  # 0x30 跳转到代码偏移 4；push_int 3
    assert len(code) * 4 == code_len
    hdr = struct.pack("<I", 4)
    return bgi_bcs.MAGIC + hdr + struct.pack(f"<{len(code)}I", *code) + pool


class Inject(unittest.TestCase):
    def setUp(self):
        self.data = make_bcs()
        self.ids = {t: o for o, t in bgi_inject.strings(self.data)}

    def test_identity(self):
        self.assertEqual(bgi_inject.inject(self.data, {}), self.data)

    def test_roundtrip(self):
        tr = {self.ids["【太郎】"]: "【太郎さま】",            # 变长
              self.ids["こんにちは。"]: "你好",                   # 变短，GBK
              self.ids["静かな夜だった。"]: "那是一个安静的夜晚。"}
        new = bgi_inject.inject(self.data, tr, encoding="gbk")
        old, info = bgi_bcs.parse(self.data), bgi_bcs.parse(new)
        # 代码区长度与非字符串操作数不变
        self.assertEqual(info["strtab"], old["strtab"])
        self.assertEqual([r[0] for r in info["refs"]], [r[0] for r in old["refs"]])
        self.assertEqual(new[old["strtab"] - 16:old["strtab"]], self.data[old["strtab"] - 16:old["strtab"]])
        pool = dict(info["pool"])
        got = [pool[s].decode("gbk") for _, s, _ in info["refs"]]
        self.assertEqual(got, ["【太郎さま】", "你好", "message", "那是一个安静的夜晚。", "message"])

    def test_charmap(self):
        # 借字：简体「这」CP932 没有，映射成「這」
        new = bgi_inject.inject(self.data, {self.ids["こんにちは。"]: "这是"},
                                charmap=str.maketrans("这", "這"))
        self.assertIn("這是\0".encode("cp932"), new)

    def test_unencodable(self):
        with self.assertRaises(bgi_bcs.BcsError):
            bgi_inject.inject(self.data, {self.ids["こんにちは。"]: "这"})
        with self.assertRaises(bgi_bcs.BcsError):
            bgi_inject.inject(self.data, {12345: "x"})


class Arc(unittest.TestCase):
    def test_roundtrip(self):
        entries = [("main", make_bcs()), ("背景01", b"CompressedBG___\x00xx"), ("empty", b"")]
        for v1 in (False, True):
            blob = bgi_arc.write(entries, v1=v1)
            self.assertEqual(bgi_arc.read(blob), entries)
            self.assertEqual(bgi_arc.write(bgi_arc.read(blob), v1=v1), blob)
        self.assertEqual(bgi_arc.kind(entries[1][1]), "CompressedBG___")
        self.assertEqual(bgi_arc.kind(entries[0][1]), "raw")

    def test_bad(self):
        with self.assertRaises(bgi_arc.ArcError):
            bgi_arc.read(b"nope")
        with self.assertRaises(bgi_arc.ArcError):
            bgi_arc.write([("x" * 16, b"")], v1=True)


def test_engine_roundtrip(tmp_path):
    game, work, out = (tmp_path / n for n in ("game", "work", "out"))
    for d in (game, work, out):
        d.mkdir()
    arc = bgi_arc.write([("main", make_bcs()), ("bg01", b"CompressedBG___\x00")])
    (game / "data01.arc").write_bytes(arc)
    assert any(cls is BgiEngine for _, cls in engine.detect(game))

    eng = BgiEngine({"encoding": "gbk"})
    eng.unpack(game, work)
    entries = eng.extract(work)
    by = {e.source: e for e in entries}
    assert set(by) == {"【太郎】", "こんにちは。", "静かな夜だった。"}
    assert by["こんにちは。"].speaker == "【太郎】" and by["【太郎】"].meta["role"] == "name"
    assert [e.id for e in BgiEngine().extract(work)] == [e.id for e in entries]  # id 穩定

    eng.inject(work, entries)  # 不改譯文
    eng.repack(work, out)
    assert list(out.iterdir()) == [] and eng.verify(work) == []

    by["こんにちは。"].target = "你好"
    eng.inject(work, entries)
    assert eng.verify(work) == []
    eng.repack(work, out)  # 預設重建 .arc
    packed = dict(bgi_arc.read((out / "data01.arc").read_bytes()))
    assert "你好".encode("gbk") + b"\0" in packed["main"] and packed["bg01"] == b"CompressedBG___\x00"
    assert eng.verify(work) == []
    (out / "data01.arc").write_bytes(arc)  # 成品被換掉 → verify 抓得到
    assert any("data01.arc/main" in p for p in eng.verify(work))

    BgiEngine({"repack": "loose", "encoding": "gbk"}).repack(work, out)
    assert (out / "main").read_bytes() == packed["main"] and eng.verify(work) == []
    assert (game / "data01.arc").read_bytes() == arc  # 遊戲目錄不動


# ---------------------------------------------------------------- 預覽資源 / DSC / 借字
import heapq  # noqa: E402
import json  # noqa: E402

from galtl.engines.bgi import bgi_res  # noqa: E402
from galtl.engines.bgi.engine import make_charmap  # noqa: E402


def bcs_of(seq):
    """依引用順序的字串序列組一個 BCS：每個字串一條 0x03，每 3 條插一條 0x7F 行號。"""
    strs = ["main.bsb"] + list(dict.fromkeys(seq))
    code = []
    for i, _ in enumerate(seq):
        code += [0x7F, None, i + 1, 0x03, None]
    code += [0xF9, 0xF4]
    code_len, offs, pool = len(code) * 4, {}, b""
    for s in strs:
        offs[s] = code_len + len(pool)
        pool += s.encode("cp932") + b"\x00"
    words, k = [], 0
    for i, w in enumerate(code):
        if w is None and code[i - 1] == 0x7F:
            w = code_len
        elif w is None:
            w, k = offs[seq[k]], k + 1
        words.append(w)
    return bgi_bcs.MAGIC + struct.pack("<I", 4) + struct.pack(f"<{len(words)}I", *words) + pool


def _huff_depths(freq):
    heap = [(f, i, [s]) for i, (s, f) in enumerate(freq.items()) if f]
    depth = dict.fromkeys(freq, 0)
    heapq.heapify(heap)
    n = len(heap)
    while len(heap) > 1:
        a, b = heapq.heappop(heap), heapq.heappop(heap)
        for s in a[2] + b[2]:
            depth[s] += 1
        heapq.heappush(heap, (a[0] + b[0], n, a[2] + b[2]))
        n += 1
    return depth


def _codes(nodes, root, is_leaf, kids):
    out, stack = {}, [(root, "")]
    while stack:
        n, path = stack.pop()
        if is_leaf(n):
            out[is_leaf(n)[1]] = path
        else:
            stack += [(kids(n)[0], path + "0"), (kids(n)[1], path + "1")]
    return out


def _pack_bits(bits):
    bits += "0" * (-len(bits) % 8)
    return bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8))


def dsc_compress(data, key=0x2468ACE1):
    syms, i = [], 0
    while i < len(data):
        best = (0, 0)
        for dist in range(2, min(i, 4097) + 1):
            n = 0
            while n < 257 and i + n < len(data) and data[i + n - dist] == data[i + n]:
                n += 1
            best = max(best, (n, dist))
        if best[0] >= 2:
            syms.append((256 + best[0] - 2, best[1] - 2))
            i += best[0]
        else:
            syms.append((data[i], None))
            i += 1
    freq = dict.fromkeys(range(512), 0)
    for s, _ in syms:
        freq[s] += 1
    depths = _huff_depths(freq)
    tree = bgi_res.dsc_tree(depths)
    codes = _codes(tree, 0, lambda n: tree[n] if tree[n][0] == "leaf" else None, lambda n: tree[n])
    bits = "".join(codes[s] + (format(d, "012b") if d is not None else "") for s, d in syms)
    ks = bgi_res.key_stream(key)
    table = bytes((depths[s] + next(ks)) & 0xFF for s in range(512))
    return bgi_res.DSC_MAGIC + struct.pack("<IIII", key, len(data), len(syms), 0) + table + _pack_bits(bits)


def _varint(v):
    out = bytearray()
    while True:
        out.append((v & 0x7F) | (0x80 if v > 0x7F else 0))
        v >>= 7
        if not v:
            return bytes(out)


def cbg_compress(w, h, bpp, pixels, key=0x13579BDF):
    px, stride = bpp // 8, w * bpp // 8
    res = bytearray(len(pixels))
    for i in range(len(pixels)):
        y, xb = divmod(i, stride)
        left = pixels[i - px] if xb >= px else None
        up = pixels[i - stride] if y else None
        avg = (left + up) // 2 if left is not None and up is not None else (left or up or 0)
        res[i] = (pixels[i] - avg) & 0xFF
    inter, i, zero = bytearray(), 0, False
    while i < len(res):
        j = i
        while j < len(res) and (res[j] == 0) == zero:
            j += 1
        inter += _varint(j - i) + (b"" if zero else res[i:j])
        i, zero = j, not zero
    freq = [inter.count(b) for b in range(256)]
    nodes = bgi_res.cbg_tree(freq)
    codes = _codes(nodes, len(nodes) - 1, lambda n: (0, n) if n < 256 else None, lambda n: nodes[n][2:])
    table = b"".join(_varint(f) for f in freq)
    s = x = 0
    for b in table:
        s, x = (s + b) & 0xFF, x ^ b
    ks = bgi_res.key_stream(key)
    enc = bytes((b + next(ks)) & 0xFF for b in table)
    head = bgi_res.CBG_MAGIC + struct.pack("<HHI", w, h, bpp) + bytes(8)
    head += struct.pack("<IIIBBH", len(inter), key, len(enc), s, x, 1)
    return head + enc + _pack_bits("".join(codes[b] for b in inter))


def _pixels(w, h, px):
    return bytes((x * 7 + y * 13 + c * 50) % 256 if (x + y) % 5 else 0
                 for y in range(h) for x in range(w) for c in range(px))


def test_dsc_roundtrip():
    data = make_bcs() * 3 + bytes(range(256))
    packed = dsc_compress(data)
    assert len(packed) < len(data) + 0x220
    assert bgi_res.dsc_decompress(packed) == data
    assert bgi_res.dsc_decompress(packed, limit=28) == data[:28]
    with pytest.raises(bgi_res.ResError):
        bgi_res.dsc_decompress(packed[:0x230])


@pytest.mark.parametrize("data", [b"", b"a", b"ab" * 3000, bytes(range(256)) * 40, make_bcs() * 50])
def test_dsc_compress(data):
    packed = bgi_res.dsc_compress(data, key=0xDEADBEEF)
    assert bgi_res.dsc_decompress(packed) == data
    assert len(data) < 1000 or len(packed) < len(data) // 2  # 有 LZ 回參


def test_repack_rebuilds_each_source_arc(tmp_path):
    """腳本分屬兩個封包：只重建含被改腳本的封包，各自用原檔名輸出。"""
    game, work, out = (tmp_path / n for n in ("game", "work", "out"))
    for d in (game, work, out):
        d.mkdir()
    a = bcs_of(["こんにちは。", "message"])
    b = bcs_of(["静かな夜。", "message"])
    (game / "scr_a.arc").write_bytes(bgi_arc.write([("sa", dsc_compress(a)), ("x", b"keep")]))
    (game / "other.arc").write_bytes(bgi_arc.write([("sb", b), ("bg", b"CompressedBG___\x00")]))
    (game / "data.arc").write_bytes(bgi_arc.write([("sc", bcs_of(["未改", "message"]))]))
    eng = BgiEngine()
    eng.unpack(game, work)
    assert eng._info(work)["source"] == {"sa": "scr_a.arc", "sb": "other.arc", "sc": "data.arc"}
    entries = {e.source: e for e in eng.extract(work)}
    entries["こんにちは。"].target, entries["静かな夜。"].target = "甲", "乙"
    eng.inject(work, list(entries.values()))
    eng.repack(work, out)
    assert sorted(f.name for f in out.iterdir()) == ["galtl_patched.json", "other.arc", "scr_a.arc"]
    pa, pb = (dict(bgi_arc.read((out / n).read_bytes())) for n in ("scr_a.arc", "other.arc"))
    assert pa["sa"].startswith(bgi_res.DSC_MAGIC) and pa["x"] == b"keep"  # 原本壓縮的照樣壓縮
    assert "甲".encode("cp932") in bgi_res.dsc_decompress(pa["sa"])
    assert "乙".encode("cp932") in pb["sb"] and not pb["sb"].startswith(bgi_res.DSC_MAGIC)
    assert eng.verify(work) == []


def test_repack_keeps_dsc(tmp_path):
    game, work, out = _game(tmp_path, dsc=True)
    eng = BgiEngine()
    eng.unpack(game, work)
    entries = eng.extract(work)
    entries[0].target = "改"
    eng.inject(work, entries)
    eng.repack(work, out)
    body = dict(bgi_arc.read((out / "data01.arc").read_bytes()))["main"]
    old = dict(bgi_arc.read((game / "data01.arc").read_bytes()))["main"]
    assert body.startswith(bgi_res.DSC_MAGIC) and body[0x10:0x14] == old[0x10:0x14]  # 沿用原 key
    assert bgi_res.dsc_decompress(body) == (work / "scripts" / "main").read_bytes()
    assert eng.verify(work) == [] and not (out / "data02.arc").exists()


@pytest.mark.parametrize("bpp", [8, 24, 32])
def test_cbg_roundtrip(bpp):
    w, h = 9, 6
    pix = _pixels(w, h, bpp // 8)
    assert bgi_res.cbg_decode(cbg_compress(w, h, bpp, pix)) == (w, h, bpp, pix)


def test_convert_formats():
    import zlib
    pix = _pixels(4, 3, 4)
    ext, body = bgi_res.convert(cbg_compress(4, 3, 32, pix))
    assert ext == ".png" and body.startswith(b"\x89PNG")
    # PNG IDAT 還原後是 RGBA（B、R 互換）
    idat = body[body.index(b"IDAT") + 4:]
    first = zlib.decompress(idat[:struct.unpack(">I", body[body.index(b"IDAT") - 4:body.index(b"IDAT")])[0]])
    assert first[1:5] == bytes((pix[2], pix[1], pix[0], pix[3]))
    raw = struct.pack("<HHI", 4, 3, 24) + bytes(8) + _pixels(4, 3, 3)
    assert bgi_res.convert(raw)[0] == ".png"
    assert bgi_res.convert(dsc_compress(raw))[0] == ".png"  # DSC 包著原始位圖
    bw = struct.pack("<I", 0x40) + b"bw  " + bytes(0x38) + b"OggS\x00rest"
    assert bgi_res.convert(bw) == (".ogg", b"OggS\x00rest")
    assert bgi_res.convert(b"unknown data") is None


PREVIEW_SEQ = ["bg01", "BgLoad", "ch_a", "CgLoad", "v001", "PlayVoice",
               "【太郎】", "こんにちは。", "message", "CgClear", "静かな夜。", "message"]
PREVIEW = {"voice": ["PlayVoice"], "bg": ["BgLoad"], "sprite": ["CgLoad"], "sprite_clear": ["CgClear"]}


def _game(tmp_path, dsc=False):
    game, work, out = (tmp_path / n for n in ("game", "work", "out"))
    for d in (game, work, out):
        d.mkdir()
    script = bcs_of(PREVIEW_SEQ)
    bg = cbg_compress(8, 4, 24, _pixels(8, 4, 3))
    voice = struct.pack("<I", 0x40) + b"bw  " + bytes(0x38) + b"OggS"
    (game / "data01.arc").write_bytes(bgi_arc.write([("main", dsc_compress(script) if dsc else script)]))
    (game / "data02.arc").write_bytes(bgi_arc.write([("bg01", bg), ("v001", voice)]))
    return game, work, out


def test_preview_meta_and_resource(tmp_path):
    game, work, out = _game(tmp_path, dsc=True)
    log = []
    eng = BgiEngine({"preview": PREVIEW}, progress=lambda s, f: log.append((s, f)))
    eng.unpack(game, work)  # 腳本包在 DSC 裡
    entries = {e.source: e for e in eng.extract(work)}
    hello, night = entries["こんにちは。"], entries["静かな夜。"]
    assert hello.meta["voice"] == "v001" and hello.meta["bg"] == "bg01" and hello.meta["sprites"] == ["ch_a"]
    assert night.meta.get("voice") is None and night.meta.get("sprites") is None and night.meta["bg"] == "bg01"
    assert "voice" not in {k for e in BgiEngine().extract(work) for k in e.meta}  # 沒設對應表就不填
    assert eng.resource(work, "bg01").read_bytes().startswith(b"\x89PNG")
    assert eng.resource(work, "bg01").parent == work / "res"  # 第二次走快取
    assert eng.resource(work, "v001").suffix == ".ogg"
    assert eng.resource(work, "nope") is None
    eng.inject(work, list(entries.values()))
    eng.repack(work, out)
    stages = [s for s, _ in log]
    assert any(s.startswith("解包") for s in stages) and "抽取完成" in stages
    assert "回寫完成" in stages and "封包完成" in stages
    assert all(f is None or 0 <= f <= 1 for _, f in log)


def test_charmap_missing_and_verify(tmp_path):
    game, work, out = _game(tmp_path)
    eng = BgiEngine()
    eng.unpack(game, work)
    entries = eng.extract(work)
    hello = next(e for e in entries if e.source == "こんにちは。")
    hello.target = "这是简体"
    eng.inject(work, entries)  # 預設自動借字
    assert eng.verify(work) == []
    auto = json.loads((work / "charmap.json").read_text(encoding="utf-8"))
    assert set(auto) == {"这", "简"}
    eng.repack(work, out)
    assert (out / "charmap.tsv").read_text(encoding="utf-8") == bgi_inject.charmap_table(auto)
    hello.target = "大丈夫"  # 不再缺字 → 舊表移除
    eng.inject(work, entries)
    assert not (work / "charmap.json").exists()
    hello.target = "这是简体"

    eng = BgiEngine({"charmap": "off"})
    eng.inject(work, entries)
    problems = eng.verify(work)
    assert any(hello.id in p and "这" in p and "简" in p for p in problems)
    assert eng.extract(work)  # orig 不受影響

    cmap = make_charmap(entries)
    assert set(cmap) == {"这", "简"} and not set(cmap.values()) & set("".join(e.source for e in entries))
    eng = BgiEngine({"charmap": cmap})
    eng.inject(work, entries)
    assert eng.verify(work) == []
    eng.repack(work, out)
    borrowed = "这是简体".translate(str.maketrans(cmap)).encode("cp932")
    assert borrowed + b"\x00" in dict(bgi_arc.read((out / "data01.arc").read_bytes()))["main"]
    table = bgi_inject.charmap_table(cmap).splitlines()
    assert table[0].startswith("char\t") and len(table) == 3
    assert json.loads((work / "missing.json").read_text(encoding="utf-8")) == {}


def test_empty_string_refs_survive_inject():
    # 真實遊戲裡 message(語音, 名字, 正文) 的語音/名字常是空字串，它們也被 0x03 引用
    data = bcs_of(["", "", "こんにちは。", "message", "v001", "", "静かな夜。", "message"])
    info = bgi_bcs.parse(data)
    assert len(info["erefs"]) == 3
    assert bgi_inject.inject(data, {}) == data
    hello = next(o for o, t in bgi_inject.strings(data) if t == "こんにちは。")
    new = bgi_inject.inject(data, {hello: "你好你好你好"}, encoding="gbk")
    ni = bgi_bcs.parse(new)
    assert [r[0] for r in ni["erefs"]] == [r[0] for r in info["erefs"]]
    assert all(new[ni["base"] + s] == 0 for _, s, _ in ni["erefs"])
    assert dict(ni["pool"])[ni["refs"][-2][1]] == "静かな夜。".encode("cp932")


# ---------------------------------------------------------------- 真實遊戲（設 BGI_GAME_DIR 才跑）
REAL = os.environ.get("BGI_GAME_DIR")


@pytest.mark.skipif(not REAL or not os.path.isdir(REAL), reason="未設定 BGI_GAME_DIR")
def test_real_game_roundtrip(tmp_path):
    from pathlib import Path
    game, work, out = Path(REAL), tmp_path / "work", tmp_path / "out"
    work.mkdir(), out.mkdir()
    assert any(cls is BgiEngine for _, cls in engine.detect(game))
    eng = BgiEngine()
    eng.unpack(game, work)
    entries = eng.extract(work)
    assert entries
    eng.inject(work, entries)
    eng.repack(work, out)
    assert list(out.iterdir()) == [] and eng.verify(work) == []
    for f in (work / "orig").iterdir():
        assert (work / "scripts" / f.name).read_bytes() == f.read_bytes()
    line = next(e for e in entries if e.meta["role"] == "dialogue")
    line.target = "测试译文"  # 假譯文，含 CP932 沒有的字 → 自動借字
    eng.inject(work, entries)
    eng.repack(work, out)
    arc = BgiEngine()._info(work)["source"][line.scene]
    assert sorted(f.name for f in out.iterdir()) == sorted([arc, "charmap.tsv", "galtl_charmap.json", "galtl_patched.json"])
    assert eng.verify(work) == []
    # 每隔幾句填假譯文 → 重建 → 對漢化後的資料夾重新抽取，id 與順序不變
    for e in entries[::7]:
        e.target = "测试" if e.meta["role"] != "name" else "名"
    eng.inject(work, entries)
    for f in out.iterdir():
        f.unlink()
    eng.repack(work, out)
    assert eng.verify(work) == []
    game2, work2 = tmp_path / "game2", tmp_path / "work2"
    game2.mkdir(), work2.mkdir()
    for f in game.glob("*.arc"):
        (game2 / f.name).symlink_to(f)
    for f in out.glob("*.arc"):
        (game2 / f.name).unlink()
        (game2 / f.name).write_bytes(f.read_bytes())
    eng2 = BgiEngine({"allow_patched": True})
    eng2.unpack(game2, work2)
    again = eng2.extract(work2)
    assert [(e.id, e.meta["role"]) for e in again] == [(e.id, e.meta["role"]) for e in entries]
    for arc in game.glob("*.arc"):
        if arc.stat().st_size < 4 << 20:
            data = arc.read_bytes()
            assert bgi_arc.write(bgi_arc.read(data), v1=data.startswith(bgi_arc.V1[0])) == data


def test_stand_rules():
    from galtl.engines.bgi.engine import _stand
    cfg = {"cmd": "stand", "args": 8, "key": 0, "name": "{0}{1}_{4}{2}{3}_{5}_{7}",
           "exit_if_empty": 1, "clear_if_empty": 0, "map": {"7": {"中": "0", "遠": "1"}},
           "default": {"4": "0", "5": "0", "7": "0"}, "keep": [5, 7]}
    chars, mem = {}, {}
    assert _stand(cfg, ["AA", "0", "2", "0", "1", "1", "center", "遠"], chars, mem) == ["AA0_120_1_1"]
    # 差分1 空白→預設 0；差分2、遠近空白→沿用
    assert _stand(cfg, ["AA", "1", "3", "3", "", "", "", ""], chars, mem) == ["AA1_033_1_1"]
    assert _stand(cfg, ["BB", "0", "0", "1", "", "", "left", "中"], chars, mem) == ["AA1_033_1_1", "BB0_001_0_0"]
    assert _stand(cfg, ["AA", "", "", "", "", "", "", ""], chars, mem) == ["BB0_001_0_0"]  # 退場
    assert _stand(cfg, ["AA", "0", "0", "0", "", "", "", ""], chars, mem)[-1] == "AA0_000_1_1"  # 退場後仍沿用
    assert _stand(cfg, [""] * 8, chars, mem) == []  # 全部退場


def test_stand_in_extract(tmp_path):
    seq = ["AA", "0", "2", "0", "", "", "center", "中", "stand", "", "", "こんにちは。", "message",
           "", "", "", "", "", "", "", "", "stand", "", "", "静かな夜。", "message"]
    game, work = tmp_path / "game", tmp_path / "work"
    game.mkdir(), work.mkdir()
    (game / "data01.arc").write_bytes(bgi_arc.write([("s1", bcs_of(seq))]))
    cfg = {"preview": {"stand": {"cmd": "stand", "args": 8, "name": "{0}{1}_{4}{2}{3}_{5}_{7}",
                                 "exit_if_empty": 1, "clear_if_empty": 0, "map": {"7": {"中": "0"}},
                                 "default": {"4": "0", "5": "0", "7": "0"}}}}
    eng = BgiEngine(cfg)
    eng.unpack(game, work)
    by = {e.source: e for e in eng.extract(work)}
    assert by["こんにちは。"].meta["sprites"] == ["AA0_020_0_0"]
    assert "sprites" not in by["静かな夜。"].meta


def test_stand_positions(tmp_path):
    seq = ["AA", "0", "2", "0", "", "", "left", "中", "stand", "", "", "こんにちは。", "message",
           "BB", "1", "0", "0", "", "", "", "", "stand", "", "", "静かな夜。", "message"]
    game, work = tmp_path / "game", tmp_path / "work"
    game.mkdir(), work.mkdir()
    sprite = cbg_compress(4, 6, 32, _pixels(4, 6, 4))
    raw = struct.pack("<HHI", 2, 3, 24) + bytes(8) + _pixels(2, 3, 3)
    (game / "data01.arc").write_bytes(bgi_arc.write([("s1", bcs_of(seq))]))
    (game / "data02.arc").write_bytes(bgi_arc.write([("aa0_020_0_0", sprite), ("bb1_000_0_0", dsc_compress(raw))]))
    stand = {"cmd": "stand", "args": 8, "name": "{0}{1}_{4}{2}{3}_{5}_{7}", "exit_if_empty": 1,
             "clear_if_empty": 0, "map": {"7": {"中": "0"}}, "default": {"4": "0", "5": "0", "7": "0"},
             "keep": [6], "x": {"arg": 6, "offsets": {"left": -3, "center": 0}}}
    eng = BgiEngine({"preview": {"stand": stand, "screen": [10, 5]}})
    eng.unpack(game, work)
    by = {e.source: e for e in eng.extract(work)}
    assert by["こんにちは。"].meta["sprites"] == [{"name": "AA0_020_0_0", "x": 0, "y": -1}]
    assert by["こんにちは。"].meta["screen"] == [10, 5]
    # BB 沒給位置 → 中央；尺寸從 DSC 包著的原始位圖讀
    assert by["静かな夜。"].meta["sprites"][1] == {"name": "BB1_000_0_0", "x": 4, "y": 2}
    # 沒設 screen → 退回純檔名
    plain = BgiEngine({"preview": {"stand": stand}}).extract(work)
    assert next(e for e in plain if e.source == "こんにちは。").meta["sprites"] == ["AA0_020_0_0"]


# ---------------------------------------------------------------- 自動推 preview（合成系統腳本）
def asm(funcs, includes=()):
    """組 BCS：funcs {函式名: 指令}；指令元素為整數、("s", 字串)、("L", 標籤) 定義、("@", 標籤) 引用。"""
    hdr = struct.pack("<I", len(includes)) + b"".join(i.encode() + b"\0" for i in includes)
    hdr += struct.pack("<I", len(funcs))
    words, labels, strs = [], {}, []
    starts = {}
    for name, body in funcs.items():
        starts[name] = len(words) * 4
        words += [0x7F, ("st",), 1]
        for t in body:
            if isinstance(t, tuple) and t[0] == "L":
                labels[t[1]] = len(words) * 4
            elif isinstance(t, tuple) and t[0] == "s":
                words += [0x03, t]
                strs.append(t[1])
            else:
                words.append(t)
    words += [0xF9, 0xF4]
    for name, off in starts.items():
        hdr += name.encode() + b"\0" + struct.pack("<I", off)
    code_len, pool, offs = len(words) * 4, b"", {}
    for s in dict.fromkeys(strs):
        offs[s] = code_len + len(pool)
        pool += s.encode("cp932") + b"\0"
    out = [code_len if t == ("st",) else offs[t[1]] if isinstance(t, tuple) and t[0] == "s"
           else labels[t[1]] if isinstance(t, tuple) else t for t in words]
    return bgi_bcs.MAGIC + struct.pack("<I", 4 + len(hdr)) + hdr + struct.pack(f"<{len(out)}I", *out) + pool


def A(slot, load=True):  # 區域變數 / 參數位址（load 時讀值）
    return [0x02, slot] + ([0x08, 2] if load else [])


def prologue(n):  # 第一個槽拿最後一個參數
    return [0x10, 0x00, 0x40, 0x20, 0x11] + [w for k in range(n) for w in (0x02, 0x80 + 4 * k, 0x0A, 2)]


def if_eq(slot, lit, body, label):
    return [("s", lit)] + A(slot) + [0x95, 0x01, ("@", label), 0x19, 0] + body + [("L", label)]


# stand(角色, 姿勢, 遠近, 位置, 圖層:int)：參數槽 角色=0x90 姿勢=0x8c 遠近=0x88 位置=0x84 圖層=0x80
STAND = (prologue(5)
         + if_eq(0x90, "", [0x00, 0, 0x2C8, 0x00, 1, 0x2C8], "a")                       # 全空 → 全部退場
         + if_eq(0x8C, "", [0x00, 0, 0x2C8, 0x01, ("@", "end"), 0x18], "b")              # 沒姿勢 → 退場
         + if_eq(0x88, "", A(0x20, False) + [0x98, 0x01, ("@", "d"), 0x18], "c")         # 遠近空白 → 沿用
         + if_eq(0x88, "遠", A(0x20, False) + [("s", "1"), 0x48], "c1")
         + if_eq(0x88, "近", A(0x20, False) + [("s", "2"), 0x48], "c2") + [("L", "d")]
         + if_eq(0x84, "", A(0x10, False) + A(0x0C) + [0xE1, 0x09, 2], "e")             # 位置空白 → 沿用
         + if_eq(0x84, "left", A(0x10, False) + [0x00, 100, 0x00, 0xFFFFFFFF, 0x22, 0x09, 2], "f")
         + if_eq(0x84, "right", A(0x10, False) + [0x00, 100, 0x09, 2], "g")
         + A(0x90) + [("s", "")] + A(0x30, False) + [0x91]
         + A(0x8C) + A(0x30, False) + A(0x30, False) + [0x91]
         + [("s", "_")] + A(0x30, False) + A(0x30, False) + [0x91]
         + A(0x20, False) + A(0x30, False) + A(0x30, False) + [0x91]
         + A(0x10) + A(0x30, False) + A(0x80) + [0x2C0]
         + [("L", "end"), 0x1F, 0x1B])
SYSTEM = {"message": prologue(4) + A(0x8C) + [0x1A4, 0x1B], "bg": prologue(3) + A(0x88) + [0x240, 0x1B],
          "stand": STAND, "ClearAll": prologue(1) + [0x00, 0, 0x2C8, 0x00, 1, 0x2C8, 0x1B]}


def call(name, *args):
    return [w for a in args for w in ([("s", a)] if isinstance(a, str) else [0x00, a])] + [("s", name), 0x1C]


def test_stand_rule_from_bytecode():
    from galtl.engines.bgi import bgi_auto
    info = bgi_bcs.parse(asm(SYSTEM))
    assert set(bgi_auto.functions(info)) == set(SYSTEM)
    assert bgi_auto.stand_rule(info, "stand", {0: 0, 1: 1, 2: 2, 3: 3}) == {
        "cmd": "stand", "args": 4, "key": 0, "name": "{0}{1}_{2}", "exit_if_empty": 1, "clear_if_empty": 0,
        "map": {"2": {"遠": "1", "近": "2"}}, "default": {"2": "0", "3": "0"}, "keep": [2, 3],
        "x": {"arg": 3, "offsets": {"left": -100, "right": 100}}}
    assert bgi_auto.stand_rule(info, "message", {}) is None


def test_auto_preview(tmp_path):
    def raw(w, h):
        return struct.pack("<HHI", w, h, 24) + bytes(8)
    scene = [w for t in (call("bg", "bg01", "fade", 0), call("stand", "AA", "1", "近", "left", 10),
                         call("message", "v001", "", "こんにちは。", 1),
                         call("stand", "AA", "2", "", "", 10), call("message", "", "", "静かな夜。", 1),
                         call("bg", "bg02", "", 0), call("ClearAll", 0), call("message", "", "", "朝。", 1),
                         call("bg", "bg03", "fade", 0)) for w in t]
    game, work = tmp_path / "game", tmp_path / "work"
    game.mkdir(), work.mkdir()
    (game / "data01.arc").write_bytes(bgi_arc.write([
        ("sys", dsc_compress(asm(SYSTEM))), ("s1", asm({"main": scene}, includes=["sys"]))]))
    (game / "data02.arc").write_bytes(bgi_arc.write(
        [(f"bg0{i}", raw(64, 48)) for i in (1, 2, 3)] + [("fade", raw(64, 48)), ("AA1_2", raw(20, 40)),
                                                         ("AA2_2", raw(20, 40))]
        + [("v001", struct.pack("<I", 0x40) + b"bw  " + bytes(0x38) + b"OggS")]))
    eng = BgiEngine()
    eng.unpack(game, work)
    pv = eng._info(work)["preview"]
    assert pv["voice"] == [["message", 3]] and pv["bg"] == [["bg", 2]] and pv["screen"] == [64, 48]
    assert pv["sprite_clear"] == ["ClearAll"] and pv["stand"]["name"] == "{0}{1}_{2}"
    by = {e.source: e.meta for e in eng.extract(work)}
    hello, night, morning = by["こんにちは。"], by["静かな夜。"], by["朝。"]
    assert hello["voice"] == "v001" and hello["bg"] == "bg01" and hello["screen"] == [64, 48]
    assert hello["sprites"] == [{"name": "AA1_2", "x": 22 - 100, "y": 8}]
    assert night["sprites"] == [{"name": "AA2_2", "x": 22 - 100, "y": 8}] and "voice" not in night  # 遠近、位置沿用
    assert morning["bg"] == "bg02" and "sprites" not in morning
    assert BgiEngine({"preview": {"voice": []}}).extract(work)[0].meta.get("voice") is None  # options 逐鍵覆蓋


def _overlay(game, out, dst):
    """模擬 GUI「輸出完整遊戲資料夾」：複製原遊戲，再用 out_dir 的成品覆蓋。"""
    import shutil
    shutil.copytree(game, dst)
    shutil.copytree(out, dst, dirs_exist_ok=True, ignore=lambda d, names: BgiEngine.out_extras)
    return dst


def test_reextract_translated_game(tmp_path):
    game, work, out = _game(tmp_path, dsc=True)
    eng = BgiEngine()
    eng.unpack(game, work)
    entries = eng.extract(work)
    for e in entries:
        e.target = "这是译文" if e.meta["role"] == "dialogue" else "名"  # 含借字
    eng.inject(work, entries)
    eng.repack(work, out)
    assert json.loads((out / "galtl_charmap.json").read_text(encoding="utf-8")) == \
        json.loads((work / "charmap.json").read_text(encoding="utf-8"))
    work2 = tmp_path / "work2"
    work2.mkdir()
    eng2 = BgiEngine({"allow_patched": True})
    eng2.unpack(_overlay(game, out, tmp_path / "game2"), work2)
    again = eng2.extract(work2)
    assert [e.id for e in again] == [e.id for e in entries]
    assert [e.meta["role"] for e in again] == [e.meta["role"] for e in entries]
    cmap = str.maketrans(json.loads((out / "galtl_charmap.json").read_text(encoding="utf-8")))
    assert [e.source for e in again] == [e.target.translate(cmap) for e in entries]

    # 組長從漢化版資料夾收回譯文：借字表不隨遊戲交付（out_extras），由組員另外提供
    from galtl.collab import from_game
    from galtl.project import Project
    assert not (tmp_path / "game2" / "galtl_charmap.json").exists()
    main = Project(tmp_path / "proj", "bgi", entries=eng.extract(work))
    src = from_game(main, tmp_path / "game2", "組員",
                    charmap=json.loads((out / "galtl_charmap.json").read_text(encoding="utf-8")))
    assert src.unaligned == [] and {r.target for r in src.records.values()} == {"这是译文", "名"}


def test_merge_legacy_ids():
    from galtl.project import merge
    old = [Entry("s1#1a", "こんにちは。", target="你好", status="reviewed")]
    new = [Entry("s1#0", "こんにちは。", meta={"offset": 0x1A, "legacy_id": "s1#1a"})]
    got = merge(old, new)
    assert got[0].id == "s1#0" and got[0].target == "你好" and got[0].status == "reviewed"


# ---------------------------------------------------------------- 檢視修正（損壞封包、備份、純 ASCII 譯文、漢化版辨識）
def test_unpack_rejects_path_names(tmp_path):
    game, work = tmp_path / "game", tmp_path / "proj" / "work"
    game.mkdir(), work.mkdir(parents=True)
    (game / "a.arc").write_bytes(bgi_arc.write([("../../evil", make_bcs()), ("ok", make_bcs())]))
    eng = BgiEngine()
    eng.unpack(game, work)
    assert not (tmp_path / "evil").exists() and not (tmp_path / "proj" / "evil").exists()
    assert eng._info(work)["source"] == {"ok": "a.arc"}


def test_dsc_rejects_corrupt_tables():
    ks = bgi_res.key_stream(0)
    deep = bytes(((40 if s == 65 else 0) + next(ks)) & 0xFF for s in range(512))  # 單一符號深度 40
    with pytest.raises(bgi_res.ResError):
        bgi_res.dsc_decompress(bgi_res.DSC_MAGIC + struct.pack("<IIII", 0, 10, 10, 0) + deep + bytes(16))
    good = bgi_res.dsc_compress(b"ab" * 500)
    lying = good[:0x14] + struct.pack("<I", 10) + good[0x18:]  # 標頭說 10 位元組，實際 1000
    with pytest.raises(bgi_res.ResError):
        bgi_res.dsc_decompress(lying)


def test_cbg_rejects_huge_size():
    head = bgi_res.CBG_MAGIC + struct.pack("<HHI", 65535, 65535, 32) + bytes(0x30)
    with pytest.raises(bgi_res.ResError):
        bgi_res.cbg_decode(head)


def test_auto_preview_failure_does_not_block_unpack(tmp_path, monkeypatch):
    game, work, _ = _game(tmp_path)
    log = []

    def boom(self, work_dir):
        raise ValueError("壞掉的系統腳本")
    monkeypatch.setattr(BgiEngine, "_auto_preview", boom)
    eng = BgiEngine(progress=lambda s, f: log.append(s))
    eng.unpack(game, work)
    assert eng._info(work)["preview"] == {} and eng.extract(work)
    assert any("自動推預覽設定失敗" in s for s in log)


def test_root_arc_wins_over_backup_copy(tmp_path):
    game, work = tmp_path / "game", tmp_path / "work"
    (game / "原檔").mkdir(parents=True), work.mkdir()
    arc = bgi_arc.write([("main", make_bcs())])
    (game / "data.arc").write_bytes(arc)
    (game / "原檔" / "data.arc").write_bytes(arc)
    eng = BgiEngine()
    eng.unpack(game, work)
    assert eng._info(work)["source"] == {"main": "data.arc"}


def _called_game(tmp_path):
    scene = [w for t in (call("message", "", "", "こんにちは。", 1), call("message", "", "【太郎】", "「元気？」", 1),
                         call("message", "", "", "静かな夜。", 1)) for w in t]
    game, work, out = (tmp_path / n for n in ("game", "work", "out"))
    for d in (game, work, out):
        d.mkdir()
    (game / "data01.arc").write_bytes(bgi_arc.write([("s1", dsc_compress(asm({"main": scene})))]))
    return game, work, out


def test_ascii_translation_survives_reextract(tmp_path):
    game, work, out = _called_game(tmp_path)
    eng = BgiEngine()
    eng.unpack(game, work)
    entries = eng.extract(work)
    assert [(e.source, e.meta["role"], e.speaker) for e in entries] == [
        ("こんにちは。", "dialogue", ""), ("【太郎】", "name", ""), ("「元気？」", "dialogue", "【太郎】"),
        ("静かな夜。", "dialogue", "")]
    entries[0].target, entries[1].target, entries[2].target = "...", "Taro", "OK!"  # 純 ASCII 譯文
    eng.inject(work, entries)
    eng.repack(work, out)
    work2 = tmp_path / "work2"
    work2.mkdir()
    eng2 = BgiEngine({"allow_patched": True})
    eng2.unpack(_overlay(game, out, tmp_path / "game2"), work2)
    again = eng2.extract(work2)
    assert [(e.id, e.meta["role"]) for e in again] == [(e.id, e.meta["role"]) for e in entries]
    assert [e.source for e in again][:3] == ["...", "Taro", "OK!"] and again[2].speaker == "Taro"


def test_patched_game_is_rejected(tmp_path):
    game, work, out = _called_game(tmp_path)
    eng = BgiEngine()
    eng.unpack(game, work)
    entries = eng.extract(work)
    entries[0].target = "你好"
    eng.inject(work, entries)
    eng.repack(work, out)
    patched = _overlay(game, out, tmp_path / "game2")
    assert (patched / "galtl_patched.json").is_file()
    with pytest.raises(bgi_arc.ArcError, match="漢化後"):
        BgiEngine().unpack(patched, tmp_path / "w2")
    BgiEngine({"allow_patched": True}).unpack(patched, tmp_path / "w3")
    (patched / "data01.arc").write_bytes((game / "data01.arc").read_bytes())  # 還原原檔、標記還留著
    BgiEngine().unpack(patched, tmp_path / "w4")
