"""KiriKiri：XP3 讀寫、.ks 抽取/回寫、完整引擎往返。全部用合成資料（尚無真實遊戲檔）。"""
import struct
import zlib
from pathlib import Path

import pytest

from galtl import engine
from galtl.engines.kirikiri import KiriKiriEngine, ks, xp3
from galtl.project import Project

KS = ('*first|はじまり\r\n'
      '; コメント\r\n'
      '@bg storage=room\r\n'
      '[cm]おはよう、[r]世界。[l][r]\r\n'
      '[iscript]\r\nvar a = "ここは訳さない";\r\n[endscript]\r\n'
      '[[括弧]から始まる行[p]\r\n'
      '*no_title\r\n'
      '最後の行\r\n')


def make_game(d: Path, ks_bytes=None, v2=True):
    d.mkdir()
    files = {'scenario/first.ks': ks_bytes or KS.encode('cp932'),
             'image/bg.png': bytes(range(256)) * 40,
             'system/空.txt': b''}
    items = [(xp3.new_entry(n), b) for n, b in files.items()]
    xp3.write(str(d / 'data.xp3'), items, v2=v2)
    return files


@pytest.mark.parametrize('v2', [True, False])
def test_xp3_read_and_byte_identical_repack(tmp_path, v2):
    files = make_game(tmp_path / 'g', v2=v2)
    src = tmp_path / 'g' / 'data.xp3'
    with xp3.Archive(str(src)) as a:
        assert a.v2 == v2
        assert {e.name: a.read(e) for e in a.entries} == files
    out = tmp_path / 'same.xp3'
    xp3.repack(str(src), str(out))
    assert out.read_bytes() == src.read_bytes()
    # 解包到目錄再整包新封，內容一致
    xp3.unpack(str(src), str(tmp_path / 'x'))
    xp3.pack_dir(str(tmp_path / 'x'), str(tmp_path / 'p.xp3'))
    with xp3.Archive(str(tmp_path / 'p.xp3')) as a:
        assert {e.name: a.read(e) for e in a.entries} == files


def test_xp3_preserves_unknown_chunks_and_multisegment(tmp_path):
    """手工拼一個含兩段（一段原樣、一段 zlib）、time chunk 與未知頂層 chunk 的 v1 封包。"""
    data = b'hello ' * 50 + b'world'
    a, b = data[:100], data[100:]
    zb = zlib.compress(b)
    body = xp3.MAGIC + struct.pack('<Q', 0)
    seg_ofs = len(body)
    body += a + zb
    name = 'x.ks'.encode('utf-16-le')
    info = struct.pack('<IQQH', 0, len(data), len(a) + len(zb), 4) + name
    segm = struct.pack('<IQQQ', 0, seg_ofs, len(a), len(a)) + struct.pack('<IQQQ', 1, seg_ofs + len(a), len(b), len(zb))
    file_ = xp3._chunk(b'File', xp3._chunk(b'time', b'\1' * 8) + xp3._chunk(b'info', info)
                       + xp3._chunk(b'segm', segm) + xp3._chunk(b'adlr', struct.pack('<I', zlib.adler32(data))))
    index = file_ + xp3._chunk(b'Hnfn', b'opaque')
    idx_ofs = len(body)
    body += b'\0' + struct.pack('<Q', len(index)) + index
    body = body[:11] + struct.pack('<Q', idx_ofs) + body[19:]
    src = tmp_path / 'm.xp3'
    src.write_bytes(body)
    with xp3.Archive(str(src)) as arc:
        assert [e.name for e in arc.entries] == ['x.ks']
        assert arc.read(arc.entries[0]) == data
        assert arc.extra == [(b'Hnfn', b'opaque')]
    xp3.repack(str(src), str(tmp_path / 'o.xp3'))
    assert (tmp_path / 'o.xp3').read_bytes() == body
    # 替換後內容正確、未知 chunk 還在
    xp3.repack(str(src), str(tmp_path / 'r.xp3'), {'x.ks': b'new'})
    with xp3.Archive(str(tmp_path / 'r.xp3')) as arc:
        assert arc.read(arc.entries[0]) == b'new' and arc.extra == [(b'Hnfn', b'opaque')]


def test_xp3_rejects_bad_input(tmp_path):
    p = tmp_path / 'bad.xp3'
    p.write_bytes(b'not xp3')
    with pytest.raises(xp3.Xp3Error):
        xp3.Archive(str(p))
    make_game(tmp_path / 'g')
    raw = bytearray((tmp_path / 'g' / 'data.xp3').read_bytes())
    raw[60] ^= 0xFF                      # 改壞資料段
    p.write_bytes(raw)
    with xp3.Archive(str(p)) as a, pytest.raises((xp3.Xp3Error, zlib.error)):
        for e in a.entries:
            a.read(e)
    with pytest.raises(xp3.Xp3Error):
        xp3._safe_join('/w', '../evil')


