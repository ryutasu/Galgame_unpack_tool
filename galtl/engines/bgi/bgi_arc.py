# -*- coding: utf-8 -*-
"""
BGI / Ethornell .arc 封包读写
==============================
两种版本，头都是 12 字节 magic + u32 文件数，之后是索引，再之后是数据区：

    "PackFile    "  每条 32 字节 ：名字 16 + offset u32 + size u32 + 8 填充
    "BURIKO ARC20"  每条 128 字节：名字 96 + offset u32 + size u32 + 24 填充

offset 相对数据区起点（= 16 + 文件数 × 条目大小）。名字 CP932、\\0 结尾、无扩展名。

条目内容可能还有一层压缩/加密（DSC FORMAT 1.00、CompressedBG___、BSE 1.0），
本模块不解这一层，原样读写；kind() 用来辨认。打包时新放进去的文件不压缩。

另外，引擎会优先读游戏根目录里同名的散文件，测试译文时可以不重新封包。

    python bgi_arc.py x data.arc out_dir        解包
    python bgi_arc.py c new.arc in_dir [--v1]   打包（默认 ARC20）
"""
import os
import struct
import sys

V1 = (b"PackFile    ", 16, 32)
V2 = (b"BURIKO ARC20", 96, 128)
INNER = (b"DSC FORMAT 1.00", b"CompressedBG___", b"BSE 1.")


class ArcError(Exception):
    pass


def _index(head, total):
    """索引 bytes（至少含完整索引）+ 檔案總長 -> [(名字, 絕對偏移, 大小)]。"""
    ver = next((v for v in (V1, V2) if head.startswith(v[0])), None)
    if not ver:
        raise ArcError("不是 BGI .arc（magic 不符）")
    magic, nlen, esz = ver
    n = struct.unpack_from("<I", head, 12)[0]
    dbase = 16 + n * esz
    if dbase > total or dbase > len(head):
        raise ArcError("索引越界")
    out = []
    for i in range(n):
        e = 16 + i * esz
        name = head[e:e + nlen].split(b"\x00")[0].decode("cp932")
        off, size = struct.unpack_from("<II", head, e + nlen)
        if dbase + off + size > total:
            raise ArcError(f"{name}: 数据越界")
        out.append((name, dbase + off, size))
    return out


def read(data):
    """bytes -> [(名字, 内容 bytes)]，保持索引顺序。"""
    return [(n, data[o:o + s]) for n, o, s in _index(data, len(data))]


def index(path):
    """只讀索引，不載入資料：[(名字, 絕對偏移, 大小)]。大封包預覽時用。"""
    with open(path, "rb") as f:
        head = f.read(16)
        esz = V1[2] if head.startswith(V1[0]) else V2[2]
        if len(head) == 16:
            head += f.read(struct.unpack_from("<I", head, 12)[0] * esz)
    return _index(head, os.path.getsize(path))


def write(entries, v1=False):
    """[(名字, 内容)] -> .arc bytes。填充字节写 0。"""
    magic, nlen, esz = V1 if v1 else V2
    index, blob = bytearray(magic + struct.pack("<I", len(entries))), bytearray()
    for name, body in entries:
        raw = name.encode("cp932")
        if len(raw) >= nlen:
            raise ArcError(f"{name}: 名字超过 {nlen - 1} 字节")
        index += raw.ljust(nlen, b"\x00") + struct.pack("<II", len(blob), len(body))
        index += b"\x00" * (esz - nlen - 8)
        blob += body
    return bytes(index + blob)


def kind(body):
    """条目内层格式：'DSC FORMAT 1.00' 等 magic 字符串，没有则为 'raw'。"""
    return next((m.decode() for m in INNER if body.startswith(m)), "raw")


def main(argv):
    if len(argv) < 3 or argv[0] not in ("x", "c"):
        print(__doc__)
        return 1
    if argv[0] == "x":
        os.makedirs(argv[2], exist_ok=True)
        for name, body in read(open(argv[1], "rb").read()):
            open(os.path.join(argv[2], name), "wb").write(body)
            print(f"{name}\t{len(body)}\t{kind(body)}")
    else:
        names = sorted(os.listdir(argv[2]))
        entries = [(n, open(os.path.join(argv[2], n), "rb").read()) for n in names]
        open(argv[1], "wb").write(write(entries, v1="--v1" in argv))
        print(f"{len(entries)} 个文件 -> {argv[1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
