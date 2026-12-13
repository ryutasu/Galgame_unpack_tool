"""遊戲診斷：沒有引擎認得、只認得一點、或解包／抽取失敗時，整理出白話的診斷報告。

報告只含檔名、大小、檔頭前 32 位元組、版本字串、偵測分數與錯誤訊息，不含劇本文字或圖片，
可以存成文字檔交給開發者。exe 只做靜態讀取，絕不執行。簽章表集中在 SIGNATURES。
"""
from __future__ import annotations

import re
import shutil
import struct
from dataclasses import dataclass, field
from pathlib import Path

from . import engine

HEAD = 32          # 報告裡附的檔頭位元組數
MAX_FILES = 400    # 掃描的檔案上限（只看兩層）
# 不附檔頭的副檔名：媒體與明文（明文可能是劇本）
NO_HEAD = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".ogg", ".wav", ".mp3", ".mp4", ".wmv", ".mpg", ".avi",
           ".pdf", ".txt", ".ks", ".tjs", ".json", ".ini", ".csv", ".md", ".s", ".htm", ".html", ".xml", ".log"}


def _ver_u32(b: bytes, off: int) -> str:
    return str(struct.unpack_from("<I", b, off)[0]) if len(b) >= off + 4 else "?"


# (格式名, 最像的引擎, 比對函式(檔名, 檔頭, 檔尾) -> 版本字串或 None)
SIGNATURES = [
    ("XP3 封包", "KiriKiri", lambda n, h, t: "" if h.startswith(b"XP3\r\n \n\x1a\x8bg\x01") else None),
    ("YPF 封包", "YU-RIS", lambda n, h, t: f"版本 {_ver_u32(h, 4)}" if h.startswith(b"YPF\0") else None),
    ("QLIE 封包", "QLIE", lambda n, h, t: (m.group().decode() if (m := re.search(rb"FilePackVer\d\.\d+", t)) else None)),
    ("Majiro 封包", "Majiro", lambda n, h, t: (m.group().decode() if (m := re.match(rb"MajiroArcV[\d.]+", h)) else None)),
    ("BGI 封包", "BGI", lambda n, h, t: "PackFile" if h.startswith(b"PackFile    ") else
     "BURIKO ARC20" if h.startswith(b"BURIKO ARC20") else None),
    ("BGI 腳本", "BGI", lambda n, h, t: "" if h.startswith(b"BurikoCompiledScriptVer") else None),
    ("TCD 封包", "TOPCAT", lambda n, h, t: h[:4].decode() if re.match(rb"TCD\d", h) else None),
    ("LCSE 索引", "LC-ScriptEngine", lambda n, h, t: "" if n.lower().endswith(".lst") else None),
    ("PSB 容器", "Emote / KiriKiri", lambda n, h, t: "" if h.startswith(b"PSB\0") else None),
    ("MED 封包", "DxLib MED", lambda n, h, t: "" if h.startswith(b"MDE0") else None),
    ("Unity 資料", "Unity", lambda n, h, t: (m.group().decode() if (m := re.search(rb"20\d\d\.\d+\.\d+\w*|[456]\.\d+\.\d+[a-z]\d+", h + t)) else "")
     if n in ("mainData", "data.unity3d", "globalgamemanagers") or h.startswith(b"UnityFS") else None),
]
# exe 裡出現就提示引擎的字串
EXE_MARKS = [(b"TVP(KIRIKIRI)", "KiriKiri"), (b"YU-RIS", "YU-RIS"), (b"UnityPlayer", "Unity"),
             (b"MajiroArc", "Majiro"), (b"BURIKO", "BGI"), (b"FilePackVer", "QLIE"), (b"LC-ScriptEngine", "LC-ScriptEngine")]
PACKER_SECTIONS = {"UPX0": "UPX", "UPX1": "UPX", ".vmp0": "VMProtect", ".vmp1": "VMProtect", ".themida": "Themida",
                   ".enigma1": "Enigma", ".aspack": "ASPack", ".petite": "Petite", ".MPRESS1": "MPRESS"}
VERSION_KEYS = ("ProductName", "CompanyName", "FileDescription", "FileVersion", "ProductVersion", "OriginalFilename")

