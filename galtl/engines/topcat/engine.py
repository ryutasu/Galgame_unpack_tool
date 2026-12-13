"""TOPCAT 引擎（操心術３）：TCD3 封包＋ .TCT（LZ 壓縮、位元旋轉的 token 腳本）。

work_dir 結構：
    topcat.json          解包記錄（遊戲目錄、劇本封包名與 sha1、腳本清單）
    orig/<名稱>.TCT       解壓後的原始腳本（extract 永遠讀這裡，所以 id 穩定）
    scripts/<名稱>.TCT    inject 寫出的腳本（每次從 orig 重算）
repack 只重建劇本封包（操心術３ 是 DATA2.TCD）：out_dir/<同名>.TCD 直接覆蓋遊戲裡的檔。
封包裡的標籤表記著每個標籤在腳本裡的位元組位置，譯文長度一變就照區塊重算。

譯文一行對應對話框一行（原文的換行）。行數比原文少時補全形空白；
沒換行且太長時依 options.line_width（預設 26 個字）自動折行；
折完仍比原文多行時多的併到最後一行，verify 會列出來。

options：
    charmap      借字表，同 Majiro；預設 "auto"
    line_width   自動折行的字數（全形字算 1、半形算 0.5），0 = 不折行
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from galtl.engine import NOTHING_TO_PACK, Engine, register
from galtl.engines.bgi import bgi_inject
from galtl.project import Entry

from . import script as tscript
from . import tcd

NAMES_SCENE = "_names"
SCREEN = [800, 600]  # exe 裡 push 800 / push 600 最多，推測；待實機確認
NO_BREAK_START = "、。，．・：；？！ー…‥」』）〕］｝〉》】々ぁぃぅぇぉっゃゅょァィゥェォッャュョ,.!?)]"


def _sha1(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _tcds(game_dir: Path) -> list[Path]:
    out = []
    for f in sorted(Path(game_dir).iterdir()):
        if f.is_file() and f.suffix.upper() == ".TCD":
            with open(f, "rb") as fh:
                if fh.read(3) == b"TCD":
                    out.append(f)
    return out


def _width(s: str) -> float:
    return sum(0.5 if ord(c) < 0x80 or 0xFF61 <= ord(c) <= 0xFF9F else 1 for c in s)


def wrap(text: str, width: float) -> str:
    """沒有換行的長句依字數折行，句讀與收尾括號不放行首。"""
    if not width or "\n" in text or _width(text) <= width:
        return text
    lines, cur = [], ""
    for c in text:
        if cur and _width(cur + c) > width and c not in NO_BREAK_START:
            lines.append(cur)
            cur = ""
        cur += c
    return "\n".join(lines + [cur])


@register
class TopcatEngine(Engine):
    name = "topcat"
    title = "TOPCAT（TCD3 .TCD）"
    # 免轉區：exe 靜態匯入 WINMM.dll，畫字用 CreateFontIndirectA＋TextOutA；存檔在 SAVE\。尚未實機確認。
    compat_proxy = "winmm.dll"
    compat_ini = {"save": {"dirs": "SAVE"}}

    @classmethod
    def detect(cls, game_dir):
        try:
            files = _tcds(game_dir)
        except OSError:
            return 0.0
        score = 0.0
        for f in files:
            if tcd.magic(f) == tcd.MAGIC:
                try:
                    if any(it.section == 0 for it in tcd.read_index(f).items):
                        return 0.95
                except ValueError:
                    pass
                score = max(score, 0.5)
            else:
                score = max(score, 0.2)  # TCD2 等舊版：認得但還不支援
        return score

    def _state(self, work_dir: Path) -> dict:
        return json.loads((Path(work_dir) / "topcat.json").read_text(encoding="utf-8"))

    def unpack(self, game_dir, work_dir):
        game_dir, work_dir = Path(game_dir), Path(work_dir)
        files = _tcds(game_dir)
        if not files:
            raise ValueError("找不到 .TCD 封包")
        old = [f.name for f in files if tcd.magic(f) != tcd.MAGIC]
        found = None
        for f in files:
            if f.name in old:
                continue
            t = tcd.read_index(f)
            if any(it.section == 0 for it in t.items):
                found = t
                break
        if found is None:
            if old:
                raise ValueError(f"封包是舊版格式（{'、'.join(old)}，不是 TCD3），目前只支援 TCD3；"
                                 "請把封包開頭 16 個位元組與檔案大小回報給開發者")
            raise ValueError("TCD3 封包裡都沒有 .TCT 劇本（劇本可能放在 ISO 或其他資料夾）")
        why = tcd.check_rebuildable(found)
        if why:
            raise ValueError(f"{found.path.name}：{why}，目前的重建方式不適用，請回報給開發者")
        if found.labels is None:
            raise ValueError(f"{found.path.name}：沒有標籤表，和已知的操心術３格式不同，請回報給開發者")
        orig = work_dir / "orig"
        shutil.rmtree(orig, ignore_errors=True)
        orig.mkdir(parents=True)
        scripts = {}
        items = [it for it in found.items if it.section == 0]
        for n, it in enumerate(items):
            self.report(f"解包 {it.name}", n / len(items))
            base = it.name.split("\\")[-1]
            if "/" in base or ":" in base or base.startswith("."):
                raise ValueError(f"封包內檔名不合法（{it.name}），疑似損壞")
            raw = tcd.unpack_tct(tcd.read(found, it))
            (orig / base).write_bytes(raw)
            scripts[base] = it.name
        state = {"game_dir": str(game_dir), "tcd": found.path.name, "sha1": _sha1(found.path), "scripts": scripts}
        (work_dir / "topcat.json").write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        self.report("解包完成", 1.0)

    def extract(self, work_dir):
        work_dir = Path(work_dir)
        scripts = list(self._state(work_dir)["scripts"])
        out, names = [], {}
        for n, name in enumerate(scripts):
            self.report("抽取文本", n / len(scripts))
            sc = tscript.parse((work_dir / "orig" / name).read_bytes())
            scene = name.rsplit(".", 1)[0]
            for k, u in enumerate(sc.units):
                if u.speaker:
                    names.setdefault(u.speaker, len(names))
                meta = {"file": name, "key": k, "line": u.lines[0].lineno, "screen": SCREEN}
                if u.voice:
                    meta["voice"] = u.voice
                if u.bg:
                    meta["bg"] = u.bg
                note = "原文有注音（ルビ），翻譯後注音不顯示" if u.ruby else ""
                out.append(Entry(f"{name}#{k}", u.text, speaker=u.speaker, scene=scene, meta=meta, note=note))
        out += [Entry(f"{NAMES_SCENE}#{k}", s, scene=NAMES_SCENE, meta={"kind": "name"},
                      note="說話人名稱：譯文會套用到所有腳本的名字欄")
                for s, k in names.items()]
        self.report("抽取完成", 1.0)
        return out

    def _charmap(self, work_dir: Path) -> dict:
        cmap = self.options.get("charmap", "auto")
        if cmap == "auto":
            f = Path(work_dir) / "charmap.json"
            return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        return cmap if isinstance(cmap, dict) else {}

    def inject(self, work_dir, entries):
        work_dir = Path(work_dir)
        state = self._state(work_dir)
        width = float(self.options.get("line_width", 26) or 0)
        (work_dir / "charmap.json").unlink(missing_ok=True)
        if self.options.get("charmap", "auto") == "auto" and any(
                e.target and bgi_inject.missing(e.target) for e in entries):
            cmap = bgi_inject.build_charmap([t for e in entries for t in (e.source, e.target)])
            (work_dir / "charmap.json").write_text(json.dumps(cmap, ensure_ascii=False, indent=1), encoding="utf-8")
        charmap = str.maketrans(self._charmap(work_dir)) or None
        encode = lambda s: (s.translate(charmap) if charmap else s).encode("cp932")  # noqa: E731
        repl: dict[str, dict[int, str]] = {}
        names, missing = {}, {}
        for e in entries:
            if not e.target or e.target == e.source:
                continue
            lack = bgi_inject.missing(e.target, "cp932", charmap)
            if lack:
                missing[e.id] = lack  # 保留原文，verify 會列出
            elif e.meta.get("kind") == "name":
                names[e.source] = e.target.replace("\n", "")
            else:
                repl.setdefault(e.meta["file"], {})[int(e.meta["key"])] = wrap(e.target, width)
        dst = work_dir / "scripts"
        shutil.rmtree(dst, ignore_errors=True)
        dst.mkdir(parents=True)
        over = []
        for n, name in enumerate(state["scripts"]):
            self.report(f"回寫 {name}", n / len(state["scripts"]))
            sc = tscript.parse((work_dir / "orig" / name).read_bytes())
            raw, _, o = tscript.apply(sc, repl.get(name, {}), names, encode)
            over += [f"{name}#{k}" for k in o]
            (dst / name).write_bytes(raw)
        (work_dir / "missing.json").write_text(json.dumps(missing, ensure_ascii=False, indent=1), encoding="utf-8")
        (work_dir / "overflow.json").write_text(json.dumps(over, ensure_ascii=False, indent=1), encoding="utf-8")
        self.report("回寫完成", 1.0)

    def _label_offsets(self, t: tcd.Tcd, state: dict, work_dir: Path) -> list[int]:
        """依區塊序號把每個標籤搬到新腳本的同一個區塊。"""
        items = [it for it in t.items if it.section == 0]
        by_item = {v: k for k, v in state["scripts"].items()}
        offs = list(t.labels.offsets)
        for fi, it in enumerate(items):
            name = by_item.get(it.name)
            new = work_dir / "scripts" / name if name else None
            if not new or not new.is_file():
                continue
            old_starts = [b[0] for b in tscript.blocks((work_dir / "orig" / name).read_bytes())]
            new_starts = [b[0] for b in tscript.blocks(new.read_bytes())]
            idx = {o: i for i, o in enumerate(old_starts)}
            for j in range(t.labels.first[fi], t.labels.first[fi + 1]):
                i = idx.get(offs[j] + 4)
                if i is None:
                    raise ValueError(f"{name}：標籤位置 {offs[j]} 不在區塊起點，無法重算")
                offs[j] = new_starts[i] - 4
        return offs

    def repack(self, work_dir, out_dir):
        work_dir, out_dir = Path(work_dir), Path(out_dir)
        state = self._state(work_dir)
        src = Path(state["game_dir"]) / state["tcd"]
        if _sha1(src) != state["sha1"]:
            raise ValueError(f"{src.name} 已經不是解包時的原檔（可能已被換成漢化版），請放回原檔再輸出")
        t = tcd.read_index(src)
        changed = {}
        names = list(state["scripts"].items())
        for n, (name, item) in enumerate(names):
            new = work_dir / "scripts" / name
            if new.is_file() and new.read_bytes() != (work_dir / "orig" / name).read_bytes():
                self.report(f"壓縮 {name}", n / len(names))
                changed[item] = tcd.pack_tct(new.read_bytes())
        if not changed:
            raise ValueError(NOTHING_TO_PACK)
        out_dir.mkdir(parents=True, exist_ok=True)
        cmap = self._charmap(work_dir)
        if cmap:
            (out_dir / "galtl_charmap.json").write_text(json.dumps(cmap, ensure_ascii=False, indent=1), encoding="utf-8")
        self.report(f"重建 {src.name}", 0.95)
        tcd.write(t, changed, out_dir / src.name, self._label_offsets(t, state, work_dir))
        self.report("封包完成", 1.0)

    def resource(self, work_dir, name):
        """語音／音效：在遊戲資料夾所有 TCD3 封包裡找同名的 OGG/WAV（OGG 補回 CRC）。圖片（SPD）尚未支援。"""
        work_dir = Path(work_dir)
        cache = work_dir / "res" / (name.replace("\\", "_").replace("/", "_") + ".ogg")
        for ext in (".ogg", ".wav"):
            if cache.with_suffix(ext).is_file():
                return cache.with_suffix(ext)
        key = name.upper()
        for f in _tcds(Path(self._state(work_dir)["game_dir"])):
            if tcd.magic(f) != tcd.MAGIC:
                continue
            t = tcd.read_index(f)
            for it in t.items:
                if it.section in (3, 4) and it.name.rsplit(".", 1)[0].upper() in (key, key.split("\\")[-1]):
                    data = tcd.read(t, it)
                    out = cache.with_suffix(".ogg" if it.section == 3 else ".wav")
                    out.parent.mkdir(parents=True, exist_ok=True)
                    out.write_bytes(tcd.restore_ogg(data) if it.section == 3 else data)
                    return out
        return None

    def verify(self, work_dir):
        """不改譯文時封包原樣重建逐位元組一致；改過的腳本能壓縮解壓還原、台詞數不變、標籤落在區塊起點。"""
        import tempfile
        work_dir = Path(work_dir)
        state = self._state(work_dir)
        src = Path(state["game_dir"]) / state["tcd"]
        problems = []
        if _sha1(src) != state["sha1"]:
            problems.append(f"{src.name}：遊戲裡的檔案已被換成漢化後的版本，略過原樣重建檢查；不需要重新解包")
            t = None
        else:
            t = tcd.read_index(src)
            with tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / src.name
                tcd.write(t, {}, out)
                if _sha1(out) != state["sha1"]:
                    problems.append(f"{src.name}：原樣重建後與原檔不一致")
        for name in state["scripts"]:
            orig = (work_dir / "orig" / name).read_bytes()
            new_f = work_dir / "scripts" / name
            if not new_f.is_file() or new_f.read_bytes() == orig:
                continue
            new = new_f.read_bytes()
            try:
                if len(tscript.parse(new).units) != len(tscript.parse(orig).units):
                    problems.append(f"{name}：回寫後的台詞數和原檔不同")
            except Exception as e:  # noqa: BLE001
                problems.append(f"{name}：回寫後的腳本無法解析（{e}）")
            if tcd.unpack_tct(tcd.pack_tct(new)) != new:
                problems.append(f"{name}：壓縮後解不回原內容")
        if t is not None:
            try:
                self._label_offsets(t, state, work_dir)
            except ValueError as e:
                problems.append(str(e))
        miss = work_dir / "missing.json"
        if miss.exists():
            for eid, chars in json.loads(miss.read_text(encoding="utf-8")).items():
                problems.append(f"{eid}：無法編碼的字 {chars}（已保留原文，請加入借字表）")
        over = work_dir / "overflow.json"
        if over.exists():
            for eid in json.loads(over.read_text(encoding="utf-8")):
                problems.append(f"{eid}：譯文行數比原文多，多的行已併到最後一行（對話框可能放不下，請縮短）")
        return problems
