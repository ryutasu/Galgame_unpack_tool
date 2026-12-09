"""BGI / Ethornell 引擎外掛：.arc → BurikoCompiledScript → 條目 → 回寫 → 散檔或 .arc。

work_dir 佈局：
    orig/<腳本名>      解出的原始腳本（extract / inject 永遠以它為準，所以 id 穩定）
    scripts/<腳本名>   注入譯文後的腳本
    res/               resource() 轉好的預覽檔（PNG / OGG）快取
    bgi.json           遊戲目錄、腳本來源 .arc、全部 .arc 條目索引
    missing.json       上次 inject 時無法編碼而保留原文的條目 {id: 缺字}
    charmap.json/.tsv  上次 inject 自動產生的借字表（沒缺字就不存在）
    repack.json        上次 repack 輸出了哪些 .arc / 散檔，verify 據此檢查成品

options：
    encoding  譯文編碼，預設 "cp932"（見 README「中文顯示」）
    charmap   "auto"（預設）：譯文有 encoding 表示不了的字時自動依全部條目產生借字表並套用，
              表存 work_dir/charmap.json、charmap.tsv，repack 時 charmap.tsv 複製到 out_dir 供字型重製；
              {"简": "褜", ...} 手動借字表；"off" 不借字（缺字條目保留原文、列進 missing.json）
    repack    "arc"（預設，重建含被改腳本的 .arc，檔名同原封包，複製進遊戲目錄覆蓋）或 "loose"（只輸出散檔）
    preview   預覽指令對應表，各作不同，沒設就不填 meta 的 voice / bg / sprites：
              {"voice": [["message", 3]], "bg": ["bg"], "sprite": [...], "sprite_clear": ["AllClear"]}
              指令名是腳本裡被引用的函式名字串；["指令", n] 表示參數取指令前第 n 個字串引用
              （含空字串），只寫指令名等於 n=1。台詞的快照在 "message" 指令處取。
"""
from __future__ import annotations

import json
import struct
from pathlib import Path

from ...engine import Engine, register
from ...project import Entry
from . import bgi_arc, bgi_bcs, bgi_inject, bgi_res

_ARC_MAGICS = (bgi_arc.V1[0], bgi_arc.V2[0])


def _script_body(body: bytes) -> bytes | None:
    """條目若是 BCS（可能包在 DSC 裡）回傳腳本 bytes，否則 None。只解壓開頭來辨認。"""
    if body.startswith(bgi_bcs.MAGIC):
        return body
    if body.startswith(bgi_res.DSC_MAGIC):
        try:
            if bgi_res.dsc_decompress(body, limit=len(bgi_bcs.MAGIC)) == bgi_bcs.MAGIC:
                return bgi_res.dsc_decompress(body)
        except bgi_res.ResError:
            pass
    return None


def _store_like(old: bytes, new: bytes) -> bytes:
    """新腳本照舊檔的形式存：舊檔是 DSC 就用舊檔的 key 壓縮，否則原樣。"""
    if old.startswith(bgi_res.DSC_MAGIC):
        return bgi_res.dsc_compress(new, struct.unpack_from("<I", old, 0x10)[0])
    return new


def make_charmap(entries: list[Entry], encoding: str = "cp932") -> dict[str, str]:
    """依全部條目（原文 + 譯文）產生借字表，結果放進 options["charmap"]；字型重製表用 bgi_inject.charmap_table。"""
    return bgi_inject.build_charmap([t for e in entries for t in (e.source, e.target)], encoding)


