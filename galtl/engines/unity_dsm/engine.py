"""Unity 自製腳本引擎：遊戲資料夾旁的 GameMaterial/ 散檔，劇本是 GameMaterial/data.dsm。

格式（由 Managed/Assembly-CSharp.dll 的 LoadScenarioScript 反組譯得知，見 README.md）：
    data.dsm  UTF-8 BOM ＋ base64（AES-256-CBC、PKCS7；金鑰與 IV 由 Rfc2898DeriveBytes(密碼, salt, 1000) 依序取 32＋16 位元組）
              ＋ CRLF。解開是 UTF-8 的 KAG 風格文字，遊戲以 CR/LF 切行並丟掉空行。
              資料夾裡有 GameMaterial/data.txt（明文）時遊戲改讀它。
    行首 ; * @ /   註解、標籤，遊戲略過
    行首 [         指令；[OnName num="名字"] 是下一句的說話人，[link target=*x] 後面那行是選項文字（[SQ]…[s] 之間）
    其餘           一句台詞或旁白；[r] 換行，半形空白會變全形
    system/name   「名字 R G B」，名字欄顏色依說話人查這張表，查不到用「その他」那列
存檔、已讀記錄用行號記位置，所以回寫一句換一行、行數永遠不變；譯文裡的換行寫成 [r]。

work_dir：
    unity_dsm.json    解包記錄（遊戲目錄、劇本來源檔與 sha1、加密參數、BOM/結尾）
    orig/data.txt     解密後的原始劇本（extract 永遠讀這裡，id 穩定）
    orig/name         system/name 原檔
    new/              inject 寫出的劇本與 name
repack 輸出 out/GameMaterial/data.dsm（遊戲原本讀 data.txt 時輸出 data.txt）與改過的 out/GameMaterial/system/name。

options（config_<slug>.json）：password、salt、iterations。沒給或解不開時會試所有內附設定檔的金鑰。
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from pathlib import Path

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from galtl.engine import NOTHING_TO_PACK, Engine, register
from galtl.project import Entry

BOM = b"\xef\xbb\xbf"
SCREEN = [1280, 720]
NAMES_SCENE = "_names"
SKIP_HEAD = ";*@/"  # 遊戲略過這些字開頭的行
# 遊戲對整行做 IndexOf 判斷的字樣：台詞裡出現就會被當成指令
TRIGGERS = ("SceneEnd", "[Cmap", "[wait time=")
NAME_BAD = re.compile(r"[\s=\"'“”\[\]]")  # 遊戲把引號換成空白再以空白與 = 切指令
ONNAME = re.compile(r"(\[OnName\s+num\s*=\s*[\"“”']?)([^\"“”'\s\]]+)")


def _sha1(b: bytes) -> str:
    return hashlib.sha1(b).hexdigest()


def _cipher(key: dict) -> Cipher:
    km = hashlib.pbkdf2_hmac("sha1", key["password"].encode(), key["salt"].encode(), int(key.get("iterations", 1000)), 48)
    return Cipher(algorithms.AES(km[:32]), modes.CBC(km[32:]))


def decrypt(raw: bytes, key: dict) -> tuple[bytes, dict]:
    """data.dsm → (明文, 外殼 {head, tail})。金鑰不對時丟 ValueError。"""
    head = BOM if raw.startswith(BOM) else b""
    body = raw[len(head):]
    b64 = body.rstrip(b"\r\n")
    tail = body[len(b64):]
    try:
        d = _cipher(key).decryptor()
        p = d.update(base64.b64decode(b64, validate=True)) + d.finalize()
        u = padding.PKCS7(128).unpadder()
        plain = u.update(p) + u.finalize()
        plain.decode("utf-8")
    except Exception as e:  # noqa: BLE001  base64、填充、UTF-8 任一不對都是金鑰錯
        raise ValueError(f"解不開（{e.__class__.__name__}）") from e
    return plain, {"head": head.hex(), "tail": tail.hex()}


def encrypt(plain: bytes, key: dict, shell: dict) -> bytes:
    pd = padding.PKCS7(128).padder()
    e = _cipher(key).encryptor()
    ct = e.update(pd.update(plain) + pd.finalize()) + e.finalize()
    return bytes.fromhex(shell["head"]) + base64.b64encode(ct) + bytes.fromhex(shell["tail"])


def tokens(line: str) -> list[str]:
    """照遊戲 CheckProgram 的切法：去掉 [ ]，引號換空白，以空白與 = 切開。"""
    s = line.replace("[", "").replace("]", "")
    for q in "'\"“”":
        s = s.replace(q, " ")
    return re.split(r"[ =]+", s.strip())


def is_text(line: str) -> bool:
    return bool(line) and line[0] not in SKIP_HEAD and line[0] != "["


def parse(plain: str) -> tuple[list[str], list[dict]]:
    """明文 → (行, 單元)。單元：{line, text, speaker, kind(text|choice), scene, meta}。"""
    lines = plain.split("\r\n")
    units, speaker, scene, in_select = [], "", "_start", False
    state: dict = {}
    for i, line in enumerate(lines):
        if not line:
            continue
        if line[0] == "*":
            scene = line[1:].strip() or scene
            continue
        if line[0] in SKIP_HEAD:
            continue
        if line[0] == "[":
            t = tokens(line)
            cmd = t[0]
            val = t[2] if len(t) > 2 else ""
            if cmd == "OnName":
                speaker = val
            elif cmd in ("cpg", "cpg1"):
                speaker = ""
            elif cmd in ("BG", "Event") and val:
                state["bg"] = f"bgimage/{val}"
                state.pop("sprites", None)
            elif cmd == "FG" and val:
                face = t[4] if len(t) > 4 else "1"
                state["sprites"] = [f"fgimage/{val}_a_{face}"]
            elif cmd == "FO":
                state.pop("sprites", None)
            elif cmd == "pv" and val:
                state["voice"] = f"voice/{val}"
            elif line.startswith("[SQ]"):
                in_select = True
            elif cmd == "s":
                in_select = False
            continue
        meta = {k: v for k, v in state.items() if v}
        state.pop("voice", None)  # 語音只屬於下一句
        units.append({"line": i, "text": line, "speaker": "" if in_select else speaker,
                      "kind": "choice" if in_select else "text", "scene": scene, "meta": meta})
        if not in_select:
            speaker = ""
    return lines, units


def text_problem(t: str) -> str:
    if not t.strip():
        return "譯文是空白"
    if t[0] in SKIP_HEAD + "[":
        return f"譯文不能以「{t[0]}」開頭（遊戲會當成註解或指令略過）"
    hit = next((k for k in TRIGGERS if k in t), None)
    return f"譯文不能含「{hit}」（遊戲會當成指令）" if hit else ""


def _keys(options: dict) -> list[dict]:
    """先用 options 的金鑰，再試所有內附設定檔的（同一開發者的其他作品常沿用同一組）。"""
    out = [options] if options.get("password") is not None and options.get("salt") is not None else []
    out += [p for p in UnityDsmEngine.presets().values() if p.get("password") is not None and p not in out]
    return out


def _script(game_dir: Path) -> Path | None:
    gm = Path(game_dir) / "GameMaterial"
    for n in ("data.txt", "data.dsm"):  # 遊戲先找 data.txt
        if (gm / n).is_file():
            return gm / n
    return None


@register
class UnityDsmEngine(Engine):
    name = "unity_dsm"
    title = "Unity 自製腳本（GameMaterial/data.dsm）"
    # 存檔、已讀記錄、截圖都寫在 GameMaterial/SaveData/
    export_exclude = ("GameMaterial/SaveData/*",)
    # 免轉區：Unity（Mono）全程 Unicode，文字是 UTF-8，不需要相容元件與借字。

    @classmethod
    def detect(cls, game_dir):
        game_dir = Path(game_dir)
        src = _script(game_dir)
        # 要同時有 Unity 的 <exe 名>_Data/Managed/Assembly-CSharp.dll，才不會把別的引擎的 GameMaterial 認成這個
        if src is None or not any(game_dir.glob("*_Data/Managed/Assembly-CSharp.dll")):
            return 0.0
        if src.suffix == ".txt":
            return 0.6
        with open(src, "rb") as f:
            head = f.read(64)
        b64 = head[3:] if head.startswith(BOM) else head
        return 0.9 if re.fullmatch(rb"[A-Za-z0-9+/=\r\n]+", b64 or b"!") else 0.0

    def _state(self, work_dir: Path) -> dict:
        return json.loads((Path(work_dir) / "unity_dsm.json").read_text(encoding="utf-8"))

    def unpack(self, game_dir, work_dir):
        game_dir, work_dir = Path(game_dir), Path(work_dir)
        src = _script(game_dir)
        if src is None:
            raise ValueError("找不到 GameMaterial/data.dsm 或 data.txt")
        raw = src.read_bytes()
        self.report(f"解密 {src.name}", 0.2)
        key, shell = None, None
        if src.suffix == ".txt":
            plain = raw[3:] if raw.startswith(BOM) else raw
            shell = {"head": raw[:len(raw) - len(plain)].hex(), "tail": ""}
        else:
            for k in _keys(self.options):
                try:
                    plain, shell = decrypt(raw, k)
                    key = {"password": k["password"], "salt": k["salt"], "iterations": int(k.get("iterations", 1000))}
                    break
                except ValueError:
                    continue
            if key is None:
                raise ValueError(
                    "data.dsm 解不開：這款遊戲的密碼或 salt 和已知的不同。請用 ILSpy 開 <遊戲>_Data/Managed/"
                    "Assembly-CSharp.dll，搜尋 DecryptString 找出密碼與 salt（GenerateKeyFromPassword），"
                    "寫進新的 config_<slug>.json 的 password、salt、iterations 再解包。")
        try:
            text = plain.decode("utf-8")
        except UnicodeDecodeError as e:
            raise ValueError(f"{src.name} 不是 UTF-8 文字，可能不是這個引擎的劇本") from e
        if not parse(text)[1]:
            raise ValueError(f"{src.name} 裡找不到任何台詞，格式可能和催眠スイッチ不同")
        orig = work_dir / "orig"
        orig.mkdir(parents=True, exist_ok=True)
        (orig / "data.txt").write_bytes(plain)
        name = game_dir / "GameMaterial" / "system" / "name"
        (orig / "name").unlink(missing_ok=True)
        if name.is_file():
            (orig / "name").write_bytes(name.read_bytes())
        state = {"game_dir": str(game_dir), "source": src.name, "sha1": _sha1(raw), "key": key, "shell": shell}
        (work_dir / "unity_dsm.json").write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        self.report("解包完成", 1.0)

    def extract(self, work_dir):
        work_dir = Path(work_dir)
        _, units = parse((work_dir / "orig" / "data.txt").read_bytes().decode("utf-8"))
        out, names = [], {}
        textbox = {"image": "sysimage/mes_window"}
        for u in units:
            if u["speaker"]:
                names.setdefault(u["speaker"], len(names))
            meta = {"line": u["line"], "kind": u["kind"], "screen": SCREEN, "textbox": textbox, **u["meta"]}
            out.append(Entry(f"data#{u['line']}", u["text"], speaker=u["speaker"], scene=u["scene"], meta=meta,
                             note="選項" if u["kind"] == "choice" else ""))
        out += [Entry(f"{NAMES_SCENE}#{k}", s, scene=NAMES_SCENE, meta={"kind": "name"},
                      note="說話人名稱：譯文會套用到所有 [OnName] 與 system/name（名字欄顏色）；不能有空白、=、引號")
                for s, k in names.items()]
        self.report("抽取完成", 1.0)
        return out

    def inject(self, work_dir, entries):
        work_dir = Path(work_dir)
        lines = (work_dir / "orig" / "data.txt").read_bytes().decode("utf-8").split("\r\n")
        names, problems = {}, {}
        for e in entries:
            if not e.target or e.target == e.source:
                continue
            t = e.target.replace("\r\n", "\n").replace("\r", "\n")
            if e.meta.get("kind") == "name":
                t = t.replace("\n", "")
                if NAME_BAD.search(t) or not t:
                    problems[e.id] = "名字不能有空白、=、引號或方括號"
                else:
                    names[e.source] = t
                continue
            t = t.replace("\n", "[r]")  # 一句只能佔一行（存檔用行號）
            bad = text_problem(t)
            if bad:
                problems[e.id] = bad
            else:
                lines[e.meta["line"]] = t
        if names:
            for i, line in enumerate(lines):
                if line.startswith("[OnName"):
                    lines[i] = ONNAME.sub(lambda m: m.group(1) + names.get(m.group(2), m.group(2)), line, count=1)
        new = work_dir / "new"
        new.mkdir(parents=True, exist_ok=True)
        (new / "data.txt").write_bytes("\r\n".join(lines).encode("utf-8"))
        (new / "name").unlink(missing_ok=True)
        if (work_dir / "orig" / "name").is_file():
            rows = (work_dir / "orig" / "name").read_bytes().decode("utf-8").split("\r\n")
            for i, row in enumerate(rows):  # 「その他」是遊戲寫死的預設列，不改
                first, sep, rest = row.partition(" ")
                if first in names and first != "その他":
                    rows[i] = names[first] + sep + rest
            (new / "name").write_bytes("\r\n".join(rows).encode("utf-8"))
        (work_dir / "problems.json").write_text(json.dumps(problems, ensure_ascii=False, indent=1), encoding="utf-8")
        self.report("回寫完成", 1.0)

    def _changed(self, work_dir: Path, name: str) -> bytes | None:
        new = work_dir / "new" / name
        if not new.is_file():
            return None
        b = new.read_bytes()
        return b if b != (work_dir / "orig" / name).read_bytes() else None

    def _script_bytes(self, state: dict, plain: bytes) -> bytes:
        if state["source"] == "data.txt":
            return bytes.fromhex(state["shell"]["head"]) + plain
        return encrypt(plain, state["key"], state["shell"])

    def repack(self, work_dir, out_dir):
        work_dir, out_dir = Path(work_dir), Path(out_dir)
        state = self._state(work_dir)
        script, name = self._changed(work_dir, "data.txt"), self._changed(work_dir, "name")
        if script is None and name is None:
            raise ValueError(NOTHING_TO_PACK)
        gm = out_dir / "GameMaterial"
        gm.mkdir(parents=True, exist_ok=True)
        if script is not None:
            self.report(f"加密 {state['source']}", 0.5)
            (gm / state["source"]).write_bytes(self._script_bytes(state, script))
        if name is not None:
            (gm / "system").mkdir(exist_ok=True)
            (gm / "system" / "name").write_bytes(name)
        self.report("封包完成", 1.0)

    def verify(self, work_dir):
        """不改譯文時重新加密與原檔逐位元組相同；回寫後行數不變（存檔靠行號）；成品解得回來。"""
        work_dir = Path(work_dir)
        state = self._state(work_dir)
        problems = []
        plain = (work_dir / "orig" / "data.txt").read_bytes()
        src = Path(state["game_dir"]) / "GameMaterial" / state["source"]
        if not src.is_file():
            problems.append(f"找不到遊戲的 {src.name}，略過原樣重建檢查")
        elif _sha1(src.read_bytes()) != state["sha1"]:
            problems.append(f"遊戲裡的 {src.name} 已被換成漢化後的版本，略過原樣重建檢查；不需要重新解包")
        elif _sha1(self._script_bytes(state, plain)) != state["sha1"]:
            problems.append(f"{src.name}：原樣重新加密後與原檔不一致")
        count = lambda b: sum(1 for x in b.decode("utf-8").split("\r\n") if x)  # noqa: E731
        new = work_dir / "new" / "data.txt"
        if new.is_file():
            b = new.read_bytes()
            if count(b) != count(plain):
                problems.append("回寫後的非空行數和原檔不同（會讓存檔錯位）")
            if state["source"] == "data.dsm":
                try:
                    if decrypt(self._script_bytes(state, b), state["key"])[0] != b:
                        problems.append("成品 data.dsm 解密後和回寫內容不同")
                except ValueError as e:
                    problems.append(f"成品 data.dsm 解不開（{e}）")
        miss = work_dir / "problems.json"
        if miss.exists():
            for eid, why in json.loads(miss.read_text(encoding="utf-8")).items():
                problems.append(f"{eid}：{why}（已保留原文）")
        return problems

    def resource(self, work_dir, name):
        """預覽資源名是 GameMaterial 下的相對路徑（不含副檔名）；.psm 是第一個位元組加了 100 的 PNG。"""
        if not name or ".." in name:
            return None
        work_dir = Path(work_dir)
        base = Path(self._state(work_dir)["game_dir"]) / "GameMaterial" / name
        for ext in (".png", ".ogg", ".wav"):  # 遊戲也是先找 .png 再找 .psm；語音先 .wav 再 .ogg，這裡兩者都只會有一個
            if base.with_name(base.name + ext).is_file():
                return base.with_name(base.name + ext)
        psm = base.with_name(base.name + ".psm")
        if not psm.is_file():
            return None
        dst = work_dir / "res" / (name + ".png")
        if not dst.exists():
            data = bytearray(psm.read_bytes())
            if data:
                data[0] = (data[0] - 100) & 0xFF
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_name(dst.name + ".tmp")
            tmp.write_bytes(bytes(data))
            tmp.replace(dst)
        return dst
