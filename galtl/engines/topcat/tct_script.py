# -*- coding: utf-8 -*-
"""操心術3 (TOPCAT) .TCT 脚本格式解析器 / 导出工具

================================ 文件结构 ================================

    [4 字节 文件头 = 0A 00 00 00]
    [块 × N]
    [4 字节 文件尾 = 00 00 | 00 02 等，含义未知]

================================ 块结构 ==================================

    [u16 块大小(含 4 字节块头, 小端)]
    [u16 源码行号]
    [载荷, 长度 = 块大小 - 4]

  块大小与行号经全语料验证：81 个文件、79720 个块可无残留地串起来，
  行号单调递增。块 = 源文件里的一行，一块里可以有若干条语句。

================================ 载荷 ====================================

    载荷 = 项* [ + 消息尾(仅 66/11 开头的块) ]

  项（按首字节判别）:
    0x00 <Shift-JIS 字节> 0x00     字符串 / 标识符
    0x01 <u32 小端>                整数
    0x02                           空参数 / 参数分隔
    0x63                           空参数（占位）
    0x05 0x06 0x16                 表达式里的单字节运算符
    0x66 <u16 长度> <数据>          文本（Shift-JIS），对话/旁白
    0x11 <u16 总长> <数据>          资源路径；数据 = 00 <路径> 00，总长=len+5
    其他 <u8 op> <u8 a> <u16 b>     4 字节命令（op, a, b）

  消息尾（块以 0x66 文本或 0x11 资源开头时，载荷最末 10 字节）:
    64 03 00 00 | 03 00 XX 00 | YY 00
    XX(1 字节有效)、YY 为两个小整数，语义未定（推测为显示/演出参数）。

================================ 已知命令位 ==============================

    0x64 a=3 b=0    消息/语音语句的终结（每个对话行都有）
    0x03 a=0 b=XX   消息属性（XX 同上）
    0x0f a=0x1d     注音(ルビ)：后面紧跟 无标签读法串 + 00 标签原字串
    0x3b / 0x3a     系统/UI 调用（INIT.TCT 里配合标识符 TALK_WIN/BAT/
                    STATUS/STITLE/EP/WCOLOR/ＭＥＳ 使用）
    0x11 亦可作 4 字节命令出现（b 常为 0xff / 0x0736 等）

================================ 用法 ====================================

    python tct_script.py [TCT 通配符] [输出目录] [--tsv]

    默认输出 _scenario.md（汇总正文）+ 每个 TCT 的逐块转储；
    --tsv 额外再写一份 _dialogue.txt（<文件>	L<行号>	<说话人：台词>），
    便于按行号对照原文或导入翻译工具。

================================ 逆向备注 ================================

  以下来自对 操心術３.exe 的 Ghidra 静态分析（地址为 imagebase 0x400000）:

  * 引擎不把 .TCT 当扁平字节码执行，而是**先解析成 token 数组**再校验/执行；
    FUN_00401370 就是对 token 数组做表达式与括号配对的校验器，
    它用的运行时类型码是 1/3/5/6/0xc/0x10/0x11（与文件里的标签字节不是一套）。
  * `00 <str> 00` 是**标识符**，运行时由 FUN_00402e40(name, 0, 0) 解析成整数。
    实例：WCOLOR 取 0~4 时对应 5 种配色（0xffffff / 0xdbf9ff / ...）；
    TALK_WIN 是在 FUN_004138a0 里绘制对话窗时读取的 UI 布局块。
    数据侧统计也印证：高频标识符是 NM/LP/FA/WI/QU/WHITE/DR 这类枚举，
    真正的资源只有 `11` 路径项（全部为 VO\\ 语音）。
  * 容器层：FUN_004313a0 处理 UNPK/SPDC，FUN_00430a50 读 .TCD 目录；
    存档 SAVE\\SAVE000.DAT 也用同一容器（FUN_0041b4a0 校验 "TCTH" magic +
    "UNPK"），所以 TCD/TCT/TSD/SAV 是同一套封装。
  * 尚未定位到按操作码分派的跳转表：标签比较是零扩展后的 32 位比较，
    因此剩余 op 语义仍需进一步分析（从此处续做即可）。
"""

import glob
import os
import re
import struct
import sys

