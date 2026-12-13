"""Majiro 引擎：MajiroArcV3.000 .arc 封包＋ .mjo（MajiroObjX1.000 加密位元組碼）劇本。

work_dir 結構：
    majiro.json          解包記錄（遊戲目錄、各封包 sha1、腳本所在封包）
    orig/<名稱>.mjo       從封包解出的原始腳本（extract 永遠讀這裡，所以 id 穩定）
    scripts/<名稱>.mjo    inject 寫出的腳本（每次從 orig 重算）
repack 把改過的腳本打成補丁封包 out_dir/update.arc（原封包不動），旁邊放 galtl_patched.json 記下成品雜湊：exe 先找 update*.arc 再找 scenario.arc，
遊戲已有別人的 update*.arc 時取更高的編號。unpack 依 exe 的搜尋順序取腳本，並略過本工具的補丁（allow_patched 時照解）。

腳本裡本引擎看得懂的部分：
    text(0x840)「【名字】」後面緊接 line   說話人，套到下一句
    其餘 text(0x840)                       一句台詞或旁白（以 processstr 收尾、txtctl 換頁）
    pushstr(0x801) 的字串多半是檔名與系統用字，不抽。
    shortcut: 選項與系統介面字串（pushstr）不抽；遇到有選項的作品再依呼叫的函式雜湊加 options。
譯文裡的換行會被拿掉（引擎靠 txtctl 指令換行，字串裡的換行字元不會換行）。

options：
    functions 函式雜湊 → image / sprite / voice（設定檔 config_<slug>.json），給預覽用；沒有就不填預覽資料
    allow_patched  也解本工具輸出的補丁封包（collab.from_game 從漢化版收回譯文用）；預設略過
    charmap   借字表 {缺字: 借用 CP932 字}；預設 "auto"：inject 時有缺字就自動產生（存 work/charmap.json），
              repack 把實際用到的表輸出成 out/galtl_charmap.json（做借字字型、免轉區畫回原字用）
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path

from galtl.engine import NOTHING_TO_PACK, Engine, register
from galtl.engines.bgi import bgi_inject
from galtl.project import Entry

from . import arc as marc
from . import image as mimage
from . import mjo_lib

NAMES_SCENE = "_names"
RES_EXT = (".rct", ".rc8", ".png", ".jpg", ".bmp", ".ogg", ".wav")
SCREEN = [1280, 720]


def _sha1(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


# exe 依這個順序登錄封包、找檔時由前往後找、取第一個找到的：同名稱 12 → 1 → 無編號（docs/locale-majiro.md）
ARC_ORDER = ("update", "fastdata", "scenario", "data", "slowdata", "stream", "voice")


def _priority(stem: str) -> tuple[int, int] | None:
    """封包的搜尋順序（小的先找）；exe 不會載入的檔名回傳 None。"""
    m = re.fullmatch(r"([a-z]+?)(\d*)", stem.lower())
    if not m or m.group(1) not in ARC_ORDER or (m.group(2) and not 1 <= int(m.group(2)) <= 12):
        return None
    return ARC_ORDER.index(m.group(1)), -int(m.group(2) or 0)


def _patch_name(files: list[Path], ours: set[str]) -> str:
    """補丁封包名：update.arc；遊戲已有別人的 update*.arc 時取比它們都高的編號，搜尋時才會先找到我們的。"""
    nums = [-_priority(f.stem)[1] for f in files if f.stem.lower().startswith("update") and f.name.lower() not in ours]
    if not nums:
        return "update.arc"
    if max(nums) >= 12:
        raise ValueError("遊戲已經有 update12.arc，沒有更高的補丁編號可用")
    return f"update{max(nums) + 1}.arc"


PATCHED = "galtl_patched.json"  # 同 BGI：本工具成品的清單 {"engine", "files": {檔名: sha1}}，隨遊戲交付


def _ours(game_dir: Path) -> set[str]:
    """遊戲資料夾裡本工具輸出的封包（檔名小寫）：清單裡 sha1 相符的，加上 v0.1.4 檔尾有舊標記的。"""
    mark = game_dir / PATCHED
    listed = json.loads(mark.read_text(encoding="utf-8")).get("files", {}) if mark.is_file() else {}
    out = {n.lower() for n, h in listed.items() if (game_dir / n).is_file() and _sha1(game_dir / n) == h}
    return out | {f.name.lower() for f in game_dir.glob("update*.arc") if marc.is_legacy_patch(f)}


def _magic(path: Path) -> bytes:
    with open(path, "rb") as f:
        return f.read(16)


def parse(raw: bytes, roles: dict[int, str] | None = None) -> tuple[list[dict], dict[int, str]]:
    """.mjo → (台詞單元, {說話人標記的指令偏移: 名字})。單元：{off, text, speaker, meta}。

    roles = {函式雜湊: image / sprite / voice}（設定檔的 functions）：照呼叫順序記下當下的背景、立繪與下一句的語音，
    放進 meta 給預覽用；參數取同一行裡最後壓入的字串，空字串表示清掉。
    """
    ins = mjo_lib.decode(mjo_lib.Mjo(raw=raw).code)
    units, tags, speaker = [], {}, ""
    roles = roles or {}
    state: dict = {}
    strs: list[str] = []
    for i, (off, op, k, *r) in enumerate(ins):
        if k == "line":
            strs = []
        elif k == "pushstr":
            strs.append(r[0].decode("cp932", "replace"))
        elif k in ("call", "syscall"):
            role, name = roles.get(r[0]), strs[-1] if strs else None
            strs = []
            if role == "image" and name is not None:
                state["bg"] = name
            elif role == "sprite" and name is not None:
                # shortcut: 立繪當成整個畫面大小的圖層（3つの催眠 的立繪都是 1280×720），別的作品要位置時再讀呼叫的座標參數
                state["sprites"] = [{"name": name, "x": 0, "y": 0}] if name else []
            elif role == "voice" and name:
                state["voice"] = name
        if k != "text":
            continue
        s = r[0].decode("cp932")
        nxt = ins[i + 1][2] if i + 1 < len(ins) else None
        if nxt == "line" and len(s) > 2 and s[0] == "【" and s[-1] == "】":
            speaker = tags[off] = s[1:-1]
            continue
        meta = {k: v for k, v in state.items() if v}
        state.pop("voice", None)  # 語音只屬於下一句
        units.append({"off": off, "text": s, "speaker": speaker, "meta": meta})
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
    # 免轉區（docs/locale-majiro.md）：exe 靜態匯入 winmm.dll（同 BGI）；存檔在 savedata\。尚未實機確認。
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
        arcs, scripts, seen, index = [], {}, set(), {}
        ours = _ours(game_dir)
        files = sorted((f for f in game_dir.glob("*.arc") if _priority(f.stem) and _magic(f) == marc.MAGIC),
                       key=lambda f: _priority(f.stem))
        for n, f in enumerate(files):
            self.report(f"解包 {f.name}", n / len(files))
            if f.name.lower() in ours and not self.options.get("allow_patched"):
                    continue  # 自家補丁不當原檔，否則譯文會變成原文；allow_patched（collab.from_game 收回譯文）時照解
            entries = marc.read_index(f)
            for k, e in enumerate(entries):  # 預覽資源：同名取搜尋順序在前的
                if e.name.lower().endswith(RES_EXT):
                    index.setdefault(e.name.lower(), [f.name, k])
            mjos = [e for e in entries if e.name.lower().endswith(".mjo") and e.name.lower() not in seen]
            if not mjos:
                continue
            arcs.append({"name": f.name, "sha1": _sha1(f)})
            for e in mjos:
                if "/" in e.name or "\\" in e.name or ":" in e.name:
                    raise ValueError(f"{f.name}：封包內檔名不合法（{e.name}），疑似損壞")
                seen.add(e.name.lower())  # exe 依搜尋順序取第一個找到的
                raw = marc.read(f, e)
                if parse(raw)[0]:  # 只留有台詞的腳本
                    (orig / e.name).write_bytes(raw)
                    scripts[e.name] = f.name
        if not scripts:
            raise ValueError("找不到含台詞的 .mjo 劇本" + ("（遊戲裡只有本工具輸出的漢化補丁，請用原版遊戲）" if ours else ""))
        state = {"game_dir": str(game_dir), "arcs": arcs, "scripts": scripts, "patch": _patch_name(files, ours),
                 "index": index}
        (work_dir / "majiro.json").write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        self.report("解包完成", 1.0)

    def extract(self, work_dir):
        work_dir = Path(work_dir)
        scripts = sorted(self._state(work_dir)["scripts"])
        roles = {int(h, 16): v for h, v in self.options.get("functions", {}).items()}
        out, names = [], {}
        for n, name in enumerate(scripts):
            self.report("抽取文本", n / len(scripts))
            units, _ = parse((work_dir / "orig" / name).read_bytes(), roles)
            scene = name[:-4]
            for k, u in enumerate(units):
                if u["speaker"]:
                    names.setdefault(u["speaker"], len(names))
                out.append(Entry(f"{name}#{k}", u["text"], speaker=u["speaker"], scene=scene,
                                 meta={"file": name, "key": str(k), "offset": u["off"], "screen": SCREEN,
                                       **u["meta"]}))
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

    def _patch_files(self, work_dir: Path, state: dict) -> list[tuple[str, int, bytes]]:
        """改過的腳本 [(檔名, 原封包裡的雜湊, 新內容)]。"""
        game_dir, hashes, out = Path(state["game_dir"]), {}, []
        for name, arc_name in sorted(state["scripts"].items()):
            new = work_dir / "scripts" / name
            if new.is_file() and new.read_bytes() != (work_dir / "orig" / name).read_bytes():
                if arc_name not in hashes:
                    hashes[arc_name] = {e.name: e.hash for e in marc.read_index(game_dir / arc_name)}
                out.append((name, hashes[arc_name][name], new.read_bytes()))
        return out

    def repack(self, work_dir, out_dir):
        """改過的腳本打成補丁封包 out_dir/update.arc（遊戲已有 update*.arc 時取更高的編號），原封包不動。"""
        work_dir, out_dir = Path(work_dir), Path(out_dir)
        state = self._state(work_dir)
        files = self._patch_files(work_dir, state)
        if not files:
            raise ValueError(NOTHING_TO_PACK)
        out_dir.mkdir(parents=True, exist_ok=True)
        cmap = self._charmap(work_dir)
        if cmap:
            (out_dir / "galtl_charmap.json").write_text(json.dumps(cmap, ensure_ascii=False, indent=1), encoding="utf-8")
        name = state.get("patch", "update.arc")
        self.report(f"建立 {name}", 0.5)
        marc.write_patch(files, out_dir / name)
        (out_dir / PATCHED).write_text(json.dumps({"engine": self.name, "files": {name: _sha1(out_dir / name)}},
                                                  ensure_ascii=False, indent=1), encoding="utf-8")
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
            files = self._patch_files(work_dir, state)
            if files:  # 補丁封包過得了 exe 的檢查、讀得回來
                out = Path(tmp) / "patch.arc"
                marc.write_patch(files, out)
                bad = marc.exe_problem(out)
                if bad:
                    problems.append(bad)
                body = {n: b for n, _, b in files}
                idx = marc.read_index(out)
                if any(marc.read(out, e) != body[e.name] for e in idx) or len(idx) != len(files):
                    problems.append("補丁封包讀回不一致")
            for arc_name in sorted(set(state["scripts"].values())):
                src = game_dir / arc_name
                if arc_name.lower() in _ours(game_dir):
                    continue  # allow_patched 時腳本來自自家補丁，不是原檔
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

    def resource(self, work_dir, name):
        if not name:
            return None
        work_dir = Path(work_dir)
        state = self._state(work_dir)
        index, game_dir = state.get("index", {}), Path(state["game_dir"])
        key = next((name.lower() + ext for ext in ("",) + RES_EXT if name.lower() + ext in index), None)
        if key is None:
            return None
        def load(n):  # noqa: E306
            hit = index.get(n.lower()) or index.get(n.lower() + ".rct")
            if not hit:
                return None
            return marc.read(game_dir / hit[0], marc.read_index(game_dir / hit[0])[hit[1]])
        dst = work_dir / "res" / (key[:-4] + ".png" if key.endswith((".rct", ".rc8")) else key)
        if dst.exists():
            return dst
        try:
            data = load(key)
            if key.endswith((".rct", ".rc8")):
                data = mimage.to_png(data, load, load(key[:-4] + "_.rc8") if key.endswith(".rct") else None)
        except Exception:  # noqa: BLE001  壞圖、不支援的格式只影響預覽
            return None
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(dst)
        return dst
