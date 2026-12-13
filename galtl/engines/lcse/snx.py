"""LC-ScriptEngine 編譯腳本 .SNX（已解 XOR 的明文）：解析、抽出可翻譯字串、換字串後重建。

結構：u32 指令數、u32 文字區長度、指令 ×12 位元組 {u32 op, u32 a, u32 b}、文字區 {u32 長度(含結尾), 位元組}…
文字只由 push 指令 (op 0x11, a=2, b=文字區偏移) 引用；換字串後重排文字區並改這些偏移即可。
系統呼叫 (op 0x0D, a=編號) 取用前面 push 的參數：
    44  顯示訊息：含 0x01 的字串是「說話人 0x01 內文 0x02 0x03 0x00」，同一呼叫的另一個 ASCII 字串是語音名
    93  選項：「選單分組 0x01 選項文字…」（沒有 0x01 時整串都是選項文字）
    77  系統對話框（內文、標題）
    30  字型名（例如 ＭＳ ゴシック）
    18  只 push 一個字串時是背景圖名
內文裡的 0x01 是換行；其他 0x20 以下的控制位元組以 <xx> 表示（例如變數 <04>…），寫回時還原。
"""
from __future__ import annotations

import re
import struct

PUSH, CALL = 0x11, 0x0D
MSG, CHOICE, DIALOG, FONT, BG = 44, 93, 77, 30, 18


def parse(raw: bytes) -> tuple[list[tuple[int, int, int]], list[int], list[bytes]]:
    """→ (指令, 各字串在文字區的偏移, 各字串位元組〔含結尾 0〕)。格式不符丟 ValueError。"""
    if len(raw) < 8:
        raise ValueError("檔案太短")
    n, text_len = struct.unpack_from("<II", raw)
    base = 8 + n * 12
    if base + text_len != len(raw):
        raise ValueError(f"表頭不符：8 + {n}×12 + {text_len} ≠ {len(raw)}")
    funcs = list(struct.iter_unpack("<III", raw[8:base]))
    offs, strs, p = [], [], base
    while p < len(raw):
        if p + 4 > len(raw):
            raise ValueError("文字區結尾不完整")
        ln = struct.unpack_from("<I", raw, p)[0]
        if p + 4 + ln > len(raw):
            raise ValueError("文字區字串超出檔尾")
        offs.append(p - base)
        strs.append(raw[p + 4:p + 4 + ln])
        p += 4 + ln
    return funcs, offs, strs


def decode(b: bytes) -> str:
    """控制位元組 → <xx>，其餘 CP932（控制位元組不會是 CP932 的第二位元組，可安全切開）。"""
    return "".join(f"<{c[0]:02x}>" if len(c) == 1 and c[0] < 0x20 else c.decode("cp932")
                   for c in re.split(rb"([\x00-\x1f])", b) if c)


def encode(s: str, enc=lambda t: t.encode("cp932")) -> bytes:
    return b"".join(bytes([int(p[1:3], 16)]) if re.fullmatch(r"<[01][0-9a-f]>", p) else enc(p)
                    for p in re.split(r"(<[01][0-9a-f]>)", s) if p)


def _safe(b: bytes) -> bool:
    try:
        return encode(decode(b)) == b
    except UnicodeError:
        return False


def _split(raw: bytes) -> tuple[bytes, bytes, bytes] | None:
    """「前段 0x01 內文 尾巴」→ (前段, 內文, 尾巴)；尾巴是結尾連續的 0x00/0x02/0x03。沒有 0x01 回傳 None。"""
    i = raw.find(b"\x01")
    if i < 0:
        return None
    body = raw[i + 1:]
    j = len(body)
    while j and body[j - 1] in (0, 2, 3):
        j -= 1
    return raw[:i], body[:j], body[j:]


def _body_text(b: bytes) -> str:
    return decode(b).replace("<01>", "\n")


def units(raw: bytes) -> list[dict]:
    """可翻譯的字串，依指令順序。每項 {i: 字串序號, kind: message|choice|dialog, text, head, voice, bg}；
    head 是說話人（message）或選單分組（choice）。另外 kind=font 的項目只供換字型用（text 是字型名）。"""
    funcs, offs, strs = parse(raw)
    by_off = {o: k for k, o in enumerate(offs)}
    out, pushes, bg = [], [], ""
    for op, a, b in funcs:
        if op == PUSH:
            if a == 2:
                if b not in by_off:
                    raise ValueError(f"push 指到不存在的字串偏移 {b}")
                pushes.append(by_off[b])
            continue
        if op != CALL:
            continue
        if a in (MSG, CHOICE):
            voice = "".join(strs[k].rstrip(b"\0").decode("ascii", "replace") for k in pushes
                            if b"\x01" not in strs[k] and all(c < 0x80 for c in strs[k])) if a == MSG else ""
            for k in pushes:
                s = strs[k]
                sp = _split(s)
                if sp is None and a == MSG:
                    continue  # 語音名、空訊息
                head, body, _ = sp or (b"", s.rstrip(b"\0"), b"")
                if _safe(head) and _safe(body):
                    out.append({"i": k, "kind": "message" if a == MSG else "choice", "head": decode(head),
                                "text": _body_text(body), "voice": voice, "bg": bg})
        elif a == DIALOG:
            for k in pushes:
                if any(c >= 0x80 for c in strs[k]) and _safe(strs[k].rstrip(b"\0")):
                    out.append({"i": k, "kind": "dialog", "head": "", "text": decode(strs[k].rstrip(b"\0")),
                                "voice": "", "bg": bg})
        elif a == FONT:
            out += [{"i": k, "kind": "font", "head": "", "text": decode(strs[k].rstrip(b"\0")), "voice": "", "bg": bg}
                    for k in pushes if _safe(strs[k].rstrip(b"\0"))]
        elif a == BG and len(pushes) == 1:
            bg = strs[pushes[0]].rstrip(b"\0").decode("cp932", "replace")
        pushes = []
    return out


def make(u: dict, raw: bytes, text: str | None, head: str | None, enc) -> bytes:
    """依單元重組字串位元組。text/head 為 None 表示沿用原字串的那一段。"""
    s = parse(raw)[2][u["i"]]
    if u["kind"] in ("dialog", "font"):
        return encode(text, enc) + b"\0" if text is not None else s
    sp = _split(s)
    if sp is None:  # 沒有分組的選項：0x01 會被當成分組分隔，所以不能換行
        return encode(text.replace("\r", "").replace("\n", ""), enc) + b"\0" if text is not None else s
    h, body, tail = sp
    return ((encode(head, enc) if head is not None else h) + b"\x01"
            + (encode(text.replace("\r", "").replace("\n", "<01>"), enc) if text is not None else body) + tail)


def rebuild(raw: bytes, repl: dict[int, bytes]) -> bytes:
    """repl = {字串序號: 新位元組（以 0 結尾；中間可有 0，例如對話框的變數參數）}；重排文字區並改 push 偏移。不改時原樣輸出。"""
    if not repl:
        return raw
    funcs, offs, strs = parse(raw)
    for k, v in repl.items():
        if not v.endswith(b"\0"):
            raise ValueError(f"字串 {k} 必須以 0 結尾")
        strs[k] = v
    new_off, area, p = {}, [], 0
    for k, s in enumerate(strs):
        new_off[offs[k]] = p
        area.append(struct.pack("<I", len(s)) + s)
        p += 4 + len(s)
    code = b"".join(struct.pack("<III", op, a, new_off[b] if op == PUSH and a == 2 else b) for op, a, b in funcs)
    return struct.pack("<II", len(funcs), p) + code + b"".join(area)