def test_ks_units():
    us = ks.units(KS)
    assert [(u.kind, u.text) for u in us] == [
        ('label', 'はじまり'), ('text', 'おはよう、[r]世界。'),
        ('text', '[[括弧]から始まる行'), ('text', '最後の行')]


@pytest.mark.parametrize('enc', ['cp932', 'utf-8', 'utf-8-bom', 'utf-16-le-bom'])
def test_ks_apply(enc):
    raw = ks.encode(KS, enc)
    assert ks.decode(raw) == (KS, enc)
    assert ks.apply(raw, {}) == raw
    out = ks.apply(raw, {3: ('おはよう、[r]世界。', '早安，[r]世界。'), 0: ('はじまり', '開始'),
                         9: ('最後の行', '第一行\n第二行')})
    assert out[:2] == b'\xff\xfe'
    text = out[2:].decode('utf-16-le')
    assert text == KS.replace('はじまり', '開始').replace('おはよう、[r]世界。', '早安，[r]世界。') \
        .replace('最後の行', '第一行[r]第二行')
    with pytest.raises(ValueError):
        ks.apply(raw, {3: ('違う原文', 'x')})


def test_ks_apply_rejects_tag_mismatch_without_leaking_text():
    raw = ks.encode('甲[l]乙[p]\r\n', 'utf-16-le-bom')
    assert b'A' in ks.apply(raw, {0: ('甲[l]乙', 'A[l]B\nC')})           # [r] 可自由增減
    assert '[[' in ks.decode(ks.apply(raw, {0: ('甲[l]乙', 'A[[x][l]B')}))[0]   # 字面 [ 寫成 [[
    for bad in ('A[x]B', 'AB', 'A[l]B[l]C'):
        with pytest.raises(ValueError) as err:
            ks.apply(raw, {0: ('甲[l]乙', bad)})
        assert '#0' in str(err.value) and bad not in str(err.value) and '甲' not in str(err.value)


def test_ks_mode2_compressed():
    text = '[p]こんにちは\r\n'
    raw = ks.encode(text, 'krkr-mode2')
    assert raw[:5] == b'\xfe\xfe\x02\xff\xfe' and ks.decode(raw) == (text, 'krkr-mode2')


def test_bad_inputs_do_not_hang(tmp_path):
    from galtl.engines.kirikiri import tlg
    with pytest.raises(tlg.TlgError):
        tlg._golomb(b'\x00', 10)                       # 截斷的 Golomb 資料
    bad = tmp_path / 'loop.xp3'                         # 索引續段偏移指回自己
    bad.write_bytes(xp3.MAGIC + struct.pack('<Q', 19) + bytes([0x80]) + struct.pack('<QQ', 0, 19))
    with pytest.raises(xp3.Xp3Error):
        xp3.Archive(str(bad))


def test_engine_roundtrip(tmp_path):
    game, work, out, proj = tmp_path / 'game', tmp_path / 'work', tmp_path / 'out', tmp_path / 'proj'
    make_game(game)
    work.mkdir()
    before = (game / 'data.xp3').read_bytes()

    (score, cls), *_ = [h for h in engine.detect(game) if h[1] is KiriKiriEngine]
    assert score > 0.5
    eng = cls()
    eng.unpack(game, work)
    assert eng.verify(work) == []
    entries = eng.extract(work)
    assert [e.id for e in entries] == [f'scenario/first.ks#{i}' for i in range(4)]
    assert eng.legacy_ids(work) == {'scenario/first.ks#1': 'scenario/first.ks#0', 'scenario/first.ks#4': 'scenario/first.ks#1',
                                    'scenario/first.ks#8': 'scenario/first.ks#2', 'scenario/first.ks#10': 'scenario/first.ks#3'}
    assert [e.id for e in eng.extract(work)] == [e.id for e in entries]   # id 穩定

    p = Project(proj, cls.name, str(game), entries=entries)
    p.entries[1].target, p.entries[1].status = '早安，[r]世界。', 'translated'
    p.save()
    p = Project.load(proj)
    eng.inject(work, p.entries)
    eng.inject(work, p.entries)          # 可重複執行
    eng.repack(work, out)

    with xp3.Archive(str(out / 'patch.xp3')) as a:
        assert [e.name for e in a.entries] == ['first.ks', 'galtl_patch']
        text, enc = ks.decode(a.read(a.entries[0]))
    assert enc == 'utf-16-le-bom' and '[cm]早安，[r]世界。[l][r]\r\n' in text
    assert (game / 'data.xp3').read_bytes() == before                    # 遊戲目錄不動

    # 遊戲資料夾已放入自家補丁：重打包沿用 patch.xp3 覆蓋；重新解包略過它，原文不被譯文取代
    (game / 'patch.xp3').write_bytes((out / 'patch.xp3').read_bytes())
    eng.repack(work, out)
    assert sorted(p.name for p in out.iterdir()) == ['patch.xp3']
    work2 = tmp_path / 'work2'
    work2.mkdir()
    eng.unpack(game, work2)
    assert [e.source for e in eng.extract(work2)] == [e.source for e in entries]
    # 遊戲原本就有（別人的）patch.xp3 → 解包時納入，成品改用 patch2.xp3
    xp3.write(str(game / 'patch.xp3'), [(xp3.new_entry('other.txt'), b'x')])
    eng.unpack(game, work2)
    eng.inject(work2, p.entries)
    eng.repack(work2, out)
    assert (out / 'patch2.xp3').exists()


