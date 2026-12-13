"""本機機翻：下載 llama.cpp 的 llama-server 與 Sakura 7B GGUF，啟動 OpenAI 相容服務，分批翻譯並檢查。

只用標準函式庫（簡繁轉換用 OpenCC）。模型與 llama.cpp 都不進倉庫與發行版，由使用者按下同意後下載到
config_dir()/mt（Windows 為 %APPDATA%/galtl/mt）。服務只聽 127.0.0.1，程式結束時一併關閉。

給 GUI：
    FILES / downloads(backend)          下載清單
    setup(backend, progress, cancel)   下載（續傳、驗雜湊）＋解壓
    server = Server(); server.start() / stop() / status()
    Config.load() / cfg.save(); is_local(cfg)
    for entry, target, issues in translate(project, entries, cfg, progress, cancel):
        apply(entry, target, issues, cfg.model)   # 逐句寫入，已被人改過的句子不覆蓋
    check(entry, target, glossary, encoding=None) -> 原因清單
"""
from __future__ import annotations

import atexit
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Iterator

from .. import settings
from ..project import Entry, Project, now
from . import zhconv

# ---- 下載清單 ----
# llama.cpp 四個檔的雜湊與大小已對官方 github.com 下載檔實算（2026-12-12）；連得上時另外比對官方 release digest。
# shortcut: 模型（Hugging Face）的雜湊取自網頁顯示的 LFS sha256，尚未實機下載確認。
LLAMA_TAG = "b12855"
_GH = f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_TAG}/"
_HF = "https://huggingface.co/SakuraLLM/Sakura-7B-Qwen2.5-v1.0-GGUF/resolve/main/"
MODEL = "sakura-7b-qwen2.5-v1.0-iq4xs.gguf"
FILES = {
    "model": {"name": MODEL, "size": 4_250_000_000,  # 約略值（網頁顯示 4.25 GB）
              "url": _HF + MODEL, "kind": "model",
              "sha256": "30e82ca13bc1e321f4f7b77459d533d483d46200522dc5c31eef9d2f2a6335d6"},
    "cuda": {"name": f"llama-{LLAMA_TAG}-bin-win-cuda-12.4-x64.zip", "size": 371_663_148, "kind": "llama",
             "sha256": "09a3ed946303398a8b7d37833012d2df374d6284693b2f580dc02b00e3dd16a0"},
    "cudart": {"name": "cudart-llama-bin-win-cuda-12.4-x64.zip", "size": 391_443_627, "kind": "llama",
               "sha256": "8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6"},
    "vulkan": {"name": f"llama-{LLAMA_TAG}-bin-win-vulkan-x64.zip", "size": 39_403_968, "kind": "llama",
               "sha256": "914ede435f4d4ef96879e72812df13cd2d92398a53643aea3489fde8d8d76efc"},
    "cpu": {"name": f"llama-{LLAMA_TAG}-bin-win-cpu-x64.zip", "size": 25_421_182, "kind": "llama",
            "sha256": "1779f4a2536035a2e0e83d8c405705dc335e656962da28ad0e2696563c4d9959"},
}
for _f in FILES.values():
    _f.setdefault("url", _GH + _f["name"])
BACKENDS = {"cuda": ["cuda", "cudart"], "vulkan": ["vulkan"], "cpu": ["cpu"]}

Progress = Callable[[int, int], None]  # (已完成, 總數；0 = 未知)


class Cancelled(Exception):
    pass


