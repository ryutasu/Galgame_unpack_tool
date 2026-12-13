"""KiriKiri2 / KiriKiriZ（KAG）引擎：未加密 XP3 + 明文 .ks → patch.xp3。

work_dir 結構：
    kirikiri.json        解包記錄（來源封包、各腳本所在封包）
    orig/<包內路徑>.ks   從封包解出的原始腳本，extract 永遠讀這裡（所以 id 穩定）
    patch/<檔名>.ks      inject 寫出的譯文腳本（只放有改動的）
repack 把 patch/ 打成 out_dir/patch.xp3（遊戲已有 patch.xp3 時用 patchN.xp3）。

options：
    archives   要解的封包檔名，預設遊戲目錄下全部 *.xp3（patch*.xp3 依序覆蓋前面的）；
               預設會略過本工具輸出的補丁（內含 galtl_patch 標記），明列或 allow_patched 為真時照解
    locale_free 免轉區：patch 內另放所有 CP932（無 BOM、非純 ASCII）文字檔的 UTF-16LE+BOM 版本
               （含沒翻譯的系統腳本，因吉里吉里2 依系統語系解讀無 BOM 的文字）；未指定 font_name 時
               字型改用簡繁日 Windows 都內建的 Microsoft JhengHei（target_lang=zh-Hans 時 Microsoft YaHei）
    font_name  有值時 repack 在 patch 內放入改好字型的設定：.tjs 的 userFace = "…" 與 .ks 的 [font/deffont face=…]
               （文字替換，只認字面值，不執行 TJS）；找不到 userFace 時 verify 會回報
    kag        覆蓋 ks.DEFAULT_RULES 的鍵：語音/背景/立繪/文字框標籤與說話人樣式（各作巨集不同）

預覽：extract 在 Entry.meta 填 voice/bg/sprites/textbox，resource() 按需從原封包取檔
（不分大小寫、可省副檔名），TLG 轉成 PNG，快取在 work_dir/res/。
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import struct
import tempfile
import zlib
from pathlib import Path

from galtl.engine import NOTHING_TO_PACK, Engine, register
from galtl.project import Entry

from . import ks, tlg, xp3

TEXT_EXT = ('.ks', '.tjs', '.asd', '.txt', '.csv', '.ini', '.func')   # locale_free 轉碼的文字檔
IMAGE_EXT = ('.png', '.jpg', '.jpeg', '.bmp', '.tlg')
AUDIO_EXT = ('.ogg', '.wav')

_USERFACE = re.compile(r'(\buserFace\s*=\s*)(["\'])(.*?)\2')
_FONTTAG = re.compile(r'(?:\[|^\s*@)(?:font|deffont|ptext)\b[^\]\n]*', re.M)
_FACE = re.compile(r'\bface\s*=\s*(?:"[^"]*"|\'[^\']*\'|[^\s\]]+)')
PATCH_RE = re.compile(r'^patch(\d*)\.xp3$', re.I)
MARKER = 'galtl_patch'      # 本工具輸出的 patch.xp3 內的標記條目，遊戲不會讀它


def _base(name: str) -> str:
    """包內路徑 → 檔名。\\ 也當分隔（Windows 會這樣解讀），拒絕會跳出目錄的名字。"""
    b = re.split(r'[\\/]', name)[-1]
    if b in ('', '.', '..'):
        raise ValueError(f'封包內檔名不合法：{name!r}')
    return b


def _archives(game_dir: Path, names=None) -> list[Path]:
    if names:
        return [game_dir / n for n in names]

    def order(p):   # data.xp3 等先，patch、patch2、patch3… 後，後者覆蓋前者
        m = PATCH_RE.match(p.name)
        return (1, int(m.group(1) or 1)) if m else (0, p.name.lower())
    return sorted(game_dir.glob('*.xp3'), key=order)


def _sha1(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


@register
class KiriKiriEngine(Engine):
    name = 'kirikiri'
    title = 'KiriKiri2 / KiriKiriZ (KAG)'
    # 免轉區元件：exe 靜態匯入 version.dll。引擎內部字串是 Unicode，所以一律照系統 ACP（codepage=0、不接管碼頁與語系）；
    # UI 字串用 ACP 轉 ANSI 時轉不出的字，由 remember_w2a 記下原本的 Unicode 再改走 W 版；
    # 封包以 CreateFileW 等 W 版開啟（GetProcAddress 動態取得），多語言的 patch.xp3 要 redirect_w 才能依語言轉向。
    # 文字檔要 locale_free（CP932 腳本轉 UTF-16），否則會被當系統 ACP 讀：選免轉區輸出時工具會代為開啟並重新打包。
    compat_proxy = 'version.dll'
    compat_options = {'locale_free': True}
    compat_ini = {
        'locale': {'codepage': '0', 'path_codepage': '0', 'remember_w2a': '1', 'redirect_w': '1',
                   'skip': 'GetACP,GetOEMCP,GetCPInfo,IsDBCSLeadByte,MultiByteToWideChar,'
                           'GetSystemDefaultLangID,GetUserDefaultLangID,GetSystemDefaultLCID,GetUserDefaultLCID,'
                           'GetThreadLocale,GetLocaleInfoA,CharNextA'},
    }

    @classmethod
    def detect(cls, game_dir):
        arcs = list(Path(game_dir).glob('*.xp3'))
        if not arcs:
            return 0.0
        try:
            with xp3.Archive(str(arcs[0])):
                pass
        except (xp3.Xp3Error, OSError, ValueError, IndexError):
            return 0.3          # 有 .xp3 但讀不了：多半加密/改過索引
        return 0.9

    def unpack(self, game_dir, work_dir):
        game_dir, work_dir = Path(game_dir), Path(work_dir)
        orig = work_dir / 'orig'
        shutil.rmtree(orig, ignore_errors=True)
        shutil.rmtree(work_dir / 'tjs', ignore_errors=True)
        scripts, arcs, by_base, tjs_base = {}, [], {}, {}
        named = self.options.get('archives')
        arc_list = _archives(game_dir, named)
        for i, arc in enumerate(arc_list):
            self.report('解包 ' + arc.name, i / len(arc_list))
            with xp3.Archive(str(arc)) as a:
                if not named and not self.options.get('allow_patched') and any(e.name == MARKER for e in a.entries):
                    # 自家補丁不當原檔，否則譯文會變成原文；allow_patched（collab.from_game 收回譯文）時照解
                    self.report(f'略過本工具輸出的補丁 {arc.name}', None)
                    continue
                filt = self.options.get('xp3_filter')
                if filt is None:
                    try:
                        filt = a.detect_filter()
                    except xp3.Xp3Error:
                        filt = None          # 未知濾鏡：加密條目略過
                arcs.append({'name': arc.name, 'sha1': _sha1(arc), 'filter': filt})
                locked = sum(e.encrypted and e.name.lower().endswith(('.ks', '.tjs')) for e in a.entries)
                if locked and filt is None:
                    raise ValueError(f'{arc.name}：{locked} 個腳本加密方式不在已知公式內，需要分析該作的 .tpm')
                for e in a.entries:
                    low = e.name.lower()
                    if not low.endswith(('.ks', '.tjs')):
                        continue
                    if low.endswith('.tjs'):    # 供 sprite_tables 與 font_name 讀，不抽文本；同檔名後面的封包覆蓋
                        key = tjs_base.setdefault(_base(e.name).lower(), e.name)
                        p = xp3._safe_join(str(work_dir / 'tjs'), key)
                        Path(p).parent.mkdir(parents=True, exist_ok=True)
                        Path(p).write_bytes(a.read(e, filt=filt))
                        continue
                    # 吉里吉里按檔名找檔：patch 裡平放的 first.ks 覆蓋 data.xp3 的 scenario/first.ks，沿用原路徑當 key
                    key = by_base.setdefault(_base(e.name).lower(), e.name)
                    p = xp3._safe_join(str(orig), key)
                    Path(p).parent.mkdir(parents=True, exist_ok=True)
                    Path(p).write_bytes(a.read(e, filt=filt))
                    scripts[key] = arc.name     # 後面的封包覆蓋前面的
        state = {'game_dir': str(game_dir), 'archives': arcs, 'scripts': scripts}
        (work_dir / 'kirikiri.json').write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')
        self._index = None
        self.report('解包', 1.0)

    def _state(self, work_dir: Path) -> dict:
        return json.loads((work_dir / 'kirikiri.json').read_text(encoding='utf-8'))

    def _rules(self, work_dir):
        kag = self.options.get('kag') or {}
        src = []
        if kag.get('sprite_tables'):
            src = [ks.decode(p.read_bytes())[0] for p in sorted((Path(work_dir) / 'tjs').rglob('*.tjs'))]
        return ks.rules(kag, src)

    def extract(self, work_dir):
        work_dir = Path(work_dir)
        out, rules = [], self._rules(work_dir)
        names = sorted(self._state(work_dir)['scripts'])
        for i, name in enumerate(names):
            self.report('抽取文本', i / len(names))
            text, _ = ks.decode((work_dir / 'orig' / name).read_bytes())
            scene = name.rsplit('/', 1)[-1][:-3]
            for seq, u in enumerate(ks.units(text, rules)):
                # id 用檔內序號而非行號：腳本行數變動時 id 不變
                out.append(Entry(f'{name}#{seq}', u.text, speaker=u.speaker, scene=scene,
                                 meta={'file': name, 'line': u.line, 'kind': u.kind, **u.meta,
                                       **({'col': u.start} if u.kind == 'choice' else {})},
                                 note='選項' if u.kind == 'choice' else ''))
        self.report('抽取文本', 1.0)
        return out

    def legacy_ids(self, work_dir) -> dict[str, str]:
        """一次性遷移：舊版 id（包內路徑#行號，1 起算）→ 新版 id（包內路徑#序號）。"""
        return {f"{e.meta['file']}#{e.meta['line'] + 1}": e.id for e in self.extract(work_dir)}

    def inject(self, work_dir, entries):
        work_dir = Path(work_dir)
        patch = work_dir / 'patch'
        shutil.rmtree(patch, ignore_errors=True)    # 每次從原檔重算，可重複執行
        by_file: dict[str, dict[int, tuple[str, str]]] = {}
        for e in entries:
            if e.target and e.target != e.source:
                key = (e.meta['line'], e.meta['col']) if 'col' in e.meta else e.meta['line']
                by_file.setdefault(e.meta['file'], {})[key] = (e.source, e.target)
        rules = self._rules(work_dir)
        for i, (name, repl) in enumerate(sorted(by_file.items())):
            self.report('回寫譯文', i / len(by_file))
            base = _base(name)      # patch 內平放：unpack 已按檔名去重，不會撞名
            try:
                data = ks.apply((work_dir / 'orig' / name).read_bytes(), repl, rules)
            except ValueError as err:   # 訊息只含位置，不含台詞
                raise ValueError(f'{name}{err}') from None
            patch.mkdir(parents=True, exist_ok=True)
            (patch / base).write_bytes(data)
        self.report('回寫譯文', 1.0)

    def repack(self, work_dir, out_dir):
        work_dir, out_dir = Path(work_dir), Path(out_dir)
        patch = work_dir / 'patch'
        files = {p.name: p.read_bytes() for p in patch.iterdir()} if patch.is_dir() else {}
        files.update(self._font_files(work_dir, files))
        if self.options.get('locale_free'):
            files.update({k: v for k, v in self._unicode_files(work_dir).items() if k not in files})
        if not files:
            raise ValueError(NOTHING_TO_PACK)
        files[MARKER] = b'galtl'
        state = self._state(work_dir)
        # 依解包時的封包決定名稱（自家補丁已在解包時略過），重打包會沿用同一個名稱覆蓋舊補丁
        nums = [int(m.group(1) or 1) for a in state['archives'] if (m := PATCH_RE.match(a['name']))]
        name = 'patch.xp3' if not nums else f'patch{max(nums) + 1}.xp3'
        out_dir.mkdir(parents=True, exist_ok=True)
        self.report('封包 ' + name, None)
        # 原封包有加密濾鏡時，patch 也用同一濾鏡加密（tpm 對 patch 一樣會解）
        filt = next((a['filter'] for a in state['archives'] if a.get('filter')), None)
        with tempfile.TemporaryDirectory() as tmp:
            for n, data in files.items():
                (Path(tmp) / n).write_bytes(data)
            xp3.pack_dir(tmp, str(out_dir / name), filt=filt)
        self.report('封包 ' + name, 1.0)

    def _font_files(self, work_dir, patched):
        """options.font_name → {patch 內檔名: 改好字型的內容}。已有譯文版本的 .ks 以譯文版本為底。"""
        font = self._font()
        if not font:
            return {}
        out = {}
        srcs = [(p, 'tjs') for p in sorted((work_dir / 'tjs').rglob('*.tjs'))] + \
               [(p, 'ks') for p in sorted((work_dir / 'orig').rglob('*.ks'))]
        for path, kind in srcs:
            base = path.name
            text, _ = ks.decode(patched.get(base) or path.read_bytes())
            new = (_USERFACE if kind == 'tjs' else _FONTTAG).sub(
                (lambda m: m.group(1) + m.group(2) + font + m.group(2)) if kind == 'tjs'
                else (lambda m: _FACE.sub('face="%s"' % font.replace('"', ''), m.group(0))), text)
            if new != text:
                out[base] = ks.encode(new, 'utf-16-le-bom')
        return out

    def _font(self):
        # 免轉區時的預設字型：英文家族名（CreateFontIndirectA 會用系統語系轉碼，ASCII 名在各語系都不變）
        default = ('Microsoft YaHei' if self.options.get('target_lang') == 'zh-Hans' else 'Microsoft JhengHei') \
            if self.options.get('locale_free') else None
        return self.options.get('font_name') or default

    def _unicode_files(self, work_dir):
        """locale_free：各封包內 CP932 文字檔 → {檔名: UTF-16LE+BOM}。後面封包的同名檔覆蓋前面的。"""
        state, out = self._state(work_dir), {}
        for arc in state['archives']:
            filt = arc.get('filter')
            with xp3.Archive(str(Path(state['game_dir']) / arc['name'])) as a:
                for e in a.entries:
                    if not e.name.lower().endswith(TEXT_EXT) or (e.encrypted and not filt):
                        continue
                    base = _base(e.name)
                    if len(base.encode('utf-16-le')) // 2 > 255:   # 防解包佔位檔（檔名是一長串警告文字）：遊戲不讀，也寫不成檔案
                        continue
                    try:
                        text, enc = ks.decode(a.read(e, filt=filt))
                    except (ValueError, zlib.error):    # 名為文字其實是二進位：不動
                        out.pop(base, None)
                        continue
                    if enc == 'cp932':
                        out[base] = ks.encode(text, 'utf-16-le-bom')
                    else:                               # 已是 Unicode 或純 ASCII：各語系都一樣
                        out.pop(base, None)
        return out

    def verify(self, work_dir):
        """原封包解包後沒被改過；每個腳本解碼再編碼與原檔一致（成品只出 patch，原封包不重封）。"""
        work_dir = Path(work_dir)
        state = self._state(work_dir)
        game_dir = Path(state['game_dir'])
        problems = [f'{a["name"]}：遊戲檔在解包後被改過，請重新解包'
                    for a in state['archives'] if _sha1(game_dir / a['name']) != a['sha1']]
        for name in state['scripts']:
            raw = (work_dir / 'orig' / name).read_bytes()
            text, enc = ks.decode(raw)
            if enc != 'krkr-mode2' and ks.encode(text, enc) != raw:   # 壓縮位元組依 zlib 版本而異，不比
                problems.append(f'{name}：解碼再編碼與原檔不一致')
        if self._font():
            tjs = [ks.decode(p.read_bytes())[0] for p in (work_dir / 'tjs').rglob('*.tjs')]
            if not any(_USERFACE.search(t) for t in tjs):
                problems.append('font_name：在 .tjs 裡找不到 userFace = "…" 的字面設定，字型不會被替換')
        return problems

    def resource(self, work_dir, name):
        """資源名 → 檔案路徑。找不到、加密或格式不支援回傳 None。"""
        if not name:
            return None
        work_dir = Path(work_dir)
        if getattr(self, '_index', None) is None:
            self._index = {}
            state = self._state(work_dir)
            for arc in state['archives']:        # 後面的封包（patch）覆蓋前面的
                try:
                    with xp3.Archive(str(Path(state['game_dir']) / arc['name'])) as a:
                        for e in a.entries:
                            if e.encrypted and not arc.get('filter'):
                                continue
                            try:
                                self._index[_base(e.name).lower()] = (arc['name'], e.name, arc.get('filter'))
                            except ValueError:      # 會跳出目錄的檔名不收
                                pass
                except (OSError, xp3.Xp3Error):
                    continue
        key = re.split(r'[\\/]', name)[-1].lower()
        hit = self._index.get(key)
        if hit is None:
            hit = next((self._index[key + ext] for ext in IMAGE_EXT + AUDIO_EXT
                        if key + ext in self._index), None)
        if hit is None:
            return None
        arc_name, entry_name, filt = hit
        base = _base(entry_name)
        res = work_dir / 'res'
        is_tlg = base.lower().endswith('.tlg')
        dst = res / (base[:-4] + '.png' if is_tlg else base)
        if dst.exists():
            return dst
        state = self._state(work_dir)
        try:
            with xp3.Archive(str(Path(state['game_dir']) / arc_name)) as a:
                e = next(e for e in a.entries if e.name == entry_name)
                data = a.read(e, filt=filt)
            if is_tlg:
                data = tlg.to_png(data)
        except (OSError, StopIteration, xp3.Xp3Error, tlg.TlgError, IndexError, struct.error):
            return None
        res.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + '.tmp')
        tmp.write_bytes(data)
        tmp.replace(dst)
        return dst