# 錯誤白話分類：(分類, 訊息關鍵字, 下一步)
CATEGORIES = [
    ("加密金鑰找不到", ("金鑰", "key", "解密", "decrypt", "密鑰"),
     "這個遊戲的封包或腳本有加密，工具還沒有它的金鑰。請把診斷檔交給開發者。"),
    ("不認得的封包或腳本版本", ("版本", "version", "不支援", "unsupported", "簽章", "magic", "格式"),
     "引擎認得這類檔案，但不是支援的版本。請把診斷檔交給開發者。"),
    ("腳本語法沒有對應的設定檔", ("設定檔", "config", "巨集", "macro", "preset"),
     "請在建立專案時選一個最接近的設定檔再試；都不合就把診斷檔交給開發者。"),
    ("找不到劇本檔", ("找不到", "not found", "no such", "沒有", "缺少"),
     "請確認選的是遊戲本體所在的資料夾（有 exe 與封包的那一層），而且封包都完整。"),
    ("文字編碼不符", ("decode", "encode", "codec", "編碼"),
     "腳本可能不是日文 Shift-JIS 編碼，或是另一種腳本格式。請把診斷檔交給開發者。"),
]


@dataclass
class Report:
    game: str
    stage: str = "偵測"            # 偵測、解包、抽取、檢查
    category: str = ""
    error: str = ""
    advice: list[str] = field(default_factory=list)
    scores: list[tuple[str, float]] = field(default_factory=list)
    formats: list[str] = field(default_factory=list)
    exes: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)   # 引擎自己的 diagnose 與抽取結果檢查
    attempts: list[str] = field(default_factory=list)  # 實際試跑的每一次：做到哪一步、結果

    def summary(self) -> str:
        """給對話框的白話摘要。"""
        lines = [f"卡在：{self.stage}" + (f"（{self.category}）" if self.category else "")]
        if self.error:
            lines.append(f"錯誤：{self.error}")
        lines += [f"認得的檔案：{f}" for f in self.formats[:6]] or ["認得的檔案：沒有（不是已知的封包格式）"]
        best = [f"{n} {s:.0%}" for n, s in self.scores if s > 0]
        lines.append("最像的引擎：" + ("、".join(best[:3]) if best else "沒有引擎認得"))
        lines += self.notes
        if self.attempts:
            lines.append("實際試跑：")
            lines += [f"・{a}" for a in self.attempts]
        lines += [f"下一步：{a}" for a in self.advice]
        return "\n".join(lines)

    def text(self) -> str:
        """存成文字檔的完整內容（只有檔名、大小、檔頭、版本字串與錯誤訊息）。"""
        from . import __version__
        parts = [f"YumeTrans 遊戲診斷（galtl {__version__}）", f"資料夾名稱：{Path(self.game).name}", "",
                 self.summary(), "", "== 引擎偵測分數 =="]
        parts += [f"{n}: {s:.2f}" for n, s in self.scores] or ["（沒有引擎）"]
        parts += ["", "== 執行檔（靜態讀取，未執行）=="] + (self.exes or ["（沒有 exe）"])
        parts += ["", f"== 檔案（最多 {MAX_FILES} 個，兩層；檔頭為前 {HEAD} 位元組）=="] + self.files
        return "\n".join(parts) + "\n"


def exe_info(path: Path) -> str:
    """PE 位元數、加殼跡象、版本資訊字串與引擎線索。只讀檔，不執行。"""
    data = Path(path).read_bytes()
    out = [path.name, f"{len(data):,} bytes"]
    try:
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        if data[:2] != b"MZ" or data[pe:pe + 4] != b"PE\0\0":
            return " | ".join(out + ["不是 PE 執行檔"])
        machine, nsec = struct.unpack_from("<HH", data, pe + 4)
        opt = struct.unpack_from("<H", data, pe + 20)[0]
        out.append({0x14C: "32 位元", 0x8664: "64 位元"}.get(machine, f"machine 0x{machine:x}"))
        sec = pe + 24 + opt
        names = [data[sec + i * 40:sec + i * 40 + 8].rstrip(b"\0").decode("latin-1") for i in range(nsec)]
        out.append("區段 " + ",".join(names))
        packed = sorted({PACKER_SECTIONS[n] for n in names if n in PACKER_SECTIONS})
        out.append("加殼跡象：" + ("、".join(packed) if packed else "無"))
    except struct.error:
        out.append("PE 標頭讀不完整")
    for key in VERSION_KEYS:
        i = data.find(key.encode("utf-16-le") + b"\0\0")
        if i < 0:
            continue
        j = i + len(key) * 2 + 2
        while j < len(data) - 1 and data[j:j + 2] == b"\0\0":
            j += 2
        end = j
        while end < min(len(data) - 1, j + 400) and data[end:end + 2] != b"\0\0":
            end += 2
        value = data[j:end].decode("utf-16-le", "replace").strip()
        if value:
            out.append(f"{key}={value}")
    marks = [name for mark, name in EXE_MARKS if mark in data]
    if marks:
        out.append("引擎線索：" + "、".join(marks))
    return " | ".join(out)