def _stand(cfg: dict, args: list[str], chars: dict, mem: dict) -> list:
    """套用 preview.stand 設定處理一次立繪指令，更新畫面上的角色並回傳立繪檔名（由後往前）。

    cfg：cmd 指令名、args 字串參數個數、key 角色參數位置、name 檔名樣板（{n} 為第 n 個參數）、
    map {位置: {值: 替換}}、default {位置: 預設}、keep [位置]（空白時沿用該角色上次的值，退場也保留）、
    exit_if_empty 該參數空白＝角色退場、clear_if_empty 該參數空白＝全部退場、
    x {"arg": 位置參數, "offsets": {位置: 相對畫面中央的水平位移}}（有設時回傳 {"name", "dx"}）。
    """
    key = args[cfg.get("key", 0)]
    if "clear_if_empty" in cfg and not args[cfg["clear_if_empty"]]:
        chars.clear()
    elif "exit_if_empty" in cfg and not args[cfg["exit_if_empty"]]:
        chars.pop(key, None)
    else:
        keep, last, cur = {str(k) for k in cfg.get("keep", ())}, mem.setdefault(key, {}), {}
        for k, v in enumerate(args):
            k = str(k)
            v = cfg.get("map", {}).get(k, {}).get(v, v)
            if not v:
                v = (last.get(k) if k in keep else None) or cfg.get("default", {}).get(k, "")
            cur[k] = last[k] = v
        chars[key] = cur
    names = [cfg["name"].format(*(c[str(k)] for k in range(len(c)))) for c in chars.values()]
    if "x" not in cfg:
        return names
    pos = str(cfg["x"]["arg"])
    return [{"name": n, "dx": cfg["x"]["offsets"].get(c[pos], 0)} for n, c in zip(names, chars.values())]


