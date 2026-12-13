"""YU-RIS 引擎：ysbin.ypf（YPF 封包）裡的 YSTB 編譯後腳本（.ybn）。

work_dir 結構：
    yuris.json          解包記錄（遊戲目錄、腳本封包相對路徑與 sha1、指令碼、各腳本的原始碼路徑與金鑰）
    orig/<包內路徑>      從封包解出的原始 .ybn（extract 永遠讀這裡，所以 id 穩定）
    scripts/<包內路徑>   inject 寫出的 .ybn（每次從 orig 重算）
repack 把改過的腳本寫回原本的封包，以「相對遊戲根目錄」的路徑輸出（例如 out_dir/pac/ysbin.ypf），
直接覆蓋遊戲裡的同名檔即可。YU-RIS 不讀散檔，所以重建同名封包；未改的檔照原位元組保留。
out_dir 另有 galtl_patched.json（同 BGI、Majiro）：記下成品與 SHA-1，隨遊戲交付，unpack 靠它認出漢化後的封包；
封包本身不加標記（exe 讀法見 ypf.py）。舊版成品檔尾的標記仍認得。

可翻譯的內容：
    WORD 指令        一行台詞或旁白；「名字「台詞」」形式時名字拆成說話人，台詞保留括號
    ES.SEL.SET 的字串參數   E-ris 選項文字
說話人名稱另列在 _names 場景，譯文套用到所有腳本。

options：
    scripts   要抽取的腳本原始碼路徑關鍵字（不分大小寫），預設 ["\\\\scenario"]；都沒有命中時抽全部含台詞的腳本
    key       YSTB 的 XOR 金鑰（8 位十六進位，例如 "d36fac96"）；預設自動判斷
    charmap   借字表 {缺字: 借用 CP932 字}；預設 "auto"：inject 時有缺字就自動產生（存 work/charmap.json），
              repack 把實際用到的表輸出成 out/galtl_charmap.json（做借字字型用）
    allow_patched  允許解包本工具輸出的漢化後封包（collab.from_game 從漢化版抽譯文時用）；預設拒絕
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path

from galtl.engine import Engine, register
from galtl.engines.bgi import bgi_inject
from galtl.project import Entry

from . import ybn
from .ypf import MAGIC, Ypf, exe_problem, supported, write_ypf

NAMES_SCENE = "_names"
PATCHED = "galtl_patched.json"  # 本工具成品的清單 {"engine", "files": {相對路徑: sha1}}
NEED_CODES = ("WORD", "GOSUB", "IF", "ELSE", "LOOP", "RETURNCODE")
# 名字「台詞」：名字 1–12 字、不含標點與括號，整句以對應的右括號收尾
SPEAKER_RE = re.compile(r"^([^「」『』（）()\s、。，！？!?…―ー・]{1,12})(「.*」|『.*』)$", re.S)
SEL_SET = b"ES.SEL.SET"


def _sha1(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _ypfs(game_dir: Path) -> list[Path]:
    return sorted([*Path(game_dir).glob("*.ypf"), *Path(game_dir).glob("*/*.ypf")])


def units(y: ybn.Ystb) -> list[dict]:
    """腳本裡可翻譯的單元，依出現順序：{kind, arg, text, speaker}；choice 另有 quote。"""
    k, out = y.codes, []
    for c in y.cmds:
        if c.code == k["WORD"]:
            raw = y.data(c.args[0])
            text = raw.decode("cp932")
            m = SPEAKER_RE.match(text)
            spk = m.group(1) if m else ""
            # cut：名字的位元組數。CP932 解碼再編碼不一定還原，沒改的部分沿用原位元組
            out.append({"kind": "dialogue" if m else "narration", "arg": c.args[0], "lno": c.lno, "speaker": spk,
                        "text": m.group(2) if m else text, "cut": len(spk.encode("cp932")), "raw": raw})
        elif c.code == k["GOSUB"] and c.args:
            head = ybn.str_const(y.data(c.args[0]))
            if not head or head[1].upper() != SEL_SET:
                continue
            for a in c.args[1:]:
                s = ybn.str_const(y.data(a))
                if s and s[1]:
                    out.append({"kind": "choice", "arg": a, "lno": c.lno, "speaker": "",
                                "text": s[1].decode("cp932"), "quote": s[0]})
    return out


def apply(y: ybn.Ystb, repl: dict[str, str], names: dict[str, str], encode) -> bytes:
    """把譯文寫回腳本。repl 鍵為單元序號（字串）；names 為說話人對照。不改時原樣輸出。"""
    edits = {}
    for i, u in enumerate(units(y)):
        t = repl.get(str(i))
        if u["kind"] == "choice":
            if t is not None:
                q = u["quote"].decode()
                t = t.replace("\n", "").replace(q, "＂" if q == '"' else "＇").replace("\\", "＼")
                edits[u["arg"]] = ybn.make_str(u["quote"], encode(t))
            continue
        if t is None and u["speaker"] not in names:
            continue
        raw, cut = u["raw"], u["cut"]
        name = encode(names[u["speaker"]]) if u["speaker"] in names else raw[:cut]
        edits[u["arg"]] = name + (raw[cut:] if t is None else encode(t.replace("\n", "") or "　"))  # 一個 WORD 一行
    return y.rebuild(edits)


@register
class YurisEngine(Engine):
    name = "yuris"
    title = "YU-RIS（ysbin.ypf）"
    # 免轉區：exe 靜態匯入 version.dll（M.C.催眠研究實測）；存檔資料夾名為 YU-RIS 預設，待實機確認
    compat_proxy = "version.dll"
    compat_ini = {"save": {"dirs": "savedata"}}

    @classmethod
    def detect(cls, game_dir):
        for p in _ypfs(game_dir):
            with open(p, "rb") as f:
                head = f.read(8)
            if head[:4] == MAGIC:
                return 0.95 if supported(int.from_bytes(head[4:8], "little")) else 0.2
        return 0.0

    @staticmethod
    def _ours(game_dir: Path, pack: Ypf) -> bool:
        """pack 是本工具的成品：galtl_patched.json 記的 sha1 相符，或是舊版檔尾有標記。"""
        mark = game_dir / PATCHED
        listed = json.loads(mark.read_text(encoding="utf-8")).get("files", {}) if mark.is_file() else {}
        rel = pack.path.relative_to(game_dir).as_posix()
        return pack.legacy_patched or listed.get(rel) == _sha1(pack.path)

    def _state(self, work_dir: Path) -> dict:
        return json.loads((Path(work_dir) / "yuris.json").read_text(encoding="utf-8"))

    def unpack(self, game_dir, work_dir):
        game_dir, work_dir = Path(game_dir), Path(work_dir)
        pack = None
        for p in _ypfs(game_dir):
            try:
                y = Ypf(p)
            except ValueError:
                continue
            if "ysbin\\ysc.ybn" in y.by_name or any(n.endswith("\\ysc.ybn") for n in y.by_name):
                pack = y
                break
        if pack is None:
            raise ValueError("找不到含 ysc.ybn 的腳本封包（通常是 ysbin.ypf）")
        if self._ours(game_dir, pack) and not self.options.get("allow_patched"):
            raise ValueError(f"{pack.path.name} 是本工具輸出的漢化後檔案，請用原版遊戲解包")
        get = lambda suffix: next((e for n, e in pack.by_name.items() if n.endswith(suffix)), None)  # noqa: E731
        ysc, ystl = get("\\ysc.ybn"), get("\\yst_list.ybn")
        if ystl is None:
            raise ValueError(f"{pack.path.name} 裡沒有 yst_list.ybn")
        names = ybn.command_names(pack.read(ysc))
        codes = {n: i for i, n in reversed(list(enumerate(names)))}  # 全部指令（parse 用指令數檢查金鑰）
        if not set(NEED_CODES) <= set(codes):
            raise ValueError(f"ysc.ybn 缺少指令 {sorted(set(NEED_CODES) - set(codes))}，不是支援的 YU-RIS 版本")
        folder = ysc.name.rsplit("\\", 1)[0]
        sources = ybn.script_list(pack.read(ystl))
        key = bytes.fromhex(self.options["key"]) if self.options.get("key") else None
        orig = work_dir / "orig"
        shutil.rmtree(orig, ignore_errors=True)
        found = {}
        items = sorted(sources.items())
        for n, (i, src) in enumerate(items):
            self.report("解包腳本", n / len(items))
            e = pack.by_name.get(f"{folder}\\yst{i:05d}.ybn".lower())
            if e is None:
                continue  # 巨集、全域定義在編譯時展開，沒有 ybn
            raw = pack.read(e)
            y = ybn.parse(raw, codes, key)
            key = key or y.key  # 同一遊戲通常同一把，之後先試它
            if any(c.code == codes["WORD"] for c in y.cmds):
                found[e.name] = {"source": src, "key": y.key.hex(), "raw": raw}
        want = [w.lower() for w in self.options.get("scripts", ["\\scenario"])]
        picked = {k: v for k, v in found.items() if any(w in v["source"].lower() for w in want)} or found
        if not picked:
            raise ValueError("找不到含台詞的腳本")
        for name, v in picked.items():
            dst = orig / name.replace("\\", "/")
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(v.pop("raw"))
        state = {"game_dir": str(game_dir), "pack": pack.path.relative_to(game_dir).as_posix(),
                 "sha1": _sha1(pack.path), "codes": codes, "scripts": picked}
        (work_dir / "yuris.json").write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        self.report("解包完成", 1.0)

    def _load(self, work_dir: Path, state: dict, name: str, sub: str = "orig") -> ybn.Ystb:
        raw = (Path(work_dir) / sub / name.replace("\\", "/")).read_bytes()
        return ybn.Ystb(raw, state["codes"], bytes.fromhex(state["scripts"][name]["key"]))

    @staticmethod
    def _scene(src: str) -> str:
        return src.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]

    def extract(self, work_dir):
        work_dir = Path(work_dir)
        state = self._state(work_dir)
        scripts = sorted(state["scripts"], key=lambda n: state["scripts"][n]["source"])
        scenes = [self._scene(state["scripts"][n]["source"]) for n in scripts]
        out, names = [], {}
        for n, name in enumerate(scripts):
            self.report("抽取文本", n / len(scripts))
            src = state["scripts"][name]["source"].replace("\\", "/")
            scene = scenes[n] if scenes.count(scenes[n]) == 1 else src.rsplit(".", 1)[0]
            for k, u in enumerate(units(self._load(work_dir, state, name))):
                if u["speaker"]:
                    names.setdefault(u["speaker"], len(names))
                meta = {"file": name, "key": str(k), "line": u["lno"], "kind": u["kind"]}
                out.append(Entry(f"{src}#{k}", u["text"], speaker=u["speaker"], scene=scene, meta=meta,
                                 note="選項" if u["kind"] == "choice" else ""))
        out += [Entry(f"{NAMES_SCENE}#{k}", s, scene=NAMES_SCENE, meta={"kind": "name"},
                      note="說話人名稱：譯文會套用到所有腳本的名字")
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
            elif e.meta.get("file") in state["scripts"]:
                repl.setdefault(e.meta["file"], {})[e.meta["key"]] = e.target
        dst = work_dir / "scripts"
        shutil.rmtree(dst, ignore_errors=True)
        for n, name in enumerate(sorted(state["scripts"])):
            self.report(f"回寫 {name}", n / len(state["scripts"]))
            path = dst / name.replace("\\", "/")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(apply(self._load(work_dir, state, name), repl.get(name, {}), names, encode))
        (work_dir / "missing.json").write_text(json.dumps(missing, ensure_ascii=False, indent=1), encoding="utf-8")
        self.report("回寫完成", 1.0)

    def repack(self, work_dir, out_dir):
        work_dir, out_dir = Path(work_dir), Path(out_dir)
        state = self._state(work_dir)
        changed = {}
        for name in state["scripts"]:
            path = name.replace("\\", "/")
            new = work_dir / "scripts" / path
            if new.is_file() and new.read_bytes() != (work_dir / "orig" / path).read_bytes():
                changed[name] = new.read_bytes()
        if not changed:
            raise ValueError("沒有任何改動的腳本，先 inject")
        cmap = self._charmap(work_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        if cmap:
            (out_dir / "galtl_charmap.json").write_text(json.dumps(cmap, ensure_ascii=False, indent=1), encoding="utf-8")
        dst = out_dir / state["pack"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        self.report(f"重建 {state['pack']}", 0.0)
        write_ypf(Ypf(Path(state["game_dir"]) / state["pack"]), changed, dst)
        (out_dir / PATCHED).write_text(json.dumps({"engine": self.name, "files": {state["pack"]: _sha1(dst)}},
                                                  ensure_ascii=False, indent=1), encoding="utf-8")
        self.report("封包完成", 1.0)

    def verify(self, work_dir):
        """不改譯文時：腳本原樣重建一致；封包原樣重建逐位元組一致；改過的腳本寫入封包後讀得回來。"""
        import tempfile
        work_dir = Path(work_dir)
        state = self._state(work_dir)
        problems = []
        for name in state["scripts"]:
            y = self._load(work_dir, state, name)
            if apply(y, {"-1": ""}, {}, lambda s: s.encode("cp932")) != y.raw or \
                    y.rebuild({u["arg"]: y.data(u["arg"]) for u in units(y)}) != y.raw:
                problems.append(f"{name}：解析後原樣寫回與原檔不一致")
        src = Path(state["game_dir"]) / state["pack"]
        if _sha1(src) != state["sha1"]:
            problems.append(f"{state['pack']}：遊戲裡的檔案已被換成漢化後的版本，略過原樣重建檢查；不需要重新解包")
        else:
            pack = Ypf(src)
            with tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / "t.ypf"
                write_ypf(pack, {}, out)
                if _sha1(out) != state["sha1"]:
                    problems.append(f"{state['pack']}：原樣重建後與原檔不一致")
                # 有回寫就用回寫後的腳本（等同成品），否則用原腳本：重新寫入後要過得了 exe 的檢查、讀得回來
                repl = {}
                for n in state["scripts"]:
                    f = work_dir / "scripts" / n.replace("\\", "/")
                    repl[n] = (f if f.is_file() else work_dir / "orig" / n.replace("\\", "/")).read_bytes()
                write_ypf(pack, repl, out)
                bad = exe_problem(out)
                if bad:
                    problems.append(bad)
                back = Ypf(out)
                if any(back.read(back.by_name[n.lower()]) != b for n, b in repl.items()):
                    problems.append(f"{state['pack']}：重新寫入的腳本讀回不一致")
        miss = work_dir / "missing.json"
        if miss.exists():
            for eid, chars in json.loads(miss.read_text(encoding="utf-8")).items():
                problems.append(f"{eid}：無法編碼的字 {chars}（已保留原文，請加入借字表）")
        return problems