ARG_STR = 0x00
ARG_INT = 0x01
ARG_TEXT = 0x66
ARG_RES = 0x11
ARG_U32 = (ARG_INT, 0x10)      # 0x01 / 0x10 均为 "op + u32"
ARG_NULL = (0x02, 0x63)
ARG_OPER = (0x05, 0x06, 0x09, 0x0b, 0x16)   # 单字节运算符/辅助项

MSG_TAIL_PREFIX = bytes((0x64, 0x03, 0x00, 0x00, 0x03, 0x00))
TWO_BYTE_OPS = (0x0F,)          # 12 处注音块证明 0x0f 只带 1 个操作数字节


def _dec(raw):
    try:
        return raw.decode("cp932")
    except UnicodeDecodeError:
        return raw.decode("cp932", "replace")


class Item(object):
    __slots__ = ("kind", "val", "raw", "op", "a", "b")

    def __init__(self, kind, val=None, raw=b"", op=None, a=None, b=None):
        self.kind = kind
        self.val = val
        self.raw = raw
        self.op = op
        self.a = a
        self.b = b

    def __repr__(self):
        if self.kind == "cmd":
            return "cmd(%02x,%d,%d)" % (self.op, self.a, self.b)
        return "%s(%r)" % (self.kind, self.val)


def _is_sjis_lead(b):
    return 0x81 <= b <= 0x9F or 0xE0 <= b <= 0xEF


def _read_item(p, i):
    """返回 (Item, next_index) 或 None。只处理非命令项。"""
    n = len(p)
    b = p[i]
    if b == ARG_STR:
        j = p.find(b"\0", i + 1)
        if j < 0:
            return None
        if j == i + 1 and j + 1 < n and _is_sjis_lead(p[j + 1]):
            # 空字符串 + Shift-JIS 起始字节 → 注音(ルビ)原文，无 0x00 标签
            k = p.find(b"\0", j + 2)
            if k > 0:
                try:
                    val = p[j + 1:k].decode("cp932")
                    return Item("ruby", val, p[i:k + 1]), k + 1
                except UnicodeDecodeError:
                    pass
        return Item("str", _dec(p[i + 1:j]), p[i:j + 1]), j + 1
    if b in ARG_U32:
        if i + 5 > n:
            return None
        kind = "int" if b == ARG_INT else "u32"
        return Item(kind, struct.unpack_from("<I", p, i + 1)[0], p[i:i + 5]), i + 5
    if b == ARG_TEXT:
        if i + 3 > n:
            return None
        L = struct.unpack_from("<H", p, i + 1)[0]
        if i + 3 + L > n:
            return None
        return Item("text", _dec(p[i + 3:i + 3 + L]), p[i:i + 3 + L]), i + 3 + L
    if b == ARG_RES:
        if i + 3 > n:
            return None
        L = struct.unpack_from("<H", p, i + 1)[0]
        if L < 3 or i + L > n:
            return None
        body = p[i + 3:i + L]
        if body[:1] == b"\0":
            return Item("res", _dec(body[1:].split(b"\0")[0]), p[i:i + L]), i + L
        return Item("res", None, p[i:i + L]), i + L
    if b in ARG_NULL:
        return Item("null", b, p[i:i + 1]), i + 1
    if b in ARG_OPER:
        return Item("oper", b, p[i:i + 1]), i + 1
    return None


def tokenize(p):
    """把载荷切成项序列。返回 (items, ok)。"""
    n = len(p)
    failed = set()

    def dfs(i):
        if i == n:
            return []
        if i in failed:
            return None
        remain = n - i
        if remain == 4:                      # 结尾正好 4 字节 → 必为命令
            op, a = p[i], p[i + 1]
            b = struct.unpack_from("<H", p, i + 2)[0]
            return [Item("cmd", op=op, a=a, b=b, raw=p[i:i + 4])]
        r = _read_item(p, i)                 # 先试非命令项
        if r is not None:
            it, ni = r
            rest = dfs(ni)
            if rest is not None:
                return [it] + rest
        # 少数操作码为 2 字节 [op][u8]（0x0f 已由注音块直接证实），优先尝试
        if p[i] in TWO_BYTE_OPS and i + 2 <= n:
            rest = dfs(i + 2)
            if rest is not None:
                return [Item("cmd", op=p[i], a=p[i + 1], b=0, raw=p[i:i + 2])] + rest
        for width in (4, 2):                 # 再试 4 / 2 字节命令
            if i + width > n:
                continue
            rest = dfs(i + width)
            if rest is not None:
                op = p[i]
                a = p[i + 1] if width >= 2 else 0
                b = struct.unpack_from("<H", p, i + 2)[0] if width >= 4 else 0
                return [Item("cmd", op=op, a=a, b=b, raw=p[i:i + width])] + rest
        if remain <= 3:                      # 末尾残留字节
            return [Item("raw", p[i:].hex(" "), p[i:])]
        failed.add(i)
        return None

    r = dfs(0)
    if r is None:
        return [Item("raw", p.hex(" "), p)], False
    return r, True


