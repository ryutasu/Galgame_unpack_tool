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

import array
import re
import struct
import sys
import zlib
from dataclasses import dataclass

# 標籤內容：引號裡的 ] 不算結尾（如 rule="&tf.a[0]"）；引號不成對時退回到第一個 ]
_BODY = r'(?:(?:"[^"\n]*"|\'[^\'\n]*\'|[^\]"\'\n])*(?=\])|[^\]]*)'
_TAG = r'\[(?!\[)' + _BODY + r'\]'
_TRAIL = re.compile(r'\s*(?:%s\s*)*$' % _TAG)
_ISCRIPT = re.compile(r'^\s*(?:\[iscript\b[^\]]*\]|@iscript\b)', re.I)
_ENDSCRIPT = re.compile(r'^\s*(?:\[endscript\b[^\]]*\]|@endscript\b)', re.I)


def _scramble(mode: int, b: bytes) -> bytes:
    """吉里吉里 TextStream 的簡易加密（檔頭 FE FE <mode> FF FE）。兩種模式都是自反運算。"""
    a = array.array('H', b)
    if sys.byteorder != 'little':
        a.byteswap()
    if mode == 1:      # 每個 UTF-16 單位的奇偶位元互換
        a = array.array('H', (((c & 0xaaaa) >> 1) | ((c & 0x5555) << 1) for c in a))
    else:              # mode 0
        a = array.array('H', (c ^ (((c & 0xfe) << 8) ^ 1) if c >= 0x20 else c for c in a))
    if sys.byteorder != 'little':
        a.byteswap()
    return a.tobytes()


def decode(raw: bytes) -> tuple[str, str]:
    """回傳 (文字, 編碼名)；編碼名可直接交回 encode()。"""
    if raw[:2] == b'\xfe\xfe' and raw[2:3] in (b'\0', b'\1') and raw[3:5] == b'\xff\xfe':
        mode = raw[2]
        return _scramble(mode, raw[5:]).decode('utf-16-le'), f'krkr-mode{mode}'
    if raw[:5] == b'\xfe\xfe\x02\xff\xfe':      # zlib 壓縮：u64 壓縮長、u64 原長、zlib 資料
        csize, size = struct.unpack_from('<QQ', raw, 5)
        data = zlib.decompress(raw[21:21 + csize])
        if len(data) != size:
            raise ValueError('壓縮文字長度不符')
        return data.decode('utf-16-le'), 'krkr-mode2'
    if raw[:2] == b'\xff\xfe':
        return raw[2:].decode('utf-16-le'), 'utf-16-le-bom'
    if raw[:3] == b'\xef\xbb\xbf':
        return raw[3:].decode('utf-8'), 'utf-8-bom'
    try:
        return raw.decode('utf-8'), 'utf-8'
    except UnicodeDecodeError:
        return raw.decode('cp932'), 'cp932'


def encode(text: str, enc: str) -> bytes:
    if enc == 'krkr-mode2':
        z = zlib.compress(text.encode('utf-16-le'), 9)
        return b'\xfe\xfe\x02\xff\xfe' + struct.pack('<QQ', len(z), len(text.encode('utf-16-le'))) + z
    if enc.startswith('krkr-mode'):
        mode = int(enc[-1])
        return b'\xfe\xfe' + bytes((mode,)) + b'\xff\xfe' + _scramble(mode, text.encode('utf-16-le'))
    if enc == 'utf-16-le-bom':
        return b'\xff\xfe' + text.encode('utf-16-le')
    if enc == 'utf-8-bom':
        return b'\xef\xbb\xbf' + text.encode('utf-8')
    return text.encode(enc)


