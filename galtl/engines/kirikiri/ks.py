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


# 預覽與說話人規則。各作巨集不同，可用 options["kag"] 覆蓋任一鍵（淺合併）。
DEFAULT_RULES = {
    # 標籤名 -> 取哪個屬性當資源名
    'voice': {'voice': 'storage', 'playvoice': 'storage', 'vo': 'storage', 'playse': 'storage'},
    'bg': {'bg': 'storage', 'back': 'storage'},
    'sprite': {'fg': 'storage', 'chara': 'storage', 'char': 'storage', 'ld': 'storage', 'stand': 'storage'},
    'sprite_slot': ['pos', 'layer', 'name'],     # 立繪「位置」屬性，同位置的新立繪取代舊的
    'sprite_clear': ['clfg', 'cl', 'freeimage', 'chara_hide', 'fgout'],  # 有位置屬性清一個，沒有清全部
    'image': {'image': 'storage'},               # 通用圖層標籤：layer 在 bg_layers 為背景，其餘為立繪
    'bg_layers': ['base', 'stage'],
    'textbox': ['position'],                     # frame=圖, left/top/width/height=框
    # 說話人：正則需有 name 群組。整行吃完 = 只設說話人；吃一部分 = 剩下的是本文
    'speaker': [r'^\s*\[名前[^\]]*?id=【?(?P<name>[^\]】\s]*)】?[^\]]*\]',
                r'^\s*\[ns\](?P<name>.*?)\[nse\]',
                r'^\s*\[(?:name|chara_ptext|nm)\s+(?:text|name|t)=["\']?(?P<name>[^"\'\]\s]+)["\']?[^\]]*\]',
                r'^\s*【(?P<name>[^】]+)】\s*$',
                r'^\s*#(?P<name>[^\s#].*?)\s*$'],
    'speaker_end': ['p', 'pg', 'cm', 'er', '￥', '改ページ'],   # 這些標籤之後說話人清空
}

_TAGS = re.compile(r'\[(?!\[)([^\s\]]+)([^\]]*)\]')
_ATTR = re.compile(r'([^\s=]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s\]]+))')
_TAG1 = re.compile(r'\s*' + _TAG)
_MACRO = re.compile(r'^\s*(?:\[macro\b|@macro\b)', re.I)
_ENDMACRO = re.compile(r'^\s*(?:\[endmacro\b|@endmacro\b)', re.I)


def rules(override: dict | None = None) -> dict:
    r = {**DEFAULT_RULES, **(override or {})}
    r['_speaker'] = [re.compile(x) for x in r['speaker']]
    return r


def tags(s: str):
    """一行裡的 (標籤名, {屬性}) ；@ 指令行整行當一個標籤。"""
    st = s.strip()
    found = [(st[1:].split(None, 1)[0], st[1:])] if st.startswith('@') and len(st) > 1 else []
    found += [(m.group(1), m.group(0)[1 + len(m.group(1)):-1]) for m in _TAGS.finditer(s)] if not found else []
    for name, rest in found:
        if name.startswith('@'):
            continue
        attrs = {m.group(1): next(g for g in m.groups()[1:] if g is not None) for m in _ATTR.finditer(rest)}
        yield name.lower() if name.isascii() else name, attrs


@dataclass
class Unit:
    line: int        # 0 起算的行號
    kind: str        # "text" | "label"
    start: int       # 本文在該行（不含換行符）的起訖
    end: int
    text: str
    speaker: str = ''
    meta: dict = None


