"""統一翻譯專案格式。

磁碟結構（全部 UTF-8 文字檔，適合 Git 管理）：

    <專案>/
      project.json          # 專案資訊：遊戲目錄、引擎名、引擎 options、格式版本
      text/<scene>.jsonl    # 每個場景一檔，每行一條 Entry，順序 = 遊戲內順序
      .backup/<UTC 時間>/    # save 前的上一版，間隔至少 BACKUP_INTERVAL 秒，保留最近 BACKUPS 份（不進 Git）
      .merge/session.json    # 多份專案合併到一半的決議進度（galtl.collab），不進 Git
      glossary.json          # 術語表與人名表 {"terms": [...], "names": [...]}，每項 {src, dst, note}

輸出穩定：每行一條、頂層鍵序固定、巢狀 dict 依鍵排序、不轉義非 ASCII、換行一律 \n，
同樣內容必得同樣位元組，一句改動在 Git diff 裡就是一行。
"""
from __future__ import annotations

import csv
import hashlib
import json
import shutil
import time
from datetime import datetime, timezone
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

FORMAT_VERSION = 1
BACKUPS = 5
BACKUP_INTERVAL = 600  # 秒；距上一份備份不到這麼久就不再備份，避免 GUI 頻繁自動儲存洗掉舊版
CSV_COLUMNS = ["id", "scene", "speaker", "source", "target", "status", "note"]

# 條目狀態：untranslated → translated → reviewed；stale = 原文在重新抽取後變了，需要重看；
# machine = 機翻待校（galtl.tools.mt 寫入，人工改過就變 translated；合併時人工譯文一律勝過它）
STATUSES = ("untranslated", "translated", "reviewed", "stale", "machine")


@dataclass
class Entry:
    id: str                 # 穩定 ID，引擎決定，專案內唯一
    source: str             # 原文
    target: str = ""        # 譯文
    speaker: str = ""       # 說話人（原文），旁白為空
    scene: str = ""         # 場景/腳本名，同時決定存在哪個 text/<scene>.jsonl
    status: str = "untranslated"
    note: str = ""          # 譯者備註
    translator: str = ""    # 最後修改譯文的人
    updated: str = ""       # 最後修改時間（UTC，ISO 8601，例如 2026-12-09T12:00:00Z）；空 = 從未編輯
    assignee: str = ""      # 指派對象，可空（選用）
    comments: list[dict[str, str]] = field(default_factory=list)  # [{"author", "time", "text"}]，依時間排序
    meta: dict[str, Any] = field(default_factory=dict)
    """引擎資料，原樣保存。下列共用鍵供 GUI 預覽，抽不到就不填；值是資源名，交給 Engine.resource() 解析：
        voice:   str        這句的語音
        bg:      str        當下的背景
        sprites: list       當下畫面上的立繪，由後往前；每項是資源名字串，或 {"name", "x", "y"}
                            （x、y 為立繪左上角，遊戲解析度像素）；沒座標時由 GUI 自動排
        screen:  [w, h]     遊戲解析度，textbox.rect 與 sprites 座標都用這個座標系；引擎知道就填
        textbox: dict       對話框，可含 image（資源名）、rect（[x, y, w, h]，遊戲解析度像素）
    其餘鍵（偏移、行號等）由各引擎自訂。"""

    def __post_init__(self):
        if self.status not in STATUSES:
            raise ValueError(f"{self.id}: 不認識的狀態 {self.status!r}")

    def set_target(self, target: str, user: str, status: str | None = None) -> bool:
        """GUI 改譯文時用：同時記下 translator 與 updated。內容沒變回傳 False。"""
        if status is None and target == self.target:
            return False  # 譯文沒變就不動狀態（例如保留 reviewed）
        status = status or ("translated" if target else "untranslated")
        if (target, status) == (self.target, self.status):
            return False
        if status not in STATUSES:
            raise ValueError(f"{self.id}: 不認識的狀態 {status!r}")
        self.target, self.status = target, status
        self.translator, self.updated = user, now()
        return True

    def add_comment(self, user: str, text: str) -> None:
        self.comments.append({"author": user, "time": now(), "text": text})


def source_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _canon(v: Any) -> Any:
    """巢狀 dict 依鍵排序，讓同內容輸出同位元組。"""
    if isinstance(v, dict):
        return {k: _canon(v[k]) for k in sorted(v)}
    if isinstance(v, list):
        return [_canon(x) for x in v]
    return v


