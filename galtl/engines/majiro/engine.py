"""Majiro 引擎：MajiroArcV3.000 .arc 封包＋ .mjo（MajiroObjX1.000 加密位元組碼）劇本。

work_dir 結構：
    majiro.json          解包記錄（遊戲目錄、各封包 sha1、腳本所在封包）
    orig/<名稱>.mjo       從封包解出的原始腳本（extract 永遠讀這裡，所以 id 穩定）
    scripts/<名稱>.mjo    inject 寫出的腳本（每次從 orig 重算）
repack 把改過的腳本寫回它們原本所在的封包：out_dir/<原封包名>.arc，直接覆蓋遊戲裡的同名檔。

腳本裡本引擎看得懂的部分：
    text(0x840)「【名字】」後面緊接 line   說話人，套到下一句
    其餘 text(0x840)                       一句台詞或旁白（以 processstr 收尾、txtctl 換頁）
    pushstr(0x801) 的字串多半是檔名與系統用字，不抽。
    shortcut: 選項與系統介面字串（pushstr）不抽；遇到有選項的作品再依呼叫的函式雜湊加 options。
譯文裡的換行會被拿掉（引擎靠 txtctl 指令換行，字串裡的換行字元不會換行）。

options：
    charmap   借字表 {缺字: 借用 CP932 字}；預設 "auto"：inject 時有缺字就自動產生（存 work/charmap.json），
              repack 把實際用到的表輸出成 out/galtl_charmap.json（做借字字型、免轉區畫回原字用）
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from galtl.engine import Engine, register
from galtl.engines.bgi import bgi_inject
from galtl.project import Entry

from . import arc as marc
from . import mjo_lib

NAMES_SCENE = "_names"
SCREEN = [1280, 720]


def _sha1(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _magic(path: Path) -> bytes:
    with open(path, "rb") as f:
        return f.read(16)


def parse(raw: bytes) -> tuple[list[dict], dict[int, str]]:
    """.mjo → (台詞單元, {說話人標記的指令偏移: 名字})。單元：{off, text, speaker}。"""
    ins = mjo_lib.decode(mjo_lib.Mjo(raw=raw).code)
    units, tags, speaker = [], {}, ""
    for i, (off, op, k, *r) in enumerate(ins):
        if k != "text":
            continue
        s = r[0].decode("cp932")
        nxt = ins[i + 1][2] if i + 1 < len(ins) else None
        if nxt == "line" and len(s) > 2 and s[0] == "【" and s[-1] == "】":
            speaker = tags[off] = s[1:-1]
            continue
        units.append({"off": off, "text": s, "speaker": speaker})
        speaker = ""
    return units, tags


def apply(raw: bytes, repl: dict[str, str], names: dict[str, str], encode) -> bytes:
    """把譯文寫回 .mjo。repl 鍵為單元序號（字串）；names 為說話人對照。不改時原樣輸出。"""
    if not repl and not names:
        return raw
    units, tags = parse(raw)
    by_off = {units[int(k)]["off"]: encode(t.replace("\r", "").replace("\n", "")) for k, t in repl.items()}
    by_off.update({off: encode(f"【{names[n]}】") for off, n in tags.items() if n in names})
    return mjo_lib.rebuild(raw, by_off)


@register
class MajiroEngine(Engine):
    name = "majiro"
    title = "Majiro（MajiroArcV3 .arc）"
    # 免轉區：exe 靜態匯入 winmm.dll（同 BGI）；存檔在 savedata\。尚未做 exe 靜態分析與實機確認。
    compat_proxy = "winmm.dll"
    compat_ini = {"save": {"dirs": "savedata"}}

    @classmethod
    def detect(cls, game_dir):
        for f in sorted(Path(game_dir).glob("*.arc")):
            magic = _magic(f)
            if magic == marc.MAGIC:
                return 0.95
            if magic.startswith(b"MajiroArcV"):
                return 0.2  # V1/V2：認得但還不支援
        return 0.0

    def _state(self, work_dir: Path) -> dict:
        return json.loads((Path(work_dir) / "majiro.json").read_text(encoding="utf-8"))

    def unpack(self, game_dir, work_dir):
        game_dir, work_dir = Path(game_dir), Path(work_dir)
        orig = work_dir / "orig"
        shutil.rmtree(orig, ignore_errors=True)
        orig.mkdir(parents=True)
        arcs, scripts = [], {}
        files = [f for f in sorted(game_dir.glob("*.arc")) if _magic(f) == marc.MAGIC]
        for n, f in enumerate(files):
            self.report(f"解包 {f.name}", n / len(files))
            mjos = [e for e in marc.read_index(f) if e.name.lower().endswith(".mjo")]
            if not mjos:
                continue
            arcs.append({"name": f.name, "sha1": _sha1(f)})
            for e in mjos:
                if "/" in e.name or "\\" in e.name or ":" in e.name:
                    raise ValueError(f"{f.name}：封包內檔名不合法（{e.name}），疑似損壞")
                raw = marc.read(f, e)
                if parse(raw)[0]:  # 只留有台詞的腳本
                    (orig / e.name).write_bytes(raw)
                    scripts[e.name] = f.name
        if not scripts:
            raise ValueError("找不到含台詞的 .mjo 劇本")
        state = {"game_dir": str(game_dir), "arcs": arcs, "scripts": scripts}
        (work_dir / "majiro.json").write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        self.report("解包完成", 1.0)

    def extract(self, work_dir):
        work_dir = Path(work_dir)
        scripts = sorted(self._state(work_dir)["scripts"])
        out, names = [], {}
        for n, name in enumerate(scripts):
            self.report("抽取文本", n / len(scripts))
            units, _ = parse((work_dir / "orig" / name).read_bytes())
            scene = name[:-4]
            for k, u in enumerate(units):
                if u["speaker"]:
                    names.setdefault(u["speaker"], len(names))
                out.append(Entry(f"{name}#{k}", u["text"], speaker=u["speaker"], scene=scene,
                                 meta={"file": name, "key": str(k), "offset": u["off"], "screen": SCREEN}))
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
        (work_dir / "charmap.json").unlink(missing_ok=True)
        if self.options.get("charmap", "auto") == "auto" and any(
                e.target and bgi_inject.missing(e.target) for e in entries):
            cmap = bgi_inject.build_charmap([t for e in entries for t in (e.source, e.target)])
            (work_dir / "charmap.json").write_text(json.dumps(cmap, ensure_ascii=False, indent=1), encoding="utf-8")
        charmap = str.maketrans(self._charmap(work_dir)) or None
        encode = lambda s: (s.translate(charmap) if charmap else s).encode("cp932")  # noqa: E731
        repl: dict[str, dict[str, str]] = {}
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
                repl.setdefault(e.meta["file"], {})[e.meta["key"]] = e.target
        dst = work_dir / "scripts"
        shutil.rmtree(dst, ignore_errors=True)
        dst.mkdir(parents=True)
        scripts = sorted(state["scripts"])
        for n, name in enumerate(scripts):
            self.report(f"回寫 {name}", n / len(scripts))
            raw = (work_dir / "orig" / name).read_bytes()
            (dst / name).write_bytes(apply(raw, repl.get(name, {}), names, encode))
        (work_dir / "missing.json").write_text(json.dumps(missing, ensure_ascii=False, indent=1), encoding="utf-8")
        self.report("回寫完成", 1.0)

    def repack(self, work_dir, out_dir):
        work_dir, out_dir = Path(work_dir), Path(out_dir)
        state = self._state(work_dir)
        game_dir = Path(state["game_dir"])
        changed: dict[str, dict[str, bytes]] = {}
        for name, arc_name in state["scripts"].items():
            new = work_dir / "scripts" / name
            if new.is_file() and new.read_bytes() != (work_dir / "orig" / name).read_bytes():
                changed.setdefault(arc_name, {})[name] = new.read_bytes()
        if not changed:
            raise ValueError("沒有任何改動的腳本，先 inject")
        out_dir.mkdir(parents=True, exist_ok=True)
        cmap = self._charmap(work_dir)
        if cmap:
            (out_dir / "galtl_charmap.json").write_text(json.dumps(cmap, ensure_ascii=False, indent=1), encoding="utf-8")
        for n, (arc_name, repl) in enumerate(sorted(changed.items())):
            self.report(f"重建 {arc_name}", n / len(changed))
            marc.write(game_dir / arc_name, repl, out_dir / arc_name)
        self.report("封包完成", 1.0)

    def verify(self, work_dir):
        """不改譯文時：腳本經重組流程寫回與原檔一致；含腳本的封包原樣重建逐位元組一致；成品腳本讀得回來。"""
        import tempfile
        work_dir = Path(work_dir)
        state = self._state(work_dir)
        game_dir = Path(state["game_dir"])
        problems = []
        for name in state["scripts"]:
            raw = (work_dir / "orig" / name).read_bytes()
            units, _ = parse(raw)
            same = {u["off"]: u["text"].encode("cp932") for u in units}
            if mjo_lib.rebuild(raw, same) != raw:
                problems.append(f"{name}：解析後原樣重組與原檔不一致")
            new = work_dir / "scripts" / name
            if new.is_file():
                try:
                    if len(parse(new.read_bytes())[0]) != len(units):
                        problems.append(f"{name}：回寫後的台詞數和原檔不同")
                except Exception as e:  # noqa: BLE001
                    problems.append(f"{name}：回寫後的腳本無法解析（{e}）")
        sha = {a["name"]: a["sha1"] for a in state["arcs"]}
        with tempfile.TemporaryDirectory() as tmp:
            for arc_name in sorted(set(state["scripts"].values())):
                src = game_dir / arc_name
                if _sha1(src) != sha.get(arc_name):
                    problems.append(f"{arc_name}：遊戲裡的檔案已被換成漢化後的版本，略過原樣重建檢查；不需要重新解包")
                    continue
                out = Path(tmp) / arc_name
                marc.write(src, {}, out)
                if _sha1(out) != sha[arc_name]:
                    problems.append(f"{arc_name}：原樣重建後與原檔不一致")
        miss = work_dir / "missing.json"
        if miss.exists():
            for eid, chars in json.loads(miss.read_text(encoding="utf-8")).items():
                problems.append(f"{eid}：無法編碼的字 {chars}（已保留原文，請加入借字表）")
        return problems
