"""MajiroArcV3.000 封包讀寫。

結構：魔數 16 位元組、檔數、檔名區偏移、資料區偏移（各 u32），接著每檔 16 位元組
(檔名雜湊 u64、偏移 u32、大小 u32)，索引依雜湊排序；檔名區是依索引順序、以 \\0 結尾的 CP932 字串；
資料依檔名順序連續存放（和索引順序不同）。
只做「替換既有檔案的內容」：索引順序、雜湊、檔名原樣保留，資料按原本的實體順序重排，
不改任何檔時重建結果與原檔逐位元組相同。
write_patch 另建只含改動檔的新封包（補丁用）：雜湊沿用原封包裡同名檔的值，所以不必知道雜湊演算法。
exe 以雜湊二分搜尋索引（bsearch，每筆 16 位元組），找不到才往下一個封包找，見 docs/locale-majiro.md。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

MAGIC = b"MajiroArcV3.000\0"
MARK = b"GALTL-PATCHED\0"  # 本工具產生的補丁封包附在檔尾；exe 只照索引的偏移讀，不看檔尾


@dataclass
class ArcEntry:
    name: str
    hash: int
    offset: int
    size: int


def read_index(path: Path) -> list[ArcEntry]:
    with open(path, "rb") as f:
        head = f.read(0x1C)
        if head[:16] != MAGIC:
            raise ValueError(f"{Path(path).name} 不是 MajiroArcV3.000 封包")
        count, name_off, data_off = struct.unpack_from("<III", head, 16)
        if not 0x1C + 16 * count <= name_off <= data_off:
            raise ValueError(f"{Path(path).name}：索引損壞")
        f.seek(0x1C)
        table = f.read(16 * count)
        names = f.read(data_off - name_off).split(b"\0")
    size = Path(path).stat().st_size
    out = []
    for i in range(count):
        h, off, n = struct.unpack_from("<QII", table, 16 * i)
        if off < data_off or off + n > size or i >= len(names):
            raise ValueError(f"{Path(path).name}：第 {i} 個檔案超出封包範圍，疑似損壞")
        out.append(ArcEntry(names[i].decode("cp932"), h, off, n))
    return out


def read(path: Path, e: ArcEntry) -> bytes:
    with open(path, "rb") as f:
        f.seek(e.offset)
        return f.read(e.size)


def write(src: Path, repl: dict[str, bytes], dst: Path) -> None:
    """以 src 為底重建封包到 dst；repl = {檔名: 新內容}。"""
    entries = read_index(src)
    unknown = set(repl) - {e.name for e in entries}
    if unknown:
        raise ValueError(f"封包裡沒有這些檔案：{sorted(unknown)}")
    with open(src, "rb") as f:
        f.seek(0x10)
        count, name_off, data_off = struct.unpack("<III", f.read(12))
        f.seek(0)
        head = bytearray(f.read(data_off))
        pos, bodies = data_off, []
        for i, e in sorted(enumerate(entries), key=lambda ie: ie[1].offset):
            size = len(repl[e.name]) if e.name in repl else e.size
            struct.pack_into("<II", head, 0x1C + 16 * i + 8, pos, size)
            bodies.append(e)
            pos += size
        tmp = Path(dst).with_name(Path(dst).name + ".tmp")
        with open(tmp, "wb") as out:
            out.write(head)
            for e in bodies:
                if e.name in repl:
                    out.write(repl[e.name])
                else:
                    f.seek(e.offset)
                    out.write(f.read(e.size))
    tmp.replace(dst)


def is_patched(path: Path) -> bool:
    with open(path, "rb") as f:
        f.seek(0, 2)
        if f.tell() < len(MARK):
            return False
        f.seek(-len(MARK), 2)
        return f.read() == MARK


def write_patch(files: list[tuple[str, int, bytes]], dst: Path) -> None:
    """新封包：files = [(檔名, 雜湊, 內容)]。索引依雜湊排序（exe 用二分搜尋）、資料依檔名排序，檔尾加 MARK。"""
    files = sorted(files, key=lambda f: f[1])
    blob = b"".join(n.encode("cp932") + b"\0" for n, _, _ in files)
    name_off = 0x1C + 16 * len(files)
    pos = data_off = name_off + len(blob)
    offs = {}
    for n, _, body in sorted(files, key=lambda f: f[0]):
        offs[n] = pos
        pos += len(body)
    table = b"".join(struct.pack("<QII", h, offs[n], len(b)) for n, h, b in files)
    Path(dst).write_bytes(MAGIC + struct.pack("<III", len(files), name_off, data_off) + table + blob
                          + b"".join(b for _, _, b in sorted(files, key=lambda f: f[0])) + MARK)
