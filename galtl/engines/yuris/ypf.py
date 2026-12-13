"""YU-RIS YPF 封包讀寫。純標準庫。

格式（小端；常數對照 shimamura-sakura/yuri 的 fileformat/ypf.py 與 GARbro ArcYPF，自行實作）
    檔頭 0x20：'YPF\\0' + u32 版本 + u32 檔案數 + u32 索引結尾偏移（含檔頭）+ 16 位元組 0
    索引每筆：u32 檔名雜湊 + u8 檔名長（XOR 0xFF 後再查換位表）+ 檔名（每位元組 XOR 0xFF，CP932）
              + u8 種類 + u8 是否 zlib 壓縮 + u32 原長 + u32 包內長 + u64 偏移 + u32 資料雜湊
    雜湊為 MurmurHash2（seed 0）：檔名雜湊算明文檔名，資料雜湊算包內（壓縮後）位元組。
    資料之間有亂數填充，所以 write_ypf 不重排：原檔整份照抄，改過的檔接在檔尾、只改索引欄位。
exe 怎麼讀（M.C.催眠研究，exe 是外殼，真正的引擎是附在檔尾 0x60000 起的 PE，位址以它的 0x400000 為基底）：
    0x456b60 登記封包：只看 'YPF\0'、版本（0x1DF 或 ≥0xEA）、檔案數（全部封包合計 < 100000、封包 < 100）
    0x45652f 建索引：從 0x20 讀「索引結尾偏移」那麼多位元組，只記每筆的檔名雜湊與欄位位置
    0x439300 讀檔：到該筆欄位讀 是否壓縮/原長/包內長/u64 偏移/雜湊，跳到偏移讀包內長
              （未壓縮時 0x439780 以 MurmurHash2 驗資料，壓縮時解壓失敗才驗）
    沒有檢查檔案大小、索引是否涵蓋全部資料或整體校驗，所以偏移可以指向檔尾追加的資料，檔尾多出位元組也無妨。
只支援版本 477 以上（64 位元偏移、MurmurHash2）；更舊或 500 版的換位表不同，detect 給低分不處理。
"""
from __future__ import annotations

import shutil
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

MAGIC = b"YPF\0"
LEGACY_MARK = b"GALTL-PATCHED\0"  # 舊版成品接在檔尾的標記，現改用旁邊的 galtl_patched.json；只留著認出舊成品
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
            f.seek(-len(LEGACY_MARK), 2)
            self.legacy_patched = f.read() == LEGACY_MARK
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
            if src.legacy_patched:
                end -= len(LEGACY_MARK)
            for name, data in repl.items():
                e = src.by_name[name.lower()]
                stored = zlib.compress(data, 9) if e.packed else data
                f.seek(end)
                f.write(stored)
                f.seek(e.index_pos)
                f.write(_ENT.pack(e.kind, e.packed, len(data), len(stored), end, murmur2(stored)))
                end += len(stored)
            f.truncate(end)
    tmp.replace(out)


def exe_problem(path: Path) -> str | None:
    """照 exe 讀封包的方式（見檔頭說明）檢查成品：版本、每筆資料在檔內、雜湊相符、壓縮的解得開且長度對。"""
    name = Path(path).name
    try:
        y = Ypf(path)
    except ValueError as e:
        return str(e)
    if y.version != 0x1DF and y.version < 0xEA:
        return f"{name}：版本 {y.version} 不是遊戲認得的版本"
    if len(y.entries) >= 100000:
        return f"{name}：檔案數 {len(y.entries)} 超過遊戲上限"
    with open(path, "rb") as f:
        for e in y.entries:
            f.seek(e.offset)
            data = f.read(e.stored)
            if murmur2(data) != e.hash:
                return f"{name}：{e.name} 的雜湊和內容不符，遊戲會判定損壞"
            if e.packed:
                try:
                    ok = len(zlib.decompress(data)) == e.size
                except zlib.error:
                    ok = False
                if not ok:
                    return f"{name}：{e.name} 解壓失敗或長度不符"
            elif e.stored != e.size:
                return f"{name}：{e.name} 未壓縮但兩個長度欄位不同"
    return None
