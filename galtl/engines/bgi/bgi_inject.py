# -*- coding: utf-8 -*-
"""
BGI 编译脚本（BurikoCompiledScriptVer1.00）译文回写
====================================================
代码区原样保留（长度不变，所以跳转偏移不用动），只重建字符串池，
再把每条 `0x03 <字符串偏移>` 的操作数改成新偏移。

字符串以「池内相对偏移」为 ID（与 bgi_bcs.parse 的 pool / _strings.tsv 一致）：

    from bgi_inject import strings, inject
    for off, text in strings(data): ...
    new = inject(data, {0x1234: "译文"}, encoding="cp932", charmap=None)

encoding / charmap 见 README「中文显示」：默认 cp932，charmap 用于把
CP932 里没有的简体字替换成借用字形。
"""
import struct

from . import bgi_bcs


def strings(data):
    """[(池内偏移, 文本)]，按池顺序。"""
    return [(o, bgi_bcs.decode(raw)) for o, raw in bgi_bcs.parse(data)["pool"]]


def inject(data, translations, encoding="cp932", charmap=None):
    """返回回写后的脚本 bytes。translations: {池内偏移: 新文本}，没给的串保持原字节。"""
    info = bgi_bcs.parse(data)
    pool, base, strtab = info["pool"], info["base"], info["strtab"]
    unknown = set(translations) - {o for o, _ in pool}
    if unknown:
        raise bgi_bcs.BcsError(f"不存在的字符串偏移: {sorted(hex(o) for o in unknown)}")

    # 池开头到第一个串之间的字节（通常为空）原样保留，第一个串的偏移因此不变
    first = pool[0][0] if pool else strtab - base
    new_pool = bytearray(data[strtab:base + first])
    new_off = {}
    for o, raw in pool:
        if o in translations:
            text = translations[o]
            if charmap:
                text = text.translate(charmap)
            try:
                raw = text.encode(encoding)
            except UnicodeEncodeError as e:
                raise bgi_bcs.BcsError(
                    f"0x{o:X} 含 {encoding} 无法编码的字 {text[e.start:e.end]!r}") from None
            if b"\x00" in raw:
                raise bgi_bcs.BcsError(f"0x{o:X} 译文不能含 \\0")
        new_off[o] = (strtab - base) + len(new_pool)
        new_pool += raw + b"\x00"

    out = bytearray(data[:strtab])
    for coff, soff, _ in info["refs"]:
        struct.pack_into("<I", out, base + coff + 4, new_off[soff])
    return bytes(out + new_pool)