def _scan(game: Path):
    files = sorted(p for p in game.rglob("*") if p.is_file() and len(p.relative_to(game).parts) <= 3)[:MAX_FILES]
    formats, lines, exes = [], [], []
    for p in files:
        rel = p.relative_to(game).as_posix()
        size = p.stat().st_size
        with open(p, "rb") as f:
            head = f.read(HEAD)
            f.seek(max(size - 64, 0))
            tail = f.read(64)
        hit = next(((name, eng, v) for name, eng, match in SIGNATURES if (v := match(p.name, head, tail)) is not None),
                   None)
        line = f"{rel}  {size:,}"
        if hit:
            formats.append(f"{rel}：{hit[0]}" + (f" {hit[2]}" if hit[2] else "") + f"（{hit[1]}）")
            line += f"  [{hit[0]}{' ' + hit[2] if hit[2] else ''}]"
        if p.suffix.lower() == ".exe":
            exes.append(exe_info(p))
        if hit or (size >= 4096 and p.suffix.lower() not in NO_HEAD and p.suffix.lower() not in (".exe", ".dll")):
            line += "  " + head.hex(" ")
        lines.append(line)
    if any(d.name.endswith("_Data") and d.is_dir() for d in game.iterdir()):
        formats.append("*_Data 資料夾（Unity）")
    return formats, exes, lines


def classify(error: BaseException | str) -> tuple[str, str]:
    msg = str(error) if isinstance(error, str) else f"{type(error).__name__}: {error}"
    low = msg.lower()
    if isinstance(error, (FileNotFoundError, NotADirectoryError)):
        return CATEGORIES[3][0], CATEGORIES[3][2]
    if isinstance(error, UnicodeError):
        return CATEGORIES[4][0], CATEGORIES[4][2]
    for name, words, advice in CATEGORIES:
        if any(w.lower() in low for w in words):
            return name, advice
    return "其他錯誤", "請把診斷檔交給開發者。"


def diagnose(game_dir, stage: str = "偵測", error: BaseException | str | None = None, cls=None,
             attempts=()) -> Report:
    """掃描遊戲資料夾產生報告。stage：偵測、解包、抽取、試跑；cls：使用者選的引擎（失敗時）；attempts：try_engines 的結果。"""
    game = Path(game_dir)
    r = Report(str(game), stage, attempts=[a.line() for a in attempts])
    r.formats, r.exes, r.files = _scan(game) if game.is_dir() else ([], [], [])
    for c in engine.engines().values():
        try:
            score = float(c.detect(game))
        except Exception as err:  # 偵測本身壞掉也要記下來
            score = 0.0
            r.notes.append(f"{c.title or c.name} 偵測時出錯：{type(err).__name__}: {err}")
        r.scores.append((c.title or c.name, score))
    r.scores.sort(key=lambda s: -s[1])
    by_title = {c.title or c.name: c for c in engine.engines().values()}
    asked = [cls] if cls else [by_title[n] for n, s in r.scores if s > 0]
    for c in asked:
        try:
            r.notes += [f"{c.title or c.name}：{n}" for n in c.diagnose(game)]
        except Exception as err:
            r.notes.append(f"{c.title or c.name} 診斷時出錯：{type(err).__name__}: {err}")
    if error is not None:
        r.error = str(error) if isinstance(error, str) else f"{type(error).__name__}: {error}"
        r.category, advice = classify(error)
        r.advice.append(advice)
    elif attempts:
        r.category = "每個候選引擎都試過，沒有抽出台詞"
        r.advice.append("請把診斷檔交給開發者；上面列出每次嘗試做到哪一步與失敗原因。")
    elif not any(s > 0 for _, s in r.scores):
        r.category = "沒有引擎認得"
        r.advice.append("請確認選的是遊戲本體所在的資料夾；確定沒選錯就把診斷檔交給開發者，"
                        "上面「認得的檔案」能看出是哪種引擎。")
    elif r.scores[0][1] < 0.5:
        r.category = "引擎認得這類檔案，但不是支援的版本或讀不了"
        r.advice.append("可以試著繼續，失敗的話把診斷檔交給開發者。")
    return r


