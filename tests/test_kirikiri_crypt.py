"""KiriKiri 加密封包與加密文字：全部自製假資料（不含任何真實遊戲內容）。"""
import struct
import zlib

import pytest

from galtl.engines.kirikiri import KiriKiriEngine, ks, xp3

FILTERS = [{'shift': 3, 'add': 0, 'inv': False}, {'shift': 0, 'add': 1, 'inv': True}, {'const': 0}, {'const': 0x5a}]


@pytest.mark.parametrize('filt', FILTERS)
def test_filter_detect_and_roundtrip(tmp_path, filt):
    files = {'a.ks': ks.encode('*s|題\r\nこんにちは[p]\r\n', 'krkr-mode1'), 'b.png': b'\x89PNG' + bytes(range(200)),
             'c.ogg': b'OggS' * 50}
    items = [(xp3.new_entry(n), d) for n, d in files.items()]
    p = tmp_path / 'x.xp3'
    xp3.write(str(p), items, filt=filt)
    with xp3.Archive(str(p)) as a:
        assert all(e.encrypted for e in a.entries)
        with pytest.raises(xp3.Xp3Error):
            a.read(a.entries[0])
        f = a.detect_filter()
        assert {e.name: a.read(e, filt=f) for e in a.entries} == files
    xp3.repack(str(p), str(tmp_path / 'y.xp3'))
    assert (tmp_path / 'y.xp3').read_bytes() == p.read_bytes()


def test_repack_keeps_gaps_overlaps_and_shared_segments(tmp_path):
    """原包數據區有防解包警示圖、共用段、重疊段且順序與索引不同：原樣重封仍逐位元組一致。"""
    warn = b'\x89PNG fake warning image'
    blob = b'ABCDEFGHIJ' * 20
    body = bytearray(xp3.MAGIC + struct.pack('<QI', 0x17, 1) + bytes([0x80]) + struct.pack('<QQ', 0, 0))
    base = len(body) + len(warn)
    body += warn + blob
    entries = [('late.txt', base + 100, 100), ('early.txt', base, 150), ('same.txt', base, 150)]
    index = b''
    for name, ofs, n in entries:
        data = bytes(body[ofs:ofs + n])
        nm = name.encode('utf-16-le')
        info = struct.pack('<IQQH', 0, n, n, len(nm) // 2) + nm
        index += xp3._chunk(b'File', xp3._chunk(b'info', info) + xp3._chunk(b'segm', struct.pack('<IQQQ', 0, ofs, n, n))
                            + xp3._chunk(b'adlr', struct.pack('<I', zlib.adler32(data))))
    idx_ofs = len(body)
    z = zlib.compress(index)
    body += b'\x01' + struct.pack('<QQ', len(z), len(index)) + z
    body[0x20:0x28] = struct.pack('<Q', idx_ofs)
    src = tmp_path / 's.xp3'
    src.write_bytes(bytes(body))
    xp3.repack(str(src), str(tmp_path / 'o.xp3'))
    assert (tmp_path / 'o.xp3').read_bytes() == bytes(body)
    xp3.repack(str(src), str(tmp_path / 'r.xp3'), {'same.txt': b'new'})
    with xp3.Archive(str(tmp_path / 'r.xp3')) as a:
        got = {e.name: a.read(e) for e in a.entries}
    assert got == {'late.txt': blob[100:200], 'early.txt': blob[:150], 'same.txt': b'new'}


@pytest.mark.parametrize('mode', [0, 1])
def test_krkr_text_modes(mode):
    text = '*a|タイトル\r\n[名前 id=【A】]本文です。[p]\r\n'
    raw = ks.encode(text, f'krkr-mode{mode}')
    assert raw[:5] == b'\xfe\xfe' + bytes((mode,)) + b'\xff\xfe'
    assert raw[5:] != text.encode('utf-16-le')
    assert ks.decode(raw) == (text, f'krkr-mode{mode}')
    out = ks.apply(raw, {1: ('本文です。', '正文。')})
    assert ks.decode(out) == (text.replace('本文です。', '正文。'), 'utf-16-le-bom')


def test_speaker_tag_attrs_and_sprite_tables():
    tjs = 'global.tf.StandA = %[\n  "笑顔" => %["layer"=>"1", "storage"=>"a01.png"],\n  "怒り" => %["storage"=>"a02.png"]\n];'
    r = ks.rules({'voice': {'名前': 'file'}, 'sprite': {'あ': 'file'}, 'sprite_tables': {'あ': 'StandA'},
                  'sprite_clear': ['立ち絵消去']}, [tjs])
    text = '[あ file=笑顔]\n[名前 id=【A】 file=v001]「はい」\n[あ file=怒り]\nうん\n[立ち絵消去]\nおわり\n'
    got = [(u.text, u.speaker, u.meta) for u in ks.units(text, r)]
    assert got == [('「はい」', 'A', {'voice': 'v001', 'sprites': ['a01.png']}),
                   ('うん', 'A', {'sprites': ['a02.png']}),
                   ('おわり', 'A', {})]


def test_engine_encrypted_game_patch(tmp_path):
    """加密封包的遊戲：自動偵測濾鏡 → 抽取 → 回寫 → patch.xp3 以同一濾鏡加密。"""
    game, work, out = tmp_path / 'g', tmp_path / 'w', tmp_path / 'o'
    game.mkdir()
    work.mkdir()
    filt = FILTERS[1]
    script = ks.encode('[名前 id=【A】]こんにちは[p]\r\n', 'krkr-mode1')
    xp3.write(str(game / 'data.xp3'), [(xp3.new_entry('scenario/a.ks'), script)], filt=filt)
    eng = KiriKiriEngine()
    eng.unpack(game, work)
    assert eng.verify(work) == []
    es = eng.extract(work)
    assert [(e.source, e.speaker) for e in es] == [('こんにちは', 'A')]
    es[0].target = '你好'
    eng.inject(work, es)
    eng.repack(work, out)
    with xp3.Archive(str(out / 'patch.xp3')) as a:
        assert a.entries[0].encrypted and a.detect_filter() == filt
        assert ks.decode(a.read(a.entries[0], filt=filt))[0] == '[名前 id=【A】]你好[p]\r\n'
