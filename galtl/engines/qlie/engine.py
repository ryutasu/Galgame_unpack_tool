"""QLIE 引擎：GameData/*.pack（FilePackVer3.0）＋ CP932 明文 .s 腳本。

work_dir 結構：
    qlie.json            解包記錄（遊戲目錄、各封包 sha1、腳本所在封包、資源索引）
    orig/<包內路徑>       從封包解出的原始腳本（extract 永遠讀這裡，所以 id 穩定）
    scripts/<包內路徑>    inject 寫出的腳本（每次從 orig 重算）
    res/                 resource() 的轉檔快取
repack 把改過的腳本寫回它們原本所在的封包，以「相對遊戲根目錄」的路徑輸出：
    out_dir/GameData/<原封包名>.pack   直接覆蓋遊戲裡的同名檔即可
    out_dir/galtl_patched.json         本工具成品清單 {"engine", "files": {路徑: sha1}}，隨遊戲交付；
                                       unpack 看到清單裡的檔雜湊相符就拒絕當原版（封包位元組不加任何標記）
（QLIE 只讀 GameData 下固定的封包，沒有追加補丁包或散檔覆蓋機制，所以重建同名封包。）

腳本語法（本引擎看得懂的部分）：
    ^指令,參數…  \\指令,參數…  @@標籤        指令行（前面可有 Tab）
    語音,說話人,台詞                       有名字的台詞（語音 none 表示無語音）
    ％語音 ／ 【說話人】 ／ 台詞（各一行）    另一種寫法，要在 options 設 name_line、voice_line
    其他非空行                             旁白；連續幾行算同一句，譯文用換行分行
    ^select,選項1,選項2…                   選項
    台詞內的 [n]、[rb,漢字,讀音] 等是行內標籤，譯文照留

options：
    scripts   要抽取的腳本目錄前綴（不分大小寫），預設 ["senario\\\\", "scenario\\\\"]
    charmap   借字表 {缺字: 借用 CP932 字}；預設 "auto"：inject 時有缺字就自動產生（存 work/charmap.json），
              repack 把實際用到的表輸出成 out/galtl_charmap.json（做借字字型用）
    allow_patched  允許解包本工具輸出的漢化後封包（collab.from_game 從漢化版抽譯文時用）；預設拒絕
    name_line 名字獨立一行的寫法（例如 "^【(.+)】$"）：符合的行是說話人，接著的行是台詞；第 1 組是名字
    voice_line 搭配 name_line 的語音行（例如 "^％(\\S+)$"），第 1 組是語音名
    font_name 遊戲用的字型名（例如 galtl.tools.fontgen 產生的借字字型；請用英數，見 docs/locale-qlie.md）：
              repack 會一併重建含 misc\\ConfigDefault.txt 的封包，把 FontName0〜7 改成它，
              並把 system\\font\\fontdata.dat 的候選清單 system_fix（只收等寬字型）放寬成 system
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

from . import pack as qpack

DIALOGUE_RE = re.compile(r"^([A-Za-z0-9_]+),([^,]*),(.*)$")
SELECT_VAR_RE = re.compile(r"^[A-Za-z_]\w*\[\w+\]$")
NAMES_SCENE = "_names"
PATCHED = "galtl_patched.json"  # 同 BGI／Majiro：本工具成品清單 {"engine", "files": {路徑: sha1}}，隨遊戲交付
SCREEN = [1280, 720]
POS_ORDER = {"left": 0, "center": 1, "right": 2}
# ^chara 的參數順序（空參數沿用該角色上次的值）
CHARA_KEYS = ("mode", "face", "cheek", "n", "pos", "size", "dress")
CHARA_DEFAULT = {"mode": "通常", "face": "", "cheek": "通常", "n": "1", "pos": "center",
                 "size": "中", "dress": "制服"}


def _sha1(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _is_cmd(line: str) -> bool:
    s = line.lstrip(" \t")
    return not s or s[0] in "^\\@" or s.startswith("//")


def _find_keys(game_dir: Path) -> tuple[bytes | None, bytes | None]:
    """key.fkey（DLL/ 或 GameData/ 旁）與 exe 內的遊戲金鑰。"""
    key_file = next((p.read_bytes() for p in (game_dir / "DLL" / "key.fkey", game_dir / "key.fkey",
                                               game_dir / "GameData" / "key.fkey") if p.is_file()), None)
    game_key = None
    for exe in sorted(game_dir.glob("*.exe")):
        game_key = qpack.find_game_key(exe)
        if game_key:
            break
    return key_file, game_key


def parse(text: str, dialect: tuple | None = None) -> tuple[list[dict], list[str]]:
    """腳本文字 → (單元, 行)。單元：{kind, line, count, text, speaker, meta 狀態}。

    dialect = (name_re, voice_re)：名字獨立一行的寫法（options.name_line / voice_line），
    名字行、語音行各自成行，接著的行是台詞；單元另記 name_line（名字行行號）。
    """
    lines = text.split("\r\n")
    units, i = [], 0
    state = {"bg": None, "voicedir": "", "chars": {}}
    mem: dict[str, dict] = {}

    def snapshot():
        snap = {}
        if state["bg"]:
            snap["bg"] = state["bg"]
        chars = sorted(state["chars"].items(), key=lambda kv: POS_ORDER.get(kv[1]["pos"], 1))
        if chars:
            snap["sprites"] = ["立ち絵\\" + "_".join([n, c["size"], c["face"], c["cheek"], c["n"], c["mode"],
                                                      c["dress"]]) for n, c in chars]
        return snap

    while i < len(lines):
        line = lines[i]
        if _is_cmd(line):
            args = line.strip(" \t").split(",")
            cmd = args[0]
            if cmd == "^select":
                for k, opt in enumerate(args[1:]):
                    if SELECT_VAR_RE.match(opt):  # ^select,s[0],s[1]：選項是變數，不是文字
                        continue
                    units.append({"kind": "choice", "line": i, "arg": k + 1, "text": opt, "speaker": "",
                                  "meta": {}})
            elif cmd in ("^bg0", "^mbg0") and len(args) > 1:
                bg = (args[-1] if cmd == "^mbg0" else args[1]).split(":")[0]  # "EV01g:キャプチャ" 之類的後綴
                state["bg"] = "画像\\" + bg if bg else None
            elif cmd == "^voicedir" and len(args) > 1:
                state["voicedir"] = args[1].strip('"')
            elif cmd == "^clear":
                state["chars"].clear()
            elif cmd == "^chara":
                if len(args) == 1:
                    state["chars"].clear()
                elif len(args) == 2:
                    state["chars"].pop(args[1], None)
                else:
                    c = mem.setdefault(args[1], dict(CHARA_DEFAULT))
                    for k, v in zip(CHARA_KEYS, args[2:]):
                        if v:
                            c[k] = v
                    state["chars"][args[1]] = c
            i += 1
            continue
        start, block = i, []
        while i < len(lines) and not _is_cmd(lines[i]):
            block.append(lines[i])
            i += 1
        if dialect:
            units += _split_named(block, start, dialect, snapshot, state)
            continue
        m = DIALOGUE_RE.match(block[0])
        speaker = voice = ""
        if m:
            voice, speaker, block[0] = m.group(1), m.group(2), m.group(3)
        meta = snapshot()
        if voice and voice.lower() != "none":
            meta["voice"] = state["voicedir"] + voice
        units.append({"kind": "dialogue" if m else "narration", "line": start, "count": len(block),
                      "text": "\n".join(block), "speaker": speaker, "meta": meta})
    return units, lines


def _split_named(block: list[str], start: int, dialect: tuple, snapshot, state) -> list[dict]:
    """名字獨立一行的寫法：語音行或（前面沒語音行的）名字行開始一個新單元，其餘行是內容。"""
    name_re, voice_re = dialect
    units, cur = [], None
    for k, line in enumerate(block):
        t = line.strip(" \t")
        vm = voice_re.match(t) if voice_re else None
        nm = name_re.match(t)
        if cur is None or vm or (nm and (cur["_name"] or cur["count"])):
            cur = {"kind": "narration", "line": start + k, "count": 0, "text": "", "speaker": "",
                   "meta": snapshot(), "_name": False}
            units.append(cur)
        if vm:
            cur["meta"]["voice"] = state["voicedir"] + vm.group(1)
            cur["line"] = start + k + 1
        elif nm and not cur["_name"] and cur["count"] == 0:
            cur.update(kind="dialogue", speaker=nm.group(1), name_line=start + k, line=start + k + 1, _name=True)
        else:
            cur["text"] = (cur["text"] + "\n" if cur["count"] else "") + line
            cur["count"] += 1
    for u in units:
        del u["_name"]
    return units


def apply(raw: bytes, repl: dict[str, str], names: dict[str, str], encode, dialect: tuple | None = None) -> bytes:
    """把譯文寫回腳本。repl 鍵為單元序號（字串）；names 為說話人對照。不改時原樣輸出。"""
    if not repl and not names:
        return raw
    units, lines = parse(raw.decode("cp932"), dialect)
    out = list(lines)
    # 由後往前替換，前面的行號才不會位移
    for k in range(len(units) - 1, -1, -1):
        u, i = units[k], units[k]["line"]
        t = repl.get(str(k))
        if u["kind"] == "choice":
            if t is not None:
                indent = out[i][:len(out[i]) - len(out[i].lstrip(" \t"))]
                args = out[i].strip(" \t").split(",")
                args[u["arg"]] = t.replace(",", "，").replace("\n", "")  # 換行會把指令行拆成兩行
                out[i] = indent + ",".join(args)
            continue
        # 空行會把一句拆成兩句（條目數就對不上），一律丟掉
        if t is None:
            new = u["text"].split("\n")
        else:
            new = [s for s in t.replace(",", "，").split("\n") if s.strip(" \t")] or ["　"]
        if "name_line" in u:  # 名字獨立一行：只換名字部分，前後的【】等照留
            j = u["name_line"]
            if u["speaker"] in names:
                m = dialect[0].match(lines[j].strip(" \t"))
                pre = lines[j][:len(lines[j]) - len(lines[j].lstrip(" \t"))] + m.string[:m.start(1)]
                out[j] = pre + names[u["speaker"]] + m.string[m.end(1):]
            if t is None:
                continue
        elif u["kind"] == "dialogue":
            m = DIALOGUE_RE.match(lines[i])
            if t is None and m.group(2) not in names:
                continue
            new[0] = f"{m.group(1)},{names.get(m.group(2), m.group(2))},{new[0]}"
        elif t is None:
            continue
        # 譯文行首若像指令，會被引擎當指令執行，前面補全形空白
        new = ["　" + s if _is_cmd(s) else s for s in new]
        out[i:i + u["count"]] = new
    return encode("\r\n".join(out))


@register
class QlieEngine(Engine):
    name = "qlie"
    title = "QLIE（FilePackVer3.0 .pack）"
    # 借字表 galtl_charmap.json 隨成品放：免轉區元件靠它把借用字畫回原字，合併時也用來還原
    # 免轉區（docs/locale-qlie.md）：exe 靜態匯入 version.dll。Delphi RTL 依系統 ACP 切路徑，
    # 所以不接管碼頁與語系、路徑照 ACP 解讀（path_codepage=0）；字型名與畫字仍照 932。
    compat_proxy = "version.dll"
    compat_ini = {
        "locale": {"path_codepage": "0",
                   "skip": "GetACP,GetOEMCP,GetCPInfo,IsDBCSLeadByte,MultiByteToWideChar,WideCharToMultiByte,"
                           "GetSystemDefaultLangID,GetUserDefaultLangID,GetSystemDefaultLCID,GetUserDefaultLCID,"
                           "GetThreadLocale,GetLocaleInfoA,CharNextA,EnumFontFamiliesA,SendMessageA,SendDlgItemMessageA"},
        "save": {"dirs": "SaveData"},
    }

    @classmethod
    def detect(cls, game_dir):
        packs = sorted(Path(game_dir).glob("GameData/*.pack"))
        for p in packs[:1]:
            if p.stat().st_size < 0x1C:
                return 0.0
            with open(p, "rb") as f:
                f.seek(-0x1C, 2)
                tail = f.read(16)
            if tail.startswith(b"FilePackVer3.0"):
                return 0.95
            if tail.startswith(b"FilePackVer"):
                return 0.2  # 其他版本：認得但還不支援
        return 0.0

    def _dialect(self) -> tuple | None:
        """options.name_line / voice_line（正規式，第 1 組是名字／語音名）：名字獨立一行的腳本寫法。"""
        name = self.options.get("name_line")
        voice = self.options.get("voice_line")
        return (re.compile(name), re.compile(voice) if voice else None) if name else None

    def _state(self, work_dir: Path) -> dict:
        return json.loads((Path(work_dir) / "qlie.json").read_text(encoding="utf-8"))

    def _open(self, game_dir: Path, name: str) -> qpack.Pack:
        cache = self.__dict__.setdefault("_packs", {})
        if name not in cache:
            if "_keys" not in self.__dict__:
                self._keys = _find_keys(game_dir)
            cache[name] = qpack.Pack(game_dir / "GameData" / name, *self._keys)
        return cache[name]

    def unpack(self, game_dir, work_dir):
        game_dir, work_dir = Path(game_dir), Path(work_dir)
        prefixes = tuple(p.lower() for p in self.options.get("scripts", ["senario\\", "scenario\\"]))
        orig = work_dir / "orig"
        shutil.rmtree(orig, ignore_errors=True)
        for old in self.__dict__.pop("_packs", {}).values():
            old.close()
        self.__dict__.pop("_keys", None)
        packs, scripts, index = [], {}, {}
        files = sorted(game_dir.glob("GameData/*.pack"))
        mark = game_dir / PATCHED
        listed = json.loads(mark.read_text(encoding="utf-8")).get("files", {}) if mark.is_file() else {}
        ours = {n for n, h in listed.items() if (game_dir / n).is_file() and _sha1(game_dir / n) == h}
        try:
            for n, f in enumerate(files):
                self.report(f"解包 {f.name}", n / len(files))
                p = self._open(game_dir, f.name)
                if (p.patched or f"GameData/{f.name}" in ours) and not self.options.get("allow_patched"):
                    raise ValueError(f"GameData/{f.name} 是本工具輸出的漢化後檔案，請用原版遊戲解包")
                packs.append({"name": f.name, "sha1": _sha1(f)})
                for i, e in enumerate(p.entries):
                    low = e.name.lower()
                    index[low] = [f.name, i]  # 後面的封包覆蓋前面的
                    if low.endswith(".s") and low.startswith(prefixes):
                        if ".." in low.split("\\") or ":" in low:
                            raise ValueError(f"GameData/{f.name}：封包內檔名不合法（{e.name}），疑似損壞")
                        dst = orig / e.name.replace("\\", "/")
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        dst.write_bytes(p.read(e))
                        scripts[e.name] = f.name
        finally:  # 不留著遊戲封包的 mmap（Windows 上會鎖住檔案，之後換檔會失敗）
            for p in self.__dict__.pop("_packs", {}).values():
                p.close()
        if not scripts:
            raise ValueError("找不到劇本腳本：請在 options.scripts 指定腳本目錄（例如 senario\\）")
        state = {"game_dir": str(game_dir), "packs": packs, "scripts": scripts, "index": index}
        (work_dir / "qlie.json").write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        self.report("解包完成", 1.0)

    def _resolve(self, index: dict, name: str) -> str | None:
        low = name.lower()
        for ext in ("", ".png", ".ogg", ".wav", ".bmp", ".jpg"):
            if low + ext in index:
                return low + ext
        return None

    def extract(self, work_dir):
        work_dir = Path(work_dir)
        state = self._state(work_dir)
        index = state["index"]
        out, names = [], {}
        scripts = sorted(state["scripts"])
        stems = [n.replace("\\", "/").rsplit("/", 1)[-1][:-2].lower() for n in scripts]
        for n, name in enumerate(scripts):
            self.report("抽取文本", n / len(scripts))
            path = name.replace("\\", "/")
            scene = path.rsplit("/", 1)[-1][:-2]
            if stems.count(scene.lower()) > 1:  # 不同目錄同名（例如多個 main.s）才用完整路徑，免得併成一個場景
                scene = path[:-2]
            units, _ = parse((work_dir / "orig" / path).read_bytes().decode("cp932"), self._dialect())
            for k, u in enumerate(units):
                key = str(k)  # 單元序號：回寫不改變單元數，漢化後的遊戲重抽 id 也一樣
                meta = {"file": name, "key": key, "line": u["line"], "kind": u["kind"], "screen": SCREEN, **u["meta"]}
                if "sprites" in meta:
                    meta["sprites"] = [s for s in (self._sprite(index, s) for s in meta["sprites"]) if s]
                    if not meta["sprites"]:
                        del meta["sprites"]
                if u["speaker"]:
                    names.setdefault(u["speaker"], len(names))
                out.append(Entry(f"{path}#{key}", u["text"], speaker=u["speaker"], scene=scene, meta=meta,
                                 note="選項" if u["kind"] == "choice" else ""))
        out += [Entry(f"{NAMES_SCENE}#{k}", s, scene=NAMES_SCENE, meta={"kind": "name"},
                      note="說話人名稱：譯文會套用到所有腳本的名字欄")
                for s, k in names.items()]
        self.report("抽取完成", 1.0)
        return out

    @staticmethod
    def _sprite(index: dict, name: str) -> str | None:
        """^chara 狀態組出的檔名不一定存在（服裝/臉紅沒指定），退而找同角色同表情的任一張。"""
        if name.lower() + ".png" in index:
            return name
        parts = name.lower().split("_")
        cands = [k for k in index if k.startswith(parts[0] + "_") and k.endswith(".png")]
        for need in (parts[1:3] + parts[5:6], parts[1:3], parts[:1]):
            hit = next((k for k in cands if all(p in k.split("_") for p in need)), None)
            if hit:
                return hit[:-4]
        return None

    def _charmap(self, work_dir: Path) -> dict:
        """實際套用的借字表：options.charmap 為字典就用它；預設 "auto" 用 inject 算出的 work/charmap.json。"""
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
                names[e.source] = e.target.replace(",", "，").replace("\n", "")  # 名字欄不能換行
            else:
                repl.setdefault(e.meta["file"], {})[e.meta["key"]] = e.target
        dst = work_dir / "scripts"
        shutil.rmtree(dst, ignore_errors=True)
        scripts = sorted(state["scripts"])
        for n, name in enumerate(scripts):
            self.report(f"回寫 {name}", n / len(scripts))
            path = name.replace("\\", "/")
            raw = (work_dir / "orig" / path).read_bytes()
            (dst / path).parent.mkdir(parents=True, exist_ok=True)
            (dst / path).write_bytes(apply(raw, repl.get(name, {}), names, encode, self._dialect()))
        (work_dir / "missing.json").write_text(json.dumps(missing, ensure_ascii=False, indent=1), encoding="utf-8")
        self.report("回寫完成", 1.0)

    def repack(self, work_dir, out_dir):
        work_dir, out_dir = Path(work_dir), Path(out_dir)
        state = self._state(work_dir)
        game_dir = Path(state["game_dir"])
        changed: dict[str, dict[str, bytes]] = {}
        for name, pack_name in state["scripts"].items():
            path = name.replace("\\", "/")
            new = work_dir / "scripts" / path
            if new.is_file() and new.read_bytes() != (work_dir / "orig" / path).read_bytes():
                changed.setdefault(pack_name, {})[name] = new.read_bytes()
        font = self.options.get("font_name")
        for pack_name, name, body in self._font_files(game_dir, state, font) if font else ():
            changed.setdefault(pack_name, {})[name] = body
        if not changed:
            raise ValueError(NOTHING_TO_PACK)
        (out_dir / "GameData").mkdir(parents=True, exist_ok=True)
        cmap = self._charmap(work_dir)
        if cmap:  # 實際套用的借字表：做借字字型、多人合併時從成品還原譯文用
            (out_dir / "galtl_charmap.json").write_text(json.dumps(cmap, ensure_ascii=False, indent=1), encoding="utf-8")
        for n, (pack_name, repl) in enumerate(sorted(changed.items())):
            self.report(f"重建 GameData/{pack_name}", n / len(changed))
            qpack.write_pack(self._open(game_dir, pack_name), repl, out_dir / "GameData" / pack_name)
        # 隨遊戲交付的成品清單（不動封包位元組）：之後誤拿漢化版建專案時 unpack 會認出來
        made = [f"GameData/{n}" for n in sorted(changed)]
        (out_dir / PATCHED).write_text(json.dumps({"engine": self.name, "files": {n: _sha1(out_dir / n) for n in made}},
                                                  ensure_ascii=False, indent=1), encoding="utf-8")
        self.report("封包完成", 1.0)

    def _font_files(self, game_dir: Path, state: dict, font: str) -> list[tuple[str, str, bytes]]:
        """換遊戲字型要改的檔：(封包, 檔名, 新內容)。

        - misc\\ConfigDefault.txt 的 FontName0〜7 全改成 font：遊戲重設設定（推測含第一次啟動）時讀它；
          字型名以 CP932 位元組交給 CreateFontIndirectA，系統卻用自己的 ACP 解讀，所以非英數名在中文 Windows 對不到。
        - system\\font\\fontdata.dat 的 system_fix → system：引擎列候選字型時 system_fix 只收等寬的
          SHIFTJIS 字型（exe 0x4940ac 檢查 FIXED_PITCH），以比例字型為底的借字字型會被排除；system 只看 charset。
        找不到的檔就略過（別的 QLIE 作品可能沒有），verify 會提醒。
        """
        try:
            enc = font.encode("cp932")
        except UnicodeEncodeError:
            raise ValueError(f"字型名「{font}」不是 CP932 能表示的字，遊戲無法指定；請用英數字型名") from None
        edits = [("configdefault.txt", rb"(?m)^(FontName\d+=)[^\r\n]*", lambda m: m.group(1) + enc),
                 ("fontdata.dat", rb"(?mi)^(Font\[\d+\]\.List\[\d+\]=)system_fix\b", lambda m: m.group(1) + b"system")]
        out = []
        for suffix, pat, repl in edits:
            key = next((k for k in state["index"] if k.lower().endswith(suffix)), None)
            if key is None:
                continue
            pack_name, i = state["index"][key]
            e = self._open(game_dir, pack_name).entries[i]
            body, n = re.subn(pat, repl, self._open(game_dir, pack_name).read(e))
            if n:
                out.append((pack_name, e.name, body))
        return out

    def verify(self, work_dir):
        """不改譯文時：腳本回寫與原檔一致；含腳本的封包原樣重建逐位元組一致；改過的腳本加密後讀得回來。"""
        import tempfile
        work_dir = Path(work_dir)
        state = self._state(work_dir)
        game_dir = Path(state["game_dir"])
        problems = []
        font = self.options.get("font_name")
        if font and not any(n.lower().endswith("configdefault.txt") for _, n, _ in self._font_files(game_dir, state, font)):
            problems.append(f"找不到含 FontName 的 ConfigDefault.txt：字型「{font}」沒有自動設定，請在遊戲設定裡手動選")
        if font and not font.isascii():
            problems.append(f"字型名「{font}」含非英數字：遊戲用系統語系解讀字型名，在中文等非日文 Windows 上會對不到這個字型、"
                            "改用別的字型。建議重新產生借字字型並取英數名（例如 GalTL Gothic）")
        sha = {p["name"]: p["sha1"] for p in state["packs"]}
        for name in state["scripts"]:
            raw = (work_dir / "orig" / name.replace("\\", "/")).read_bytes()
            if apply(raw, {"-1": ""}, {}, lambda s: s.encode("cp932"), self._dialect()) != raw:
                problems.append(f"{name}：解析後原樣寫回與原檔不一致")
        with tempfile.TemporaryDirectory() as tmp:
            for pack_name in sorted(set(state["scripts"].values())):
                src = game_dir / "GameData" / pack_name
                if _sha1(src) != sha.get(pack_name):  # 成品仍以解包時的原文產生，不必重新解包
                    problems.append(f"GameData/{pack_name}：遊戲裡的檔案已被換成漢化後的版本，"
                                    "略過原樣重建檢查；不需要重新解包")
                    continue
                p = self._open(game_dir, pack_name)
                out = Path(tmp) / pack_name
                qpack.write_pack(p, {}, out)
                if _sha1(out) != sha[pack_name]:
                    problems.append(f"GameData/{pack_name}：原樣重建後與原檔不一致")
                repl = {e.name: p.read(e) for e in p.entries if e.name in state["scripts"]}
                qpack.write_pack(p, repl, out)
                problems += [f"GameData/{pack_name}：{x}" for x in qpack.exe_problems(p, out)]
                q = qpack.Pack(out, *self._keys)
                if any(q.read(e) != repl[e.name] for e in q.entries if e.name in repl):
                    problems.append(f"GameData/{pack_name}：重新加密寫入的腳本讀回不一致")
                q.close()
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
        key = self._resolve(state["index"], name.replace("/", "\\"))
        if key is None:
            return None
        cache = work_dir / "res"
        dst = cache / key.replace("\\", "_")
        if dst.exists():
            return dst
        pack_name, i = state["index"][key]
        try:
            p = self._open(Path(state["game_dir"]), pack_name)
            data = p.read(p.entries[i])
            if data[:4] == b"DPNG":
                data = qpack.dpng_to_png(data)
        except Exception:  # 壞圖、壞封包只影響預覽
            return None
        if not data or data[:4] in (b"abmp", b"BM8W"):  # 動態圖/遮罩不支援
            return None
        cache.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(dst)
        return dst