def default_home() -> Path:
    """建議的存放位置：打包版放在 YumeTrans.exe 旁的 mt（通常不在 C 槽的使用者資料夾）；從原始碼執行退回 config_dir。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent / "mt"
    return settings.config_dir() / "mt"


def home(cfg: Config | None = None) -> Path:
    """模型與 llama-server 的存放位置：Config.home，沒設就用 default_home()。"""
    h = (cfg or Config.load()).home
    return Path(h) if h else default_home()


def downloads(backend: str = "cuda") -> list[dict]:
    return [FILES["model"]] + [FILES[k] for k in BACKENDS[backend]]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _official_digest(name: str) -> str | None:
    """GitHub 官方 release 上該檔的 sha256；連不上或沒有就回 None（不因此中止）。"""
    url = f"https://api.github.com/repos/ggml-org/llama.cpp/releases/tags/{LLAMA_TAG}"
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            for a in json.load(r).get("assets", []):
                if a.get("name") == name and str(a.get("digest", "")).startswith("sha256:"):
                    return a["digest"][7:]
    except (OSError, ValueError):
        pass
    return None


def download(item: dict, dest_dir: Path, progress: Progress | None = None,
             cancel: threading.Event | None = None) -> Path:
    """下載到 dest_dir/name：.part 續傳，寫死的 sha256 不符就刪掉重來並丟 ValueError。已存在且雜湊正確就跳過。"""
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / item["name"]
    if dest.exists() and _sha256(dest) == item["sha256"]:
        return dest
    part = dest.with_name(dest.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    req = urllib.request.Request(item["url"], headers={"Range": f"bytes={have}-"} if have else {})
    try:
        r = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as err:
        if err.code != 416:  # 416 = .part 已完整
            raise
        r = None
    if r is not None:
        with r:
            if have and r.status != 206:  # 伺服器不支援續傳：從頭來
                have = 0
            total = have + int(r.headers.get("Content-Length") or 0)
            with open(part, "ab" if have else "wb") as f:
                done = have
                while block := r.read(1 << 20):
                    if cancel is not None and cancel.is_set():
                        raise Cancelled()
                    f.write(block)
                    done += len(block)
                    if progress:
                        progress(done, total)
    got = _sha256(part)
    if got != item["sha256"]:
        part.unlink()
        raise ValueError(f"{item['name']}：雜湊不符（{got}），已刪除，請重新下載")
    if item["kind"] == "llama":
        official = _official_digest(item["name"])
        if official and official != got:
            part.unlink()
            raise ValueError(f"{item['name']}：與 llama.cpp 官方發行版的雜湊不同，已刪除")
    part.replace(dest)
    return dest


def setup(backend: str = "cuda", progress: Callable[[str, int, int], None] | None = None,
          cancel: threading.Event | None = None) -> None:
    """下載模型與 llama-server 並解壓。progress(檔名, 已完成, 總數)。"""
    cfg = Config.load()
    for item in downloads(backend):
        if item["kind"] == "model" and cfg.model_path:
            continue  # 使用者自選的模型檔：不下載、不驗雜湊
        install(item, backend, (lambda d, t, n=item["name"]: progress(n, d, t)) if progress else None, cancel)


def install(item: dict, backend: str = "cuda", progress: Progress | None = None,
            cancel: threading.Event | None = None) -> Path:
    """下載 downloads() 的一項到存放位置；llama-server 的壓縮檔順便解壓。取消時 .part 保留，下次續傳。"""
    root = home()
    path = download(item, root / "downloads" if item["kind"] == "llama" else root, progress, cancel)
    if item["kind"] == "llama":
        with zipfile.ZipFile(path) as z:
            z.extractall(root / f"llama-{LLAMA_TAG}-{backend}")  # extractall 會擋掉 .. 與絕對路徑
    return path


# ---- 設定 ----

@dataclass
class Config:
    base_url: str = ""          # 空 = 用本機 llama-server；填了就不啟動本機服務
    api_key: str = ""
    model: str = "sakura-7b-qwen2.5-v1.0"
    backend: str = "cuda"
    batch: int = 8              # 每批句數
    context: int = 4            # 附前幾句已譯脈絡
    convert: str = ""           # 簡繁轉換："" 依專案 target_lang（繁體用 s2twp）；或 none / s2t / s2tw / s2twp
    port: int = 18080
    home: str = ""              # 存放位置；空 = default_home()
    model_path: str = ""        # 使用者自選的 .gguf；空 = home 下的預設模型

    @classmethod
    def load(cls) -> Config:
        d = settings.load().get("mt", {})
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})

    def save(self) -> None:
        s = settings.load()
        s["mt"] = asdict(self)
        settings.save(s)

    def url(self) -> str:
        return (self.base_url or f"http://127.0.0.1:{self.port}").rstrip("/")


def is_local(cfg: Config) -> bool:
    """譯文會不會離開這台電腦；False 時 GUI 要先警告。"""
    from urllib.parse import urlparse
    return urlparse(cfg.url()).hostname in ("127.0.0.1", "localhost", "::1")


# ---- 本機服務 ----

class Server:
    def __init__(self, cfg: Config | None = None):
        self.cfg = cfg or Config.load()
        self.proc: subprocess.Popen | None = None
        self.error = ""
        self.log = home(self.cfg) / "server.log"
        atexit.register(self.stop)

    def exe(self) -> Path | None:
        name = "llama-server.exe" if os.name == "nt" else "llama-server"
        return next(iter(sorted(home(self.cfg).glob(f"llama-{LLAMA_TAG}-{self.cfg.backend}/**/{name}"))), None)

    def model(self) -> Path:
        return Path(self.cfg.model_path) if self.cfg.model_path else home(self.cfg) / MODEL

    def _healthy(self) -> bool:
        try:
            with urllib.request.urlopen(self.cfg.url() + "/health", timeout=2) as r:
                return r.status == 200
        except OSError:
            return False

    def status(self) -> dict:
        """state：not_installed / stopped / starting / running / error；log：記錄檔最後幾行。"""
        if self.cfg.base_url:
            state = "running" if self._healthy() else "error"
        elif not (self.exe() and self.model().exists()):
            state = "not_installed"
        elif self.error:
            state = "error"
        elif self.proc is None or self.proc.poll() is not None:
            state = "error" if self.proc is not None else "stopped"
        else:
            state = "running" if self._healthy() else "starting"
        tail = self.log.read_text(encoding="utf-8", errors="replace").splitlines()[-20:] if self.log.exists() else []
        return {"state": state, "error": self.error, "log": "\n".join(tail)}

    def start(self, timeout: float = 180) -> None:
        """啟動並等到 /health 就緒。外部 base_url 時什麼都不做。"""
        if self.cfg.base_url or (self.proc and self.proc.poll() is None):
            return
        exe = self.exe()
        if not exe or not self.model().exists():
            raise FileNotFoundError("尚未下載模型或 llama-server，請先執行 setup()")
        self.error = ""
        cmd = [str(exe), "-m", str(self.model()), "--host", "127.0.0.1", "--port", str(self.cfg.port),
               "-ngl", "999", "-c", "4096", "-np", "1"]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.log = home(self.cfg) / "server.log"  # 存放位置可能在建立後才改
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log, "w", encoding="utf-8") as log:
            self.proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, creationflags=flags)
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.proc.poll() is not None:
                self.error = f"llama-server 結束（代碼 {self.proc.returncode}），見記錄"
                raise RuntimeError(self.error)
            if self._healthy():
                return
            time.sleep(0.5)
        self.stop()
        self.error = "llama-server 啟動逾時"
        raise TimeoutError(self.error)

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None


# ---- 翻譯 ----

SYSTEM = ("你是一个轻小说翻译模型，可以流畅通顺地以日本轻小说的风格将日文翻译成简体中文，"
          "并联系上下文正确使用人称代词，不擅自添加原文中没有的代词。")
NL = "\\n"  # 句內換行送模型時的寫法；回來後還原


def _prompt(lines: list[str], glossary: list[dict]) -> str:
    text = "\n".join(lines)
    if not glossary:
        return "将下面的日文文本翻译成中文：" + text
    gd = "\n".join(f"{t['src']}->{t['dst']}" + (f" #{t['note']}" if t["note"] else "") for t in glossary)
    return f"根据以下术语表（可以为空）：\n{gd}\n将下面的日文文本根据对应关系和备注翻译成中文：{text}"


def chat(cfg: Config, messages: list[dict]) -> str:
    body = {"model": cfg.model, "messages": messages, "temperature": 0.1, "top_p": 0.3,
            "frequency_penalty": 0.1, "max_tokens": 1024}
    req = urllib.request.Request(cfg.url() + "/v1/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json",
                                  **({"Authorization": f"Bearer {cfg.api_key}"} if cfg.api_key else {})})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.load(r)["choices"][0]["message"]["content"]


def _to_model(cfg: Config, project: Project) -> Callable[[str], str]:
    """把繁體譯文轉回簡體（餵給模型用）；不轉繁時原樣。"""
    if _converter(cfg, project)("软件") == "软件":
        return lambda s: s
    return lambda s: zhconv.convert(s, zhconv.HANT, zhconv.HANS)


def _converter(cfg: Config, project: Project) -> Callable[[str], str]:
    """Sakura 出簡體；專案目標是繁體就轉（預設 s2twp，含台灣用語）。轉換在檢查之前做。"""
    if not cfg.convert and project.options.get("target_lang") == zhconv.HANT:
        return lambda s: zhconv.convert(s, zhconv.HANS, zhconv.HANT)
    if cfg.convert in ("", "none"):
        return lambda s: s
    return zhconv.opencc(cfg.convert)


_KANA = re.compile(r"[ぁ-ゖァ-ヺ]")  # 不含長音符ー與中點・
_CODE = re.compile(r"\\\w+|<[^<>\n]+>|\{[^{}\n]+\}|%\w+")


def check(entry: Entry, target: str, glossary: dict | None = None, encoding: str | None = None) -> list[str]:
    """回傳問題清單（空 = 通過）。"""
    src, out = entry.source, []
    if not target.strip():
        return ["譯文空白"]
    if target.strip() == src.strip():
        out.append("與原文相同")
    if _KANA.search(target):
        out.append("殘留假名")
    if sorted(_CODE.findall(src)) != sorted(_CODE.findall(target)):
        out.append("控制碼不符")
    if src.count("\n") != target.count("\n"):
        out.append("換行數不符")
    n, m = len(src.strip()), len(target.strip())
    if n >= 4 and (m < n * 0.3 or m > n * 3 + 10):
        out.append("長度異常")
    for t in (glossary or {}).get("terms", []) + (glossary or {}).get("names", []):
        if t["src"] in src and t["dst"] and t["dst"] not in target:
            out.append(f"未套用：{t['src']}→{t['dst']}")
    if encoding:
        bad = sorted({c for c in target if not _encodable(c, encoding)})
        if bad:
            out.append("引擎顯示不了：" + "".join(bad))
    return out


def _encodable(c: str, encoding: str) -> bool:
    try:
        c.encode(encoding)
        return True
    except UnicodeEncodeError:
        return False


def translate(project: Project, entries: list[Entry], cfg: Config, progress: Progress | None = None,
              cancel: threading.Event | None = None, encoding: str | None = None,
              redo: bool = False) -> Iterator[tuple[Entry, str, list[str]]]:
    """逐句 yield (entry, 譯文, 問題)。譯文空字串 = 譯文空白、行數不符或服務錯誤；其他問題保留譯文並附原因。

    只翻未翻譯的句子（redo=True 時連機翻待校也重翻），依專案順序、同場景分批，附前文脈絡。
    呼叫端用 apply() 寫入，可隨時 cancel；已寫入的句子下次自然略過，所以能續翻。
    """
    glossary = project.glossary
    conv = _converter(cfg, project)
    back = _to_model(cfg, project)  # Sakura 是簡體模型：繁體的脈絡與術語譯文先轉回簡體再送
    terms = [{**t, "dst": back(t["dst"])} for t in glossary.get("terms", []) + glossary.get("names", [])]
    todo = {id(e) for e in entries if e.status == "untranslated" or (redo and e.status == "machine")}
    order = [e for e in project.entries if id(e) in todo] or [e for e in entries if id(e) in todo]
    pos = {id(e): i for i, e in enumerate(project.entries)}
    done = 0

    def context(first: Entry) -> list[dict]:
        idx = pos.get(id(first), 0)
        prev = [e for e in project.entries[max(0, idx - 50):idx] if e.scene == first.scene and e.target][-cfg.context:]
        if not prev:
            return []
        return [{"role": "user", "content": _prompt([e.source.replace("\n", NL) for e in prev], [])},
                {"role": "assistant", "content": "\n".join(back(e.target).replace("\n", NL) for e in prev)}]

    def run(batch: list[Entry]) -> Iterator[tuple[Entry, str, list[str]]]:
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        lines = [e.source.replace("\n", NL) for e in batch]
        used = [t for t in terms if any(t["src"] in e.source for e in batch)]
        try:
            reply = chat(cfg, [{"role": "system", "content": SYSTEM}, *context(batch[0]),
                               {"role": "user", "content": _prompt(lines, used)}])
            got = reply.strip("\n").split("\n")
            err = None
        except (OSError, ValueError, KeyError, IndexError) as e:
            got, err = [], f"服務錯誤：{e}"
        results = []
        if len(got) == len(batch):
            results = [(e, t, check(e, t, glossary, encoding))
                       for e, t in zip(batch, (conv(g.strip()).replace(NL, "\n") for g in got))]
        if results and not any(r[2] for r in results):
            yield from results
        elif len(batch) > 1:  # 行數不符或有問題：拆半重翻
            half = len(batch) // 2
            yield from run(batch[:half])
            yield from run(batch[half:])
        elif results and results[0][2] != ["譯文空白"]:
            yield results[0]  # 單句只有軟性問題：保留譯文讓人照著改，問題記在 mt_issues
        else:
            yield batch[0], "", results[0][2] if results else [err or f"行數不符（{len(got)} 行）"]

    i = 0
    while i < len(order):
        batch = [order[i]]
        while len(batch) < cfg.batch and i + len(batch) < len(order) and order[i + len(batch)].scene == batch[0].scene:
            batch.append(order[i + len(batch)])
        i += len(batch)
        for r in run(batch):
            done += 1
            if progress:
                progress(done, len(order))
            yield r


def apply(entry: Entry, target: str, issues: list[str], model: str) -> bool:
    """寫入一句機翻；該句已有人工譯文（不是未翻譯或機翻待校）就不動，回傳 False。"""
    if entry.status not in ("untranslated", "machine"):
        return False
    if issues:
        entry.meta["mt_issues"] = issues
    else:
        entry.meta.pop("mt_issues", None)
    if target:
        entry.target, entry.status = target, "machine"
        entry.translator, entry.updated = f"機翻：{model}", now()
    return True

