"""KiriKiri2 / KiriKiriZ（KAG）引擎：未加密 XP3 + 明文 .ks → patch.xp3。

work_dir 結構：
    kirikiri.json        解包記錄（來源封包、各腳本所在封包）
    orig/<包內路徑>.ks   從封包解出的原始腳本，extract 永遠讀這裡（所以 id 穩定）
    patch/<檔名>.ks      inject 寫出的譯文腳本（只放有改動的）
repack 把 patch/ 打成 out_dir/patch.xp3（遊戲已有 patch.xp3 時用 patchN.xp3）。

options：
    archives   要解的封包檔名，預設遊戲目錄下全部 *.xp3（patch*.xp3 依序覆蓋前面的）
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
from pathlib import Path

from galtl.engine import Engine, register
from galtl.project import Entry

from . import ks, tlg, xp3

IMAGE_EXT = ('.png', '.jpg', '.jpeg', '.bmp', '.tlg')
AUDIO_EXT = ('.ogg', '.wav')

_USERFACE = re.compile(r'(\buserFace\s*=\s*)(["\'])(.*?)\2')
_FONTTAG = re.compile(r'(?:\[|^\s*@)(?:font|deffont)\b[^\]\n]*', re.M)
_FACE = re.compile(r'\bface\s*=\s*(?:"[^"]*"|\'[^\']*\'|[^\s\]]+)')
PATCH_RE = re.compile(r'^patch(\d*)\.xp3$', re.I)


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
        scripts, arcs, by_base = {}, [], {}
        arc_list = _archives(game_dir, self.options.get('archives'))
        for i, arc in enumerate(arc_list):
            self.report('解包 ' + arc.name, i / len(arc_list))
            with xp3.Archive(str(arc)) as a:
                filt = self.options.get('xp3_filter')
                if filt is None:
                    try:
                        filt = a.detect_filter()
                    except xp3.Xp3Error:
                        filt = None          # 未知濾鏡：加密條目略過
                arcs.append({'name': arc.name, 'sha1': _sha1(arc), 'filter': filt})
                for e in a.entries:
                    low = e.name.lower()
                    if not low.endswith(('.ks', '.tjs')) or (e.encrypted and filt is None):
                        continue
                    if low.endswith('.tjs'):    # 只供 sprite_tables 讀字典，不抽文本
                        p = xp3._safe_join(str(work_dir / 'tjs'), e.name)
                        Path(p).parent.mkdir(parents=True, exist_ok=True)
                        Path(p).write_bytes(a.read(e, filt=filt))
                        continue
                    # 吉里吉里按檔名找檔：patch 裡平放的 first.ks 覆蓋 data.xp3 的 scenario/first.ks，沿用原路徑當 key
                    key = by_base.setdefault(e.name.rsplit('/', 1)[-1].lower(), e.name)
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
                                 meta={'file': name, 'line': u.line, 'kind': u.kind, **u.meta}))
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
                by_file.setdefault(e.meta['file'], {})[e.meta['line']] = (e.source, e.target)
        flat: dict[str, str] = {}
        rules = self._rules(work_dir)
        for i, (name, repl) in enumerate(sorted(by_file.items())):
            self.report('回寫譯文', i / len(by_file))
            base = name.rsplit('/', 1)[-1]
            # shortcut: patch 內一律平放（吉里吉里按檔名搜 autopath），同名不同目錄直接報錯；遇到再改成保留目錄
            if base.lower() in flat:
                raise ValueError(f'patch 內檔名衝突：{flat[base.lower()]} 與 {name}')
            flat[base.lower()] = name
            data = ks.apply((work_dir / 'orig' / name).read_bytes(), repl, rules)
            patch.mkdir(parents=True, exist_ok=True)
            (patch / base).write_bytes(data)
        self.report('回寫譯文', 1.0)

    def repack(self, work_dir, out_dir):
        work_dir, out_dir = Path(work_dir), Path(out_dir)
        patch = work_dir / 'patch'
        files = {p.name: p.read_bytes() for p in patch.iterdir()} if patch.is_dir() else {}
        files.update(self._font_files(work_dir, files))
        if not files:
            raise ValueError('沒有任何譯文，先 inject')
        game_dir = Path(self._state(work_dir)['game_dir'])
        nums = [int(m.group(1) or 1) for p in game_dir.glob('*.xp3') if (m := PATCH_RE.match(p.name))]
        name = 'patch.xp3' if not nums else f'patch{max(nums) + 1}.xp3'
        out_dir.mkdir(parents=True, exist_ok=True)
        self.report('封包 ' + name, None)
        # 原封包有加密濾鏡時，patch 也用同一濾鏡加密（tpm 對 patch 一樣會解）
        filt = next((a['filter'] for a in self._state(work_dir)['archives'] if a.get('filter')), None)
        with tempfile.TemporaryDirectory() as tmp:
            for n, data in files.items():
                (Path(tmp) / n).write_bytes(data)
            xp3.pack_dir(tmp, str(out_dir / name), filt=filt)
        self.report('封包 ' + name, 1.0)

    def _font_files(self, work_dir, patched):
        """options.font_name → {patch 內檔名: 改好字型的內容}。已有譯文版本的 .ks 以譯文版本為底。"""
        font = self.options.get('font_name')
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

    def verify(self, work_dir):
        """不改譯文時：每個封包原樣重封與原檔逐位元組一致；每個腳本回寫後與原檔一致。"""
        work_dir = Path(work_dir)
        state = self._state(work_dir)
        game_dir = Path(state['game_dir'])
        problems = []
        with tempfile.TemporaryDirectory() as tmp:
            for arc in state['archives']:
                src = game_dir / arc['name']
                dst = Path(tmp) / arc['name']
                cur = _sha1(src)
                if cur != arc['sha1']:
                    problems.append(f'{arc["name"]}：遊戲檔在解包後被改過，請重新解包')
                xp3.repack(str(src), str(dst))
                if _sha1(dst) != cur:
                    problems.append(f'{arc["name"]}：原樣重封後與原檔不一致')
                dst.unlink()
        for name in state['scripts']:
            raw = (work_dir / 'orig' / name).read_bytes()
            text, enc = ks.decode(raw)
            if ks.encode(text, enc) != raw:
                problems.append(f'{name}：解碼再編碼與原檔不一致')
        if self.options.get('font_name'):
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
                            if not e.encrypted or arc.get('filter'):
                                self._index[e.name.rsplit('/', 1)[-1].lower()] = (arc['name'], e.name, arc.get('filter'))
                except (OSError, xp3.Xp3Error):
                    continue
        key = name.replace('\\', '/').rsplit('/', 1)[-1].lower()
        hit = self._index.get(key)
        if hit is None:
            hit = next((self._index[key + ext] for ext in IMAGE_EXT + AUDIO_EXT
                        if key + ext in self._index), None)
        if hit is None:
            return None
        arc_name, entry_name, filt = hit
        base = entry_name.rsplit('/', 1)[-1]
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