def check_entries(entries, eng, work_dir, sample: int = 200) -> list[str]:
    """抽取結果是否像是沒對上（巨集、目錄不同的新遊戲）：回傳白話問題清單，空 = 看起來正常。"""
    out = []
    n = len(entries)
    if n == 0:
        return ["抽出 0 條台詞：腳本格式或巨集沒對上，或劇本在別的封包裡。"]
    preset_keys = set().union(*eng.presets().values())
    if preset_keys and not preset_keys & set(eng.options):
        out.append("沒選遊戲設定檔：說話人、語音、預覽可能抽不全，選最接近的設定檔重新解包可能改善。")
    named = sum(bool(e.speaker) for e in entries)
    if n >= 100 and named < n * 0.02:
        out.append(f"{n:,} 條裡只有 {named:,} 條有說話人（{named / n:.0%}）：說話人的寫法可能沒對上。")
    voiced = [e for e in entries if e.meta.get("voice")] if type(eng).resource is not engine.Engine.resource else []
    if voiced:
        step = max(len(voiced) // sample, 1)
        picked = voiced[::step][:sample]
        miss = sum(eng.resource(Path(work_dir), e.meta["voice"]) is None for e in picked)
        if miss > len(picked) * 0.3:
            out.append(f"語音抽樣 {len(picked)} 句有 {miss} 句找不到音檔（{miss / len(picked):.0%}）：語音目錄或命名可能沒對上。")
    return out


# ---- 沒見過的遊戲：實際試跑 ----

@dataclass
class Attempt:
    engine: str
    preset: str          # 設定檔顯示名；"" = 不用設定檔
    stage: str           # 做到哪一步：解包、抽取、完成
    entries: int = 0
    error: str = ""
    issues: list[str] = field(default_factory=list)

    def line(self) -> str:
        who = self.engine + (f"＋設定檔「{self.preset}」" if self.preset else "（不用設定檔）")
        if self.error:
            return f"{who}：{self.stage}失敗，{self.error}"
        return f"{who}：抽出 {self.entries:,} 條" + (f"；{'；'.join(self.issues)}" if self.issues else "")


def candidates(game_dir) -> list:
    """要試的引擎：偵測分數 > 0 的依分數排，再加上封包簽章指向、但分數是 0 的引擎。"""
    game = Path(game_dir)
    all_ = list(engine.engines().values())
    scored = sorted(((c.detect(game), c) for c in all_), key=lambda s: -s[0])
    out = [c for s, c in scored if s > 0]
    hints = {f.rsplit("（", 1)[-1].rstrip("）").split()[0].lower() for f in _scan(game)[0] if "（" in f}
    out += [c for s, c in scored if c not in out and any(h in f"{c.name} {c.title}".lower() for h in hints)]
    return out


def try_engines(game_dir, scratch: Path, step=lambda *a: None, stop=()) -> tuple[tuple | None, list[Attempt]]:
    """依序實際試跑候選引擎（暫存資料夾裡解包、抽取，不動遊戲檔），每個引擎再試它內附的每個設定檔。

    回傳 (最好的 (引擎類別, options, 解包好的 work 資料夾, 那次 Attempt), 每次嘗試)。全部失敗時第一項是 None。
    stop：要往外丟的例外（使用者取消）；其他例外都記成該次嘗試失敗。work 資料夾留給呼叫端搬走或清掉。
    """
    game, scratch = Path(game_dir), Path(scratch)
    attempts, best, best_key = [], None, None
    cands = candidates(game)
    for i, cls in enumerate(cands):
        title = cls.title or cls.name
        sets = [("", {})] + list(cls.presets().items())
        work = scratch / f"try{i}"
        unpacked = None
        for label, opts in sets:
            step(f"嘗試 {title}" + (f"＋{label}" if label else "") + f"（{i + 1}/{len(cands)}）", None)
            a = Attempt(title, label, "解包")
            try:
                eng = cls(dict(opts), progress=lambda s, f=None: step(f"嘗試 {title}：{s}", f))
                if unpacked is None:  # 先用預設解包；失敗才每個設定檔各自重解（設定檔可能帶金鑰）
                    shutil.rmtree(work, ignore_errors=True)
                    work.mkdir(parents=True)
                    eng.unpack(game, work)
                    unpacked = label
                a.stage = "抽取"
                entries = eng.extract(work)
                a.stage, a.entries = "完成", len(entries)
                a.issues = check_entries(entries, eng, work)
            except stop:
                raise
            except Exception as err:
                a.error = f"{type(err).__name__}: {err}"
                if a.stage == "解包":
                    unpacked = None
            attempts.append(a)
            key = a.entries * 0.8 ** len(a.issues)  # 條數為主，每個品質問題打八折
            if a.stage == "完成" and a.entries and (best_key is None or key > best_key):
                if best and best[2] != work:
                    shutil.rmtree(best[2], ignore_errors=True)
                best, best_key = (cls, dict(opts), work, a), key
        if best is None or best[2] != work:
            shutil.rmtree(work, ignore_errors=True)
    return best, attempts
