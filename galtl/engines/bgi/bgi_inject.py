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

    # 按 \0 切出池里的每一段（含空字串），逐段重写；空字串和非文本串原样保留
    segs = data[strtab:].split(b"\x00")
    new_pool, new_off, pos = bytearray(), {}, strtab - base
    for k, raw in enumerate(segs):
        o = pos
        pos += len(raw) + 1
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
        new_pool += raw if k == len(segs) - 1 else raw + b"\x00"

    out = bytearray(data[:strtab])
    for coff, soff, _ in info["refs"] + info["erefs"]:
        struct.pack_into("<I", out, base + coff + 4, new_off[soff])
    return bytes(out + new_pool)


def missing(text, encoding="cp932", charmap=None):
    """套用 charmap 後仍無法以 encoding 表示的字（去重、保持順序）。"""
    if charmap:
        text = text.translate(charmap)
    return "".join(dict.fromkeys(c for c in text if not _encodable(c, encoding)))


def _encodable(c, encoding):
    try:
        c.encode(encoding)
        return True
    except UnicodeEncodeError:
        return False


def _cp932_kanji():
    """可借的 CP932 漢字，依借用優先序：IBM/NEC 擴充漢字 → 第二水準由後往前 → 第一水準由後往前。"""
    def scan(leads, lo=(0, 0)):
        out = []
        for lead in leads:
            for trail in range(0x40, 0xFD):
                if trail == 0x7F or (lead, trail) < lo:
                    continue
                try:
                    c = bytes((lead, trail)).decode("cp932")
                except UnicodeDecodeError:
                    continue
                if len(c) == 1 and "\u4e00" <= c <= "\u9fff":
                    out.append(c)
        return out
    level1 = scan(range(0x88, 0x99), (0x88, 0x9F))
    level2 = scan(range(0x98, 0xEB), (0x98, 0x9F))
    level1 = [c for c in level1 if c not in set(level2)]
    order = scan((0xFA, 0xFB, 0xFC, 0xED, 0xEE)) + level2[::-1] + level1[::-1]
    return list(dict.fromkeys(order))


def build_charmap(texts, encoding="cp932"):
    """依譯文產生借字表 {缺字: 借用的 CP932 漢字}。

    texts 要包含所有會顯示的文字（原文 + 譯文），借用碼位不會和其中任何字衝突；
    遊戲字型必須重製，把借用碼位畫成真正的字（見 charmap_table）。
    """
    used = set("".join(texts))
    need = [c for c in dict.fromkeys("".join(texts)) if not _encodable(c, encoding)]
    free = (c for c in _cp932_kanji() if c not in used)
    cmap = {}
    for c in need:
        b = next(free, None)
        if b is None:
            raise bgi_bcs.BcsError(f"CP932 可借碼位不足，還缺 {len(need) - len(cmap)} 字")
        cmap[c] = b
    return cmap


def charmap_table(cmap):
    """給字型重製用的 TSV：真正的字、其 Unicode、借用字、借用字的 Unicode 與 CP932 碼。

    遊戲以 CP932 繪字時，Windows 會查借用字 Unicode 的字形，所以字型要在那個 Unicode 位置畫真正的字。"""
    rows = ["char\tunicode\tborrowed\tborrowed_unicode\tcp932"]
    rows += [f"{c}\tU+{ord(c):04X}\t{b}\tU+{ord(b):04X}\t{b.encode('cp932').hex().upper()}"
             for c, b in cmap.items()]
    return "\n".join(rows) + "\n"
