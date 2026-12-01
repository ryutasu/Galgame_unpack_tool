# -*- coding: utf-8 -*-
"""BGI 剧本记录流分析（辅助模块）。

背景
----
`bgi_bcs.py` 原来只按 4 字节扫描 `0x7F`（行号）和 `0x03`（字符串）两种
记录。实际的剧本 `.bcs` 是一串「dword 记录类型 + dword 操作数」：

    0x7F <字符串池基址> <源码行号>
    0x03 <字符串偏移>

菜单块在各作里逐字节一致：

    每项  10 0 04 0x20 11 2 4 03 <选项文本> 09 2
    收尾  3F 2 0x160

注意：引擎 exe 里的 `funcs_466450` 表是 **DSC 系统程序**（`DSC FORMAT 1.00`，
system.arc / sysprg.arc 里的 `ipl._bp`、`scrslct._bp` 等）的 VM，不是剧本
解释器；选项真正的分支语义在加密/压缩的 DSC 系统程序里。因此这里只做
**结构识别**：列出菜单块、选项，以及菜单之后出现的场景调用/跳转候选，
不臆造「第 n 项 → 某个场景」。

对外的两个函数：
    find_menus(info)        -> [menu, ...]
    menu_targets(info, m)   -> {"scenes": [...], "jumps": [...]}
"""
import struct

OP_LINE = 0x7F

# 菜单项模板
ITEM = (0x10, 0x00, 0x04, 0x20, 0x11, 0x02, 0x04, 0x03)
ITEM_LEN = 11              # dword 数
ITEM_STR_IDX = 8           # 选项文本偏移在模板中的下标
ITEM_TAIL = (0x09, 0x02)   # 模板最后两个 dword
MENU_OP = 0x3F


def code_words(info):
    """按 dword 取出代码区（不含字符串池）。"""
    data, base, strtab = info["data"], info["base"], info["strtab"]
    n = (strtab - base) // 4
    return list(struct.unpack_from("<%dI" % n, data, base))


def _decode(raw):
    try:
        return raw.decode("cp932")
    except UnicodeDecodeError:
        return raw.decode("cp932", "replace")


def _is_item(w, i):
    if i + ITEM_LEN > len(w):
        return False
    if tuple(w[i:i + 8]) != ITEM:
        return False
    return tuple(w[i + 9:i + 11]) == ITEM_TAIL


def find_menus(info):
    """识别菜单块。

    返回列表，每项：
        {"pos": 代码偏移, "line": 源码行号, "opts": [(stroff, text), ...],
         "menu_args": (a, b), "end": 菜单记录后的代码偏移}
    """
    w = code_words(info)
    pool = dict(info["pool"])
    menus = []
    i = 0
    while i < len(w):
        if not _is_item(w, i):
            i += 1
            continue
        j = i
        opts = []
        while _is_item(w, j):
            off = w[j + ITEM_STR_IDX]
            raw = pool.get(off)
            opts.append((off, _decode(raw) if raw is not None else ""))
            j += ITEM_LEN
        if not opts or j + 2 >= len(w) or w[j] != MENU_OP:
            i = j
            continue
        pos = i * 4
        line = _line_at(info, pos)
        menus.append({
            "pos": pos,
            "line": line,
            "opts": opts,
            "menu_args": (w[j + 1], w[j + 2]),
            "end": (j + 3) * 4,
        })
        i = j + 3
    return menus


