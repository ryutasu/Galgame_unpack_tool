"""KiriKiri 預覽：KAG 狀態追蹤、說話人、TLG5/6 解碼、resource()、進度回報。全部合成資料。

TLG 測試用下面的最小編碼器產生檔案，編碼器照解碼器的規格反推（含 16 種色彩濾波的反矩陣），
所以能驗證位元流、區塊鋸齒順序、奇數區塊上下翻轉、MED/AVG 預測與色彩濾波彼此一致；
是否與吉里吉里官方編碼器的產物一致，要等真實遊戲檔驗證。"""
import random
import struct
import zlib

import pytest

from galtl.engines.kirikiri import KiriKiriEngine, ks, tlg, xp3


# ---------- KAG ----------

SCRIPT = '''*s1|プロローグ
@bg storage=room01
[fg storage=ayu_a pos=c]
[playse storage=se01]
[cm][名前 id=【あゆ】]おはよう。[p]
地の文。
@position layer=message0 frame=win01 left=10 top=400 width=780 height=180
[ns]健[nse]やあ。[l][r]
続き。[p]
【あゆ】
[voice storage=ayu_002]うん！[p]
[image storage=bg02 layer=base page=back][fg storage=ken_a pos=l][fg storage=ayu_b pos=c]
並ぶ。
[clfg pos=c]
一人。
[clfg]
[macro name=x][fg storage=%a][endmacro]
誰もいない。
'''


def test_kag_state_and_speaker():
    us = ks.units(SCRIPT)
    got = [(u.text, u.speaker, u.meta) for u in us]
    win = {'image': 'win01', 'rect': [10, 400, 780, 180]}
    assert got == [
        ('プロローグ', '', {}),
        ('おはよう。', 'あゆ', {'voice': 'se01', 'bg': 'room01', 'sprites': ['ayu_a']}),
        ('地の文。', '', {'bg': 'room01', 'sprites': ['ayu_a']}),
        ('やあ。', '健', {'bg': 'room01', 'sprites': ['ayu_a'], 'textbox': win}),
        ('続き。', '健', {'bg': 'room01', 'sprites': ['ayu_a'], 'textbox': win}),
        ('うん！', 'あゆ', {'voice': 'ayu_002', 'bg': 'room01', 'sprites': ['ayu_a'], 'textbox': win}),
        ('並ぶ。', '', {'bg': 'bg02', 'sprites': ['ken_a', 'ayu_b'], 'textbox': win}),
        ('一人。', '', {'bg': 'bg02', 'sprites': ['ken_a'], 'textbox': win}),
        ('誰もいない。', '', {'bg': 'bg02', 'textbox': win}),
    ]


def test_kag_rules_override_and_apply():
    text = '[say who=ミナ]こんにちは\n'
    r = {'speaker': [r'^\[say who=(?P<name>[^\]]+)\]'], 'voice': {'v': 'file'}}
    assert [(u.text, u.speaker) for u in ks.units(text, r)] == [('こんにちは', 'ミナ')]
    out = ks.apply(text.encode('utf-8'), {0: ('こんにちは', '你好')}, r)
    assert out[2:].decode('utf-16-le') == '[say who=ミナ]你好\n'
    # 只設說話人的行不是條目
    assert [u.text for u in ks.units('【あゆ】\nはい\n')] == ['はい']


# ---------- TLG 測試用編碼器 ----------

class Bits:
    def __init__(self):
        self.b = []

    def put(self, v, n):
        self.b += [(v >> i) & 1 for i in range(n)]

    def gamma(self, count):
        bc = count.bit_length() - 1
        self.put(0, bc)
        self.put(1, 1)
        self.put(count, bc)

    def bytes(self):
        bits = self.b + [0] * (-len(self.b) % 8)
        return len(self.b), bytes(sum(bits[i + j] << j for j in range(8)) for i in range(0, len(bits), 8))


def golomb_encode(vals):
    w = Bits()
    runs, cur = [], None
    for v in vals:
        nz = v != 0
        if nz != cur:
            runs.append([nz, []])
            cur = nz
        runs[-1][1].append(v)
    w.put(1 if runs[0][0] else 0, 1)
    n, a = 3, 0
    for nz, rv in runs:
        w.gamma(len(rv))
        if not nz:
            continue
        for v in rv:
            e = v - 256 if v >= 128 else v
            vv = (e - 1) * 2 + 1 if e > 0 else (-e - 1) * 2
            k = tlg.GOLOMB[a][n]
            q, pos = vv >> k, len(w.b) % 8
            if q >= 32 - pos:              # 解碼端看到 32 位元窗全 0 → 逸出：補 0 到第 4 位元組尾，第 5 位元組放 q
                w.put(0, 32 - pos)
                w.put(q, 8)
            else:
                w.put(0, q)
                w.put(1, 1)
            w.put(vv, k)
            a += vv >> 1
            n -= 1
            if n < 0:
                a >>= 1
                n = 3
    return w.bytes()


