"""統一翻譯專案格式。

磁碟結構（全部 UTF-8 文字檔，適合 Git 管理）：

    <專案>/
      project.json          # 專案資訊：遊戲目錄、引擎名、引擎 options、格式版本
      text/<scene>.jsonl    # 每個場景一檔，每行一條 Entry，順序 = 遊戲內順序
      .backup/<UTC 時間>/    # save 前的上一版，間隔至少 BACKUP_INTERVAL 秒，保留最近 BACKUPS 份（不進 Git）

每行固定鍵序、不轉義非 ASCII，一句改動在 diff 裡就是一行。
"""
from __future__ import annotations

import csv
import json
import shutil
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

FORMAT_VERSION = 1
BACKUPS = 5
BACKUP_INTERVAL = 600  # 秒；距上一份備份不到這麼久就不再備份，避免 GUI 頻繁自動儲存洗掉舊版
CSV_COLUMNS = ["id", "scene", "speaker", "source", "target", "status", "note"]

# 條目狀態：untranslated → translated → reviewed；stale = 原文在重新抽取後變了，需要重看
STATUSES = ("untranslated", "translated", "reviewed", "stale")


@dataclass
class Entry:
    id: str                 # 穩定 ID，引擎決定，專案內唯一
    source: str             # 原文
    target: str = ""        # 譯文
    speaker: str = ""       # 說話人（原文），旁白為空
    scene: str = ""         # 場景/腳本名，同時決定存在哪個 text/<scene>.jsonl
    status: str = "untranslated"
    note: str = ""          # 譯者備註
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

    def save(self) -> None:
        self._backup()
        text_dir = self.root / "text"
        text_dir.mkdir(parents=True, exist_ok=True)
        meta = {"format": FORMAT_VERSION, "engine": self.engine,
                "game_dir": self.game_dir, "options": self.options}
        _write(self.root / "project.json", json.dumps(meta, ensure_ascii=False, indent=2) + "\n")

        seen: set[str] = set()
        by_file: dict[str, list[str]] = {}
        for e in self.entries:
            if e.id in seen:
                raise ValueError(f"重複的條目 ID：{e.id}")
            seen.add(e.id)
            row = {k: getattr(e, k) for k in _KEYS}
            by_file.setdefault(_scene_file(e.scene), []).append(json.dumps(row, ensure_ascii=False))
        for name, lines in by_file.items():
            _write(text_dir / name, "\n".join(lines) + "\n")
        for old in text_dir.glob("*.jsonl"):
            if old.name not in by_file:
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

        status 欄空白或不合法時：有譯文 → translated，沒有 → untranslated；
        有譯文卻標 untranslated 也升為 translated。原文欄位不匯入。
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
                e.target = row["target"] or ""
                e.note = row.get("note") or e.note
                st = row.get("status")
                if st not in STATUSES or (st == "untranslated" and e.target):
                    st = "translated" if e.target else "untranslated"
                e.status = st
        return unknown

    @classmethod
    def load(cls, root: Path) -> Project:
        root = Path(root)
        meta = json.loads((root / "project.json").read_text(encoding="utf-8"))
        if meta.get("format") != FORMAT_VERSION:
            raise ValueError(f"不支援的專案格式版本：{meta.get('format')}")
        entries = []
        for path in sorted((root / "text").glob("*.jsonl")):
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if line.strip():
                    try:
                        entries.append(Entry(**json.loads(line)))
                    except (ValueError, TypeError) as err:
                        raise ValueError(f"{path.name}:{n}: {err}") from err
        return cls(root, meta["engine"], meta.get("game_dir", ""), meta.get("options", {}), entries)


def _write(path: Path, text: str) -> None:
    # 先寫暫存檔再替換，避免中途當掉毀掉譯文
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(path)


def merge(old: list[Entry], new: list[Entry]) -> list[Entry]:
    """重新抽取後合併：以 new 的順序與原文為準，依 id 帶回舊譯文。

    原文沒變 → 保留譯文、狀態、備註；原文變了 → 保留譯文但標 stale；舊條目消失 → 丟棄。
    新條目的 meta.legacy_id 若對得到舊 id 也算同一條（引擎換 id 格式後的一次性轉換）。
    """
    prev = {e.id: e for e in old}
    out = []
    for e in new:
        p = prev.get(e.id) or prev.get(e.meta.get("legacy_id"))  # 引擎改過 id 格式時，舊 id 放在 meta.legacy_id
        if p and p.target:
            status = p.status if p.source == e.source else "stale"
            e = Entry(**{**asdict(e), "target": p.target, "note": p.note, "status": status})
        out.append(e)
    return out
