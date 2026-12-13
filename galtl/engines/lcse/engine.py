"""LC-ScriptEngine（Nexton LikeC）引擎：資料檔＋同名 .lst 索引（lcsebody1、SoundPackSEVo…）＋ .SNX 劇本。

work_dir 結構：
    lcse.json            解包記錄（遊戲目錄、各索引 sha1、腳本所在封包、預覽資源索引）
    orig/<名稱>.SNX       從封包解出的明文腳本（extract 永遠讀這裡，所以 id 穩定）
    scripts/<名稱>.SNX    inject 寫出的腳本（每次從 orig 重算）
repack 只重建含改動腳本的封包：out_dir/<封包名> 與 <封包名>.lst，直接覆蓋遊戲裡的同名檔。

抽出的條目（格式見 snx.py）：訊息（說話人另列 _names）、選項（選單分組另列 _menus）、系統對話框。
譯文換行會寫成引擎的換行碼 0x01；<xx> 是原文裡的控制位元組，請原樣保留。

options：
    charmap    借字表 {缺字: 借用 CP932 字}；預設 "auto"：inject 時有缺字就自動產生（存 work/charmap.json），
               repack 把實際用到的表輸出成 out/galtl_charmap.json（做借字字型、免轉區畫回原字用）
    font_name  有值時把腳本裡設定字型的字串（例如 INIT 的 ＭＳ ゴシック）換成這個字型名
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from galtl.engine import Engine, register
from galtl.engines.bgi import bgi_inject
from galtl.project import Entry

from . import lst as lstf
from . import snx

NAMES_SCENE, MENUS_SCENE = "_names", "_menus"
SCREEN = [800, 600]  # 大催眠的背景圖 800×600；shortcut: 其他解析度的作品出現時改由背景圖尺寸推算
RES_TYPES = {2, 3, 4, 5}  # bmp、png、wav、ogg：預覽用


def _sha1(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _bodies(game_dir: Path) -> list[tuple[Path, int, list]]:
    """遊戲目錄裡所有「資料檔＋同名 .lst」封包：[(資料檔, key, 檔案清單)]。"""
    out = []
    for f in sorted(Path(game_dir).glob("*.lst")):
        body = f.with_suffix("")
        if not body.is_file():
            continue
        try:
            out.append((body, *lstf.read_index(body)))
        except (ValueError, OSError):
            continue
    return out


@register
class LcseEngine(Engine):
    name = "lcse"
    title = "LC-ScriptEngine（Nexton .lst＋.SNX）"
    # 免轉區：執行檔有加殼，殼層匯入表含 VERSION.dll；能否被代理 DLL 接管、存檔位置都未實機確認。
    compat_proxy = "version.dll"

    @classmethod
    def detect(cls, game_dir):
        return 0.9 if any(any(e.type == lstf.SNX for e in ents) for _, _, ents in _bodies(game_dir)) else 0.0

    def _state(self, work_dir: Path) -> dict:
        return json.loads((Path(work_dir) / "lcse.json").read_text(encoding="utf-8"))

    def unpack(self, game_dir, work_dir):
        game_dir, work_dir = Path(game_dir), Path(work_dir)
        orig = work_dir / "orig"
        shutil.rmtree(orig, ignore_errors=True)
        orig.mkdir(parents=True)
        bodies, scripts, res = [], {}, {}
        found = _bodies(game_dir)
        for n, (body, key, ents) in enumerate(found):
            self.report(f"解包 {body.name}", n / max(len(found), 1))
            for e in ents:
                if e.type in RES_TYPES:
                    res.setdefault(e.name.lower(), [body.name, e.offset, e.size, lstf.TYPES[e.type]])
            snxs = [e for e in ents if e.type == lstf.SNX]
            if not snxs:
                continue
            bodies.append({"name": body.name, "lst_sha1": _sha1(lstf.lst_path(body))})
            for e in snxs:
                if any(c in e.name for c in "/\\:"):
                    raise ValueError(f"{body.name}：封包內檔名不合法（{e.name}），疑似損壞")
                raw = lstf.read(body, e, key)
                try:
                    if not snx.units(raw):
                        continue
                except ValueError:
                    continue  # 不是劇本格式的 SNX（例如大催眠的 NECEMEM），原樣留在封包
                fname = e.name + ".SNX"
                if fname in scripts:
                    raise ValueError(f"{body.name}：有兩個劇本都叫 {e.name}")
                (orig / fname).write_bytes(raw)
                scripts[fname] = body.name
        if not scripts:
            raise ValueError("找不到含台詞的 .SNX 劇本")
        state = {"game_dir": str(game_dir), "bodies": bodies, "scripts": scripts, "res": res}
        (work_dir / "lcse.json").write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        self.report("解包完成", 1.0)

    def extract(self, work_dir):
        work_dir = Path(work_dir)
        scripts = sorted(self._state(work_dir)["scripts"])
        out, names, menus = [], {}, {}
        for n, fname in enumerate(scripts):
            self.report("抽取文本", n / len(scripts))
            scene = fname[:-4]
            for k, u in enumerate(snx.units((work_dir / "orig" / fname).read_bytes())):
                if u["kind"] == "font":
                    continue
                speaker = u["head"] if u["kind"] == "message" else ""
                if speaker:
                    names.setdefault(speaker, len(names))
                if u["kind"] == "choice" and u["head"]:
                    menus.setdefault(u["head"], len(menus))
                meta = {"file": fname, "key": str(k), "kind": u["kind"], "screen": SCREEN}
                meta.update({x: u[x] for x in ("voice", "bg") if u[x]})
                note = {"choice": f"選項（選單：{u['head']}）" if u["head"] else "選項",
                        "dialog": "系統對話框"}.get(u["kind"], "")
                out.append(Entry(f"{fname}#{k}", u["text"], speaker=speaker, scene=scene, meta=meta, note=note))
        out += [Entry(f"{NAMES_SCENE}#{k}", s, scene=NAMES_SCENE, meta={"kind": "name"},
                      note="說話人名稱：譯文會套用到所有腳本的名字欄") for s, k in names.items()]
        out += [Entry(f"{MENUS_SCENE}#{k}", s, scene=MENUS_SCENE, meta={"kind": "menu"},
                      note="選單分組名稱：譯文會套用到所有同組選項") for s, k in menus.items()]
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
        (work_dir / "charmap.json").unlink(missing_ok=True)
        if self.options.get("charmap", "auto") == "auto" and any(
                e.target and bgi_inject.missing(e.target) for e in entries):
            cmap = bgi_inject.build_charmap([t for e in entries for t in (e.source, e.target)])
            (work_dir / "charmap.json").write_text(json.dumps(cmap, ensure_ascii=False, indent=1), encoding="utf-8")
        charmap = str.maketrans(self._charmap(work_dir)) or None
        enc = lambda s: (s.translate(charmap) if charmap else s).encode("cp932")  # noqa: E731
        repl: dict[str, dict[str, str]] = {}
        heads = {"name": {}, "menu": {}}
        missing = {}
        for e in entries:
            if not e.target or e.target == e.source:
                continue
            lack = bgi_inject.missing(e.target, "cp932", charmap)
            if lack:
                missing[e.id] = lack  # 保留原文，verify 會列出
            elif e.meta.get("kind") in heads:
                heads[e.meta["kind"]][e.source] = e.target.replace("\r", "").replace("\n", "")
            else:
                repl.setdefault(e.meta["file"], {})[e.meta["key"]] = e.target
        font = self.options.get("font_name") or None
        if font and bgi_inject.missing(font, "cp932"):
            missing["font_name"] = bgi_inject.missing(font, "cp932")
            font = None
        dst = work_dir / "scripts"
        shutil.rmtree(dst, ignore_errors=True)
        dst.mkdir(parents=True)
        scripts = sorted(state["scripts"])
        for n, fname in enumerate(scripts):
            self.report(f"回寫 {fname}", n / len(scripts))
            raw = (work_dir / "orig" / fname).read_bytes()
            mine, new = repl.get(fname, {}), {}
            for k, u in enumerate(snx.units(raw)):
                head = heads["name" if u["kind"] == "message" else "menu"].get(u["head"]) if u["head"] else None
                text = font if u["kind"] == "font" else mine.get(str(k))
                if text is not None or head is not None:
                    new[u["i"]] = snx.make(u, raw, text, head, enc)
            (dst / fname).write_bytes(snx.rebuild(raw, new))
        (work_dir / "missing.json").write_text(json.dumps(missing, ensure_ascii=False, indent=1), encoding="utf-8")
        self.report("回寫完成", 1.0)

    def repack(self, work_dir, out_dir):
        work_dir, out_dir = Path(work_dir), Path(out_dir)
        state = self._state(work_dir)
        game_dir = Path(state["game_dir"])
        changed: dict[str, dict[str, bytes]] = {}
        for fname, body in state["scripts"].items():
            new = work_dir / "scripts" / fname
            if new.is_file() and new.read_bytes() != (work_dir / "orig" / fname).read_bytes():
                changed.setdefault(body, {})[fname[:-4] + ".snx"] = new.read_bytes()
        if not changed:
            raise ValueError("沒有任何改動的腳本，先 inject")
        out_dir.mkdir(parents=True, exist_ok=True)
        cmap = self._charmap(work_dir)
        if cmap:
            (out_dir / "galtl_charmap.json").write_text(json.dumps(cmap, ensure_ascii=False, indent=1), encoding="utf-8")
        for n, (body, repl) in enumerate(sorted(changed.items())):
            self.report(f"重建 {body}", n / len(changed))
            lstf.write(game_dir / body, repl, out_dir / body)
        self.report("封包完成", 1.0)

    def resource(self, work_dir, name):
        if not name:
            return None
        work_dir = Path(work_dir)
        state = self._state(work_dir)
        hit = state.get("res", {}).get(name.lower())
        if not hit:
            return None
        body, off, size, ext = hit
        dst = work_dir / "res" / f"{name.lower()}.{ext}"
        if dst.exists():
            return dst
        try:
            with open(Path(state["game_dir"]) / body, "rb") as f:
                f.seek(off)
                data = f.read(size)
        except OSError:  # 封包被換掉或搬走只影響預覽
            return None
        if len(data) != size:
            return None
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(dst)
        return dst

    def verify(self, work_dir):
        """不改譯文時：腳本經重組流程寫回與原檔一致；封包原樣重建的索引與排放和原檔一致；成品腳本讀得回來。"""
        work_dir = Path(work_dir)
        state = self._state(work_dir)
        game_dir = Path(state["game_dir"])
        problems = []
        enc = lambda s: s.encode("cp932")  # noqa: E731
        for fname in state["scripts"]:
            raw = (work_dir / "orig" / fname).read_bytes()
            units = snx.units(raw)
            same = {u["i"]: snx.make(u, raw, u["text"], u["head"] if u["kind"] in ("message", "choice") else None, enc)
                    for u in units}
            if snx.rebuild(raw, same) != raw or any(snx.parse(raw)[2][i] != b for i, b in same.items()):
                problems.append(f"{fname}：解析後原樣重組與原檔不一致")
            new = work_dir / "scripts" / fname
            if new.is_file():
                try:
                    if len(snx.units(new.read_bytes())) != len(units):
                        problems.append(f"{fname}：回寫後的可翻譯字串數和原檔不同")
                except Exception as e:  # noqa: BLE001
                    problems.append(f"{fname}：回寫後的腳本無法解析（{e}）")
        for b in state["bodies"]:
            src = game_dir / b["name"]
            if _sha1(lstf.lst_path(src)) != b["lst_sha1"]:
                problems.append(f"{b['name']}：遊戲裡的檔案已被換成漢化後的版本，略過原樣重建檢查；不需要重新解包")
                continue
            # 原樣重建時資料逐段照抄，只要排放位置與原索引相同，成品就和原檔逐位元組相同（不必真的寫 600 MB）
            _, ents = lstf.read_index(src)
            offs = lstf.layout(ents, {})
            end = max((offs[i] + e.size for i, e in enumerate(ents)), default=0)
            if any(offs[i] != e.offset for i, e in enumerate(ents)) or end != src.stat().st_size:
                problems.append(f"{b['name']}：封包內資料不連續，重建後會和原檔不同")
        miss = work_dir / "missing.json"
        if miss.exists():
            for eid, chars in json.loads(miss.read_text(encoding="utf-8")).items():
                problems.append(f"{eid}：無法編碼的字 {chars}（已保留原文，請加入借字表）")
        return problems
