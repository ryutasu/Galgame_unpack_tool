"""統一翻譯專案格式。

磁碟結構（全部 UTF-8 文字檔，適合 Git 管理）：

    <專案>/
      project.json          # 專案資訊：遊戲目錄、引擎名、引擎 options、格式版本
      text/<scene>.jsonl    # 每個場景一檔，每行一條 Entry，順序 = 遊戲內順序

每行固定鍵序、不轉義非 ASCII，一句改動在 diff 裡就是一行。
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

FORMAT_VERSION = 1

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
    meta: dict[str, Any] = field(default_factory=dict)  # 引擎私有資料（偏移、語音檔等），原樣保存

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
    entries: list[Entry] = field(default_factory=list)

    def save(self) -> None:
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
    """
    prev = {e.id: e for e in old}
    out = []
    for e in new:
        p = prev.get(e.id)
        if p and p.target:
            status = p.status if p.source == e.source else "stale"
            e = Entry(**{**asdict(e), "target": p.target, "note": p.note, "status": status})
        out.append(e)
    return out
