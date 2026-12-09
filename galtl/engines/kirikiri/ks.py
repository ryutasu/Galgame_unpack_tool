"""明文 KAG `.ks` 腳本的文本抽取與譯文回寫。

抽取規則（逐行）：
- 跳過空行、`;` 註解、`@` 指令行、`[iscript]`/`@iscript` ~ `[endscript]`/`@endscript` 之間的 TJS。
- `*label|標題`：`|` 後的標題（存檔畫面會顯示）抽成 kind="label"。
- 其他行：去掉行首、行尾連續的 `[tag]` 後，剩下的就是可翻譯本文（kind="text"），
  行中間的 tag（如 `[r]`、`[ruby text=…]`）保留在本文裡，譯者要原樣保留。
  `[[` 是 KAG 的字面 `[`，不算 tag。

回寫只替換本文那一段，行首/行尾 tag、換行符原樣保留；有任何改動的檔案整份以
UTF-16LE + BOM 寫出（吉里吉里2/Z 都認 BOM，CP932 編不出簡繁中文）。沒改動就回傳原位元組。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_TAG = r'\[(?!\[)[^\]]*\]'
_LEAD = re.compile(r'^(?:\s*%s)*\s*' % _TAG)
_TRAIL = re.compile(r'\s*(?:%s\s*)*$' % _TAG)
_ISCRIPT = re.compile(r'^\s*(?:\[iscript\b[^\]]*\]|@iscript\b)', re.I)
_ENDSCRIPT = re.compile(r'^\s*(?:\[endscript\b[^\]]*\]|@endscript\b)', re.I)


def decode(raw: bytes) -> tuple[str, str]:
    """回傳 (文字, 編碼名)；編碼名可直接交回 encode()。"""
    if raw[:2] == b'\xff\xfe':
        return raw[2:].decode('utf-16-le'), 'utf-16-le-bom'
    if raw[:3] == b'\xef\xbb\xbf':
        return raw[3:].decode('utf-8'), 'utf-8-bom'
    try:
        return raw.decode('utf-8'), 'utf-8'
    except UnicodeDecodeError:
        return raw.decode('cp932'), 'cp932'


def encode(text: str, enc: str) -> bytes:
    if enc == 'utf-16-le-bom':
        return b'\xff\xfe' + text.encode('utf-16-le')
    if enc == 'utf-8-bom':
        return b'\xef\xbb\xbf' + text.encode('utf-8')
    return text.encode(enc)


@dataclass
class Unit:
    line: int        # 0 起算的行號
    kind: str        # "text" | "label"
    start: int       # 本文在該行（不含換行符）的起訖
    end: int
    text: str


def units(text: str) -> list[Unit]:
    out, in_script = [], False
    for n, raw in enumerate(text.splitlines()):
        s = raw.strip()
        if in_script:
            in_script = not _ENDSCRIPT.match(raw)
            continue
        if _ISCRIPT.match(raw):
            in_script = True
            continue
        if not s or s[0] in ';@':
            continue
        if s[0] == '*':
            bar = raw.find('|')
            if bar >= 0 and raw[bar + 1:].strip():
                a = bar + 1
                b = len(raw.rstrip())
                out.append(Unit(n, 'label', a, b, raw[a:b]))
            continue
        a = _LEAD.match(raw).end()
        b = _TRAIL.search(raw, a).start()
        if a < b:
            out.append(Unit(n, 'text', a, b, raw[a:b]))
    return out


def apply(raw: bytes, repl: dict[int, tuple[str, str]]) -> bytes:
    """repl: {行號: (原文, 譯文)}。原文對不上就報錯，避免把譯文寫到錯的行。"""
    if not repl:
        return raw
    text, _ = decode(raw)
    lines = text.splitlines(keepends=True)
    by_line = {u.line: u for u in units(text)}
    for n, (src, dst) in repl.items():
        u = by_line.get(n)
        if u is None or u.text != src:
            raise ValueError(f'第 {n + 1} 行原文已變，無法回寫：{src!r}')
        if '\n' in dst or '\r' in dst:
            dst = dst.replace('\r\n', '\n').replace('\r', '\n').replace('\n', '[r]')
        line = lines[n]
        lines[n] = line[:u.start] + dst + line[u.end:]
    return encode(''.join(lines), 'utf-16-le-bom')