# 預覽與說話人規則。各作巨集不同，可用 options["kag"] 覆蓋任一鍵（淺合併）。
DEFAULT_RULES = {
    # 標籤名 -> 取哪個屬性當資源名。值也可寫 {"attr": 屬性, "when": {屬性: 值}}（條件相符才算，如 setag cmd=voice）；
    # sprite 的值可寫屬性清單（一個標籤放多張立繪，如 char2tag item1/item2）
    'voice': {'voice': 'storage', 'playvoice': 'storage', 'vo': 'storage', 'playse': 'storage'},
    'bg': {'bg': 'storage', 'back': 'storage'},
    'sprite': {'fg': 'storage', 'chara': 'storage', 'char': 'storage', 'ld': 'storage', 'stand': 'storage'},
    'sprite_slot': ['pos', 'layer', 'name'],     # 立繪「位置」屬性，同位置的新立繪取代舊的；都沒有時以標籤名為位置
    # 立繪巨集的參數經 TJS 字典轉成圖檔名時：{標籤名: 字典變數名}，從已解出的 .tjs 讀
    # 形如 Name = %[ "鍵" => %[ ..., "storage"=>"檔名" ], ... ] 的字典字面值
    'sprite_tables': {},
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
    'sprite_replace': [],     # 這些立繪標籤先清掉全部立繪再放（巨集一次決定整個畫面時）
    'off_values': [],         # 背景/立繪資源名是這些值時當作「清除」（如 item=off）
    'text_attrs': {},         # {標籤名: [屬性]}：顯示在畫面上的屬性文字（如選項 menutag item1），抽成 kind="choice"
}


def _attr(spec, a):
    """規則值 → 標籤上的資源名（沒有或條件不符回傳 None）。"""
    if isinstance(spec, dict):
        v = a.get(spec['attr']) if all(a.get(k) == v for k, v in spec.get('when', {}).items()) else None
    else:
        v = a.get(spec)
    return None if v and v.startswith('&') else v      # &… 是執行時才算的 TJS 式，無法預覽

_TAGS = re.compile(r'\[(?!\[)([^\s\]]+)(' + _BODY + r')\]')
_ATTR = re.compile(r'([^\s=]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s\]]+))')
_TAG1 = re.compile(r'\s*' + _TAG)
_MACRO = re.compile(r'^\s*(?:\[macro\b|@macro\b)', re.I)
_ENDMACRO = re.compile(r'^\s*(?:\[endmacro\b|@endmacro\b)', re.I)


_TJS_DICT_ITEM = re.compile(r'"([^"]+)"\s*=>\s*%\[[^\]]*?"storage"\s*=>\s*"([^"]+)"')


def tjs_tables(sources: list[str], names) -> dict[str, dict[str, str]]:
    """從 TJS 原始碼找 `名稱 = %[ ... ]` 字典，取每個鍵的 "storage"。shortcut: 只認字面值，不執行 TJS。"""
    out = {}
    for var in set(names):
        for src in sources:
            m = re.search(r'\b%s\s*=\s*%%\[' % re.escape(var), src)
            if not m:
                continue
            depth, i = 1, m.end()
            while depth and i < len(src):
                depth += {'[': 1, ']': -1}.get(src[i], 0)
                i += 1
            out[var] = dict(_TJS_DICT_ITEM.findall(src[m.end():i]))
            break
    return out


def rules(override: dict | None = None, tjs_sources: list[str] | None = None) -> dict:
    r = {**DEFAULT_RULES, **(override or {})}
    if r['sprite_tables'] and tjs_sources:
        found = tjs_tables(tjs_sources, r['sprite_tables'].values())
        r['_tables'] = {tag: found.get(var, {}) for tag, var in r['sprite_tables'].items()}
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


def _list(v):
    return v if isinstance(v, list) else [v]


