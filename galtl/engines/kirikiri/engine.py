"""KiriKiri2 / KiriKiriZ（KAG）引擎：未加密 XP3 + 明文 .ks → patch.xp3。

work_dir 結構：
    kirikiri.json        解包記錄（來源封包、各腳本所在封包）
    orig/<包內路徑>.ks   從封包解出的原始腳本，extract 永遠讀這裡（所以 id 穩定）
    patch/<檔名>.ks      inject 寫出的譯文腳本（只放有改動的）
repack 把 patch/ 打成 out_dir/patch.xp3（遊戲已有 patch.xp3 時用 patchN.xp3）。

options：
    archives   要解的封包檔名，預設遊戲目錄下全部 *.xp3（patch*.xp3 依序覆蓋前面的）
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
from pathlib import Path

from galtl.engine import Engine, register
from galtl.project import Entry

from . import ks, xp3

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
        scripts, arcs = {}, []
        for arc in _archives(game_dir, self.options.get('archives')):
            arcs.append({'name': arc.name, 'sha1': _sha1(arc)})
            with xp3.Archive(str(arc)) as a:
                for e in a.entries:
                    if not e.name.lower().endswith('.ks') or e.encrypted:
                        continue
                    p = xp3._safe_join(str(orig), e.name)
                    Path(p).parent.mkdir(parents=True, exist_ok=True)
                    Path(p).write_bytes(a.read(e))
                    scripts[e.name] = arc.name     # 後面的封包覆蓋前面的
        state = {'game_dir': str(game_dir), 'archives': arcs, 'scripts': scripts}
        (work_dir / 'kirikiri.json').write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')

    def _state(self, work_dir: Path) -> dict:
        return json.loads((work_dir / 'kirikiri.json').read_text(encoding='utf-8'))

    def extract(self, work_dir):
        work_dir = Path(work_dir)
        out = []
        for name in sorted(self._state(work_dir)['scripts']):
            text, _ = ks.decode((work_dir / 'orig' / name).read_bytes())
            scene = name.rsplit('/', 1)[-1][:-3]
            for u in ks.units(text):
                out.append(Entry(f'{name}#{u.line + 1}', u.text, scene=scene,
                                 meta={'file': name, 'line': u.line, 'kind': u.kind}))
        return out

    def inject(self, work_dir, entries):
        work_dir = Path(work_dir)
        patch = work_dir / 'patch'
        shutil.rmtree(patch, ignore_errors=True)    # 每次從原檔重算，可重複執行
        by_file: dict[str, dict[int, tuple[str, str]]] = {}
        for e in entries:
            if e.target and e.target != e.source:
                by_file.setdefault(e.meta['file'], {})[e.meta['line']] = (e.source, e.target)
        flat: dict[str, str] = {}
        for name, repl in sorted(by_file.items()):
            base = name.rsplit('/', 1)[-1]
            # shortcut: patch 內一律平放（吉里吉里按檔名搜 autopath），同名不同目錄直接報錯；遇到再改成保留目錄
            if base.lower() in flat:
                raise ValueError(f'patch 內檔名衝突：{flat[base.lower()]} 與 {name}')
            flat[base.lower()] = name
            data = ks.apply((work_dir / 'orig' / name).read_bytes(), repl)
            patch.mkdir(parents=True, exist_ok=True)
            (patch / base).write_bytes(data)

    def repack(self, work_dir, out_dir):
        work_dir, out_dir = Path(work_dir), Path(out_dir)
        patch = work_dir / 'patch'
        if not patch.is_dir() or not any(patch.iterdir()):
            raise ValueError('沒有任何譯文，先 inject')
        game_dir = Path(self._state(work_dir)['game_dir'])
        nums = [int(m.group(1) or 1) for p in game_dir.glob('*.xp3') if (m := PATCH_RE.match(p.name))]
        name = 'patch.xp3' if not nums else f'patch{max(nums) + 1}.xp3'
        out_dir.mkdir(parents=True, exist_ok=True)
        xp3.pack_dir(str(patch), str(out_dir / name))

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
        return problems
