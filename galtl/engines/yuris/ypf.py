"""YU-RIS YPF 封包讀寫。純標準庫。

格式（小端；常數對照 shimamura-sakura/yuri 的 fileformat/ypf.py 與 GARbro ArcYPF，自行實作）
    檔頭 0x20：'YPF\\0' + u32 版本 + u32 檔案數 + u32 索引結尾偏移（含檔頭）+ 16 位元組 0
    索引每筆：u32 檔名雜湊 + u8 檔名長（XOR 0xFF 後再查換位表）+ 檔名（每位元組 XOR 0xFF，CP932）
              + u8 種類 + u8 是否 zlib 壓縮 + u32 原長 + u32 包內長 + u64 偏移 + u32 資料雜湊
    雜湊為 MurmurHash2（seed 0）：檔名雜湊算明文檔名，資料雜湊算包內（壓縮後）位元組。
    資料之間有亂數填充，所以 write_ypf 不重排：原檔整份照抄，改過的檔接在檔尾、只改索引欄位。
只支援版本 477 以上（64 位元偏移、MurmurHash2）；更舊或 500 版的換位表不同，detect 給低分不處理。
"""
from __future__ import annotations

import shutil
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

MAGIC = b"YPF\0"
MARK = b"GALTL-PATCHED\0"  # write_ypf 有替換檔案時接在檔尾，見 Ypf.patched
_ENT = struct.Struct("<BBIIQI")
_SWAPS = ((3, 72), (6, 53), (9, 11), (12, 16), (13, 19), (17, 25), (21, 27), (28, 30), (32, 35),
          (38, 41), (44, 47), (46, 50))
NAME_LEN = list(range(256))
for _a, _b in _SWAPS:
    NAME_LEN[_a], NAME_LEN[_b] = _b, _a


def supported(version: int) -> bool:
    return 477 <= version < 500


def murmur2(data: bytes, seed: int = 0) -> int:
    m, M = 0x5BD1E995, 0xFFFFFFFF
    h = (seed ^ len(data)) & M
    n = len(data) // 4 * 4
    for (k,) in struct.iter_unpack("<I", data[:n]):
        k = k * m & M
        k ^= k >> 24
        h = (h * m & M) ^ (k * m & M)
    rest = data[n:]
    if rest:
        for i in range(len(rest) - 1, -1, -1):
            h ^= rest[i] << (8 * i)
        h = h * m & M
    h ^= h >> 13
    h = h * m & M
    return h ^ (h >> 15)


@dataclass
class YpfEntry:
    name: str        # 包內路徑（反斜線）
    index_pos: int   # 這筆的「種類」欄在檔內的位置（write_ypf 改欄位用）
    kind: int
    packed: int
    size: int
    stored: int
    offset: int
    hash: int


class Ypf:
    def __init__(self, path: Path):
        self.path = Path(path)
        with open(self.path, "rb") as f:
            head = f.read(0x20)
            if len(head) < 0x20 or head[:4] != MAGIC:
                raise ValueError(f"{self.path.name} 不是 YPF 封包")
            self.version, count, end = struct.unpack_from("<III", head, 4)
            if not supported(self.version):
                raise ValueError(f"{self.path.name}：YPF 版本 {self.version} 尚未支援（目前支援 477–499）")
            index = head + f.read(end - 0x20)
            f.seek(-len(MARK), 2)
            self.patched = f.read() == MARK
        size = self.path.stat().st_size
        self.entries: list[YpfEntry] = []
        o = 0x20
        try:
            for _ in range(count):
                n = NAME_LEN[index[o + 4] ^ 0xFF]
                name = bytes(b ^ 0xFF for b in index[o + 5:o + 5 + n]).decode("cp932")
                o += 5 + n
                e = YpfEntry(name, o, *_ENT.unpack_from(index, o))
                o += _ENT.size
                if e.offset + e.stored > size or e.packed > 1:
                    raise ValueError
                self.entries.append(e)
        except (ValueError, IndexError, struct.error, UnicodeDecodeError):
            raise ValueError(f"{self.path.name}：索引無法解析，可能已損壞或是不支援的變體") from None
        if o != end:
            raise ValueError(f"{self.path.name}：索引長度不符，可能是不支援的變體")
        self.by_name = {e.name.lower(): e for e in self.entries}

    def read(self, e: YpfEntry) -> bytes:
        with open(self.path, "rb") as f:
            f.seek(e.offset)
            data = f.read(e.stored)
        return zlib.decompress(data) if e.packed else data


def write_ypf(src: Ypf, repl: dict[str, bytes], out: Path) -> None:
    """以 src 為底輸出 out：repl {包內路徑: 新內容}。沒有替換時與原檔逐位元組相同。"""
    out = Path(out)
    tmp = out.with_name(out.name + ".tmp")
    shutil.copyfile(src.path, tmp)
    if repl:
        unknown = set(n.lower() for n in repl) - set(src.by_name)
        if unknown:
            tmp.unlink()
            raise KeyError(f"{src.path.name} 裡沒有 {sorted(unknown)}")
        with open(tmp, "r+b") as f:
            end = f.seek(0, 2)
            if src.patched:
                end -= len(MARK)
            for name, data in repl.items():
                e = src.by_name[name.lower()]
                stored = zlib.compress(data, 9) if e.packed else data
                f.seek(end)
                f.write(stored)
                f.seek(e.index_pos)
                f.write(_ENT.pack(e.kind, e.packed, len(data), len(stored), end, murmur2(stored)))
                end += len(stored)
            f.seek(end)
            f.write(MARK)
            f.truncate()
    tmp.replace(out)
