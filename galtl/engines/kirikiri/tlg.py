"""吉里吉里 TLG5 / TLG6 圖片解碼，輸出 PNG。純 Python，只用標準庫。

依 W.Dee 的 TLG5/6 解碼器（GARbro ArcFormats/KiriKiri/ImageTLG.cs 的 C# 移植版，MIT）逐步翻成 Python。
支援：TLG5（3/4 色）、TLG6（3/4 色、Golomb 編碼）、TLG0 "sds" 外殼。
不支援：TLG6 灰階（1 色）、TLG6 非 Golomb 編碼、"sgat" 差分合成，遇到就丟 TlgError。
shortcut: 純 Python 逐像素解碼，720p 一張約數秒；呼叫端要快取結果，太慢再換 C 擴充。
"""
from __future__ import annotations

import struct
import zlib

TLG5 = b'TLG5.0\x00raw\x1a'
TLG6 = b'TLG6.0\x00raw\x1a'
SDS = b'TLG0.0\x00sds\x1a'


class TlgError(Exception):
    pass


def decode(data: bytes) -> tuple[int, int, bytearray]:
    """回傳 (寬, 高, RGBA 位元組)。"""
    if data[:11] == SDS:
        data = data[15:]
    if data[:11] == TLG5:
        return _tlg5(data)
    if data[:11] == TLG6:
        return _tlg6(data)
    raise TlgError('不是 TLG5/TLG6')


def to_png(data: bytes) -> bytes:
    w, h, rgba = decode(data)
    return png(w, h, rgba)


def png(w: int, h: int, rgba: bytes) -> bytes:
    stride = w * 4
    raw = b''.join(b'\0' + bytes(rgba[y * stride:(y + 1) * stride]) for y in range(h))

    def chunk(tag, body):
        return struct.pack('>I', len(body)) + tag + body + struct.pack('>I', zlib.crc32(tag + body))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw, 6)) + chunk(b'IEND', b''))


def _slide(inbuf: bytes, text: bytearray, r: int, out_len: int) -> tuple[bytearray, int]:
    """TLG5 的 LZSS（4096 位元組滑動字典，跨區塊延續）。"""
    out = bytearray()
    flags, i, n = 0, 0, len(inbuf)
    while i < n:
        flags >>= 1
        if not flags & 256:
            flags = inbuf[i] | 0xff00
            i += 1
            if i >= n:
                break
        if flags & 1:
            mpos = inbuf[i] | ((inbuf[i + 1] & 0xf) << 8)
            mlen = ((inbuf[i + 1] & 0xf0) >> 4) + 3
            i += 2
            if mlen == 18:
                mlen += inbuf[i]
                i += 1
            for _ in range(mlen):
                c = text[mpos]
                out.append(c)
                text[r] = c
                mpos = (mpos + 1) & 0xfff
                r = (r + 1) & 0xfff
        else:
            c = inbuf[i]
            i += 1
            out.append(c)
            text[r] = c
            r = (r + 1) & 0xfff
    if len(out) < out_len:
        raise TlgError('LZSS 資料不足')
    return out, r


