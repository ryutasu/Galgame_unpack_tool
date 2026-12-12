"""多人協作：把多份譯文合併進主專案。

情境：每位組員各自解包同一款遊戲、建立完整專案、翻其中一部分，再交給統整者合併。
沒有共同祖先，所以是 N 方、無 base 的合併，以 Entry.id 對應。

來源（Source）三種讀法：
    from_project(資料夾)              另一個完整專案
    from_translations(檔案)           Project.export_translations 產生的譯文包（.galtr）
    from_game(主專案, 漢化版遊戲資料夾)  用同一引擎 unpack + extract，同場景內依序號對齊
                                     （回寫後 id 可能變，例如含字串池偏移），並用借字表還原

merge_many(主專案, [來源...]) -> MergeSession：
    - 原文雜湊不同：列入 mismatched（原文不符），不自動採用。
    - 只有一份譯文，或多份譯文完全相同：直接寫進主專案。
    - 譯文不同：列為 Conflict，保留所有候選（含主專案自己的），主專案暫不變。
    - 留言一律取聯集。
決議：session.resolve("translator:小明" | "reviewed" | "newest") 批次決議；
      conflict.choice = 候選索引 或 conflict.custom = 手改文字 逐條決議；
      session.apply(主專案條目, 使用者) 把已決議的寫回並移出清單。
session.save(path) / MergeSession.load(path) 存檔續作（預設 session_path(主專案)）。
主專案的條目改動仍由呼叫端 Project.save() 存檔。
"""
from __future__ import annotations

import json
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .project import STATUSES, Entry, Project, _glossary, now, source_hash


@dataclass
class Rec:
    target: str
    translator: str = ""
    updated: str = ""
    status: str = "translated"
    comments: list[dict] = field(default_factory=list)
    source_hash: str | None = None   # None = 無法核對原文（例如從漢化版遊戲抽出）


@dataclass
class Source:
    name: str                         # 顯示用：組員名或檔名
    records: dict[str, Rec]           # 主專案 id -> 譯文
    unaligned: list[str] = field(default_factory=list)  # from_game：條目數對不上而略過的場景
    glossary: dict = field(default_factory=dict)        # 譯文包帶來的術語表；合併時只補主專案沒有的詞


@dataclass
class Candidate:
    origin: str
    target: str
    translator: str = ""
    updated: str = ""
    status: str = "translated"


@dataclass
class Conflict:
    id: str
    candidates: list[Candidate]
    choice: int | None = None         # 選第幾個候選
    custom: str | None = None         # 或手動改寫（優先於 choice）

    @property
    def resolved(self) -> bool:
        return self.custom is not None or self.choice is not None


@dataclass
class Mismatch:
    id: str
    origin: str
    target: str                       # 對方譯文，供人參考


@dataclass
class MergeSession:
    conflicts: list[Conflict] = field(default_factory=list)
    mismatched: list[Mismatch] = field(default_factory=list)
    unknown: dict[str, list[str]] = field(default_factory=dict)    # 來源 -> 主專案沒有的 id
    unaligned: dict[str, list[str]] = field(default_factory=dict)  # 來源 -> 對不齊的場景
    adopted: int = 0                  # 直接採用的譯文條數

    def resolve(self, strategy: str) -> int:
        """批次決議尚未決議的衝突，回傳這次決議的條數；選不出唯一答案的維持未決。"""
        if not (strategy.startswith("translator:") or strategy in ("reviewed", "newest")):
            raise ValueError(f"不認識的決議策略：{strategy}")
        n = 0
        for c in self.conflicts:
            if c.resolved:
                continue
            if strategy.startswith("translator:"):
                pick = [i for i, k in enumerate(c.candidates) if k.translator == strategy[11:]]
            elif strategy == "reviewed":
                pick = [i for i, k in enumerate(c.candidates) if k.status == "reviewed"]
            else:  # newest
                top = max(k.updated for k in c.candidates)
                pick = [i for i, k in enumerate(c.candidates) if top and k.updated == top]
            if len({c.candidates[i].target for i in pick}) == 1:
                c.choice = pick[0]
                n += 1
        return n

    def apply(self, entries: list[Entry], user: str) -> int:
        """把已決議的衝突寫回條目並移出清單，回傳寫回條數。"""
        by_id = {e.id: e for e in entries}
        left, n = [], 0
        for c in self.conflicts:
            e = by_id.get(c.id)
            if not c.resolved or e is None:
                left.append(c)
                continue
            if c.custom is not None:
                e.set_target(c.custom, user, "translated" if c.custom else "untranslated")
            else:
                k = c.candidates[c.choice]
                e.target, e.translator, e.updated, e.status = k.target, k.translator, k.updated, k.status
            n += 1
        self.conflicts = left
        return n

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        (path.parent / ".gitignore").write_text("*\n", encoding="utf-8")
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)

    @classmethod
    def load(cls, path: Path) -> MergeSession:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        d["conflicts"] = [Conflict(c["id"], [Candidate(**k) for k in c["candidates"]], c["choice"], c["custom"])
                          for c in d["conflicts"]]
        d["mismatched"] = [Mismatch(**m) for m in d["mismatched"]]
        return cls(**d)