def _line_at(info, pos):
    """pos 之前最近的一条 0x7F 行号（直接查记录，不依赖 refs）。"""
    w = code_words(info)
    st = info["st"]
    line = 0
    for k in range(0, min(pos // 4, len(w) - 2)):
        if w[k] == OP_LINE and w[k + 1] == st:
            line = w[k + 2]
    return line


def line_table(info):
    """[(代码起点, 代码终点, 行号)]，每个源码行的记录区间。"""
    w = code_words(info)
    st = info["st"]
    rows = []
    for i in range(len(w) - 2):
        if w[i] == OP_LINE and w[i + 1] == st:
            rows.append([i * 4, None, w[i + 2]])
    for k in range(len(rows) - 1):
        rows[k][1] = rows[k + 1][0]
    if rows:
        rows[-1][1] = len(w) * 4
    return rows


def line_of(info, pos):
    """pos 落在哪个源码行；返回 (行号, 起点, 终点)。"""
    for start, end, line in line_table(info):
        if start <= pos < end:
            return line, start, end
    return None, None, None


def find_switch(info, menu):
    """菜单的 dispatch：E1 0 <k> 30 <cond> <target>。

    返回 ({k: target}, dispatch 首条比较的代码偏移)。
    只取第一组完整的 0..n-1；后面的 E1 属于下一个菜单。
    """
    w = code_words(info)
    n = len(menu["opts"])
    found = {}
    first = None
    start = menu["end"] // 4
    for k in range(start, len(w) - 5):
        if len(found) >= n:
            break
        key = w[k + 2]
        if (w[k] == 0xE1 and w[k + 1] == 0 and key < n
                and key not in found and w[k + 3] == 0x30):
            if first is None:
                first = k * 4
            found[key] = w[k + 5]
    return found, first


def scan_range(info, a, b, known=None):
    """扫一个代码区间里的场景调用、3F 记录、跳转。

    - scenes: [(行号, 名称)]
    - flags:  [(值, 变量)]，来自 3F <值> <变量>
    - writes: [(变量, 值)]，来自 00 <变量> 00 <值> 20（选项差异写）
    - jumps:  [(源偏移, 目标偏移, 目标行号)]，来自 01/30/34
    """
    w = code_words(info)
    pool = dict(info["pool"])
    st = info["st"]
    scenes = []
    for coff, soff, line in info["refs"]:
        if not (a <= coff < b):
            continue
        raw = pool.get(soff)
        if raw is None:
            continue
        text = _decode(raw)
        if known is not None and text.lower() not in known:
            continue
        if text.isascii() and any(c.isalpha() for c in text):
            scenes.append((line, text))
    flags = []
    writes = []
    jumps = []
    for k in range(a // 4, min(b // 4, len(w) - 1)):
        v = w[k]
        if v == 0x3F and k + 2 < len(w):
            flags.append((w[k + 1], w[k + 2]))
        elif (v == 0x00 and k + 4 < len(w) and w[k + 2] == 0x00
              and w[k + 4] == 0x20 and w[k + 1] < 0x1000):
            writes.append((w[k + 1], w[k + 3]))
        elif v in (0x01, 0x30, 0x34) and k + 2 < len(w):
            tgt = w[k + 2] if v != 0x01 else w[k + 1]
            if 0 <= tgt < st:
                jumps.append((k * 4, tgt, _line_at(info, tgt)))
    return {"scenes": scenes, "flags": flags, "writes": writes,
            "jumps": jumps}


def _uniq(seq):
    out = []
    for x in seq:
        if x not in out:
            out.append(x)
    return out


def option_actions(info, menu, known=None):
    """每个选项的结构化动作：目标行、场景、flag 写入、跳转。"""
    sw, dispatch_pos = find_switch(info, menu)
    rows = []
    if not sw:
        return rows
    dispatch_line = _line_at(info, dispatch_pos) if dispatch_pos else None
    lines = line_table(info)
    for idx, (_, text) in enumerate(menu["opts"]):
        tgt = sw.get(idx)
        if tgt is None:
            rows.append({"index": idx + 1, "text": text, "target": None,
                         "line": None, "scenes": [], "flags": [],
                         "writes": [], "jumps": [], "hint": "",
                         "dispatch_line": dispatch_line})
            continue
        line, start, end = line_of(info, tgt)
        # 目标行没有场景时，顺着往下看两行
        scenes, flags, writes, jumps = [], [], [], []
        if start is not None:
            pos = next((n for n, r in enumerate(lines) if r[0] == start),
                       len(lines))
            for row in lines[pos:pos + 3]:
                r = scan_range(info, row[0], row[1], known)
                scenes += r["scenes"]
                flags += r["flags"]
                writes += r["writes"]
                jumps += r["jumps"]
                if scenes:
                    break
        hint = line_hint(info, line, known) if line else ""
        rows.append({"index": idx + 1, "text": text, "target": tgt,
                     "line": line, "scenes": _uniq(scenes),
                     "flags": _uniq(flags), "writes": _uniq(writes),
                     "jumps": _uniq(jumps), "hint": hint,
                     "dispatch_line": dispatch_line})
    return rows


def line_hint(info, line, known=None):
    """把源码行号翻成一行摘要：调用了哪个场景、写了什么变量、跳到哪里。

    `.bcs` 里没有源码文本，只有编译时写入的行号；这里按记录还原该行的内容。
    """
    w = code_words(info)
    st = info["st"]
    pool = dict(info["pool"])
    starts = [i for i in range(len(w) - 2)
              if w[i] == OP_LINE and w[i + 1] == st]
    for n, i in enumerate(starts):
        if w[i + 2] != line:
            continue
        end = starts[n + 1] if n + 1 < len(starts) else len(w)
        seg = w[i + 3:end]
        parts = []
        # 行首的跳转记录：目标行的内容往往就是一句跳转
        if len(seg) > 1 and seg[0] == 0x01 and seg[1] < st:
            parts.append("跳转 0x%X" % seg[1])
        elif len(seg) > 2 and seg[0] == 0x30 and seg[2] < st:
            parts.append("条件跳转 0x%X" % seg[2])
        for k in range(len(seg) - 1):
            v = seg[k]
            if v == 0x03 and k + 1 < len(seg):
                raw = pool.get(seg[k + 1])
                if raw is None:
                    continue
                text = _decode(raw)
                if known is not None and text.lower() in known:
                    parts.append("调用 %s" % text)
                elif text.isascii():
                    continue          # music / AllClear 这类命令名，不进摘要
                elif text:
                    parts.append("文本 %s" % text[:12])
            elif (v == 0x00 and k + 4 < len(seg) and seg[k + 2] == 0
                  and seg[k + 4] == 0x20 and seg[k + 1] < 0x1000):
                parts.append("变量 0x%X=%d" % (seg[k + 1], seg[k + 3]))
            elif v == 0x3F and k + 2 < len(seg):
                parts.append("3F 0x%X=%d" % (seg[k + 2], seg[k + 1]))
        parts = _uniq(parts)
        if parts:
            return "；".join(parts[:3])
        return ""
    return ""


def flag_conditions(info):
    """E1 <变量> <值> 30 <条件> <目标> -> [(变量, 值, 目标, 目标行)]。"""
    w = code_words(info)
    st = info["st"]
    out = []
    for k in range(len(w) - 5):
        if (w[k] == 0xE1 and w[k + 3] == 0x30
                and 0 <= w[k + 5] < st):
            out.append((w[k + 1], w[k + 2], w[k + 5],
                        _line_at(info, w[k + 5])))
    return out


def menu_targets(info, menu, known=None, max_scenes=4):
    """菜单之后出现的场景调用与跳转候选（不做真假判断）。

    - scenes: [(行号, 名称)]，按代码顺序，最多 max_scenes 个；
              给了 known 时只保留 known 里的名字（场景/流程脚本）
    - jumps:  [(跳转记录偏移, 目标偏移, 目标之前的行号)]
    """
    w = code_words(info)
    pool = dict(info["pool"])
    scenes = []
    for coff, soff, line in info["refs"]:
        if coff < menu["end"]:
            continue
        raw = pool.get(soff)
        if raw is None:
            continue
        text = _decode(raw)
        if known is not None and text.lower() not in known:
            continue
        if text.isascii() and any(c.isalpha() for c in text):
            scenes.append((line, text))
            if len(scenes) >= max_scenes:
                break
    # 0x01 <代码偏移> 形式：目标落在代码区内的，作为「跳转候选」
    st = info["st"]
    jumps = []
    start = menu["end"] // 4
    for k in range(start, min(len(w) - 1, start + 400)):
        if w[k] != 0x01:
            continue
        tgt = w[k + 1]
        if 0 <= tgt < st:
            jumps.append((k * 4, tgt, _line_at(info, tgt)))
        if len(jumps) >= 8:
            break
    return {"scenes": scenes, "jumps": jumps}