class _State:
    def __init__(self, r):
        self.r, self.bg, self.sprites, self.textbox, self.voice, self.speaker = r, '', {}, {}, '', ''

    def feed(self, name, a):
        r = self.r
        off = r.get('off_values', ())
        if name in r['voice'] and _attr(r['voice'][name], a):
            self.voice = _attr(r['voice'][name], a)
        elif name in r['bg'] and _attr(r['bg'][name], a):
            v = _attr(r['bg'][name], a)
            self.bg = '' if v in off else v
        elif name in r['image'] and _attr(r['image'][name], a):
            layer = a.get('layer', '')
            if layer in r['bg_layers']:
                self.bg = a[r['image'][name]]
            else:
                self._put(layer or a.get('pos', ''), a[r['image'][name]])
        elif name in r['sprite'] and any(_attr(k, a) for k in _list(r['sprite'][name])):
            if name in r.get('sprite_replace', ()):
                self.sprites.clear()
            keys = _list(r['sprite'][name])
            for i, k in enumerate(keys):
                val = _attr(k, a)
                if not val:
                    continue
                slot = next((a[s] for s in r['sprite_slot'] if s in a), name) + (f'#{i}' if len(keys) > 1 else '')
                if val in off:
                    self.sprites.pop(slot, None)
                else:
                    self._put(slot, r.get('_tables', {}).get(name, {}).get(val, val))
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
                for name, at in tags(raw[a:a + m.end()]):   # 說話人標籤上的其他屬性（如語音 file=）照常處理
                    st.feed(name, at)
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
        if a < b and not (raw[a] == '[' and raw[a:a + 2] != '[['):   # 剩下的以 [ 開頭 = 沒寫完的標籤，不是本文
            out.append(Unit(n, 'text', a, b, raw[a:b], st.speaker, st.snapshot()))
        out += _attr_units(n, raw, r)
        for name, at in tags(raw[a:b]):     # 行中標籤（[r] 之類）只看會不會清說話人
            if name in r['speaker_end']:
                st.speaker = ''
        for name, at in tags(raw[b:]):
            st.feed(name, at)
    return out


def _attr_units(n: int, raw: str, r: dict) -> list[Unit]:
    """text_attrs 指定的屬性值 → kind="choice" 的單位；start/end 含引號，回寫時一律加雙引號。"""
    want, out = r.get('text_attrs') or {}, []
    if not want:
        return out
    for t in _TAGS.finditer(raw):
        name = t.group(1).lower() if t.group(1).isascii() else t.group(1)
        for m in _ATTR.finditer(t.group(2)):
            if name in want and m.group(1) in want[name]:
                g = next(i for i in (2, 3, 4) if m.group(i) is not None)
                q = 1 if g < 4 else 0
                s, e = t.start(2) + m.start(g) - q, t.start(2) + m.end(g) + q
                if m.group(g).strip():
                    out.append(Unit(n, 'choice', s, e, m.group(g), meta={}))
    return out


def _tag_names(s: str) -> list[str]:
    """本文中的標籤名（[r] 換行不算，譯者可自由增減）。"""
    return sorted(n for n, _ in tags(s.replace('[[', '')) if n != 'r')   # [[ 是字面 [，先拿掉


def apply(raw: bytes, repl: dict, r: dict | None = None) -> bytes:
    """repl: {行號 或 (行號, 起點): (原文, 譯文)}；同一行有多個單位（選項屬性）時用 (行號, 起點)。
    原文對不上、或譯文的標籤與原文不同就報錯（訊息只給位置，不含台詞）。r 須與抽取時相同。"""
    if not repl:
        return raw
    text, _ = decode(raw)
    lines = text.splitlines(keepends=True)
    us = list(enumerate(units(text, r)))
    by_pos = {(u.line, u.start): (seq, u) for seq, u in us}
    by_line = {}
    for seq, u in us:
        if u.kind != 'choice':
            by_line.setdefault(u.line, (seq, u))
    todo = []
    for key, (src, dst) in repl.items():
        n = key[0] if isinstance(key, tuple) else key
        seq, u = (by_pos if isinstance(key, tuple) else by_line).get(key, (None, None))
        if u is None or u.text != src:
            raise ValueError(f'（第 {n + 1} 行）原文已變，無法回寫')
        if '\n' in dst or '\r' in dst:
            dst = dst.replace('\r\n', '\n').replace('\r', '\n').replace('\n', '[r]')
        if u.kind == 'text' and _tag_names(dst) != _tag_names(src):
            raise ValueError(f'#{seq}（第 {n + 1} 行）譯文的 [標籤] 與原文不同；字面的 [ 請寫成 [[')
        if u.kind == 'choice':
            if '"' in dst or ']' in dst:
                raise ValueError(f'#{seq}（第 {n + 1} 行）選項譯文不可含 " 或 ]')
            dst = f'"{dst}"'
        todo.append((u, dst))
    for u, dst in sorted(todo, key=lambda t: (t[0].line, -t[0].start)):    # 同一行由右往左換，起點不變
        lines[u.line] = lines[u.line][:u.start] + dst + lines[u.line][u.end:]
    return encode(''.join(lines), 'utf-16-le-bom')
