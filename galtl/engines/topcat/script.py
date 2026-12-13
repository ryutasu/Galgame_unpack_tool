"""解壓後的 .TCT：找出台詞單元、寫回譯文。區塊與項目格式見 tct_script.py 開頭的說明。

一個區塊 = 原始碼一行；顯示時一個文字區塊就是對話框裡的一行。
    「【名字】」獨佔一塊        說話人，套到後面的台詞
    「ＭＥＳ」獨佔一塊          旁白開頭（不顯示名字）
    `11 VO\\...` 資源區塊        語音，套到下一句
    以 BG 開頭的字串參數        背景（推測：區塊第一個項目是 BGxx 字串）
台詞單元 = 一個說話人（或旁白）標記後面、行號連續的文字區塊；譯文以換行分回各區塊。
注音（`0f <長度> 00 00 讀音 00 00 漢字 00`）抽取時只留漢字；那一行有譯文時整段換成一個文字項目，注音就不再顯示。
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field

from .tct_script import ARG_RES, ARG_TEXT, MSG_TAIL_PREFIX, NOISE_TEXT, bad_text, tokenize

SPEAKER = re.compile(r"^【(.{1,12})】$")
BG = re.compile(r"^BG\d")
PAD = "　"  # 譯文行數比原文少時，多出的行填全形空白（原檔也有只放全形空白的行）


@dataclass
class Line:
    off: int          # 區塊起點（含 4 位元組區塊頭）
    lineno: int
    start: int        # 要替換的範圍（相對於區塊載荷）
    end: int
    text: str


@dataclass
class Unit:
    lines: list[Line]
    speaker: str = ""
    tag_off: int = -1     # 說話人區塊的位置（-1 = 沒有）
    voice: str = ""
    bg: str = ""
    ruby: bool = False

    @property
    def text(self) -> str:
        return "\n".join(ln.text for ln in self.lines)


@dataclass
class Script:
    raw: bytes
    blocks: list[tuple[int, int, int]] = field(default_factory=list)   # (位置, 大小, 行號)
    units: list[Unit] = field(default_factory=list)
    tags: dict[int, str] = field(default_factory=dict)                 # 說話人區塊位置 → 名字


def blocks(raw: bytes) -> list[tuple[int, int, int]]:
    out, off = [], 4
    while off + 4 <= len(raw):
        sz, line = struct.unpack_from("<HH", raw, off)
        if sz < 4 or off + sz > len(raw):
            break  # 檔尾：最後一塊在封包裡就被截短了（原檔如此），不碰
        out.append((off, sz, line))
        off += sz
    return out


def _text_span(payload: bytes) -> tuple[int, int, str, bool] | None:
    """區塊裡顯示用的文字範圍：(起, 迄, 文字, 有注音)。不是台詞區塊回傳 None。"""
    body = payload
    if len(payload) >= 10 and payload[0] in (ARG_TEXT, ARG_RES) and payload[-10:-4] == MSG_TAIL_PREFIX:
        body = payload[:-10]
    if ARG_TEXT not in body:
        return None
    items, ok = tokenize(body)
    if not ok:
        return None
    pos, spans = 0, []
    for it in items:
        spans.append((pos, pos + len(it.raw), it))
        pos += len(it.raw)
    keep = [i for i, (_, _, it) in enumerate(spans) if it.kind == "text"]
    if not keep:
        return None
    a, b = keep[0], keep[-1]
    # 開頭若是注音（0f 指令＋讀音＋漢字），一併納入
    while a >= 3 and spans[a - 1][2].kind == "str" and spans[a - 2][2].kind == "ruby" and spans[a - 3][2].op == 0x0F:
        a -= 3
    while b + 3 < len(spans) and spans[b + 1][2].kind == "cmd" and spans[b + 1][2].op == 0x0F \
            and spans[b + 2][2].kind == "ruby" and spans[b + 3][2].kind == "str":
        b += 3  # 行尾的注音
    text, ruby, i = "", False, a
    while i <= b:
        it = spans[i][2]
        if it.kind == "text":
            text += it.val
            i += 1
        elif it.kind == "cmd" and it.op == 0x0F and i + 2 <= b and spans[i + 1][2].kind == "ruby" \
                and spans[i + 2][2].kind == "str":
            text += spans[i + 2][2].val
            ruby = True
            i += 3
        else:
            return None  # 文字中間夾著別的東西（條件式等），不動
    if bad_text(text):
        return None
    return spans[a][0], spans[b][1], text, ruby


def _first_str(payload: bytes) -> str:
    if payload[:1] != b"\0":
        return ""
    j = payload.find(b"\0", 1)
    return payload[1:j].decode("cp932", "replace") if j > 0 else ""


def parse(raw: bytes) -> Script:
    sc = Script(raw, blocks(raw))
    cur: Unit | None = None
    speaker, tag_off, voice, bg = "", -1, "", ""

    def close():
        nonlocal cur
        if cur and cur.lines:
            sc.units.append(cur)
        cur = None

    for off, sz, lineno in sc.blocks:
        payload = raw[off + 4:off + sz]
        span = _text_span(payload)
        if span is None:
            close()
            if payload[:1] == bytes([ARG_RES]):
                j = payload.find(b"\0", 4)
                name = payload[4:j].decode("cp932", "replace") if j > 4 else ""
                if name.upper().startswith("VO\\"):
                    voice = name
            s = _first_str(payload)
            if BG.match(s):
                bg = s
            continue
        start, end, text, ruby = span
        stripped = text.strip()
        m = SPEAKER.match(stripped)
        if m or (stripped and NOISE_TEXT.match(stripped)):
            close()
            speaker, tag_off = (m.group(1), off) if m else ("", -1)
            if m:
                sc.tags[off] = m.group(1)
            continue
        line = Line(off, lineno, start, end, text)
        if cur is None or cur.lines[-1].lineno + 1 != lineno:
            close()
            cur = Unit([], speaker, tag_off, voice, bg)
            speaker, tag_off, voice = "", -1, ""
        cur.lines.append(line)
        cur.ruby |= ruby
    close()
    return sc


def split_lines(target: str, n: int) -> tuple[list[str], bool]:
    """譯文分成 n 行；回傳 (各行, 是否有行被併掉)。少的補全形空白，多的併到最後一行。"""
    parts = target.replace("\r", "").split("\n")
    over = len(parts) > n
    if over:
        parts = parts[:n - 1] + ["".join(parts[n - 1:])]
    return parts + [PAD] * (n - len(parts)), over


def _text_item(b: bytes) -> bytes:
    if len(b) > 0xFFFF:
        raise ValueError("一行譯文太長")
    return bytes([ARG_TEXT]) + struct.pack("<H", len(b)) + b


def rebuild(raw: bytes, repl: dict[int, bytes]) -> tuple[bytes, dict[int, int]]:
    """repl：{區塊位置: 該區塊的新載荷}。回傳 (新腳本, {舊區塊位置: 新區塊位置})。"""
    out = bytearray(raw[:4])
    moved = {}
    last = 4
    for off, sz, line in blocks(raw):
        moved[off] = len(out)
        payload = repl.get(off)
        if payload is None:
            out += raw[off:off + sz]
        else:
            if len(payload) + 4 > 0xFFFF:
                raise ValueError(f"第 {line} 行譯文太長")
            out += struct.pack("<HH", len(payload) + 4, line) + payload
        last = off + sz
    out += raw[last:]
    return bytes(out), moved


def apply(sc: Script, repl: dict[int, str], names: dict[str, str], encode) -> tuple[bytes, dict[int, int], list[int]]:
    """repl：{單元序號: 譯文}；names：{原名: 譯名}。回傳 (新腳本, 區塊位置對照, 行數超過原文的單元序號)。"""
    raw = sc.raw
    new: dict[int, bytes] = {}
    over = []

    def put(off, start, end, b):
        sz = struct.unpack_from("<H", raw, off)[0]
        p = raw[off + 4:off + sz]
        new[off] = p[:start] + _text_item(b) + p[end:]

    for k, t in repl.items():
        u = sc.units[k]
        parts, o = split_lines(t, len(u.lines))
        if o:
            over.append(k)
        for ln, s in zip(u.lines, parts):
            if s != ln.text:
                put(ln.off, ln.start, ln.end, encode(s))
    for off, name in sc.tags.items():
        if name in names:
            sz = struct.unpack_from("<H", raw, off)[0]
            span = _text_span(raw[off + 4:off + sz])
            put(off, span[0], span[1], encode(f"【{names[name]}】"))
    if not new:
        return raw, {}, over
    out, moved = rebuild(raw, new)
    return out, moved, over