class _State:
    def __init__(self, r):
        self.r, self.bg, self.sprites, self.textbox, self.voice, self.speaker = r, '', {}, {}, '', ''

    def feed(self, name, a):
        r = self.r
        if name in r['voice'] and a.get(r['voice'][name]):
            self.voice = a[r['voice'][name]]
        elif name in r['bg'] and a.get(r['bg'][name]):
            self.bg = a[r['bg'][name]]
        elif name in r['image'] and a.get(r['image'][name]):
            layer = a.get('layer', '')
            if layer in r['bg_layers']:
                self.bg = a[r['image'][name]]
            else:
                self._put(layer or a.get('pos', ''), a[r['image'][name]])
        elif name in r['sprite'] and a.get(r['sprite'][name]):
            slot = next((a[k] for k in r['sprite_slot'] if k in a), '')
            self._put(slot, a[r['sprite'][name]])
        elif name in r['sprite_clear']:
            slot = next((a[k] for k in r['sprite_slot'] if k in a), None)
            if slot is None:
                self.sprites.clear()
            elif slot not in r['bg_layers']:
                self.sprites.pop(slot, None)
        elif name in r['textbox']:
            if 'frame' in a:
                self.textbox['image'] = a['frame']
            box = [a.get(k) for k in ('left', 'top', 'width', 'height')]
            if all(v is not None and v.lstrip('-').isdigit() for v in box):
                self.textbox['rect'] = [int(v) for v in box]
        if name in r['speaker_end']:
            self.speaker = ''

    def _put(self, slot, storage):
        self.sprites.pop(slot, None)       # 重新放上的立繪移到最前
        self.sprites[slot] = storage

    def snapshot(self):
        m = {}
        if self.voice:
            m['voice'], self.voice = self.voice, ''      # 語音只屬於下一句
        if self.bg:
            m['bg'] = self.bg
        if self.sprites:
            m['sprites'] = list(self.sprites.values())
        if self.textbox:
            m['textbox'] = dict(self.textbox)
        return m


def units(text: str, r: dict | None = None) -> list[Unit]:
    r = r if r and '_speaker' in r else rules(r)
    st = _State(r)
    out, in_script, in_macro = [], False, False
    for n, raw in enumerate(text.splitlines()):
        s = raw.strip()
        if in_script:
            in_script = not _ENDSCRIPT.match(raw)
            continue
        if _ISCRIPT.match(raw):
            in_script = True
            continue
        if in_macro:
            in_macro = not _ENDMACRO.match(raw)
            continue
        if _MACRO.match(raw):
            in_macro = not re.search(r'(?:\[|@)endmacro\b', raw, re.I)
            continue
        if not s or s[0] == ';':
            continue
        if s[0] == '@':
            for name, a in tags(raw):
                st.feed(name, a)
            continue
        if s[0] == '*':
            bar = raw.find('|')
            if bar >= 0 and raw[bar + 1:].strip():
                a = bar + 1
                b = len(raw.rstrip())
                out.append(Unit(n, 'label', a, b, raw[a:b], meta={}))
            continue
        a = 0
        while True:     # 行首：說話人樣式與一般標籤交錯，依序處理
            m = next((m for rx in r['_speaker'] if (m := rx.match(raw[a:]))), None)
            if m:
                st.speaker, a = m.group('name').strip(), a + m.end()
                continue
            m = _TAG1.match(raw, a)
            if not m:
                break
            for name, at in tags(m.group(0)):
                st.feed(name, at)
            a = m.end()
        a += len(raw[a:]) - len(raw[a:].lstrip())
        b = _TRAIL.search(raw, a).start()
        if a < b:
            out.append(Unit(n, 'text', a, b, raw[a:b], st.speaker, st.snapshot()))
        for name, at in tags(raw[a:b]):     # 行中標籤（[r] 之類）只看會不會清說話人
            if name in r['speaker_end']:
                st.speaker = ''
        for name, at in tags(raw[b:]):
            st.feed(name, at)
    return out


def apply(raw: bytes, repl: dict[int, tuple[str, str]], r: dict | None = None) -> bytes:
    """repl: {行號: (原文, 譯文)}。原文對不上就報錯，避免把譯文寫到錯的行。r 須與抽取時相同。"""
    if not repl:
        return raw
    text, _ = decode(raw)
    lines = text.splitlines(keepends=True)
    by_line = {u.line: u for u in units(text, r)}
    for n, (src, dst) in repl.items():
        u = by_line.get(n)
        if u is None or u.text != src:
            raise ValueError(f'第 {n + 1} 行原文已變，無法回寫：{src!r}')
        if '\n' in dst or '\r' in dst:
            dst = dst.replace('\r\n', '\n').replace('\r', '\n').replace('\n', '[r]')
        line = lines[n]
        lines[n] = line[:u.start] + dst + line[u.end:]
    return encode(''.join(lines), 'utf-16-le-bom')
