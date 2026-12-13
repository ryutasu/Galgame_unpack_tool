"""BGI / Ethornell 引擎外掛：.arc → BurikoCompiledScript → 條目 → 回寫 → 散檔或 .arc。

work_dir 佈局：
    orig/<腳本名>      解出的原始腳本（extract / inject 永遠以它為準，所以 id 穩定）
    scripts/<腳本名>   注入譯文後的腳本
    res/               resource() 轉好的預覽檔（PNG / OGG）快取
    bgi.json           遊戲目錄、腳本來源 .arc、全部 .arc 條目索引
    missing.json       上次 inject 時無法編碼而保留原文的條目 {id: 缺字}
    charmap.json/.tsv  上次 inject 自動產生的借字表（沒缺字就不存在）；repack 把實際套用的表
                       輸出成 out_dir/charmap.tsv（字型重製）與 out_dir/galtl_charmap.json（匯入漢化版時還原）
    repack.json        上次 repack 輸出了哪些 .arc / 散檔，verify 據此檢查成品

out_dir 另有 galtl_patched.json：記下本工具產出的檔案與 SHA-1，隨遊戲交付。unpack 看到遊戲裡的檔案
與它相符就報錯（這是漢化後的遊戲），options.allow_patched 為真時放行（collab.from_game 收回譯文用）。

條目 id = 「腳本名#序號」：序號是池內字串（含非台詞）第一次被引用的順序，回寫、借字、重建 .arc 後都不變，
所以對已漢化的遊戲資料夾重新 unpack + extract 也得到同一組 id。舊版 id「腳本名#池偏移(hex)」放在
meta.legacy_id，project.merge 會用它把舊專案的譯文對回來。

options：
    encoding  譯文編碼，預設 "cp932"（見 README「中文顯示」）
    charmap   "auto"（預設）：譯文有 encoding 表示不了的字時自動依全部條目產生借字表並套用，
              表存 work_dir/charmap.json、charmap.tsv，repack 時輸出 charmap.tsv、galtl_charmap.json；
              {"简": "褜", ...} 手動借字表；"off" 不借字（缺字條目保留原文、列進 missing.json）
    repack    "arc"（預設，重建含被改腳本的 .arc，檔名同原封包，複製進遊戲目錄覆蓋）或 "loose"（只輸出散檔）
    preview   預覽指令對應表；unpack 時已自動推得（bgi.json），這裡的鍵逐一覆蓋自動結果：
              {"voice": [["message", 3]], "bg": ["bg"], "sprite": [...], "sprite_clear": ["AllClear"]}
              指令名是腳本裡被引用的函式名字串；["指令", n] 表示參數取指令前第 n 個字串引用
              （含空字串），只寫指令名等於 n=1。台詞的快照在 "message" 指令處取。
"""
from __future__ import annotations

import json
import struct
from pathlib import Path

from ...engine import NOTHING_TO_PACK, Engine, register
from ...project import Entry
import hashlib
from collections import Counter

from . import bgi_arc, bgi_auto, bgi_bcs, bgi_inject, bgi_res

_ARC_MAGICS = (bgi_arc.V1[0], bgi_arc.V2[0])
PATCHED = "galtl_patched.json"


def _safe(name: str) -> bool:
    """封包內檔名可以當成 work_dir 底下的單一檔名（擋 ../、路徑分隔與磁碟代號）。"""
    return bool(name) and not set(name) & set("/\\:") and ".." not in name