@register
class BgiEngine(Engine):
    name = "bgi"
    title = "BGI / Ethornell"

    @classmethod
    def detect(cls, game_dir):
        for f in Path(game_dir).glob("*.arc"):
            with open(f, "rb") as fh:
                if fh.read(12) in _ARC_MAGICS:
                    return 0.9
        return 0.0

    def unpack(self, game_dir, work_dir):
        game_dir, work_dir = Path(game_dir), Path(work_dir)
        orig = work_dir / "orig"
        orig.mkdir(parents=True, exist_ok=True)
        arcs = [a for a in sorted(game_dir.glob("*.arc")) if a.open("rb").read(12) in _ARC_MAGICS]
        src, index = {}, {}
        for n, arc in enumerate(arcs):
            self.report(f"解包 {arc.name}", n / max(len(arcs), 1))
            with open(arc, "rb") as fh:
                for name, off, size in bgi_arc.index(arc):
                    index[name.lower()] = [arc.name, off, size]
                    fh.seek(off)
                    if fh.read(16) not in (bgi_bcs.MAGIC[:16], bgi_res.DSC_MAGIC):
                        continue
                    fh.seek(off)
                    body = _script_body(fh.read(size))
                    if body:
                        (orig / name).write_bytes(body)
                        src[name] = arc.name
        # 只有 .arc 裡沒有的腳本才取根目錄散檔（實測 Houkago 引擎不讀根目錄散檔）
        for f in game_dir.iterdir():
            if f.is_file() and f.suffix == "" and f.name not in src and f.open("rb").read(16) in (bgi_bcs.MAGIC[:16], bgi_res.DSC_MAGIC):
                body = _script_body(f.read_bytes())
                if body:
                    (orig / f.name).write_bytes(body)
                    src[f.name] = ""
        (work_dir / "bgi.json").write_text(json.dumps(
            {"game_dir": str(game_dir), "source": src, "index": index}, ensure_ascii=False), encoding="utf-8")
        self.report("解包完成", 1.0)
        if not src:
            raise bgi_arc.ArcError("找不到 BurikoCompiledScript（.arc 內或遊戲根目錄散檔）")

    def _scripts(self, work_dir):
        return sorted((Path(work_dir) / "orig").iterdir())

    def _info(self, work_dir):
        return json.loads((Path(work_dir) / "bgi.json").read_text(encoding="utf-8"))

    def extract(self, work_dir):
        out = []
        scripts = self._scripts(work_dir)
        cmd_role: dict[str, list] = {}  # 指令名 -> [(角色, 參數位置)]
        preview = self.options.get("preview", {})
        stand = preview.get("stand")
        for r, cmds in preview.items():
            if r in ("stand", "screen"):
                continue
            for c in cmds:
                c, n = (c, 1) if isinstance(c, str) else c
                cmd_role.setdefault(c, []).append((r, n))
        for n, f in enumerate(scripts):
            self.report(f"抽取 {f.name}", n / len(scripts))
            info = bgi_bcs.parse(f.read_bytes())
            pool, refs = dict(info["pool"]), info["refs"]
            text = {o: bgi_bcs.decode(r) for o, r in pool.items()}
            kinds = {o: bgi_bcs.classify(r) for o, r in pool.items()}
            role, speaker = {}, {}
            for i, (_, soff, _) in enumerate(refs):
                if kinds[soff] != "text":
                    continue
                nxt = [refs[j][1] for j in (i + 1, i + 2) if j < len(refs)]
                cmd = [text[s] for s in nxt]
                if len(nxt) == 2 and kinds[nxt[0]] == "text" and cmd[1] == "message":
                    role.setdefault(soff, "name")
                    speaker.setdefault(nxt[0], text[soff])
                elif cmd[:1] == ["message"]:
                    role[soff] = "dialogue"

            # 依引用順序（含空字串）走一遍，記下每句台詞當下的語音 / 背景 / 立繪
            seq = sorted(refs + info["erefs"])
            words = [text.get(soff, "") for _, soff, _ in seq]
            scene, state, chars, mem = {}, {"voice": None, "bg": None, "sprites": []}, {}, {}
            for i, w in enumerate(words):
                if stand and w == stand["cmd"] and i >= stand["args"]:
                    state["sprites"] = _stand(stand, words[i - stand["args"]:i], chars, mem)
                for r, n in cmd_role.get(w, ()):
                    arg = words[i - n] if i >= n else ""
                    if r == "sprite_clear":
                        state["sprites"] = []
                        chars.clear()
                    elif r == "sprite" and arg:
                        state["sprites"].append(arg)
                    elif r in ("voice", "bg"):
                        state[r] = arg or (state[r] if r == "bg" else None)
                if w == "message" and i and role.get(seq[i - 1][1]) == "dialogue" and seq[i - 1][1] not in scene:
                    snap = {k: v for k, v in state.items() if v and k != "sprites"}
                    if preview.get("screen"):
                        snap["screen"] = list(preview["screen"])
                    if state["sprites"]:
                        snap["sprites"] = [self._place(work_dir, sp, preview.get("screen")) for sp in state["sprites"]]
                    scene[seq[i - 1][1]] = snap
                if w == "message":
                    state["voice"] = None

            seen = set()
            for _, soff, _ in refs:  # 依第一次被引用的順序 = 遊戲內順序
                if kinds[soff] != "text" or soff in seen:
                    continue
                seen.add(soff)
                r = role.get(soff, "other")
                out.append(Entry(
                    f"{f.name}#{soff:x}", text[soff],
                    speaker=speaker.get(soff, "") if r == "dialogue" else "",
                    scene=f.name, meta={"offset": soff, "role": r, **scene.get(soff, {})},
                    note="" if r != "other" else "非台詞（選項/UI/參數），確認用途再譯"))
        self.report("抽取完成", 1.0)
        return out

    def _place(self, work_dir, sp, screen):
        """{"name", "dx"} → {"name", "x", "y"}（左上角，遊戲解析度像素；水平置中加位移、腳底貼齊下緣）。

        shortcut: 下緣對齊是推定，avgsystem 只看得到水平位移；拿到遊戲截圖對照後再修正。
        沒設 screen 或讀不到圖片尺寸時退回純檔名。"""
        if not isinstance(sp, dict):
            return sp
        size = self._img_size(work_dir, sp["name"]) if screen else None
        if not size:
            return sp["name"]
        return {"name": sp["name"], "x": (screen[0] - size[0]) // 2 + sp["dx"], "y": screen[1] - size[1]}

    def _img_size(self, work_dir, name):
        cache = self.__dict__.setdefault("_sizes", {})
        if name not in cache:
            cache[name] = None
            hit = self._info(work_dir).get("index", {}).get(name.lower())
            if hit:
                arc, off, size = hit
                with open(Path(self._info(work_dir)["game_dir"]) / arc, "rb") as fh:
                    fh.seek(off)
                    head = fh.read(min(size, 64))
                if head.startswith(bgi_res.DSC_MAGIC):
                    with open(Path(self._info(work_dir)["game_dir"]) / arc, "rb") as fh:
                        fh.seek(off)
                        head = bgi_res.dsc_decompress(fh.read(size), limit=32)
                if head.startswith(bgi_res.CBG_MAGIC):
                    cache[name] = struct.unpack_from("<HH", head, 0x10)
                elif len(head) >= 16 and head[8:16] == bytes(8):  # 無標頭位圖：寬、高、bpp、8 個 0
                    w, h, bpp = struct.unpack_from("<HHI", head)
                    cache[name] = (w, h) if w and h and bpp in (8, 24, 32) else None
        return cache[name]

    def inject(self, work_dir, entries):
        work_dir = Path(work_dir)
        (work_dir / "scripts").mkdir(exist_ok=True)
        enc = self.options.get("encoding", "cp932")
        cmap = self.options.get("charmap", "auto")
        for f in ("charmap.json", "charmap.tsv"):
            (work_dir / f).unlink(missing_ok=True)
        if cmap == "auto":
            cmap = {}
            if any(e.target and bgi_inject.missing(e.target, enc) for e in entries):
                cmap = make_charmap(entries, enc)
                (work_dir / "charmap.json").write_text(json.dumps(cmap, ensure_ascii=False, indent=1), encoding="utf-8")
                (work_dir / "charmap.tsv").write_text(bgi_inject.charmap_table(cmap), encoding="utf-8")
        charmap = str.maketrans(cmap) if isinstance(cmap, dict) and cmap else None
        tr: dict[str, dict[int, str]] = {}
        missing = {}
        for e in entries:
            if not e.target:
                continue
            lack = bgi_inject.missing(e.target, enc, charmap)
            if lack:
                missing[e.id] = lack  # 保留原文，verify 會列出
            else:
                tr.setdefault(e.scene, {})[e.meta["offset"]] = e.target
        scripts = self._scripts(work_dir)
        for n, f in enumerate(scripts):
            self.report(f"回寫 {f.name}", n / len(scripts))
            new = bgi_inject.inject(f.read_bytes(), tr.get(f.name, {}), enc, charmap)
            (work_dir / "scripts" / f.name).write_bytes(new)
        (work_dir / "missing.json").write_text(json.dumps(missing, ensure_ascii=False, indent=1), encoding="utf-8")
        self.report("回寫完成", 1.0)

    def repack(self, work_dir, out_dir):
        """預設重建含被改腳本的 .arc（檔名同原封包，複製進遊戲目錄覆蓋即可）；repack="loose" 只輸出散檔。
        被改腳本維持原本的儲存形式（原本 DSC 壓縮就重新壓縮）。輸出清單記在 work_dir/repack.json 供 verify。"""
        work_dir, out_dir = Path(work_dir), Path(out_dir)
        self.report("比對改動", None)
        changed = {f.name: f.read_bytes() for f in (work_dir / "scripts").iterdir()
                   if f.read_bytes() != (work_dir / "orig" / f.name).read_bytes()}
        info = self._info(work_dir)
        game_dir = Path(info["game_dir"])
        loose = self.options.get("repack", "arc") == "loose"
        record = {"out_dir": str(out_dir), "arcs": {}, "loose": []}
        arcs: dict[str, list] = {}
        for n in changed:
            if not loose and info["source"].get(n):
                arcs.setdefault(info["source"][n], []).append(n)
        for k, (arc, names) in enumerate(sorted(arcs.items())):
            self.report(f"重建 {arc}", k / len(arcs))
            data = (game_dir / arc).read_bytes()
            entries = [(n, _store_like(b, changed[n]) if n in names else b) for n, b in bgi_arc.read(data)]
            (out_dir / arc).write_bytes(bgi_arc.write(entries, v1=data.startswith(bgi_arc.V1[0])))
            record["arcs"][arc] = sorted(names)
        for n, body in changed.items():  # 散檔模式，或本來就是散檔的腳本
            if loose or not info["source"].get(n):
                old = game_dir / n
                (out_dir / n).write_bytes(_store_like(old.read_bytes(), body) if old.is_file() else body)
                record["loose"].append(n)
        if (work_dir / "charmap.tsv").exists():  # 自動借字表：給字型重製用
            (out_dir / "charmap.tsv").write_bytes((work_dir / "charmap.tsv").read_bytes())
        (work_dir / "repack.json").write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        self.report("封包完成", 1.0)

    def verify(self, work_dir):
        problems = []
        for f in self._scripts(work_dir):
            data = f.read_bytes()
            try:
                if bgi_inject.inject(data, {}) != data:
                    problems.append(f"{f.name}: 空譯文回寫後與原檔不一致")
                new = Path(work_dir) / "scripts" / f.name
                if new.exists():
                    a, b = bgi_bcs.parse(data), bgi_bcs.parse(new.read_bytes())
                    if ([r[0] for r in a["refs"] + a["erefs"]] != [r[0] for r in b["refs"] + b["erefs"]]
                            or a["strtab"] != b["strtab"]):
                        problems.append(f"{f.name}: 回寫後代碼區或字串引用位置改變")
            except bgi_bcs.BcsError as e:
                problems.append(f"{f.name}: {e}")
        problems += self._verify_repack(Path(work_dir))
        miss = Path(work_dir) / "missing.json"
        if miss.exists():
            for eid, chars in json.loads(miss.read_text(encoding="utf-8")).items():
                problems.append(f"{eid}: 無法編碼的字 {chars}（已保留原文，請加入借字表）")
        return problems

    def _verify_repack(self, work_dir):
        """repack 輸出解回來要等於 scripts/ 的腳本；重建 .arc 裡沒改的條目要與原封包逐位元組相同。"""
        rec = work_dir / "repack.json"
        if not rec.exists():
            return []
        rec, problems = json.loads(rec.read_text(encoding="utf-8")), []
        out, game_dir = Path(rec["out_dir"]), Path(self._info(work_dir)["game_dir"])

        def same(name, body):
            if body.startswith(bgi_res.DSC_MAGIC):
                body = bgi_res.dsc_decompress(body)
            return body == (work_dir / "scripts" / name).read_bytes()

        for arc, names in rec["arcs"].items():
            try:
                new, old = dict(bgi_arc.read((out / arc).read_bytes())), bgi_arc.read((game_dir / arc).read_bytes())
            except (OSError, bgi_arc.ArcError, bgi_res.ResError) as e:
                problems.append(f"{arc}: 重建的封包讀不回來（{e}）")
                continue
            if sorted(new) != sorted(n for n, _ in old):
                problems.append(f"{arc}: 重建後條目清單與原封包不同")
            for n, b in old:
                try:
                    ok = same(n, new.get(n, b"")) if n in names else new.get(n) == b
                except bgi_res.ResError:
                    ok = False
                if not ok:
                    problems.append(f"{arc}/{n}: 重建後內容與預期不一致")
        for n in rec["loose"]:
            f = out / n
            if not f.is_file() or not same(n, f.read_bytes()):
                problems.append(f"{n}: 輸出的散檔與回寫結果不一致")
        return problems

    def resource(self, work_dir, name):
        work_dir = Path(work_dir)
        base = Path(name).name
        cache = work_dir / "res"
        hit = next(cache.glob(f"{base}.*"), None) if cache.exists() else None
        if hit:
            return hit
        info = self._info(work_dir)
        loose = Path(info["game_dir"]) / base
        if loose.is_file():
            body = loose.read_bytes()
        elif base.lower() in info.get("index", {}):
            arc, off, size = info["index"][base.lower()]
            with open(Path(info["game_dir"]) / arc, "rb") as fh:
                fh.seek(off)
                body = fh.read(size)
        else:
            return None
        try:
            conv = bgi_res.convert(body)
        except (bgi_res.ResError, IndexError, KeyError):
            return None
        if not conv:
            return None
        cache.mkdir(exist_ok=True)
        path = cache / (base + conv[0])
        path.write_bytes(conv[1])
        return path