class Block(object):
    __slots__ = ("line", "payload", "items", "ok", "msg", "flags")

    def __init__(self, line, payload):
        self.line = line
        self.payload = payload
        self.msg = None
        self.flags = None
        body = payload
        if len(payload) >= 10 and payload[0] in (ARG_TEXT, ARG_RES) \
                and payload[-10:-4] == MSG_TAIL_PREFIX:
            self.flags = (struct.unpack_from("<H", payload, -4)[0],
                          struct.unpack_from("<H", payload, -2)[0])
            body = payload[:-10]
        self.items, self.ok = tokenize(body)
        for it in self.items:
            if it.kind == "text":
                self.msg = it.val

    @property
    def strings(self):
        return [it.val for it in self.items if it.kind == "str"]

    @property
    def resources(self):
        return [it.val for it in self.items if it.kind == "res"]

    @property
    def texts(self):
        return [it.val for it in self.items if it.kind == "text"]


def read_blocks(path):
    data = open(path, "rb").read()
    out = []
    off = 4
    while off + 4 <= len(data):
        sz, lin = struct.unpack_from("<HH", data, off)
        if sz < 4 or off + sz > len(data):
            break
        out.append(Block(lin, data[off + 4:off + sz]))
        off += sz
    return out


# ----------------------------------------------------------------- 导出

# 纯全角/半角字母数字的文本项是引擎内部标记（本作大量出现「ＭＥＳ」），不是台词
NOISE_TEXT = re.compile(r"^[A-Za-z0-9_\-Ａ-Ｚａ-ｚ０-９]+$")
SPEAKER_TAG = re.compile(r"^【(.{1,12})】$")

KIND_TAG = {"text": "MSG", "str": "STR", "res": "RES", "int": "INT",
            "u32": "U32", "null": "---", "oper": "OP ", "cmd": "CMD",
            "raw": "RAW", "ruby": "RUBY"}


def fmt_item(it):
    if it.kind == "cmd":
        note = "   ; 注音(ルビ)" if (it.op == 0x0F and it.a == 0x1D) else ""
        return "CMD  op=0x%02x a=%d b=%d%s" % (it.op, it.a, it.b, note)
    if it.kind in ("int", "u32"):
        return "%s  %d (0x%x)" % (KIND_TAG[it.kind], it.val, it.val)
    if it.kind == "null":
        return "---"
    if it.kind == "oper":
        return "OP   0x%02x" % it.val
    if it.kind == "raw":
        return "RAW  %s" % it.val
    if it.kind == "res":
        return 'RES  "%s"' % it.val
    return '%s  "%s"' % (KIND_TAG[it.kind], it.val)


def bad_text(t):
    """控制字符 / 私用区字符 = 资源路径或二进制串被当成文本，丢弃。"""
    return any((ord(c) < 0x20 and c != "\n") or 0xE000 <= ord(c) <= 0xF8FF for c in t)


def lines_of(blocks):
    """把块流还原成「说话人 + 台词」的行。

    一个块 = 源文件一行，但未必是一行台词：注音会把一句拆成
    `text` + `cmd 0x0f` + `ruby` + `str`，说话人又单独占一块。规则：

      * `str`（汉字本体）与 `text` 拼接，`ruby`（假名读音）丢弃；
      * `【X】` 独占一块 = 说话人标签，挂到后面的正文上；
      * 以全角空格「　」开头的块 = 上一行的续行，直接拼回去；
      * 纯 ASCII 标识符 / 资源名（`BG02_0_120`、`REIO_0220000`、`ＭＥＳ`）丢弃。
    """
    out, cur = [], None
    for b in blocks:
        text = "".join(it.val for it in b.items
                       if it.kind in ("text", "str") and not bad_text(it.val))
        if not text or NOISE_TEXT.match(text.strip()):
            continue
        m = SPEAKER_TAG.match(text.strip())
        if m:
            if cur and cur["text"]:
                out.append(cur)
            cur = {"line": b.line, "speaker": m.group(1), "text": ""}
            continue
        if cur and (cur["text"] == "" or text.startswith("\u3000")):
            cur["text"] += text
            continue
        if cur:
            out.append(cur)
        cur = {"line": b.line, "speaker": None, "text": text}
    if cur and cur["text"]:
        out.append(cur)
    return out


