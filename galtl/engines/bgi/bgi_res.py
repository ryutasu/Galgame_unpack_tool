# -*- coding: utf-8 -*-
"""
BGI 資源格式：DSC 解壓、圖片轉 PNG、語音剝頭
==============================================
依公開格式資料（GARbro ArcBGI / ImageCBG 等）以純 Python 重寫，**尚未用真實遊戲檔驗證**。

DSC FORMAT 1.00
    0x00 magic(16)  0x10 key u32  0x14 解壓後大小 u32  0x18 符號數 u32  0x1C 保留
    0x20 512 個 Huffman 碼長（每個減去 key 流的一個位元組）  0x220 位元流（MSB 先）
    符號 <256 為字面值；>=256 為回參：長度 = (符號 & 0xFF) + 2，距離 = 12 bit + 2。

CompressedBG___（只支援 version 1；version 2 是 DCT，未實作）
    0x10 寬 u16  0x12 高 u16  0x14 bpp u32  0x20 中間資料長 u32  0x24 key u32
    0x28 加密表長 u32  0x2C sum u8  0x2D xor u8  0x2E version u16  0x30 加密頻率表，之後是位元流
    頻率表(varint ×256) → Huffman → 零值游程 → 左/上平均預測還原 → BGRA

原始位圖：寬 u16、高 u16、bpp u32、8 個 0，之後是 BGR(A) 由上而下。
語音：u32 標頭長 + "bw  "，標頭後是 OGG。
"""
import struct
import zlib
from itertools import accumulate

DSC_MAGIC = b"DSC FORMAT 1.00\x00"
CBG_MAGIC = b"CompressedBG___\x00"


class ResError(Exception):
    pass


def key_stream(key):
    """BGI 共用的金鑰序列（DSC / CompressedBG），每次產出一個位元組。"""
    while True:
        v0 = 20021 * (key & 0xFFFF)
        v1 = (20021 * (key >> 16) + 346 * key + (v0 >> 16)) & 0xFFFF
        key = ((v1 << 16) + (v0 & 0xFFFF) + 1) & 0xFFFFFFFF
        yield v1 & 0xFF


def _bits(data, pos):
    """從 pos 起逐 bit（MSB 先）產出。"""
    for byte in data[pos:]:
        for s in range(7, -1, -1):
            yield (byte >> s) & 1


# ---------------------------------------------------------------- DSC
def dsc_tree(depths):
    """碼長表 {符號: 長度} → 樹 [(左, 右) 或 符號]。同一深度內葉子依符號序排在前，其餘為內部節點。"""
    leaves = sorted((d, s) for s, d in depths.items() if d)
    nodes = [None]           # 0 = 根
    level, i, depth = [0], 0, 0
    while i < len(leaves):
        if len(level) > len(leaves) - i:  # 合法的樹每層節點不會多於剩下的葉子；損壞的碼長表會讓節點數爆增
            raise ResError("DSC 碼長表無效")
        nxt = []
        for slot in level:
            if i < len(leaves) and leaves[i][0] == depth:
                nodes[slot] = ("leaf", leaves[i][1])
                i += 1
            else:
                left, right = len(nodes), len(nodes) + 1
                nodes += [None, None]
                nodes[slot] = (left, right)
                nxt += [left, right]
        level, depth = nxt, depth + 1
    return nodes


def dsc_decompress(data, limit=None):
    """limit：只要前 limit 位元組時提早停止（辨認內容類型用）。"""
    if not data.startswith(DSC_MAGIC):
        raise ResError("不是 DSC FORMAT 1.00")
    key, size, count = struct.unpack_from("<III", data, 0x10)
    ks = key_stream(key)
    depths = {s: (data[0x20 + s] - next(ks)) & 0xFF for s in range(512)}
    tree = dsc_tree(depths)
    bits = _bits(data, 0x220)
    out = bytearray()
    try:
        for _ in range(count):
            if limit is not None and len(out) >= limit:
                return bytes(out[:limit])
            n = tree[0]
            while n[0] != "leaf":
                n = tree[n[next(bits)]]
            code = n[1]
            if code < 256:
                out.append(code)
            else:
                dist = 2
                for k in range(11, -1, -1):
                    dist += next(bits) << k
                if dist > len(out):
                    raise ResError("DSC 回參越界")
                for _ in range((code & 0xFF) + 2):
                    out.append(out[-dist])
            if len(out) > size:
                raise ResError("DSC 解壓超過標頭大小")
    except (StopIteration, TypeError, IndexError):
        raise ResError("DSC 位元流損壞") from None
    if len(out) != size:
        raise ResError(f"DSC 解壓大小不符：{len(out)} != {size}")
    return bytes(out)