def _sha1(path: Path) -> str:
    return hashlib.sha1(path.read_bytes()).hexdigest()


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
    out_extras = ("charmap.tsv",)  # 字型重製表不隨遊戲交付；galtl_charmap.json 要隨遊戲放，合併時才能還原借字
    compat_proxy = "winmm.dll"  # docs/locale-bgi.md：exe 靜態匯入 winmm
    compat_ini = {"save": {"dirs": "UserData"}}  # 存檔在 UserData\*.sud，依語言分開

    @classmethod
    def detect(cls, game_dir):
        for f in Path(game_dir).glob("*.arc"):
            with open(f, "rb") as fh:
                if fh.read(12) in _ARC_MAGICS:
                    return 0.9
        return 0.0

    def unpack(self, game_dir, work_dir):
        game_dir, work_dir = Path(game_dir), Path(work_dir)
        mark = game_dir / PATCHED
        if mark.is_file() and not self.options.get("allow_patched"):
            ours = [n for n, h in json.loads(mark.read_text(encoding="utf-8")).get("files", {}).items()
                    if (game_dir / n).is_file() and _sha1(game_dir / n) == h]
            if ours:
                raise bgi_arc.ArcError(f"這是漢化後的檔案（{'、'.join(ours)} 是本工具打包的成品），請用原版遊戲")
        orig = work_dir / "orig"
        orig.mkdir(parents=True, exist_ok=True)
        # 子資料夾先、根目錄最後：同名腳本以根目錄的封包為準（使用者常在遊戲資料夾裡留備份）
        arcs = [a for a in sorted(game_dir.rglob("*.arc"), key=lambda a: (-len(a.parts), a))
                if a.open("rb").read(12) in _ARC_MAGICS]
        src, index = {}, {}
        for n, arc in enumerate(arcs):
            self.report(f"解包 {arc.name}", n / max(len(arcs), 1))
            with open(arc, "rb") as fh:
                rel = arc.relative_to(game_dir).as_posix()  # 相對遊戲根目錄，repack 照同一路徑輸出
                for name, off, size in bgi_arc.index(arc):
                    if not _safe(name):
                        continue
                    index[name.lower()] = [rel, off, size]
                    fh.seek(off)
                    if fh.read(16) not in (bgi_bcs.MAGIC[:16], bgi_res.DSC_MAGIC):
                        continue
                    fh.seek(off)
                    body = _script_body(fh.read(size))
                    if body:
                        (orig / name).write_bytes(body)
                        src[name] = rel
        # 只有 .arc 裡沒有的腳本才取根目錄散檔（實測 Houkago 引擎不讀根目錄散檔）
        for f in game_dir.iterdir():
            if f.is_file() and f.suffix == "" and f.name not in src and f.open("rb").read(16) in (bgi_bcs.MAGIC[:16], bgi_res.DSC_MAGIC):
                body = _script_body(f.read_bytes())
                if body:
                    (orig / f.name).write_bytes(body)
                    src[f.name] = ""
        if not src:
            raise bgi_arc.ArcError("找不到 BurikoCompiledScript（.arc 內或遊戲根目錄散檔）")
        info = {"game_dir": str(game_dir), "source": src, "index": index}
        (work_dir / "bgi.json").write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
        self.report("分析系統腳本", None)
        try:
            info["preview"] = self._auto_preview(work_dir)
        except Exception as e:  # 自動推設定只是推測，失敗不能擋住解包與翻譯
            self.report(f"自動推預覽設定失敗（{type(e).__name__}），預覽不填語音/背景/立繪", None)
            info["preview"] = {}
        (work_dir / "bgi.json").write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
        self.__dict__.pop("_info_key", None)  # 兩次寫入可能落在同一個時間戳（Windows），_info 的快取會留著沒有 preview 的舊版
        self.report("解包完成", 1.0)

    def _auto_preview(self, work_dir):
        """從遊戲自己的系統腳本與資源索引推 preview 設定（存進 bgi.json，options.preview 逐鍵覆蓋）。

        參數型別取自劇本呼叫處；語音＝台詞指令（message）裡能對到語音檔的字串參數；
        背景＝圖片尺寸一致的字串參數中面積最大的那組，該尺寸即解析度；立繪規則讀函式字節碼（bgi_auto.stand_rule）；
        清立繪＝沒有字串參數、卻多次呼叫立繪「全部退場」那個系統呼叫的函式。推不出的鍵就不放。"""
        infos = {}
        for f in self._scripts(work_dir):
            try:
                infos[f.name] = bgi_bcs.parse(f.read_bytes())
            except bgi_bcs.BcsError:
                pass
        defs = {}
        for n, info in infos.items():
            for fn in bgi_auto.functions(info):
                if fn != "main":
                    defs.setdefault(fn, n)
        sites = {}
        for n, info in infos.items():
            for fn, pushes in bgi_auto.call_sites(info):
                if defs.get(fn, n) != n:
                    sites.setdefault(fn, []).append(pushes)
        sig = {}  # 函式 -> (字串參數序號, 各參數在呼叫處的值)
        for fn, calls in sites.items():
            nargs = len(bgi_auto.body(infos[defs[fn]], fn)[0])
            tails = [p[len(p) - nargs:] for p in calls if len(p) >= nargs]
            if not tails:
                continue
            types = Counter(tuple(t for t, _ in p) for p in tails).most_common(1)[0][0]
            good = [p for p in tails if tuple(t for t, _ in p) == types]
            sig[fn] = ([k for k, t in enumerate(types) if t == "s"], [[p[k][1] for p in good] for k in range(nargs)])

        def back(fn, k):  # 參數 k 是呼叫前第幾個字串
            return len(sig[fn][0]) - sig[fn][0].index(k)

        def values(fn, k):
            return sorted({v for v in sig[fn][1][k] if v})

        pv, kinds = {}, {}
        if "message" in sig:
            rates = [(sum(self._is_audio(work_dir, v) for v in values("message", k)) / max(len(values("message", k)), 1), k)
                     for k in sig["message"][0]]
            rate, k = max(rates, default=(0, None))
            if rate >= 0.5:
                pv["voice"] = [["message", back("message", k)]]
        for fn, (strs, _) in sig.items():
            found = []
            for k in strs:
                vals = values(fn, k)
                sizes = [s for s in (self._img_size(work_dir, v) for v in vals) if s]
                if vals and len(sizes) >= max(3, len(vals) / 2):
                    size, n = Counter(sizes).most_common(1)[0]
                    if n >= 0.9 * len(sizes):
                        found.append((len(vals), k, tuple(size)))
            if found:  # 同一函式只取一個：轉場遮罩也是全螢幕圖，但種類遠比背景少
                _, k, size = max(found)
                kinds[(fn, k)] = size
        if kinds:
            screen = max(kinds.values(), key=lambda s: s[0] * s[1])
            pv["screen"] = list(screen)
            pv["bg"] = [[fn, back(fn, k)] for (fn, k), s in sorted(kinds.items()) if s == screen]
        for fn, (strs, _) in sig.items():
            rule = bgi_auto.stand_rule(infos[defs[fn]], fn, {k: i for i, k in enumerate(strs)})
            if rule:
                pv["stand"] = rule
                rel = bgi_auto.stand_release(infos[defs[fn]], rule)
                clear = [c for c, n in defs.items() if c != fn and c in sig and not sig[c][0]
                         and bgi_auto.syscalls(infos[n], c).get(rel, 0) >= 2]
                if rel and clear:
                    pv["sprite_clear"] = sorted(clear)
                break
        return pv

    def _is_audio(self, work_dir, name):
        hit = self._info(work_dir).get("index", {}).get(name.lower())
        if not hit:
            return False
        with open(Path(self._info(work_dir)["game_dir"]) / hit[0], "rb") as fh:
            fh.seek(hit[1])
            head = fh.read(8)
        return head[4:8] == b"bw  " or head.startswith((b"OggS", b"RIFF"))

    def _scripts(self, work_dir):
        return sorted((Path(work_dir) / "orig").iterdir())

    def _info(self, work_dir):
        f = Path(work_dir) / "bgi.json"
        key = (str(f), f.stat().st_mtime_ns)
        if self.__dict__.get("_info_key") != key:  # 索引可能很大，同一份只讀一次
            self._info_key, self._info_val = key, json.loads(f.read_text(encoding="utf-8"))
        return self._info_val

    def extract(self, work_dir):
        out = []
        scripts = self._scripts(work_dir)
        cmd_role: dict[str, list] = {}  # 指令名 -> [(角色, 參數位置)]
        preview = {**self._info(work_dir).get("preview", {}), **self.options.get("preview", {})}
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
            seq = sorted(refs + info["erefs"])
            words = [text.get(soff, "") for _, soff, _ in seq]
            # 依呼叫結構定位：message 前最後一個字串＝台詞、倒數第二個＝名字（有兩個以上字串參數時）。
            # 不看字串長相，所以譯成「...」這類純 ASCII 的句子回寫後重新抽取也還在。
            calls = [sum(t == "s" for t, _ in p) for fn, p in bgi_auto.call_sites(info) if fn == "message"]
            at = [i for i, w in enumerate(words) if w == "message"]
            if calls and len(calls) == len(at):
                for i, n in zip(at, calls):
                    if n >= 1 and i >= 1 and words[i - 1]:
                        role[seq[i - 1][1]] = "dialogue"
                    if n >= 2 and i >= 2 and words[i - 2]:
                        role.setdefault(seq[i - 2][1], "name")
                        speaker.setdefault(seq[i - 1][1], words[i - 2])
            for i, (_, soff, _) in enumerate(refs if not role else ()):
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

            seq = {}
            for _, soff, _ in refs:  # 依第一次被引用的順序 = 遊戲內順序；序號含非台詞串，回寫後不變
                if soff in seq:
                    continue
                seq[soff] = len(seq)
                if kinds[soff] != "text" and soff not in role:
                    continue
                r = role.get(soff, "other")
                out.append(Entry(
                    f"{f.name}#{seq[soff]}", text[soff],
                    speaker=speaker.get(soff, "") if r == "dialogue" else "",
                    scene=f.name, meta={"offset": soff, "legacy_id": f"{f.name}#{soff:x}", "role": r,
                                        **scene.get(soff, {})},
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
        """預設重建含被改腳本的每個 .arc，照相對遊戲根目錄的路徑放進 out_dir（把 out_dir 疊到遊戲目錄上即覆蓋）；
        repack="loose" 只輸出散檔（實測 Houkago 引擎不讀根目錄散檔，該作無效）。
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
            (out_dir / arc).parent.mkdir(parents=True, exist_ok=True)
            (out_dir / arc).write_bytes(bgi_arc.write(entries, v1=data.startswith(bgi_arc.V1[0])))
            record["arcs"][arc] = sorted(names)
        for n, body in changed.items():  # 散檔模式，或本來就是散檔的腳本
            if loose or not info["source"].get(n):
                old = game_dir / n
                (out_dir / n).write_bytes(_store_like(old.read_bytes(), body) if old.is_file() else body)
                record["loose"].append(n)
        cmap = self.options.get("charmap", "auto")
        if cmap == "auto" and (work_dir / "charmap.json").exists():
            cmap = json.loads((work_dir / "charmap.json").read_text(encoding="utf-8"))
        if isinstance(cmap, dict) and cmap:  # 實際套用的借字表：字型重製用 TSV，及供匯入漢化版時還原的 JSON
            (out_dir / "charmap.tsv").write_text(bgi_inject.charmap_table(cmap), encoding="utf-8")
            (out_dir / "galtl_charmap.json").write_text(json.dumps(cmap, ensure_ascii=False, indent=1), encoding="utf-8")
        made = list(record["arcs"]) + record["loose"]
        if not made:
            raise ValueError(NOTHING_TO_PACK)
        if made:  # 隨遊戲交付的標記：之後誤拿漢化版建專案時 unpack 會認出來
            (out_dir / PATCHED).write_text(json.dumps(
                {"engine": self.name, "files": {n: _sha1(out_dir / n) for n in made}}, ensure_ascii=False, indent=1),
                encoding="utf-8")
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
