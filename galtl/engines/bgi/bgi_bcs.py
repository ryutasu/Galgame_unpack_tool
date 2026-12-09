# -*- coding: utf-8 -*-
"""BurikoCompiledScriptVer1.00 剧本解析：字符串池、0x03 引用（含空字串）与类型判断。

文件结构
    0x00  0x1C   magic "BurikoCompiledScriptVer1.00\\0"
    0x1C  u32    header_size   -> 代码区起点 = 0x1C + header_size
    代码区       dword 记录流，结尾 0xF9 0xF4
    字符串池     CP932 明文，\\0 结尾

记录
    0x7F <池基址> <行号>   行号信息（3 个 dword）
    0x03 <字符串偏移>      引用字符串池中的一个字符串（2 个 dword）

上游的章节表 / 选项分析命令行工具（bgi_vm.py、verify.py 与本档的汇总输出）已移除，见 git 历史。
"""
import re
import struct

MAGIC = b"BurikoCompiledScriptVer1.00\x00"
OP_LINE = 0x7F
OP_STR = 0x03

ASCII_IDENT = re.compile(rb"^[A-Za-z0-9_.\-+/~!@#$%^&*()\[\]{}<>,;:=|\\ ]+$")
INCLUDE_EXT = (b".bss", b".bsb", b".bcs", b".h")


class BcsError(Exception):
    pass


# ---------------------------------------------------------------- 解析
def find_strtab(data, base):
    """投票法定位字符串池：代码区里所有 `0x7F <v>` 的 v 取众数。"""
    votes = {}
    for off in range(base, len(data) - 8, 4):
        a, b = struct.unpack_from("<II", data, off)
        if a == OP_LINE and 0 < b < len(data) - base:
            votes[b] = votes.get(b, 0) + 1
    if not votes:
        raise BcsError("找不到 0x7F 行号指令，无法定位字符串池")
    return max(votes.items(), key=lambda kv: kv[1])[0]


def parse(path):
    """path 可以是文件路径，也可以直接给 bytes（回写时用）。"""
    data = path if isinstance(path, bytes) else open(path, "rb").read()
    if not data.startswith(MAGIC):
        raise BcsError("不是 BurikoCompiledScriptVer1.00")
    hdr = struct.unpack_from("<I", data, 0x1C)[0]
    base = 0x1C + hdr
    if base >= len(data):
        raise BcsError("header_size 越界")
    st = find_strtab(data, base)
    strtab = base + st

    # --- 字符串池 ---
    pool = []          # [(rel_offset, raw_bytes)]
    starts = {}
    empties = set()    # 空字串的起點（连续 \0），也会被 0x03 引用
    i = strtab
    while i < len(data):
        if data[i] == 0:
            if i == strtab or data[i - 1] == 0:
                empties.add(i - base)
            i += 1
            continue
        j = data.find(b"\x00", i)
        if j < 0:
            j = len(data)
        pool.append((i - base, data[i:j]))
        starts[i - base] = len(pool) - 1
        i = j + 1

    # --- 指令流 ---
    refs = []          # [(code_offset, str_offset, line)]
    erefs = []         # 指向空字串的引用，格式同 refs（回写时也要改偏移）
    line = 0
    off = base
    end = strtab - 4
    while off <= end:
        a = struct.unpack_from("<I", data, off)[0]
        if a == OP_LINE and off + 12 <= strtab:
            b, c = struct.unpack_from("<II", data, off + 4)
            if b == st:
                line = c
                off += 12
                continue
        if a == OP_STR and off + 8 <= strtab:
            b = struct.unpack_from("<I", data, off + 4)[0]
            if b in starts:
                refs.append((off - base, b, line))
                off += 8
                continue
            if b in empties:
                erefs.append((off - base, b, line))
                off += 8
                continue
        off += 4

    return {
        "data": data, "hdr": hdr, "base": base, "strtab": strtab,
        "st": st, "pool": pool, "refs": refs, "erefs": erefs,
    }


def decode(raw):
    try:
        return raw.decode("cp932")
    except UnicodeDecodeError:
        return raw.decode("cp932", "replace")


def classify(raw):
    low = raw.lower()
    if low.endswith(INCLUDE_EXT) or (b"." in raw and ASCII_IDENT.match(raw)
                                     and not raw.isdigit()):
        return "include"
    if ASCII_IDENT.match(raw):
        return "ident"
    return "text"