def entry_line(e: Entry) -> str:
    return json.dumps({k: _canon(getattr(e, k)) for k in _KEYS}, ensure_ascii=False)


def read_lines(text: str, where: str) -> list[Entry]:
    out = []
    for n, line in enumerate(text.split("\n"), 1):  # 不用 splitlines：它會在譯文裡的 U+2028 等字元斷行
        if line.strip():
            try:
                out.append(Entry(**json.loads(line)))
            except (ValueError, TypeError) as err:
                raise ValueError(f"{where}:{n}: {err}") from err
    return out


_KEYS = [f.name for f in fields(Entry)]


def _scene_file(scene: str) -> str:
    # 場景名可能含 / 或日文；檔名保持可讀，只替換路徑分隔與 Windows 禁用字元
    safe = "".join("_" if c in '/\\:*?"<>|' else c for c in scene) or "_"
    return safe + ".jsonl"


@dataclass
class Project:
    root: Path
    engine: str
    game_dir: str = ""
    options: dict[str, Any] = field(default_factory=dict)
    """傳給引擎的 options，另含共用鍵：target_lang（"zh-Hant" 或 "zh-Hans"，譯文語言）。"""
    entries: list[Entry] = field(default_factory=list)
    members: list[str] = field(default_factory=list)  # 漢化組成員名稱；目前使用者見 galtl.settings
    glossary: dict[str, list[dict[str, str]]] = field(default_factory=dict)  # 見 glossary.json；機翻與檢查用

    def save(self) -> None:
        if not self.entries and any((self.root / "text").glob("*.jsonl")):
            raise ValueError("沒有任何條目，拒絕覆蓋既有專案（多半是抽取失敗）")
        self._backup()
        text_dir = self.root / "text"
        text_dir.mkdir(parents=True, exist_ok=True)
        meta = {"format": FORMAT_VERSION, "engine": self.engine, "game_dir": self.game_dir,
                "members": self.members, "options": self.options}
        _write(self.root / "project.json", json.dumps(_canon(meta), ensure_ascii=False, indent=2) + "\n")
        if any(self.glossary.values()) or (self.root / "glossary.json").exists():
            _write(self.root / "glossary.json", json.dumps(_glossary(self.glossary), ensure_ascii=False, indent=1) + "\n")

        seen: set[str] = set()
        by_file: dict[str, list[str]] = {}
        for e in self.entries:
            if e.id in seen:
                raise ValueError(f"重複的條目 ID：{e.id}")
            seen.add(e.id)
            # 依 casefold 分組：Windows 不分大小寫，只差大小寫的場景必須寫進同一檔（每行自帶 scene）
            name = _scene_file(e.scene)
            by_file.setdefault(name.casefold(), (name, []))[1].append(entry_line(e))
        for name, lines in by_file.values():
            _write(text_dir / name, "\n".join(lines) + "\n")
        for old in text_dir.glob("*.jsonl"):
            if old.name.casefold() not in by_file:
                old.unlink()

    def _backup(self) -> None:
        if not (self.root / "project.json").exists():
            return
        bak = self.root / ".backup"
        bak.mkdir(exist_ok=True)
        dirs = [p for p in bak.iterdir() if p.is_dir()]
        if dirs and time.time() - max(p.stat().st_mtime for p in dirs) < BACKUP_INTERVAL:
            return
        (bak / ".gitignore").write_text("*\n", encoding="utf-8")
        t = time.time_ns()
        while True:  # 名稱依時間可排序；同一時刻重複儲存就往後推 1ns
            dest = bak / f"{time.strftime('%Y%m%d-%H%M%S', time.gmtime(t // 10**9))}.{t % 10**9:09d}"
            if not dest.exists():
                break
            t += 1
        dest.mkdir()
        shutil.copy2(self.root / "project.json", dest)
        if (self.root / "text").is_dir():
            shutil.copytree(self.root / "text", dest / "text")
        for old in sorted(p for p in bak.iterdir() if p.is_dir())[:-BACKUPS]:
            shutil.rmtree(old)

    def export_csv(self, path: Path) -> None:
        """匯出譯文表（UTF-8 BOM，Excel 可直接開）。"""
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, CSV_COLUMNS, extrasaction="ignore")
            w.writeheader()
            w.writerows(asdict(e) for e in self.entries)

    def import_csv(self, path: Path) -> list[str]:
        """依 id 匯入 target / note / status，只改記憶體，呼叫端再 save()。回傳專案裡找不到的 id。

        status 欄沒有、空白或不合法時保留原狀態（譯文有改則 reviewed 降為 translated）；有譯文卻是 untranslated 升為 translated，
        沒譯文則為 untranslated。note 欄存在就照填（空白會清掉備註）。原文欄位不匯入。
        """
        by_id = {e.id: e for e in self.entries}
        unknown = []
        with open(path, encoding="utf-8-sig", newline="") as f:
            r = csv.DictReader(f)
            if not r.fieldnames or "id" not in r.fieldnames or "target" not in r.fieldnames:
                raise ValueError(f"{path}: CSV 至少要有 id 與 target 欄")
            for row in r:
                e = by_id.get(row["id"])
                if e is None:
                    unknown.append(row["id"])
                    continue
                changed = (row["target"] or "") != e.target
                if changed:
                    e.target, e.updated = row["target"] or "", now()
                if row.get("note") is not None:
                    e.note = row["note"]
                st = row.get("status")
                if st in STATUSES:
                    e.status = st
                elif changed and e.status == "reviewed":
                    e.status = "translated"  # 譯文被改過，校對標記不再成立
                if e.target and e.status == "untranslated":
                    e.status = "translated"
                elif not e.target and e.status != "untranslated":
                    e.status = "untranslated"
        return unknown

    @classmethod
    def load(cls, root: Path) -> Project:
        root = Path(root)
        meta = json.loads((root / "project.json").read_text(encoding="utf-8"))
        if meta.get("format") != FORMAT_VERSION:
            raise ValueError(f"不支援的專案格式版本：{meta.get('format')}")
        entries = []
        for path in sorted((root / "text").glob("*.jsonl")):
            entries += read_lines(path.read_text(encoding="utf-8"), path.name)
        g = root / "glossary.json"
        glossary = _glossary(json.loads(g.read_text(encoding="utf-8"))) if g.exists() else {}
        return cls(root, meta["engine"], meta.get("game_dir", ""), meta.get("options", {}), entries,
                   meta.get("members", []), glossary)

    def export_translations(self, path: Path, user: str = "") -> int:
        """匯出譯文包（建議副檔名 .galtr）：只含有譯文或留言的條目，回傳條數。

        每條：id、scene、source_hash（原文雜湊，對方用來確認是同一句）、target、translator、
        updated、status、comments。交給統整者用 galtl.collab.from_translations 讀入合併。
        """
        rows = [{"id": e.id, "scene": e.scene, "source_hash": source_hash(e.source), "target": e.target,
                 "translator": e.translator, "updated": e.updated, "status": e.status,
                 "comments": _canon(e.comments)}
                for e in self.entries if e.target or e.comments]
        pack = {"format": FORMAT_VERSION, "kind": "galtl-translations", "engine": self.engine,
                "exporter": user, "exported": now(), "entries": rows, "glossary": _glossary(self.glossary)}
        _write(Path(path), json.dumps(pack, ensure_ascii=False, indent=1) + "\n")
        return len(rows)


