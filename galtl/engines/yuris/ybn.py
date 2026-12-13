"""YU-RIS 編譯後腳本（.ybn）：YSCM 指令表、YSTL 腳本清單、YSTB 腳本的解析與回寫。純標準庫。

格式（小端；版本 300 以上，對照 shimamura-sakura/yuri 的 fileformat/ 自行實作）
    YSCM（ysc.ybn）：'YSCM' + u32 版本 + u32 指令數 + u32 0，每個指令：名稱\\0 + u8 參數數 +（參數名\\0 + 2 位元組）
    YSTL（yst_list.ybn）：'YSTL' + u32 版本 + u32 腳本數，每筆：u32 編號 + u32 路徑長 + 路徑
                          + u64 時間 + i32 變數數 + i32 標籤數 + i32 文字數（版本 474 起）
    YSTB（yst%05d.ybn）：檔頭 '4s7I' = 'YSTB'、版本、指令數、指令段長、參數段長、資料段長、行號段長、0，
        之後四段都用同一把 4 位元組循環 XOR（預設 d3 6f ac 96）：
        指令段每筆 4 位元組 = u8 指令碼 + u8 參數數 + u16；參數段每筆 12 位元組 = u16 id + u8 型別 + u8 運算
        + u32 長度 + u32 資料段偏移；行號段每個指令一個 u32。
        WORD（台詞）的參數指向資料段裡的 CP932 原文；其他參數指向運算式位元組碼，
        字串常數是 0x4D + u16 長度 + 含引號的字串。IF/ELSE（3 參數）、LOOP 只有第一個參數指向資料段，
        RETURNCODE 不指向資料段。實檔的資料段依參數順序連續排放，rebuild 據此重排。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

DEFAULT_KEY = bytes.fromhex("d36fac96")
_HEAD = struct.Struct("<4s7I")


def command_names(raw: bytes) -> list[str]:
    magic, _ver, n, _pad = struct.unpack_from("<4sIII", raw)
    if magic != b"YSCM":
        raise ValueError("不是 YSCM 指令表（ysc.ybn）")
    o, out = 16, []
    for _ in range(n):
        e = raw.index(b"\0", o)
        out.append(raw[o:e].decode("cp932"))
        o = e + 1
        narg = raw[o]
        o += 1
        for _ in range(narg):
            o = raw.index(b"\0", o) + 3
    return out


def script_list(raw: bytes) -> dict[int, str]:
    """yst_list.ybn → {腳本編號: 原始碼路徑}。"""
    magic, ver, n = struct.unpack_from("<4sII", raw)
    if magic != b"YSTL":
        raise ValueError("不是 YSTL 腳本清單（yst_list.ybn）")
    tail = 20 if ver >= 474 else 16
    o, out = 12, {}
    for _ in range(n):
        i, plen = struct.unpack_from("<II", raw, o)
        out[i] = raw[o + 8:o + 8 + plen].decode("cp932")
        o += 8 + plen + tail
    return out


def _xor(data: bytes, key: bytes) -> bytes:
    k = (key * (len(data) // 4 + 1))[:len(data)]
    return (int.from_bytes(data, "little") ^ int.from_bytes(k, "little")).to_bytes(len(data), "little")


@dataclass
class Command:
    code: int
    args: list[int]   # 參數在參數段的序號
    lno: int


class Ystb:
    """解密後的 YSTB。codes = ysc.ybn 的全部 {指令名: 指令碼}（至少要有 WORD、IF、ELSE、LOOP、RETURNCODE）。"""

    def __init__(self, raw: bytes, codes: dict[str, int], key: bytes = DEFAULT_KEY):
        magic, ver, ncmd, lcmd, larg, lexp, llno, pad = _HEAD.unpack_from(raw)
        if magic != b"YSTB" or ver < 300:
            raise ValueError("不是 300 版以後的 YSTB 腳本")
        if ncmd * 4 != lcmd or lcmd != llno or larg % 12 or 32 + lcmd + larg + lexp + llno != len(raw):
            raise ValueError("YSTB 檔頭長度不符")
        self.raw, self.key, self.codes, self.head = raw, key, codes, (magic, ver, pad)
        o = 32
        cmd = _xor(raw[o:o + lcmd], key)
        self.argbuf = bytearray(_xor(raw[o + lcmd:o + lcmd + larg], key))
        self.exp = _xor(raw[o + lcmd + larg:o + lcmd + larg + lexp], key)
        self.lnobuf = raw[o + lcmd + larg + lexp:]
        lno = _xor(self.lnobuf, key)
        ncode = max(codes.values()) + 1
        self.cmds: list[Command] = []
        ai, nargs = 0, larg // 12
        for i in range(ncmd):
            code, na, _ = struct.unpack_from("<BBH", cmd, 4 * i)
            if code >= ncode or ai + na > nargs:
                raise ValueError("YSTB 指令碼超出範圍（金鑰可能不對）")
            self.cmds.append(Command(code, list(range(ai, ai + na)), struct.unpack_from("<I", lno, 4 * i)[0]))
            ai += na
        if ai != nargs:
            raise ValueError("YSTB 參數數不符（金鑰可能不對）")
        self.refs = [a for c in self.cmds for a in self._refs(c)]
        pos = 0
        for a in self.refs:
            size, off = struct.unpack_from("<II", self.argbuf, 12 * a + 4)
            if off != pos:
                raise ValueError("YSTB 資料段不是依參數順序連續排放（金鑰可能不對，或是不支援的編譯器）")
            pos += size
        if pos != lexp:
            raise ValueError("YSTB 資料段長度不符（金鑰可能不對）")

    def _refs(self, c: Command) -> list[int]:
        """指向資料段的參數。"""
        k = self.codes
        if c.code == k.get("RETURNCODE"):
            return []
        if c.code == k.get("LOOP") or (c.code in (k.get("IF"), k.get("ELSE")) and len(c.args) == 3):
            return c.args[:1]
        return c.args

    def data(self, a: int) -> bytes:
        size, off = struct.unpack_from("<II", self.argbuf, 12 * a + 4)
        return self.exp[off:off + size]

    def arg_id(self, a: int) -> int:
        return struct.unpack_from("<H", self.argbuf, 12 * a)[0]

    def rebuild(self, edits: dict[int, bytes]) -> bytes:
        """edits {參數序號: 新的資料段位元組}；沒有修改時與原檔逐位元組相同。"""
        if not edits:
            return self.raw
        args, exp, pos = bytearray(self.argbuf), bytearray(), 0
        for a in self.refs:
            d = edits.get(a, None)
            if d is None:
                d = self.data(a)
            struct.pack_into("<II", args, 12 * a + 4, len(d), pos)
            exp += d
            pos += len(d)
        o = 32
        lcmd = len(self.cmds) * 4
        magic, ver, pad = self.head
        return (_HEAD.pack(magic, ver, len(self.cmds), lcmd, len(args), len(exp), lcmd, pad)
                + self.raw[o:o + lcmd] + _xor(bytes(args), self.key) + _xor(bytes(exp), self.key) + self.lnobuf)


def parse(raw: bytes, codes: dict[str, int], key: bytes | None = None) -> Ystb:
    """解析 YSTB；key 為 None 時先試預設金鑰，再用行號段猜（行號高位元組是 0，所以密文高三位元組就是金鑰）。"""
    try:
        return Ystb(raw, codes, key or DEFAULT_KEY)
    except ValueError:
        if key:
            raise
    llno = _HEAD.unpack_from(raw)[6]
    lno = raw[len(raw) - llno:]
    if len(lno) >= 4:
        for b in range(256):
            k = bytes([b]) + lno[1:4]
            try:
                return Ystb(raw, codes, k)
            except ValueError:
                pass
    raise ValueError("找不到這個 YSTB 的 XOR 金鑰，請在 options.key 指定（8 位十六進位）")


def str_const(expr: bytes) -> tuple[bytes, bytes] | None:
    """運算式只有一個字串常數時回傳 (引號, 內文)，否則 None。"""
    if len(expr) >= 5 and expr[0] == 0x4D and struct.unpack_from("<H", expr, 1)[0] == len(expr) - 3:
        q = expr[3:4]
        if q in (b'"', b"'") and expr[-1:] == q:
            return q, expr[4:-1]
    return None


def make_str(quote: bytes, body: bytes) -> bytes:
    s = quote + body + quote
    return b"\x4D" + struct.pack("<H", len(s)) + s