def test_engine_verify_catches_mismatch(tmp_path):
    game, work = tmp_path / 'game', tmp_path / 'work'
    make_game(game)
    work.mkdir()
    eng = KiriKiriEngine()
    eng.unpack(game, work)
    (game / 'data.xp3').write_bytes((game / 'data.xp3').read_bytes() + b'junk')
    assert eng.verify(work)


def test_ids_stable_after_inject(tmp_path):
    """回寫後把成品（原遊戲＋patch.xp3）重新 unpack+extract：條目數、順序、id 與原版相同。"""
    import shutil
    game, work, out = tmp_path / 'game', tmp_path / 'work', tmp_path / 'out'
    make_game(game)
    work.mkdir()
    eng = KiriKiriEngine()
    eng.unpack(game, work)
    entries = eng.extract(work)
    for e in entries:
        e.target = '譯' + e.source + '\n第二行'      # 含換行
    eng.inject(work, entries)
    eng.repack(work, out)
    product = tmp_path / 'product'                   # GUI 的「完整遊戲資料夾」：複製原遊戲再覆蓋成品
    shutil.copytree(game, product)
    shutil.copytree(out, product, dirs_exist_ok=True)
    assert (out / 'patch.xp3').exists()
    work2 = tmp_path / 'work2'
    work2.mkdir()
    KiriKiriEngine({'allow_patched': True}).unpack(product, work2)   # collab.from_game 收回譯文時自家補丁照解
    again = eng.extract(work2)
    assert [e.id for e in again] == [e.id for e in entries]
    assert [e.source for e in again] == [e.target.replace('\n', '[r]') for e in entries]


def test_later_archive_overrides_by_basename(tmp_path):
    """後面封包（或同包後面條目）的同檔名 .ks/.tjs 覆蓋前面的。"""
    game, work = tmp_path / 'g', tmp_path / 'w'
    game.mkdir()
    work.mkdir()
    u16 = lambda t: ks.encode(t, 'utf-16-le-bom')
    xp3.write(str(game / 'data.xp3'), [
        (xp3.new_entry('scenario/a.ks'), u16('舊[p]\r\n')),
        (xp3.new_entry('system/Config.tjs'), u16('userFace = "old";\r\n')),
        (xp3.new_entry('other/b.ks'), u16('乙[p]\r\n')), (xp3.new_entry('more/b.ks'), u16('丙[p]\r\n'))])
    xp3.write(str(game / 'patch.xp3'), [
        (xp3.new_entry('a.ks'), u16('新[p]\r\n')), (xp3.new_entry('Config.tjs'), u16('fixed;\r\nuserFace = "x";\r\n'))])
    eng = KiriKiriEngine({'font_name': 'F'})
    eng.unpack(game, work)
    es = eng.extract(work)
    assert [(e.id, e.source) for e in es if e.id.startswith('scenario')] == [('scenario/a.ks#0', '新')]
    assert ks.decode(eng._font_files(work, {})['Config.tjs'])[0] == 'fixed;\r\nuserFace = "F";\r\n'
    eng.repack(work, tmp_path / 'o')
    assert (tmp_path / 'o' / 'patch2.xp3').exists()
    assert [e.id for e in es if e.id.endswith('b.ks#0')] == ['other/b.ks#0']   # 同檔名只留一份（後者內容）
    assert [e.source for e in es if e.id == 'other/b.ks#0'] == ['丙']


def test_unknown_filter_is_an_error(tmp_path):
    game, work = tmp_path / 'g', tmp_path / 'w'
    game.mkdir()
    work.mkdir()
    xp3.write(str(game / 'data.xp3'), [(xp3.new_entry('a.ks'), ks.encode('甲[p]\r\n', 'utf-16-le-bom'))],
              filt={'shift': 3, 'add': 0, 'inv': False})
    with pytest.raises(ValueError, match='tpm'):
        _unpack_without_candidates(game, work)


def _unpack_without_candidates(game, work):
    saved = xp3.FILTER_CANDIDATES[:]
    xp3.FILTER_CANDIDATES[:] = []          # 模擬公式不在已知清單內
    try:
        KiriKiriEngine().unpack(game, work)
    finally:
        xp3.FILTER_CANDIDATES[:] = saved


def test_base_rejects_escape():
    from galtl.engines.kirikiri.engine import _base
    assert _base('a/b\\c.png') == 'c.png'
    for bad in ('a\\..', 'a/', '..'):
        with pytest.raises(ValueError):
            _base(bad)