def session_path(project: Project) -> Path:
    return project.root / ".merge" / "session.json"


# ---- 來源 ----

def _rec(e: Entry, check: bool = True) -> Rec:
    return Rec(e.target, e.translator, e.updated, e.status, e.comments, source_hash(e.source) if check else None)


def from_project(path: Path, name: str | None = None) -> Source:
    p = Project.load(path)
    return Source(name or Path(path).name, {e.id: _rec(e) for e in p.entries if e.target or e.comments})


def from_translations(path: Path, name: str | None = None) -> Source:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    if d.get("kind") != "galtl-translations":
        raise ValueError(f"{path}: 不是譯文包")
    recs = {r["id"]: Rec(r["target"], r.get("translator", ""), r.get("updated", ""),
                         r["status"] if r.get("status") in STATUSES else "translated",
                         r.get("comments", []), r["source_hash"])
            for r in d["entries"]}
    return Source(name or d.get("exporter") or Path(path).stem, recs, glossary=_glossary(d.get("glossary")))


def from_game(main: Project, game_dir: Path, name: str, charmap: dict[str, str] | None = None) -> Source:
    """從已打包的漢化版遊戲抽出譯文：用主專案的引擎解包抽取，同場景內依順序對齊。

    charmap 是「原字 -> 借字」表，預設讀遊戲資料夾的 galtl_charmap.json，沒有再用主專案 options["charmap"]（dict 時）；
    抽出的文字會反向還原。
    場景條目數不同就整個場景略過（列入 unaligned），避免錯位。
    """
    from . import engine

    eng = engine.get(main.engine)({**main.options, "allow_patched": True})  # 本來就是讀漢化版，別擋
    with tempfile.TemporaryDirectory() as work:
        eng.unpack(Path(game_dir), Path(work))
        theirs = eng.extract(Path(work))
    if charmap is None:  # 打包時引擎把實際套用的借字表放在遊戲根目錄的 galtl_charmap.json
        f = Path(game_dir) / "galtl_charmap.json"
        opt = main.options.get("charmap")
        charmap = (json.loads(f.read_text(encoding="utf-8")) if f.is_file()
                   else opt if isinstance(opt, dict) else {})
    try:
        undo = str.maketrans({v: k for k, v in charmap.items()})
    except (ValueError, TypeError, AttributeError) as err:
        raise ValueError(f"借字表格式錯誤（應為「原字: 借字」的單字元對應）：{err}") from err
    mine_by_scene, theirs_by_scene = _group(main.entries), _group(theirs)
    recs, unaligned = {}, []
    for scene, mine in mine_by_scene.items():
        other = theirs_by_scene.get(scene, [])
        if len(other) != len(mine):
            unaligned.append(scene)
            continue
        for m, t in zip(mine, other):
            text = t.source.translate(undo)
            if text != m.source:  # 和原文一樣 = 這句沒翻
                recs[m.id] = Rec(text, name)
    return Source(name, recs, unaligned)


def _group(entries: list[Entry]) -> dict[str, list[Entry]]:
    out: dict[str, list[Entry]] = {}
    for e in entries:
        out.setdefault(e.scene, []).append(e)
    return out


# ---- 合併 ----

def merge_many(main: Project, sources: list[Source]) -> MergeSession:
    """把多個來源合併進 main.entries（只改記憶體），回傳待決議的 MergeSession。"""
    s = MergeSession()
    by_id = {e.id: e for e in main.entries}
    cands: dict[str, list[Candidate]] = {}
    for src in sources:
        s.unknown[src.name] = [i for i in src.records if i not in by_id]
        if src.unaligned:
            s.unaligned[src.name] = src.unaligned
        for k, items in _glossary(src.glossary).items():
            have = {t["src"] for t in main.glossary.setdefault(k, [])}
            main.glossary[k] += [t for t in items if t["src"] not in have]
        for i, r in src.records.items():
            e = by_id.get(i)
            if e is None:
                continue
            if r.source_hash is not None and r.source_hash != source_hash(e.source):
                s.mismatched.append(Mismatch(i, src.name, r.target))
                continue
            seen = {(c["author"], c["time"], c["text"]) for c in e.comments}
            e.comments += [c for c in r.comments if (c["author"], c["time"], c["text"]) not in seen]
            e.comments.sort(key=lambda c: c["time"])
            if r.target:
                cands.setdefault(i, []).append(Candidate(src.name, r.target, r.translator, r.updated, r.status))
    for i, others in cands.items():
        e = by_id[i]
        own = [Candidate("本專案", e.target, e.translator, e.updated, e.status)] if e.target else []
        # 人工譯文一律勝過機翻：有任何人工候選就不看機翻，不列衝突
        pool = [c for c in own + others if c.status != "machine"] or own + others
        if len({c.target for c in pool}) > 1:
            s.conflicts.append(Conflict(i, pool))
        elif not (own and own[0] in pool):
            # 一致：同譯文中取已校對者，否則取最新
            k = max(pool, key=lambda c: (c.status == "reviewed", c.updated))
            e.target, e.translator, e.updated = k.target, k.translator, k.updated
            e.status = k.status if k.status != "untranslated" else "translated"
            s.adopted += 1
    return s