def write_md(path, sections, nblocks, nbad, game=""):
    """汇总版：目录 + 每文件全文（说话人合并成「名字：台词」）。"""
    total = sum(len(rows) for _, rows in sections)
    L = ["# %s　剧本汇总" % (game or "剧本"), "",
         "> 源：`TXT/*.TCT`　·　%d 个文件　·　%d 块（未能完全切分 %d）　·　台词 **%d** 行"
         % (len(sections), nblocks, nbad, total),
         "> 文本按块还原：`【说话人】` 标签挂到后面的正文；以全角空格（　）开头的块是上一行的续行；"
         "注音只保留汉字本体。", "",
         '<a id="toc"></a>', "", "## 目录", "",
         "| 文件 | 台词行 |", "|:--|--:|"]
    for base, rows in sections:
        L.append("| [%s](#%s) | %d |" % (base, base.lower(), len(rows)))
    for base, rows in sections:
        L += ["", '<a id="%s"></a>' % base.lower(), "", "## %s" % base, ""]
        for r in rows:
            say = ("%s：%s" % (r["speaker"], r["text"])) if r["speaker"] else r["text"]
            L.append(say)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(L) + "\n")


def dump_file(path, out):
    blocks = read_blocks(path)
    w = out.write
    w("; %s   %d 块\n" % (os.path.basename(path), len(blocks)))
    for blk in blocks:
        lines = [fmt_item(it) for it in blk.items]
        if not lines:
            lines = ["(空)"]
        if blk.flags is not None:
            lines[-1] += "   flags=(%d,%d)" % blk.flags
        for s in lines:
            w("L%-5d %s\n" % (blk.line, s))
    if not blocks:
        w("; (空)\n")


def main(argv):
    want_tsv = "--tsv" in argv          # 额外导出 _dialogue.txt（按文件+行号的台词表）
    pos = [a for a in argv[1:] if not a.startswith("--")]
    pat = pos[0] if pos else "TXT/*.TCT"
    outdir = pos[1] if len(pos) > 1 else "SCRIPT"
    files = sorted(glob.glob(pat))
    if not files:
        print("没有匹配到文件:", pat)
        return 1
    if outdir:
        os.makedirs(outdir, exist_ok=True)
    nblocks = nbad = nmsg = 0
    dialogue, sections = [], []
    for fn in files:
        blocks = read_blocks(fn)
        nblocks += len(blocks)
        nbad += sum(1 for b in blocks if not b.ok)
        base = os.path.splitext(os.path.basename(fn))[0]
        rows = lines_of(blocks)
        nmsg += len(rows)
        for r in rows:
            say = ("%s：%s" % (r["speaker"], r["text"])) if r["speaker"] else r["text"]
            dialogue.append("%s\tL%d\t%s" % (base, r["line"], say))
        sections.append((base, rows))
        if outdir:
            dst = os.path.join(outdir, base + ".txt")
            with open(dst, "w", encoding="utf-8", newline="\n") as f:
                dump_file(fn, f)
        else:
            dump_file(fn, sys.stdout)
    if outdir:
        if want_tsv:
            with open(os.path.join(outdir, "_dialogue.txt"), "w",
                      encoding="utf-8", newline="\n") as f:
                f.write("\n".join(dialogue) + "\n")
        game = os.path.basename(os.path.dirname(os.path.abspath(outdir)))
        write_md(os.path.join(outdir, "_scenario.md"), sections, nblocks, nbad, game)
    print("文件 %d / 块 %d / 未能完全切分的块 %d / 台词行 %d → %s"
          % (len(files), nblocks, nbad, nmsg, outdir or "(stdout)"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
