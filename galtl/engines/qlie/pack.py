"""QLIE FilePackVer3.0 封包讀寫。純標準庫。

演算法移植自 GARbro（morkt/GARbro，ArcFormats/Qlie/ArcQLIE.cs、Encryption.cs、
QlieMersenneTwister.cs，MIT 授權，Copyright (C) 2015-2017 by morkt）。

格式（小端）
    檔尾 0x1C 位元組：'FilePackVerX.Y\\0\\0' + u32 檔案數 + u64 索引偏移
    檔尾往前 0x41C 起 0x100 位元組：雜湊出 ArcKey（同時是檔名金鑰）
    索引每筆：u16 名長 + 加密名(CP932) + u64 偏移 + u32 包內長 + u32 原長
              + u32 是否壓縮 + u32 加密方式 + u32 雜湊
    索引之後、檔尾之前是 key 區（含 0x100 雜湊來源），原樣保留。
    v3.0 的內容加密：檔名雜湊＋長度產生種子 → 64 字狀態的 MT 亂數，狀態再與
    key.fkey 及 exe 內的遊戲金鑰（TFORM1 / IconKeyImage 圖示的 0x100 位元組）XOR。
    「pack_keyfile」這一筆解出來取代 key.fkey 給後續檔案用。
    壓縮為 '1PC\\xFF' 位元組對編碼（byte-pair encoding）。重建時改過的檔存成不壓縮。
    圖片多為 DPNG（多張 PNG 橫條拼成），dpng_to_png 不靠 Pillow 直接拼回一張 PNG。
"""
from __future__ import annotations

import mmap
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

M64 = (1 << 64) - 1
MARK = b"GALTL-PATCHED\0"  # v0.1.4 以前 write_pack 寫在索引前的成品標記；現在改放 galtl_patched.json，只用來認舊成品
MAX_PIXELS = 8192 * 8192


def _padd(a: int, b: int, hi: int) -> int:
    """MMX 分道加法：hi 是每道最高位的遮罩。"""
    lo = M64 ^ hi
    return ((a & lo) + (b & lo)) ^ ((a ^ b) & hi)


H_D, H_W, H_B = 0x8000000080000000, 0x8000800080008000, 0x8080808080808080


def paddd(a, b): return _padd(a, b, H_D)
def paddw(a, b): return _padd(a, b, H_W)
def paddb(a, b): return _padd(a, b, H_B)
def pslld1(a): return (a << 1) & 0xFFFFFFFEFFFFFFFE


