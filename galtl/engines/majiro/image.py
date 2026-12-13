"""Majiro 圖檔 .rct（24 位元 RGB）與 .rc8（8 位元索引）解碼成 PNG，只給預覽用。

.rct：「六丁TC00」或「六丁TC01」、寬、高、資料長（u32），TC01 再接 u16 長度＋底圖檔名；
      TC01 是差分圖：解出來是純紅 (255,0,0) 的像素改用底圖的。
.rc8：「六丁8_00」、寬、高、資料長、256 色調色盤（BGR），同名加底線的 <名>_.rc8 是 <名>.rct 的遮罩（0 = 不透明）。
壓縮：控制位元組 < 0x80 是 (c+1) 個原樣像素（c = 0x7F 時再加 u16）；否則從前面某個位置複製，
      位置查位移表（同列往左、上幾列左右），長度在低位元（全 1 時再加 u16）。
加密的 TS00/TS01 沒遇到，不支援。
"""
from __future__ import annotations

import struct
import zlib

RCT = "六丁TC".encode("cp932")
RC8 = "六丁8_".encode("cp932")
KEY_COLOR = b"\x00\x00\xff"  # BGR 純紅 = 用底圖


def _unpack(src: bytes, n: int, px: int, table: list[int], len_bits: int, min_len: int) -> bytearray:
    out = bytearray(n)
    out[0:px] = src[0:px]
    i = d = px
    mask = (1 << len_bits) - 1
    while d < n:
        c = src[i]
        i += 1
        if c < 0x80:
            k = c + 1
            if c == 0x7F:
                k += struct.unpack_from("<H", src, i)[0]
                i += 2
            k *= px
            out[d:d + k] = src[i:i + k]
            i += k
        else:
            k = c & mask
            if k == mask:
                k += struct.unpack_from("<H", src, i)[0]
                i += 2
            k = (k + min_len) * px
            s = d - table[(c >> len_bits) & (0x1F if px == 3 else 0x0F)] * px
            if s < 0:
                raise ValueError("圖檔資料損壞")
            if s + k <= d:
                out[d:d + k] = out[s:s + k]
            else:  # 重疊複製：每次複製已寫好的那段
                while k > 0:
                    step = min(k, d - s)
                    out[d:d + step] = out[s:s + step]
                    d, k = d + step, k - step
                continue
        d += k
    return out[:n]


def rct(data: bytes, load=None, depth: int = 0) -> tuple[int, int, bytes]:
    """→ (寬, 高, BGR 像素)。load(檔名) 取 TC01 的底圖內容（找不到回傳 None）。"""
    if data[:6] != RCT or data[6:8] not in (b"00", b"01"):
        raise ValueError("不是支援的 .rct")
    w, h, size = struct.unpack_from("<III", data, 8)
    p, base = 20, None
    if data[6:8] == b"01":
        n = struct.unpack_from("<H", data, p)[0]
        base = data[p + 2:p + 2 + n].split(b"\0")[0].decode("cp932")
        p += 2 + n
    # 位移表（往回幾個像素）：同列往左 1..6，上 1..3 列的 x+3..x-3，上 4 列的 x+2..x-2
    table = [*range(1, 7), *(y * w + x for y in (1, 2, 3) for x in range(-3, 4)), *(4 * w + x for x in range(-2, 3))]
    px = _unpack(data[p:p + size], w * h * 3, 3, table, 2, 1)
    if base and load and depth < 4:
        raw = load(base)
        if raw:
            bw, bh, bpx = rct(raw, load, depth + 1)
            if (bw, bh) == (w, h):
                for i in range(0, len(px), 3):
                    if px[i:i + 3] == KEY_COLOR:
                        px[i:i + 3] = bpx[i:i + 3]
    return w, h, bytes(px)


def rc8(data: bytes) -> tuple[int, int, bytes, bytes]:
    """→ (寬, 高, 調色盤 BGR×256, 索引像素)。"""
    if data[:6] != RC8 or data[6:8] != b"00":
        raise ValueError("不是支援的 .rc8")
    w, h, size = struct.unpack_from("<III", data, 8)
    table = [*range(1, 5), *(w + x for x in range(-3, 4)), *(2 * w + x for x in range(-2, 3))]
    return w, h, data[0x14:0x314], bytes(_unpack(data[0x314:0x314 + size], w * h, 1, table, 3, 3))


def png(w: int, h: int, pixels: bytes, alpha: bool) -> bytes:
    ch = 4 if alpha else 3
    raw = b"".join(b"\0" + pixels[y * w * ch:(y + 1) * w * ch] for y in range(h))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))  # noqa: E731
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6 if alpha else 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 1)) + chunk(b"IEND", b""))


def to_png(data: bytes, load=None, mask: bytes | None = None) -> bytes:
    """.rct（可帶 <名>_.rc8 遮罩）或 .rc8 → PNG。"""
    if data[:6] == RC8:
        w, h, pal, idx = rc8(data)
        rgb = bytearray(w * h * 3)
        for k in range(3):  # 調色盤 BGR → RGB
            rgb[k::3] = idx.translate(bytes(pal[3 * i + 2 - k] for i in range(256)))
        return png(w, h, bytes(rgb), False)
    w, h, bgr = rct(data, load)
    if mask:
        mw, mh, _, m = rc8(mask)
        if (mw, mh) == (w, h):
            out = bytearray(w * h * 4)
            out[0::4], out[1::4], out[2::4] = bgr[2::3], bgr[1::3], bgr[0::3]
            out[3::4] = m.translate(bytes(range(255, -1, -1)))
            return png(w, h, bytes(out), True)
    rgb = bytearray(len(bgr))
    rgb[0::3], rgb[1::3], rgb[2::3] = bgr[2::3], bgr[1::3], bgr[0::3]
    return png(w, h, bytes(rgb), False)