def _dsc_depths(freq):
    """符號頻率 → Huffman 碼長 {符號: 長度}；至少兩個符號（單一葉子會落在深度 0，格式表示不了）。"""
    import heapq
    freq = dict(freq)
    while len(freq) < 2:
        freq[next(s for s in range(512) if s not in freq)] = 0
    heap = [(f, s, (s,)) for s, f in freq.items()]
    heapq.heapify(heap)
    depth = dict.fromkeys(freq, 0)
    while len(heap) > 1:
        f1, k1, a = heapq.heappop(heap)
        f2, k2, b = heapq.heappop(heap)
        for s in a + b:
            depth[s] += 1
        heapq.heappush(heap, (f1 + f2, min(k1, k2), a + b))
    return depth


def dsc_compress(data, key=0x12345678):
    """DSC FORMAT 1.00 壓縮：貪婪 LZ（距離 2..4097、長度 3..257）+ 依碼長的正規 Huffman。
    壓縮率不及原廠，但輸出與 dsc_decompress 用同一棵樹，格式合法。"""
    data = bytes(data)
    toks, heads, i, n = [], {}, 0, len(data)
    while i < n:
        best, bdist = 0, 0
        if i + 3 <= n:
            chain = heads.get(data[i:i + 3], ())
            for j in reversed(chain[-32:]):
                dist = i - j
                if dist > 4097:
                    break
                if dist < 2:
                    continue
                m = 3
                while m < 257 and i + m < n and data[j + m] == data[i + m]:
                    m += 1
                if m > best:
                    best, bdist = m, dist
                    if m == 257:
                        break
        step = best if best >= 3 else 1
        toks.append((256 + best - 2, bdist - 2) if best >= 3 else (data[i], None))
        for k in range(i, min(i + step, n - 2)):
            heads.setdefault(data[k:k + 3], []).append(k)
        i += step
    freq = {}
    for sym, _ in toks:
        freq[sym] = freq.get(sym, 0) + 1
    depths = _dsc_depths(freq)
    tree, codes = dsc_tree(depths), {}
    stack = [(0, "")]
    while stack:
        node, path = stack.pop()
        if tree[node][0] == "leaf":
            codes[tree[node][1]] = path
        else:
            stack += [(tree[node][0], path + "0"), (tree[node][1], path + "1")]
    bits = "".join(codes[s] + ("" if d is None else format(d, "012b")) for s, d in toks)
    bits += "0" * (-len(bits) % 8)
    ks = key_stream(key)
    table = bytes((depths.get(s, 0) + next(ks)) & 0xFF for s in range(512))
    body = int(bits, 2).to_bytes(len(bits) // 8, "big") if bits else b""
    return DSC_MAGIC + struct.pack("<IIII", key, n, len(toks), 0) + table + body


# ---------------------------------------------------------------- 圖片
def _varint(buf, pos):
    v = shift = 0
    while True:
        b = buf[pos]
        pos += 1
        v |= (b & 0x7F) << shift
        shift += 7
        if not b & 0x80:
            return v, pos


def cbg_tree(freq):
    """頻率表 → 樹：每次取權重最小的兩個有效節點（同權取索引小者）合併，直到權重等於總和。"""
    nodes = [[f, f > 0, None, None] for f in freq]  # 權重, 有效, 左, 右
    total = sum(freq)
    while True:
        kids = []
        for _ in range(2):
            best = min((n for n in range(len(nodes)) if nodes[n][1]),
                       key=lambda n: nodes[n][0], default=None)
            if best is None:
                raise ResError("CompressedBG 頻率表無效")
            nodes[best][1] = False
            kids.append(best)
        w = nodes[kids[0]][0] + nodes[kids[1]][0]
        nodes.append([w, True, kids[0], kids[1]])
        if w >= total:
            return nodes


def cbg_decode(data):
    """CompressedBG v1 → (寬, 高, bpp, BGR(A) 由上而下)。"""
    w, h, bpp = struct.unpack_from("<HHI", data, 0x10)
    inter_len, key, enc_len = struct.unpack_from("<III", data, 0x20)
    csum, cxor, ver = struct.unpack_from("<BBH", data, 0x2C)
    if ver >= 2:
        raise ResError("CompressedBG version 2（DCT）尚未支援")
    if bpp not in (8, 24, 32):
        raise ResError(f"CompressedBG bpp={bpp} 不支援")
    if not w or not h or w * h > 1 << 26:  # 8192×8192 以上當損壞，免得配置數 GB
        raise ResError(f"CompressedBG 尺寸 {w}×{h} 不合理")
    ks = key_stream(key)
    table = bytes((b - next(ks)) & 0xFF for b in data[0x30:0x30 + enc_len])
    s = x = 0
    for b in table:
        s, x = (s + b) & 0xFF, x ^ b
    if (s, x) != (csum, cxor):
        raise ResError("CompressedBG 頻率表校驗失敗")
    freq, p = [], 0
    for _ in range(256):
        v, p = _varint(table, p)
        freq.append(v)
    nodes = cbg_tree(freq)
    root = len(nodes) - 1
    # 以「(目前節點, 下一個位元組)」為鍵記住走完 8 bit 的結果，避免逐 bit 呼叫
    memo, parts, node = {}, [], root
    add = parts.append
    for byte in data[0x30 + enc_len:]:  # 位元流到檔尾為止，多解的部分最後截掉
        k = node << 8 | byte
        try:
            syms, node = memo[k]
        except KeyError:
            syms, n = bytearray(), node
            for sh in range(7, -1, -1):
                n = nodes[n][3] if (byte >> sh) & 1 else nodes[n][2]
                if n < 256:
                    syms.append(n)
                    n = root
            syms = bytes(syms)
            memo[k] = syms, n
            node = n
        add(syms)
    inter = b"".join(parts)
    if len(inter) < inter_len:
        raise ResError("CompressedBG 位元流不足")
    inter = inter[:inter_len]
    # 零值游程：交替「複製 n 個 / 補 n 個 0」，從複製開始
    px = bpp // 8
    size = w * h * px
    chunks, p, have, zero, end = [], 0, 0, False, len(inter)
    while have < size and p < end:
        n = shift = 0
        while True:
            b = inter[p]
            p += 1
            n |= (b & 0x7F) << shift
            shift += 7
            if not b & 0x80:
                break
        if zero:
            chunks.append(bytes(n))
        else:
            chunks.append(inter[p:p + n])
            p += n
        have += n
        zero = not zero
    out = bytearray(b"".join(chunks)[:size].ljust(size, b"\x00"))
    # 左/上平均預測：每列每個色版各自是一條遞推，用 accumulate 在 C 層跑
    stride = w * px
    prev = None
    for y in range(h):
        row = out[y * stride:(y + 1) * stride]
        for c in range(px):
            res = row[c::px]
            if prev is None:
                row[c::px] = bytes(accumulate(res, lambda l, r: (l + r) & 0xFF))
            else:
                up = prev[c::px]
                first = (res[0] + up[0]) & 0xFF
                row[c::px] = bytes(accumulate(zip(res[1:], up[1:]),
                                              lambda l, ru: (ru[0] + ((l + ru[1]) >> 1)) & 0xFF,
                                              initial=first))
        out[y * stride:(y + 1) * stride] = row
        prev = row
    return w, h, bpp, bytes(out)


def raw_decode(data):
    """無標頭 BGI 位圖：標頭像就回 (寬, 高, bpp, 像素)，否則 None。"""
    if len(data) < 16:
        return None
    w, h, bpp = struct.unpack_from("<HHI", data)
    if bpp not in (8, 24, 32) or not w or not h or data[8:16] != bytes(8):
        return None
    if len(data) != 16 + w * h * bpp // 8:
        return None
    return w, h, bpp, data[16:]


def png(w, h, bpp, pixels):
    """BGR(A)/灰階 由上而下 → PNG bytes。"""
    px = bpp // 8
    rows = bytearray()
    for y in range(h):
        row = pixels[y * w * px:(y + 1) * w * px]
        if px >= 3:  # BGR(A) → RGB(A)
            row = bytearray(row)
            row[0::px], row[2::px] = row[2::px], row[0::px]
        rows += b"\x00" + row
    color = {1: 0, 3: 2, 4: 6}[px]

    def chunk(tag, body):
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, color, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 1)) + chunk(b"IEND", b""))


# ---------------------------------------------------------------- 總入口
def convert(body):
    """arc 條目 → (副檔名, bytes)；認不出或不支援回 None。"""
    if body.startswith(DSC_MAGIC):
        body = dsc_decompress(body)
    if body.startswith(CBG_MAGIC):
        return ".png", png(*cbg_decode(body))
    if len(body) > 8 and body[4:8] == b"bw  ":
        hdr = struct.unpack_from("<I", body)[0]
        if body[hdr:hdr + 4] == b"OggS":
            return ".ogg", body[hdr:]
    for magic, ext in ((b"OggS", ".ogg"), (b"RIFF", ".wav"), (b"\x89PNG", ".png"),
                       (b"\xff\xd8", ".jpg"), (b"BM", ".bmp")):
        if body.startswith(magic):
            return ext, body
    raw = raw_decode(body)
    return (".png", png(*raw)) if raw else None