def arc_hash(data: bytes) -> int:
    h = k = 0
    for (q,) in struct.iter_unpack("<Q", data[:len(data) // 8 * 8]):
        h = paddw(h, 0x0307030703070307)
        k = paddw(k, q ^ h)
    return (k ^ (k >> 32)) & 0xFFFFFFFF


class _MT:
    """QLIE 改的 Mersenne Twister：狀態只有 64 字、常數不同。"""
    N, M = 64, 39

    def __init__(self, seed: int):
        mt = [seed & 0xFFFFFFFF]
        for i in range(1, self.N):
            p = mt[-1]
            mt.append((0x6611BC19 * (p ^ (p >> 30)) + i) & 0xFFFFFFFF)
        self.mt, self.i = mt, self.N

    def xor(self, key: bytes) -> None:
        for i, (v,) in enumerate(struct.iter_unpack("<I", key[:min(len(key) // 4, self.N) * 4])):
            self.mt[i] ^= v

    def rand(self) -> int:
        mt, N, M = self.mt, self.N, self.M
        if self.i >= N:
            mag = (0, 0x9908B0DF)
            for kk in range(N - 1):
                y = (mt[kk] & 0x80000000) | ((mt[kk + 1] & 0x7FFFFFFF) >> 1)  # 原作如此（非標準 MT）
                mt[kk] = mt[(kk + M) % N] ^ y ^ mag[mt[kk + 1] & 1]
            y = (mt[N - 1] & 0x80000000) | ((mt[0] & 0x7FFFFFFF) >> 1)
            mt[N - 1] = mt[M - 1] ^ y ^ mag[mt[N - 2] & 1]
            self.i = 0
        y = mt[self.i]
        self.i += 1
        y ^= y >> 11
        y ^= (y << 7) & 0x9C4F88E3
        y ^= (y << 15) & 0xE7F70000
        y ^= y >> 18
        return y

    def rand64(self) -> int:
        a = self.rand()
        return a | self.rand() << 32


def _keystream_setup(raw_name: bytes, length: int, arc_key: int, key_file: bytes | None,
                     game_key: bytes | None):
    h, seed = 0x85F532, 0x33F641
    for i, c in enumerate(raw_name):
        h = (h + (i & 0xFF) * c) & 0xFFFFFFFF
        seed ^= h
    seed = (seed + (arc_key ^ ((7 * (length & 0xFFFFFF) + length + h + (h ^ length ^ 0x8F32DC))
                               & 0xFFFFFFFF))) & 0xFFFFFFFF
    seed = 9 * (seed & 0xFFFFFF)
    if game_key is not None:
        seed ^= 0x453A
    mt = _MT(seed)
    if key_file is not None:
        mt.xor(key_file)
    if game_key is not None:
        mt.xor(game_key)
    table = [mt.rand64() for _ in range(16)]
    for _ in range(9):
        mt.rand()
    return table, mt.rand64(), mt.rand() & 0xF


def _crypt_v2(data: bytes, arc_key: int, decrypt: bool) -> bytes:
    n = len(data)
    x = ((n + arc_key) ^ 0xFEC9753E) & 0xFFFFFFFF
    x |= x << 32
    h = 0xA73C5F9DA73C5F9D
    out = bytearray(data)
    for i, (w,) in enumerate(struct.iter_unpack("<Q", data[:n // 8 * 8])):
        h = paddd(h, 0xCE24F523CE24F523) ^ x
        p = w ^ h
        x = p if decrypt else w  # 鏈結用的是明文
        struct.pack_into("<Q", out, i * 8, p)
    return bytes(out)


def _crypt_v3(data: bytes, raw_name: bytes, arc_key: int, key_file: bytes | None,
              game_key: bytes | None, decrypt: bool) -> bytes:
    n = len(data)
    if key_file is None:
        return _crypt_v2(data, arc_key, decrypt)
    if n < 8:
        return data
    table, h, t = _keystream_setup(raw_name, n, arc_key, key_file, game_key)
    out = bytearray(data)
    for i, (w,) in enumerate(struct.iter_unpack("<Q", data[:n // 8 * 8])):
        h = paddd(h ^ table[t], table[t])
        d = w ^ h if decrypt else w  # 狀態一律由明文 d 推進
        struct.pack_into("<Q", out, i * 8, d if decrypt else w ^ h)
        h = paddb(h, d) ^ d
        h = paddw(pslld1(h), d)
        t = (t + 1) & 0xF
    return bytes(out)


def decompress(buf: bytes) -> bytes:
    """'1PC\\xFF' 位元組對解碼。"""
    if buf[:4] != b"1PC\xff":
        raise ValueError("不是 1PC 壓縮")
    wide = buf[4] & 1
    size, = struct.unpack_from("<I", buf, 8)
    out = bytearray()
    src = 12
    while src < len(buf):
        n0 = list(range(256))
        n1 = [0] * 256
        i = 0
        while i < 256:
            c = buf[src]; src += 1
            if c > 127:
                i += c - 127
                c = 0
            if i > 255:
                break
            for _ in range(c + 1):
                n0[i] = buf[src]; src += 1
                if n0[i] != i:
                    n1[i] = buf[src]; src += 1
                i += 1
        if wide:
            count, = struct.unpack_from("<H", buf, src); src += 2
        else:
            count, = struct.unpack_from("<I", buf, src); src += 4
        stack = []
        for b in buf[src:src + count]:
            stack.append(b)
            while stack:
                x = stack.pop()
                if n0[x] == x:
                    out.append(x)
                else:
                    stack.append(n1[x]); stack.append(n0[x])
                    if len(stack) > 512:  # 正常字典最多展開 256 層；超過就是循環（壞檔）
                        raise ValueError("1PC 字典有循環")
            if len(out) > size:
                raise ValueError("1PC 解壓超過宣告長度")
        src += count
    if len(out) != size:
        raise ValueError(f"1PC 解壓長度不符：{len(out)} != {size}")
    return bytes(out)


def find_game_key(exe: Path) -> bytes | None:
    return find_game_key_bytes(Path(exe).read_bytes())


def find_game_key_bytes(d: bytes) -> bytes | None:
    """exe 內 Delphi 表單 TFORM1 的 IconKeyImage.Picture.Data（TIcon）前 0x100 位元組。"""
    i = d.find(b"IconKeyImage")
    while i >= 0:
        j = d.find(b"Picture.Data", i, i + 200)
        k = d.find(b"\x05TIcon", j, j + 64) if j >= 0 else -1
        if k >= 0:
            return d[k + 6:k + 6 + 0x100]
        i = d.find(b"IconKeyImage", i + 1)
    return None


@dataclass
class PackEntry:
    name: str
    raw_name: bytes        # 解密後的 CP932 檔名位元組（加密種子用）
    offset: int
    size: int
    unpacked: int
    packed: int
    method: int
    hash: int


class Pack:
    """讀一個 .pack。key_file=key.fkey 內容，game_key=find_game_key(exe)。"""

    def __init__(self, path: Path, key_file: bytes | None = None, game_key: bytes | None = None):
        self.path = Path(path)
        with open(self.path, "rb") as f:  # 大包（200 MB）用 mmap，只讀到的部分才進記憶體
            self._mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        self.data = memoryview(self._mm)
        tail = bytes(self.data[-0x1C:])
        if tail[:11] != b"FilePackVer" or tail[12:13] != b".":
            raise ValueError(f"{self.path.name} 不是 QLIE 封包")
        self.version = tail[:16]
        if tail[11:14] != b"3.0":
            raise ValueError(f"只支援 FilePackVer3.0：{tail[:14]!r}")
        count, self.index_offset = struct.unpack_from("<IQ", tail, 0x10)
        self.arc_key = arc_hash(bytes(self.data[-0x41C:-0x31C])) & 0x0FFFFFFF
        self.game_key = game_key
        self.entries: list[PackEntry] = []
        self.index_pos: list[int] = []  # 各筆在索引裡的位置（重建時原樣搬加密檔名）
        pos = self.index_offset
        d = self.data
        kf = key_file
        for _ in range(count):
            self.index_pos.append(pos)
            n, = struct.unpack_from("<H", d, pos)
            raw = bytearray(d[pos + 2:pos + 2 + n])
            key = n + (self.arc_key ^ 0x3E)
            for k in range(n):
                raw[k] ^= (((k + 1) ^ key) + k + 1) & 0xFF
            pos += 2 + n
            e = PackEntry(raw.decode("cp932"), bytes(raw), *struct.unpack_from("<QIIIII", d, pos))
            pos += 28
            self.entries.append(e)
            e.key_file = kf  # 各筆解密時用的 key（pack_keyfile 之後換成它）
            if kf is not None and "pack_keyfile" in e.name and kf is key_file:
                kf = self.read(e)
        self.index_end = pos
        self.patched = bytes(d[max(0, self.index_offset - len(MARK)):self.index_offset]) == MARK

    def close(self) -> None:
        """釋放 mmap（Windows 上沒關就不能刪/覆寫該檔）。"""
        self.data.release()
        self._mm.close()

    def _crypt(self, e: PackEntry, data: bytes, decrypt: bool) -> bytes:
        # 索引的加密方式欄：1 = 舊式（2009 年前後的作品，不用 key.fkey 與 exe 金鑰），其他 = v3
        if e.method == 1:
            return _crypt_v2(data, self.arc_key, decrypt)
        return _crypt_v3(data, e.raw_name, self.arc_key, e.key_file, self.game_key, decrypt)

    def raw(self, e: PackEntry) -> bytes:
        return bytes(self.data[e.offset:e.offset + e.size])

    def read(self, e: PackEntry) -> bytes:
        data = self.raw(e)
        if e.method:
            data = self._crypt(e, data, True)
        if e.packed:
            data = decompress(data)
        return data

    def encode(self, e: PackEntry, plain: bytes) -> bytes:
        """把明文編成可放回本包的位元組，並更新 e 的長度欄位（不改偏移）。"""
        data = plain  # 改過的檔一律不壓縮（遊戲本來就讀未壓縮的項目，如 data1–4）
        e.unpacked, e.packed = len(plain), 0
        if e.method:
            data = self._crypt(e, data, False)
        e.size = len(data)
        e.hash = arc_hash(data)  # 索引雜湊 = 包內原始位元組的 arc_hash
        return data


def write_pack(src: Pack, replace: dict[str, bytes], out: Path) -> None:
    """以 src 為底重建封包：replace 給的檔名換成新明文，其餘搬原始位元組；索引與 key 區照原樣。

    不改任何檔案時輸出與原檔逐位元組一致（前提：原包資料區連續排列，見 verify）。
    """
    import copy
    entries = [copy.copy(e) for e in src.entries]
    body = bytearray()
    blobs = []
    for e in entries:
        blob = src.encode(e, replace[e.name]) if e.name in replace else src.raw(e)
        blobs.append(blob)
    off = min((e.offset for e in src.entries), default=0)
    body += bytes(src.data[:off])
    for e, blob in zip(entries, blobs):
        e.offset = len(body)
        body += blob
    index = bytearray()
    for e, pos in zip(entries, src.index_pos):
        # 名字原樣搬加密後的位元組（名長沒變）
        n, = struct.unpack_from("<H", src.data, pos)
        index += bytes(src.data[pos:pos + 2 + n])
        index += struct.pack("<QIIIII", e.offset, e.size, e.unpacked, e.packed, e.method, e.hash)
    index_offset = len(body)
    body += index
    body += bytes(src.data[src.index_end:-0x1C])  # key 區
    body += src.version + struct.pack("<IQ", len(entries), index_offset)
    Path(out).write_bytes(body)


def exe_problems(src: Pack, new: Path) -> list[str]:
    """照 exe 讀 FilePackVer3.0 的方式檢查重建的封包（三款 exe 靜態確認同一套邏輯，見 docs/locale-qlie.md）：

    exe 從檔尾讀 0x440 位元組：最後 0x1C 是版本字串＋檔案數＋索引偏移；前面 0x100 位元組雜湊成 ArcKey；
    開頭 0x20 位元組用 ArcKey 解開要等於固定字串；再往前是 HashVer 檔名表（長度記在其後）。
    接著跳到索引偏移讀「檔案數」筆索引，各檔照索引裡的偏移讀；CRCCheck=1 時 16 MB 以下的檔驗索引雜湊。
    exe 不檢查檔案總長或索引後面接什麼，所以只要這些都對就讀得到。
    """
    q = Pack(new, None, src.game_key)  # 只看結構，不解內容
    try:
        out = []
        tail_len = len(src.data) - src.index_end  # HashVer 表＋0x440
        if bytes(q.data[-tail_len:-0x1C]) != bytes(src.data[src.index_end:-0x1C]):
            out.append("檔尾 key 區（HashVer 表、ArcKey、驗證字串）和原檔不同")
        if q.version != src.version or len(q.entries) != len(src.entries):
            out.append("檔尾版本或檔案數和原檔不同")
        if q.index_end != len(q.data) - tail_len:
            out.append("索引結尾沒有接上 key 區")
        if [e.raw_name for e in q.entries] != [e.raw_name for e in src.entries]:
            out.append("索引檔名和原檔不同")
        for e in q.entries:
            if e.offset + e.size > q.index_offset:
                out.append(f"{e.name}：資料超出資料區")
            elif arc_hash(q.raw(e)) != e.hash:
                out.append(f"{e.name}：索引雜湊不符（CRCCheck=1 時遊戲會報錯）")
        return out
    finally:
        q.close()


def _chunk(tag: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))


def _unfilter(raw: bytes, w: int, h: int, bpp: int) -> bytearray:
    """PNG 掃描線去濾波 → 連續像素。"""
    stride = w * bpp
    out = bytearray(stride * h)
    prev = bytearray(stride)
    for r in range(h):
        f = raw[r * (stride + 1)]
        line = bytearray(raw[r * (stride + 1) + 1:(r + 1) * (stride + 1)])
        if f == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif f == 2:
            line = bytearray((a + b) & 0xFF for a, b in zip(line, prev))
        elif f == 3:
            for i in range(stride):
                line[i] = (line[i] + ((line[i - bpp] if i >= bpp else 0) + prev[i] >> 1)) & 0xFF
        elif f == 4:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 0xFF
        out[r * stride:(r + 1) * stride] = line
        prev = line
    return out


def _png_pixels(png: bytes):
    """8-bit RGB/RGBA 非交錯 PNG → (w, h, RGBA bytes)；其他格式回傳 None。"""
    if png[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    w, h, depth, ctype, _, _, interlace = struct.unpack_from(">IIBBBBB", png, 16)
    if depth != 8 or interlace or ctype not in (2, 6) or not 0 < w * h <= MAX_PIXELS:
        return None
    idat, p = bytearray(), 8
    while p < len(png):
        ln, tag = struct.unpack_from(">I4s", png, p)
        if tag == b"IDAT":
            idat += png[p + 8:p + 8 + ln]
        p += 12 + ln
    bpp = 3 if ctype == 2 else 4
    px = _unfilter(zlib.decompress(idat), w, h, bpp)
    if bpp == 3:
        rgba = bytearray(w * h * 4)
        rgba[0::4], rgba[1::4], rgba[2::4] = px[0::3], px[1::3], px[2::3]
        rgba[3::4] = b"\xff" * (w * h)
        px = rgba
    return w, h, px


def dpng_to_png(data: bytes) -> bytes | None:
    """DPNG（多張 PNG 拼成，各有 x/y 位置）→ 一張 RGBA PNG。純 Python，大立繪約 1–2 秒。"""
    if data[:4] != b"DPNG":
        return None
    n, w, h = struct.unpack_from("<iII", data, 8)
    if not 0 < w * h <= MAX_PIXELS:
        return None
    canvas = bytearray(w * h * 4)
    pos = 0x14
    for _ in range(n):
        x, y, _, _, size = struct.unpack_from("<iiiiI", data, pos)
        pos += 28
        png, pos = data[pos:pos + size], pos + size
        if not size:
            continue
        tile = _png_pixels(png)
        if tile is None or not (0 <= x < w and 0 <= y < h):
            return None
        tw, th, px = tile
        for r in range(min(th, h - y)):
            row = px[r * tw * 4:(r * tw + min(tw, w - x)) * 4]
            canvas[((y + r) * w + x) * 4:((y + r) * w + x) * 4 + len(row)] = row
    rows = b"".join(b"\x00" + bytes(canvas[r * w * 4:(r + 1) * w * 4]) for r in range(h))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr)
            + _chunk(b"IDAT", zlib.compress(rows, 6)) + _chunk(b"IEND", b""))