def lzss_literal(data):
    out = bytearray()
    for i in range(0, len(data), 8):
        out.append(0)
        out += data[i:i + 8]
    return bytes(out)


def chroma_inverse(ft):
    """色彩濾波是 Z/256 上的 3x3 線性映射，用伴隨矩陣求反。"""
    f = tlg._CHROMA[ft >> 1]
    cols = [f(*e) for e in ((1, 0, 0), (0, 1, 0), (0, 0, 1))]
    m = [[cols[c][r] for c in range(3)] for r in range(3)]
    det = (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
           + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])) % 256
    assert det % 2, f'濾波 {ft} 不可逆'
    inv_det = pow(det, -1, 256)
    adj = [[(m[(c + 1) % 3][(r + 1) % 3] * m[(c + 2) % 3][(r + 2) % 3]
             - m[(c + 1) % 3][(r + 2) % 3] * m[(c + 2) % 3][(r + 1) % 3]) * inv_det % 256
            for c in range(3)] for r in range(3)]
    return lambda b, g, r: tuple(sum(adj[i][j] * x for j, x in enumerate((b, g, r))) % 256 for i in range(3))


def encode_tlg6(w, h, px, colors, ftypes):
    """px: BGRA 打包的 uint32 列表。"""
    xb, yb = (w - 1) // 8 + 1, (h - 1) // 8 + 1
    zc = 0xff000000 if colors == 3 else 0
    invs = {ft: chroma_inverse(ft) for ft in set(ftypes)}
    body = bytearray(tlg.TLG6 + bytes((colors, 0, 0, 0)) + struct.pack('<III', w, h, 0))
    fl = lzss_literal(bytes(ftypes))
    body += struct.pack('<I', len(fl)) + fl
    prev = [zc] * w
    for y in range(0, h, 8):
        rows = min(8, h - y)
        buf = [0] * (rows * w)
        for yy in range(y, y + rows):
            j, fwd = yy - y, not (yy & 1)
            p = up = zc
            for bi in range(xb):
                x0, ww = bi * 8, min(8, w - bi * 8)
                base = bi * 8 * rows + ww * ((rows - 1 - j) if bi & 1 else j)
                ft = ftypes[(y // 8) * xb + bi]
                pred_fn = tlg._avg if ft & 1 else tlg._med
                for x in range(ww):
                    u = prev[x0 + x]
                    pix = px[yy * w + x0 + x]
                    pred = pred_fn(p, u, up, 0)
                    res = [((pix >> s) - (pred >> s)) & 255 for s in (0, 8, 16, 24)]
                    b, g, r = invs[ft](*res[:3]) if ft > 1 else res[:3]
                    buf[base + (x if fwd else ww - 1 - x)] = b | g << 8 | r << 16 | res[3] << 24
                    p, up = pix, u
            prev = px[yy * w:(yy + 1) * w]
        for c in range(colors):
            nbits, data = golomb_encode([(v >> (8 * c)) & 255 for v in buf])
            body += struct.pack('<I', nbits) + data
    return bytes(body)


def encode_tlg5(w, h, px, colors, bh=4):
    body = bytearray(tlg.TLG5 + bytes((colors,)) + struct.pack('<III', w, h, bh))
    body += b'\0' * (((h - 1) // bh + 1) * 4)
    ch = lambda v, c: (v >> (8 * c)) & 255
    for y0 in range(0, h, bh):
        bufs = [bytearray() for _ in range(colors)]
        for y in range(y0, min(y0 + bh, h)):
            d = [[(ch(px[y * w + x], c) - (ch(px[(y - 1) * w + x], c) if y else 0)) & 255 for x in range(w)]
                 for c in range(4)]
            for x in range(w):
                delta = [(d[c][x] - (d[c][x - 1] if x else 0)) & 255 for c in range(4)]
                g = delta[1]
                vals = [(delta[0] - g) & 255, g, (delta[2] - g) & 255, delta[3]]
                for c in range(colors):
                    bufs[c].append(vals[c])
        for c in range(colors):
            raw = (y0 // bh) % 2 == 1                       # 交替用原樣與 LZSS 區段
            data = bytes(bufs[c]) if raw else lzss_literal(bytes(bufs[c]))
            body += bytes((1 if raw else 0,)) + struct.pack('<I', len(data)) + data
    return bytes(body)


def image(w, h, colors, seed):
    rnd = random.Random(seed)
    px = []
    for y in range(h):
        for x in range(w):
            b, g, r = (x * 7 + rnd.randint(0, 6)) & 255, (y * 5 + rnd.randint(0, 3)) & 255, (x + y + rnd.randint(-2, 2)) & 255
            a = 255 if colors == 3 else (x * 9 + y) & 255
            px.append(b | g << 8 | r << 16 | a << 24)
    return px


def rgba(px):
    return bytearray(b for v in px for b in ((v >> 16) & 255, (v >> 8) & 255, v & 255, v >> 24))


@pytest.mark.parametrize('w,h,colors', [(19, 13, 3), (16, 8, 4), (5, 3, 4), (24, 17, 3)])
def test_tlg6_roundtrip(w, h, colors):
    px = image(w, h, colors, w * h)
    xb, yb = (w - 1) // 8 + 1, (h - 1) // 8 + 1
    ftypes = [i % 32 for i in range(xb * yb)]            # 盡量用遍 32 種濾波
    data = encode_tlg6(w, h, px, colors, ftypes)
    assert tlg.decode(data) == (w, h, rgba(px))
    assert tlg.decode(tlg.SDS + struct.pack('<I', len(data)) + data) == (w, h, rgba(px))


def test_tlg6_all_filters_invertible():
    for ft in range(0, 32, 2):
        chroma_inverse(ft)


@pytest.mark.parametrize('colors', [3, 4])
def test_tlg5_roundtrip(colors):
    w, h = 11, 10
    px = image(w, h, colors, 7)
    assert tlg.decode(encode_tlg5(w, h, px, colors)) == (w, h, rgba(px))


def test_lzss_match_and_png():
    out, r = tlg._slide(bytes([0b10, ord('A'), 0x00, 0x00]), bytearray(4096), 0, 4)
    assert bytes(out) == b'AAAA' and r == 4
    p = tlg.png(1, 1, b'\x01\x02\x03\x04')
    assert p.startswith(b'\x89PNG') and zlib.decompress(p[p.index(b'IDAT') + 4:-16]) == b'\0\x01\x02\x03\x04'
    with pytest.raises(tlg.TlgError):
        tlg.decode(b'nope')


# ---------- 引擎 ----------

def test_engine_preview_resource_and_progress(tmp_path):
    game, work = tmp_path / 'game', tmp_path / 'work'
    game.mkdir()
    work.mkdir()
    w, h = 9, 9
    px = image(w, h, 4, 1)
    files = {'scenario/a.ks': SCRIPT.encode('cp932'),
             'bgimage/room01.tlg': encode_tlg6(w, h, px, 4, [0, 1, 2, 3]),
             'fgimage/ayu_a.png': b'\x89PNG fake',
             'voice/ayu_002.ogg': b'OggS fake'}
    xp3.write(str(game / 'data.xp3'), [(xp3.new_entry(n), b) for n, b in files.items()])
    seen = []
    eng = KiriKiriEngine(progress=lambda stage, f: seen.append((stage, f)))
    eng.unpack(game, work)
    entries = eng.extract(work)
    assert entries[1].speaker == 'あゆ' and entries[1].meta['bg'] == 'room01'
    eng.inject(work, entries)
    assert {s for s, _ in seen} >= {'解包', '抽取文本', '回寫譯文'}
    assert all(f is None or 0 <= f <= 1 for _, f in seen)

    eng = KiriKiriEngine()                     # 新實例：索引要能重建
    bg = eng.resource(work, 'room01')
    assert bg.suffix == '.png' and tlg.png(w, h, rgba(px)) == bg.read_bytes()
    assert eng.resource(work, 'ROOM01.tlg') == bg             # 不分大小寫、可帶副檔名
    assert eng.resource(work, 'AYU_A').read_bytes() == files['fgimage/ayu_a.png']
    assert eng.resource(work, 'ayu_002').read_bytes() == files['voice/ayu_002.ogg']
    assert eng.resource(work, 'missing') is None
    assert eng.resource(work, '') is None