def _tlg5(d: bytes):
    colors = d[11]
    if colors not in (3, 4):
        raise TlgError(f'TLG5 色數 {colors} 不支援')
    w, h, bh = struct.unpack_from('<III', d, 12)
    pos = 24 + ((h - 1) // bh + 1) * 4
    out = bytearray(w * h * 4)
    text, r = bytearray(4096), 0
    for y0 in range(0, h, bh):
        rows = min(bh, h - y0)
        bufs = []
        for _ in range(colors):
            mark = d[pos]
            size, = struct.unpack_from('<I', d, pos + 1)
            chunk = d[pos + 5:pos + 5 + size]
            pos += 5 + size
            if mark == 0:
                buf, r = _slide(chunk, text, r, rows * w)
            else:
                buf = chunk
            bufs.append(buf)
        for j in range(rows):
            y = y0 + j
            o, up = y * w * 4, (y - 1) * w * 4      # out 暫存 BGRA，最後再轉 RGBA
            pc = [0, 0, 0, 0]
            for x in range(w):
                k = j * w + x
                g = bufs[1][k]
                c = (bufs[0][k] + g, g, bufs[2][k] + g, bufs[3][k] if colors == 4 else 0)
                for ch in range(4):
                    pc[ch] = (pc[ch] + c[ch]) & 255
                    out[o + ch] = (pc[ch] + out[up + ch]) & 255 if y else pc[ch]
                if colors == 3:
                    out[o + 3] = 255
                o += 4
                up += 4
    out[0::4], out[2::4] = out[2::4], out[0::4]
    return w, h, out


# ---- TLG6 ----

_W = _H = 8
_GOLOMB_N = 4
_GOLOMB_COMPRESSED = (
    (3, 7, 15, 27, 63, 108, 223, 448, 130),
    (3, 5, 13, 24, 51, 95, 192, 384, 257),
    (2, 5, 12, 21, 39, 86, 155, 320, 384),
    (2, 3, 9, 18, 33, 61, 129, 258, 511),
)


def _golomb_table():
    t = [[0] * _GOLOMB_N for _ in range(_GOLOMB_N * 2 * 128)]
    for n in range(_GOLOMB_N):
        a = 0
        for i, cnt in enumerate(_GOLOMB_COMPRESSED[n]):
            for _ in range(cnt):
                t[a][n] = i
                a += 1
        assert a == _GOLOMB_N * 2 * 128
    return t


GOLOMB = _golomb_table()


class _Bits:
    """LSB 先的位元讀取，行為對齊原版的 bit_pool/bit_pos（含 t==0 的跳 5 位元組逸出）。"""

    def __init__(self, data: bytes):
        self.d = data + b'\0' * 8
        self.i = 0
        self.pos = 1          # 第 0 位是「先零還是先非零」旗標

    def fetch(self):
        return int.from_bytes(self.d[self.i:self.i + 4], 'little') >> self.pos

    def adv(self, n):
        self.pos += n
        self.i += self.pos >> 3
        self.pos &= 7

    def zeros(self):
        """數到下一個 1 為止的 0 的個數，並吃掉那個 1。"""
        n = 0
        while True:
            if self.i >= len(self.d):     # 截斷的資料永遠讀到 0，不擋會無窮迴圈
                raise TlgError('Golomb 資料不足')
            t = self.fetch() & 0xfff
            if t:
                z = (t & -t).bit_length() - 1
                self.adv(z + 1)
                return n + z
            n += 12
            self.adv(12)


def _golomb(bits_data: bytes, count_total: int) -> list[int]:
    """解出一個通道的 count_total 個殘差位元組。"""
    out = [0] * count_total
    b = _Bits(bits_data)
    zero = not (bits_data[0] & 1) if bits_data else True
    n, a, px = _GOLOMB_N - 1, 0, 0
    while px < count_total:
        bc = b.zeros()
        count = (1 << bc) + (b.fetch() & ((1 << bc) - 1))
        b.adv(bc)
        if zero:
            px += count          # out 已是 0
        else:
            for _ in range(count):
                k = GOLOMB[a][n]
                if b.fetch():
                    q = b.zeros()
                    v = (q << k) + (b.fetch() & ((1 << k) - 1))
                else:            # 逸出：跳 5 位元組，第 5 個位元組是 q
                    b.i += 5
                    q = b.d[b.i - 1]
                    b.pos = 0
                    v = (q << k) + (b.fetch() & ((1 << k) - 1))
                b.adv(k)
                sign = (v & 1) - 1
                v >>= 1
                a += v
                if px < count_total:
                    out[px] = ((v ^ sign) + sign + 1) & 0xff
                px += 1
                n -= 1
                if n < 0:
                    a >>= 1
                    n = _GOLOMB_N - 1
        zero = not zero
    return out


def _gt_mask(a, b):
    t2 = ~b & 0xffffffff
    t = ((a & t2) + (((a ^ t2) >> 1) & 0x7f7f7f7f)) & 0x80808080
    return (((t >> 7) + 0x7f7f7f7f) ^ 0x7f7f7f7f) & 0xffffffff


def _add(a, b):
    t = (((a & b) << 1) + ((a ^ b) & 0xfefefefe)) & 0x01010100
    return (a + b - t) & 0xffffffff


def _med(a, b, c, v):
    agb = _gt_mask(a, b)
    x = (a ^ b) & agb
    aa, bb = x ^ a, x ^ b
    n = _gt_mask(c, bb)
    nn = _gt_mask(aa, c)
    m = ~(n | nn) & 0xffffffff
    return _add(((n & aa) | (nn & bb) | ((bb & m) - (c & m) + (aa & m))) & 0xffffffff, v)


def _avg(a, b, c, v):
    return _add(((a & b) + (((a ^ b) & 0xfefefefe) >> 1)) + ((a ^ b) & 0x01010101), v)


# 16 種色彩相關濾波：輸入殘差的 (b, g, r) → 實際 (B, G, R)，與 ImageTLG.cs 的 case 2N/2N+1 一一對應
_CHROMA = (
    lambda b, g, r: (b, g, r),
    lambda b, g, r: (b + g, g, r + g),
    lambda b, g, r: (b, g + b, r + b + g),
    lambda b, g, r: (b + r + g, g + r, r),
    lambda b, g, r: (b + r, g + b + r, r + b + r + g),
    lambda b, g, r: (b + r, g + b + r, r),
    lambda b, g, r: (b + g, g, r),
    lambda b, g, r: (b, g + b, r),
    lambda b, g, r: (b, g, r + g),
    lambda b, g, r: (b + g + r + b, g + r + b, r + b),
    lambda b, g, r: (b + r, g + r, r),
    lambda b, g, r: (b, g + b, r + b),
    lambda b, g, r: (b, g + r + b, r + b),
    lambda b, g, r: (b + g, g + r + b + g, r + b + g),
    lambda b, g, r: (b + g + r, g + r, r + b + g + r),
    lambda b, g, r: (b, g + (b << 1), r + (b << 1)),
)


def _chroma(ft, v):
    b, g, r = _CHROMA[ft >> 1](v & 0xff, (v >> 8) & 0xff, (v >> 16) & 0xff)
    return (b & 0xff) | ((g & 0xff) << 8) | ((r & 0xff) << 16) | (v & 0xff000000)


def _tlg6(d: bytes):
    colors = d[11]
    if colors not in (3, 4):
        raise TlgError(f'TLG6 色數 {colors} 不支援')
    if d[12] or d[13] or d[14]:
        raise TlgError('TLG6 旗標不支援')
    w, h, _maxbits = struct.unpack_from('<III', d, 15)
    pos = 27
    xb = (w - 1) // _W + 1
    yb = (h - 1) // _H + 1
    text = bytearray()
    for i in range(32):
        for j in range(16):
            text += bytes((i,) * 4 + (j,) * 4)
    size, = struct.unpack_from('<I', d, pos)
    ftypes, _ = _slide(d[pos + 4:pos + 4 + size], text, 0, xb * yb)
    pos += 4 + size
    if any(f >= 32 for f in ftypes[:xb * yb]):
        raise TlgError('TLG6 濾波類型超出範圍')

    zc = 0xff000000 if colors == 3 else 0
    img = [0] * (w * h)
    prev = [zc] * w
    for y in range(0, h, _H):
        ylim = min(y + _H, h)
        rows = ylim - y
        cnt = rows * w
        chans = []
        for _ in range(colors):
            bl, = struct.unpack_from('<I', d, pos)
            if bl >> 30:
                raise TlgError('TLG6 非 Golomb 編碼不支援')
            nb = (bl + 7) // 8
            chans.append(_golomb(d[pos + 4:pos + 4 + nb], cnt))
            pos += 4 + nb
        if colors == 3:
            buf = [c0 | (c1 << 8) | (c2 << 16) for c0, c1, c2 in zip(*chans)]
        else:
            buf = [c0 | (c1 << 8) | (c2 << 16) | (c3 << 24) for c0, c1, c2, c3 in zip(*chans)]
        ft0 = (y // _H) * xb
        for yy in range(y, ylim):
            j = yy - y
            fwd = not (yy & 1)
            p = up = zc
            row = yy * w
            for bi in range(xb):
                x0 = bi * _W
                ww = min(_W, w - x0)
                base = bi * _W * rows + ww * ((rows - 1 - j) if bi & 1 else j)
                ft = ftypes[ft0 + bi]
                fn = _avg if ft & 1 else _med
                for x in range(ww):
                    u = prev[x0 + x]
                    v = buf[base + (x if fwd else ww - 1 - x)]
                    p = fn(p, u, up, _chroma(ft, v) if ft > 1 else v)
                    up = u
                    img[row + x0 + x] = p
            prev = img[row:row + w]
    out = bytearray(w * h * 4)
    for i, px in enumerate(img):
        out[i * 4:i * 4 + 4] = bytes(((px >> 16) & 255, (px >> 8) & 255, px & 255, (px >> 24) & 255))
    return w, h, out
