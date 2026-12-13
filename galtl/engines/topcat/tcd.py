"""TOPCAT TCD3 封包（操心術３）：讀索引、解出 .TCT / .OGG，換掉 .TCT 後重建封包。

格式（參考 GARbro ArcTCD3.cs，MIT，並以實檔驗證）：
    "TCD3" u32 檔數
    5 個區段描述 × 0x20，依序 TCT、TSF、SPD、OGG、WAV：
        u32 資料大小、u32 索引偏移（0 = 沒有）、u32 目錄數、u32 目錄名長、u32 檔數、u32 檔名長、
        u32 標籤數、u32 標籤名長（後兩個只有 TCT 用到，GARbro 沒讀）
    0xA8 起是資料；索引 = 目錄名 × 目錄數（每位元組減去 key，key = 第一個目錄名的最後一個位元組）、
        目錄項 16 位元組 × 目錄數、檔名 × 檔數（同樣減 key）、u32 偏移 × (檔數 + 1)
    TCT 區段的索引後面還有標籤表（GARbro 沒處理）：
        u32 × (檔數 + 1)   每個腳本的第一個標籤序號（累計）
        u32 × 標籤數        標籤位置 = 解壓後腳本裡的區塊起點 - 4   ← 改譯文後要重算
        標籤名 × 標籤數     每個減去該欄最後一個位元組（填充值）
        u32 × (檔數 + 1)   每個腳本最後一行的行號（累計），和位元組無關
.TCT 項目：u32 解壓大小 + LZ（4 KB 視窗，旗標位元 1 = 原樣位元組）壓縮，解壓後每個位元組循環右移 1 位。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path

MAGIC = b"TCD3"
EXTS = (".TCT", ".TSF", ".SPD", ".OGG", ".WAV")
DATA_START = 8 + 5 * 0x20


@dataclass
class Item:
    name: str        # 目錄\名稱.副檔名，例如 TXT\EP1_010.TCT
    offset: int
    size: int
    section: int


@dataclass
class Labels:
    first: list[int]                 # 每個腳本的第一個標籤序號（檔數 + 1 個）
    offsets: list[int]
    names: bytes                     # 原樣（仍是加密狀態）
    lines: list[int]                 # 累計行號（檔數 + 1 個）


@dataclass
class Tcd:
    path: Path
    count: int
    sections: list[tuple] = field(default_factory=list)   # 每區段原始 8 個 u32
    items: list[Item] = field(default_factory=list)
    index_end: dict[int, int] = field(default_factory=dict)  # 區段 → 索引結束位置
    labels: Labels | None = None


def _names(buf: bytes, key: int, size: int, n: int) -> list[str]:
    raw = bytes((b - key) & 0xFF for b in buf)
    return [raw[i * size:(i + 1) * size].split(b"\0")[0].decode("cp932") for i in range(n)]


def read_index(path: Path) -> Tcd:
    """只讀標頭與索引（大封包不整個讀進來）。"""
    path = Path(path)
    with open(path, "rb") as f:
        head = f.read(DATA_START)
        total = f.seek(0, 2)
        if head[:4] != MAGIC or len(head) < DATA_START:
            raise ValueError(f"{path.name}：不是 TCD3 封包")
        t = Tcd(path, struct.unpack_from("<I", head, 4)[0])
        for s in range(5):
            sec = struct.unpack_from("<8I", head, 8 + s * 0x20)
            t.sections.append(sec)
            _, io, dc, dl, fc, fl, nl, nlen = sec
            if io == 0:
                continue
            size = dl * dc + 16 * dc + fl * fc + 4 * (fc + 1)
            if io + size > total or dl == 0 or fl == 0:
                raise ValueError(f"{path.name}：{EXTS[s]} 區段索引超出檔案，疑似損壞或是不同版本的 TCD")
            f.seek(io)
            d = f.read(size if s or not nl else total - io)
            p = 0
            key = d[dl - 1]
            dirs = _names(d[:dl * dc], key, dl, dc)
            p += dl * dc
            ents = [struct.unpack_from("<4i", d, p + 16 * j) for j in range(dc)]
            p += 16 * dc
            files = _names(d[p:p + fl * fc], key, fl, fc)
            p += fl * fc
            offs = struct.unpack_from(f"<{fc + 1}I", d, p)
            p += 4 * (fc + 1)
            t.index_end[s] = io + p
            for dname, (cnt, name_off, first, _) in zip(dirs, ents):
                for i in range(cnt):
                    k = first + i
                    if not 0 <= k < fc or name_off // fl + i >= fc:
                        raise ValueError(f"{path.name}：目錄項超出範圍，疑似損壞")
                    t.items.append(Item(f"{dname}\\{files[name_off // fl + i]}{EXTS[s]}",
                                        offs[k], offs[k + 1] - offs[k], s))
            if s == 0 and nl:
                q = p
                need = 4 * (fc + 1) * 2 + nl * (4 + nlen)
                if q + need > len(d):
                    raise ValueError(f"{path.name}：標籤表不完整")
                first = list(struct.unpack_from(f"<{fc + 1}I", d, q))
                q += 4 * (fc + 1)
                loffs = list(struct.unpack_from(f"<{nl}I", d, q))
                q += 4 * nl
                names = d[q:q + nl * nlen]
                q += nl * nlen
                lines = list(struct.unpack_from(f"<{fc + 1}I", d, q))
                t.labels = Labels(first, loffs, names, lines)
    return t


def magic(path: Path) -> bytes:
    with open(path, "rb") as f:
        return f.read(4)


def label_names(t: Tcd) -> list[str]:
    nlen = t.sections[0][7]
    raw = t.labels.names
    out = []
    for i in range(len(t.labels.offsets)):
        r = raw[i * nlen:(i + 1) * nlen]
        out.append(bytes((b - r[-1]) & 0xFF for b in r).split(b"\0")[0].decode("cp932", "replace"))
    return out


# ---------------------------------------------------------------- .TCT 壓縮

def unlz(src: bytes, size: int) -> bytes:
    out = bytearray()
    i, bits, n = 0, 2, len(src)
    while len(out) < size and i < n:
        bits >>= 1
        if bits == 1:
            bits = src[i] | 0x100
            i += 1
            if i >= n:
                break
        if bits & 1:
            out.append(src[i])
            i += 1
        else:
            if i + 1 >= n:
                break
            c, o = src[i], src[i + 1] << 4 | src[i] >> 4
            i += 2
            if o == 0 or o > len(out):
                raise ValueError("TCT 壓縮資料損壞（往回參照超出範圍）")
            for _ in range(min((c & 15) + 3, size - len(out))):
                out.append(out[-o])
    return bytes(out)


def lz(data: bytes) -> bytes:
    """unlz 的反向：貪婪比對，4095 位元組視窗、長度 3–18。"""
    out = bytearray()
    heads: dict[bytes, list[int]] = {}
    i, n = 0, len(data)
    while i < n:
        flag_pos = len(out)
        out.append(0)
        flags = 0
        for bit in range(8):
            if i >= n:
                break
            best_len = best_off = 0
            key = data[i:i + 3]
            if len(key) == 3:
                chain = heads.get(key, ())
                for j in reversed(chain[-64:]):
                    if i - j > 4095:
                        break
                    ln = 3
                    while ln < 18 and i + ln < n and data[j + ln] == data[i + ln]:
                        ln += 1
                    if ln > best_len:
                        best_len, best_off = ln, i - j
                        if ln == 18:
                            break
            step = best_len if best_len >= 3 else 1
            if best_len >= 3:
                out += bytes(((best_len - 3) | (best_off & 15) << 4, best_off >> 4))
            else:
                flags |= 1 << bit
                out.append(data[i])
            for k in range(i, i + step):
                if k + 3 <= n:
                    heads.setdefault(data[k:k + 3], []).append(k)
            i += step
        out[flag_pos] = flags
    return bytes(out)


def _rotr(b: bytes) -> bytes:
    return bytes(((x >> 1) | (x << 7)) & 0xFF for x in b)


def _rotl(b: bytes) -> bytes:
    return bytes(((x << 1) | (x >> 7)) & 0xFF for x in b)


def unpack_tct(blob: bytes) -> bytes:
    size = struct.unpack_from("<I", blob)[0]
    return _rotr(unlz(blob[4:], size))


def pack_tct(raw: bytes) -> bytes:
    return struct.pack("<I", len(raw)) + lz(_rotl(raw))


def read(t: Tcd, item: Item) -> bytes:
    with open(t.path, "rb") as f:
        f.seek(item.offset)
        return f.read(item.size)


def restore_ogg(data: bytes) -> bytes:
    """TOPCAT 把每頁 OGG 的 CRC 清掉了，重算回來播放器才認。"""
    data = bytearray(data)
    src = 0
    while len(data) - src > 0x1B and data[src:src + 4] == b"OggS":
        segs = data[src + 0x1A]
        size = 0x1B + segs + sum(data[src + 0x1B:src + 0x1B + segs])
        if src + size > len(data):
            break
        data[src + 0x16:src + 0x1A] = b"\0\0\0\0"
        struct.pack_into("<I", data, src + 0x16, _ogg_crc(data[src:src + size]))
        src += size
    return bytes(data)


_CRC: list[int] = []  # OGG 用非反射 CRC32（多項式 0x04C11DB7），zlib 的不能用


def _ogg_crc(buf: bytes) -> int:
    if not _CRC:
        for i in range(256):
            r = i << 24
            for _ in range(8):
                r = ((r << 1) ^ 0x04C11DB7) if r & 0x80000000 else r << 1
            _CRC.append(r & 0xFFFFFFFF)
    crc = 0
    for b in buf:
        crc = ((crc << 8) & 0xFFFFFFFF) ^ _CRC[(crc >> 24) ^ b]
    return crc


# ---------------------------------------------------------------- 重建

def check_rebuildable(t: Tcd) -> str:
    """本工具只重建「只有 TCT 區段、資料緊接標頭、索引緊接資料」的封包；不合回傳原因。"""
    used = [s for s, sec in enumerate(t.sections) if sec[1]]
    if used != [0]:
        return "劇本封包裡還有其他種類的檔案（" + "、".join(EXTS[s] for s in used) + "）"
    tct = [it for it in t.items if it.section == 0]
    pos = DATA_START
    for it in sorted(tct, key=lambda x: x.offset):
        if it.offset != pos:
            return "腳本資料之間有空隙或重疊"
        pos += it.size
    if pos != t.sections[0][1]:
        return "索引不是緊接在資料後面"
    return ""


def write(t: Tcd, repl: dict[str, bytes], out: Path, new_label_offsets: list[int] | None = None) -> None:
    """repl：{項目名: 新的 .TCT 壓縮項目（含 u32 大小）}。不給 repl 與標籤時輸出和原檔逐位元組相同。"""
    why = check_rebuildable(t)
    if why:
        raise ValueError(f"{t.path.name}：無法重建，{why}")
    d = t.path.read_bytes()
    sec = list(t.sections[0])
    tct = sorted((it for it in t.items if it.section == 0), key=lambda x: x.offset)
    blobs = {it.name: repl.get(it.name) or d[it.offset:it.offset + it.size] for it in tct}
    # 偏移表依「索引序號」排，和資料順序一致（check_rebuildable 已確認）
    data = b"".join(blobs[it.name] for it in tct)
    old_io = sec[1]
    sec[0] = len(data)
    sec[1] = DATA_START + len(data)
    _, _, dc, dl, fc, fl, nl, _ = sec
    index = bytearray(d[old_io:t.index_end[0]])
    offs_at = dl * dc + 16 * dc + fl * fc
    pos = DATA_START
    offs = []
    for it in tct:
        offs.append(pos)
        pos += len(blobs[it.name])
    offs.append(pos)
    index[offs_at:] = struct.pack(f"<{fc + 1}I", *offs)
    trailer = bytearray(d[t.index_end[0]:])
    if new_label_offsets is not None:
        struct.pack_into(f"<{nl}I", trailer, 4 * (fc + 1), *new_label_offsets)
    head = bytearray(d[:DATA_START])
    struct.pack_into("<8I", head, 8, *sec)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(bytes(head) + data + bytes(index) + bytes(trailer))