def _glossary(g: dict) -> dict[str, list[dict[str, str]]]:
    """正規化術語表：只留 terms / names、每項 src 非空，欄位補齊為字串。外來檔案（譯文包）也走這裡。"""
    out = {}
    for k in ("terms", "names"):
        out[k] = [{"src": str(t.get("src", "")), "dst": str(t.get("dst", "")), "note": str(t.get("note", ""))}
                  for t in (g or {}).get(k, []) if isinstance(t, dict) and t.get("src")]
    return out


def _write(path: Path, text: str) -> None:
    # 先寫暫存檔再替換，避免中途當掉毀掉譯文
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(path)


_KEPT = ("target", "note", "translator", "updated", "assignee", "comments")


def merge(old: list[Entry], new: list[Entry]) -> list[Entry]:
    """重新抽取後合併：以 new 的順序與原文為準，依 id 帶回舊譯文。

    原文沒變 → 保留譯文、狀態、備註與協作欄位；原文變了 → 同樣保留但有譯文者標 stale；舊條目消失 → 丟棄。
    新條目的 meta.legacy_id 若對得到舊 id 也算同一條（引擎換 id 格式後的一次性轉換）。
    """
    prev = {e.id: e for e in old}
    out = []
    for e in new:
        p = prev.get(e.id) or prev.get(e.meta.get("legacy_id"))  # 引擎改過 id 格式時，舊 id 放在 meta.legacy_id
        if p:
            status = p.status if p.source == e.source or not p.target else "stale"
            e = Entry(**{**asdict(e), **{k: getattr(p, k) for k in _KEPT}, "status": status})
        out.append(e)
    return out
