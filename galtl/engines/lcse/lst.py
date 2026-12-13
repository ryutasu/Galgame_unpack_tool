"""Nexton LC-ScriptEngine 封包：資料檔（無副檔名，例如 lcsebody1、SoundPackSEVo）＋同名 .lst 索引。

.lst：u32 檔數，接著每檔 0x4C 位元組 {u32 偏移, u32 大小, 檔名 0x40, u32 類型}。
key = .lst 第 4 個位元組；檔數、偏移、大小與 key×0x01010101 XOR，檔名逐位元組與 key XOR
（等於 key 的位元組不動，0 結尾）。類型 0 LST、1 SNX、2 BMP、3 PNG、4 WAV、5 OGG；
只有 SNX 的內容整檔與 (key+1) XOR，其餘明文（同 GARbro ArcLST.cs 的 OpenNexton）。
只做「替換既有檔案的內容」：檔案順序、檔名、類型原樣保留，資料依原本的實體順序連續重排，
不改任何檔時重建結果與原檔逐位元組相同。
shortcut: 不能新增檔案，原封包資料之間若有空隙會被擠掉（verify 會報不一致）；遇到再補。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

TYPES = ("lst", "snx", "bmp", "png", "wav", "ogg")
SNX = 1
REC = 0x4C


@dataclass
class LstEntry:
    name: str      # 不含副檔名，CP932
    offset: int
    size: int
    type: int

    @property
    def file(self) -> str:
        """唯一名稱：檔名＋類型副檔名（同名不同類型的檔案在封包裡可以並存）。"""
        return f"{self.name}.{TYPES[self.type] if 0 <= self.type < len(TYPES) else self.type}"


def lst_path(body: Path) -> Path:
    return Path(str(body) + ".lst")


def read_index(body: Path) -> tuple[int, list[LstEntry]]:
    """回傳 (key, 檔案清單)；不是這種封包或索引損壞時丟 ValueError。"""
    body = Path(body)
    lst = lst_path(body).read_bytes()
    if len(lst) < 4 or not lst[3]:
        raise ValueError(f"{body.name}.lst 不是 LC-ScriptEngine 索引")
    key = lst[3]
    k4 = key * 0x01010101
    count = struct.unpack_from("<I", lst)[0] ^ k4
    if not 0 < count or 4 + count * REC > len(lst):
        raise ValueError(f"{body.name}.lst：檔數不合理，不是 LC-ScriptEngine 索引")
    size = body.stat().st_size
    out = []
    for i in range(count):
        o = 4 + i * REC
        off, n = (x ^ k4 for x in struct.unpack_from("<II", lst, o))
        raw = bytes(b ^ key if b != key else b for b in lst[o + 8:o + 0x48].split(b"\0")[0])
        if not raw or off + n > size:
            raise ValueError(f"{body.name}.lst：第 {i} 個檔案超出封包範圍，疑似損壞")
        try:
            name = raw.decode("cp932")
        except UnicodeDecodeError:
            raise ValueError(f"{body.name}.lst：第 {i} 個檔名無法解讀，疑似損壞") from None
        out.append(LstEntry(name, off, n, struct.unpack_from("<i", lst, o + 0x48)[0]))
    return key, out


def _xor(data: bytes, key: int) -> bytes:
    return bytes(b ^ key for b in data)


def read(body: Path, e: LstEntry, key: int) -> bytes:
    with open(body, "rb") as f:
        f.seek(e.offset)
        data = f.read(e.size)
    return _xor(data, (key + 1) & 0xFF) if e.type == SNX else data


def layout(entries: list[LstEntry], sizes: dict[int, int]) -> dict[int, int]:
    """依實體順序連續排放後的新偏移 {索引序號: 偏移}；sizes 為改了大小的檔 {索引序號: 新大小}。"""
    order = sorted(range(len(entries)), key=lambda i: entries[i].offset)
    pos = entries[order[0]].offset if order else 0
    out = {}
    for i in order:
        out[i] = pos
        pos += sizes.get(i, entries[i].size)
    return out


def write(src: Path, repl: dict[str, bytes], dst: Path) -> None:
    """以 src（＋src.lst）為底重建到 dst（＋dst.lst）；repl = {LstEntry.file: 明文新內容}。"""
    src, dst = Path(src), Path(dst)
    key, entries = read_index(src)
    by_file = {}
    for i, e in enumerate(entries):
        if e.file in repl and e.file in by_file:
            raise ValueError(f"{src.name}：封包裡有兩個 {e.file}，無法判斷要換哪一個")
        by_file[e.file] = i
    unknown = set(repl) - set(by_file)
    if unknown:
        raise ValueError(f"封包裡沒有這些檔案：{sorted(unknown)}")
    new = {by_file[f]: _xor(d, (key + 1) & 0xFF) if entries[by_file[f]].type == SNX else d
           for f, d in repl.items()}
    offs = layout(entries, {i: len(d) for i, d in new.items()})
    lst = bytearray(lst_path(src).read_bytes())
    k4 = key * 0x01010101
    for i, e in enumerate(entries):
        struct.pack_into("<II", lst, 4 + i * REC, offs[i] ^ k4, len(new[i]) ^ k4 if i in new else e.size ^ k4)
    tmp = dst.with_name(dst.name + ".tmp")
    with open(src, "rb") as f, open(tmp, "wb") as out:
        out.write(f.read(min(offs.values(), default=0)))
        for i in sorted(offs, key=offs.get):
            if i in new:
                out.write(new[i])
                continue
            f.seek(entries[i].offset)
            left = entries[i].size
            while left:
                chunk = f.read(min(left, 1 << 22))
                out.write(chunk)
                left -= len(chunk)
    tmp.replace(dst)
    lst_path(dst).write_bytes(lst)
