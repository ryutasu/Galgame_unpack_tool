"""主視窗：工具列、左場景清單、中原文/譯文對照表、右遊戲畫面預覽。

GUI 只透過 galtl.engine 的 Engine 介面與引擎溝通，不含任何引擎專屬邏輯。
專案資料夾除了 galtl.project 格式（project.json、text/、.backup/）外，GUI 另用：
    work/          引擎的 work_dir（unpack 產物，inject 寫回處）
    out/           引擎的 out_dir（repack 成品，每次打包清空重建）
    lang/<語言>/   另一種中文的成品（out/）與字型（font/），輸出完整遊戲時由譯文自動轉換、每次重建
    preview.json   畫面預覽設定
使用者層級的設定（介面縮放、表格字級）存在 QSettings("galtl", "gui")。
"""
from __future__ import annotations

import fnmatch
import json
import shutil
import time
from collections import Counter
import multiprocessing
import os
import pickle
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import (
    QAbstractTableModel, QEvent, QModelIndex, QObject, QPoint, QRect, QSettings, QSize, Qt, QThread, QTimer, QUrl,
    Signal,
)
from PySide6.QtGui import QAction, QActionGroup, QColor, QDesktopServices, QFont, QFontDatabase, QFontMetrics, QImage, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QHeaderView, QInputDialog,
    QApplication, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit,
    QProgressDialog, QPushButton,
    QSplitter, QStackedWidget, QStyle, QStyledItemDelegate, QTableView, QTableWidget, QTableWidgetItem,
    QToolBar, QVBoxLayout, QWidget, QSizePolicy,
)

from galtl import diagnose, engine, settings

try:
    from galtl.tools import mt as mt_backend
except ImportError:  # 自動翻譯後端還沒裝或還沒合併：選單照樣有，按了說明
    mt_backend = None
from galtl.project import Entry, Project, merge
from galtl.tools import compat as compat_tool
from galtl.tools import zhconv

from . import i18n
from . import mt as mtui
from . import theme
from .diagnose import show_report
from .preview import PreviewPanel

STATUS_TEXT = {"untranslated": "未翻譯", "translated": "已翻譯", "reviewed": "已校對", "stale": "原文已變", "machine": "機翻待校"}
UI_SCALES = (1.0, 1.25, 1.5, 1.75, 2.0)
# 預設版面，依螢幕可用寬度（邏輯像素，已扣掉 Windows 系統縮放）自動選：
# (名稱, 可用寬下限, 視窗寬高, 場景欄寬, 中間:預覽, 編輯區高, 字級 pt, 介面縮放)。尺寸都是套用該介面縮放後的邏輯像素。
LAYOUTS = (
    ("1366×768（或 1920×1080 縮放 150%）", 0, (1340, 720), 170, (62, 38), 270, 11, 1.0),
    ("1600×900（或 1920×1080 縮放 125%）", 1500, (1560, 860), 190, (60, 40), 300, 12, 1.0),
    ("1920×1080（或 4K 縮放 200%）", 1800, (1860, 1000), 210, (58, 42), 330, 12, 1.0),
    ("2560×1440（或 4K 縮放 150%）", 2400, (2480, 1360), 250, (56, 44), 420, 14, 1.0),
    ("3840×2160 縮放 100%", 3400, (2480, 1360), 250, (56, 44), 420, 14, 1.5),
)
LAYOUT_KEYS = ("layout/geometry", "layout/split", "layout/mid", "layout/header", "layout/preset", "text_pt")


def pick_layout(width: int) -> tuple:
    return [p for p in LAYOUTS if width >= p[1]][-1]
AUTOSAVE_MS = 3000
PREFETCH = 5  # 預覽圖預載往後幾句
PIXMAP_CACHE = 120  # 記憶體裡最多留幾張解碼好的預覽圖（800×600 約 2 MB 一張）


# ---- 與引擎往返（不碰 Qt，方便測試）；step(階段, 比例或 None) 同 Engine 的 progress ----

def _quiet(_stage: str, _fraction=None) -> None:
    pass


def create_project(game_dir: Path, root: Path, cls: type[engine.Engine], options=None, step=_quiet,
                   unpacked: Path | None = None) -> Project:
    """unpack + extract；資料夾已有專案時保留舊譯文（merge）。options=None 沿用舊專案的選項。

    unpacked：已經解包好的 work 資料夾（自動試跑的結果），搬過來就不再解包。"""
    game_dir, root = Path(game_dir), Path(root)
    problem = project_root_problem(root, game_dir)
    if problem:
        raise ValueError(problem)
    old = Project.load(root) if (root / "project.json").exists() else None
    if options is None:
        options = old.options if old and old.engine == cls.name else {}
    work = root / "work"
    shutil.rmtree(work, ignore_errors=True)  # work/ 是本工具自己的中間產物，重來比殘留安全
    eng = cls(options, progress=step)
    if unpacked:
        root.mkdir(parents=True, exist_ok=True)
        shutil.move(str(unpacked), str(work))
    else:
        work.mkdir(parents=True)
        step("解包中…", None)
        eng.unpack(game_dir, work)
    step("抽取文本中…", None)
    entries = eng.extract(work)
    if old:
        entries = merge(old.entries, entries)
    step("儲存專案中…", None)
    p = Project(root, cls.name, str(game_dir), options, entries, old.members if old else [])
    p.save()
    return p


TRY_DIR = ".galtl_try"  # 自動試跑的暫存（放在專案資料夾裡，結果直接搬成 work/；結束就清掉）


def project_root_problem(root: Path, game: Path) -> str | None:
    """專案資料夾不能放在遊戲裡（打包會清 work/、out/，輸出完整遊戲會把譯文一起帶走），
    也不能是有其他檔案的資料夾（work/、out/ 會被清掉）。回傳錯誤訊息，沒問題回 None。"""
    root, game = Path(root).resolve(), Path(game).resolve()
    if root == game or game in root.parents:
        return f"專案資料夾不能是遊戲資料夾或在它裡面：\n{root}\n請另選一個空資料夾。"
    if root.is_dir() and not (root / "project.json").exists() and any(x.name != TRY_DIR for x in root.iterdir()):
        return f"這個資料夾裡已經有其他檔案，也不是本工具的專案：\n{root}\n請選一個空資料夾（工具會在裡面建立 work、out 等資料夾）。"
    return None


def build(p: Project, step=_quiet) -> tuple[Path, list[str]]:
    """inject + repack + verify，回傳 (成品資料夾, 校驗問題)。"""
    eng = engine.get(p.engine)(p.options, progress=step)
    work, out = p.root / "work", p.root / "out"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir()
    step("寫回譯文中…", None)
    eng.inject(work, p.entries)
    step("重新打包中…", None)
    eng.repack(work, out)
    step("往返校驗中…", None)
    problems = eng.verify(work)
    machine = sum(e.status == "machine" for e in p.entries)
    if machine:  # 只提醒、不擋打包
        problems.append(f"還有 {machine} 句是「機翻待校」，尚未人工校對")
    return out, problems


def make_borrow_font(cmap_path: Path, font_dir: Path, family: str, src, index: int = 0, bundled: bool = False):
    """依借字表產生借字字型到 font_dir，回傳 (字型檔, 缺字)。bundled = 底字型是內建 Noto（要附 OFL）。"""
    from fontTools.ttLib import TTFont
    from galtl.tools import fontgen
    charmap = json.loads(Path(cmap_path).read_text(encoding="utf-8"))
    safe = "".join(c for c in family if c not in '\\/:*?"<>|') or "font"
    cff = "CFF " in TTFont(str(src), fontNumber=index, lazy=True)  # CFF 外框存成 .otf，TrueType 存 .ttf
    dest = Path(font_dir) / (safe + (".otf" if cff else ".ttf"))
    dest.parent.mkdir(parents=True, exist_ok=True)
    missing = fontgen.build_font(src, charmap, dest, family, index)
    if bundled:  # OFL：再散佈時要附授權全文
        shutil.copyfile(fontgen.BASE_DIR / fontgen.BASE_LICENSE, dest.parent / "OFL.txt")
    return dest, missing


def build_lang(p: Project, lang: str, step=_quiet, idiom: bool = True) -> Path:
    """輸出另一種中文：譯文用 OpenCC 轉成 lang（專案裡的譯文不動），以該語言的 options 各自 inject、repack。

    成品在 <專案>/lang/<lang>/out，字型在 lang/<lang>/font；lang 與譯文語言相同時就是一般打包（out/）。回傳成品資料夾。
    用了借字表時依這個語言的借字表、用內建該語言字形重新產生同名借字字型；沒用借字表時沿用專案 font/ 的字型。
    """
    src = p.options.get(LANG_KEY, zhconv.HANT)
    if lang == src:
        return build(p, step)[0]
    root = p.root / "lang" / lang
    out, font = root / "out", root / "font"
    shutil.rmtree(root, ignore_errors=True)
    out.mkdir(parents=True)
    opts = {**p.options, LANG_KEY: lang}
    entries = [replace(e, target=zhconv.convert(e.target, src, lang, idiom)) for e in p.entries]
    eng = engine.get(p.engine)(opts, progress=step)
    step(f"轉成{LANGS.get(lang, lang)}並寫回譯文中…", None)
    eng.inject(p.root / "work", entries)  # inject 每次從原檔重算，之後一般打包會再寫回專案語言
    step(f"重新打包{LANGS.get(lang, lang)}中…", None)
    eng.repack(p.root / "work", out)
    family = opts.get(FONT_KEY, "")
    from galtl.tools import fontgen
    base = fontgen.bundled_font(lang)
    if (out / CHARMAP_FILE).is_file() and family and base:
        step("產生借字字型中…", None)
        make_borrow_font(out / CHARMAP_FILE, font, family, base[0], base[1], bundled=True)
    elif (p.root / "font").is_dir():
        # shortcut: 自備字型直接沿用（可能缺另一種中文的字形），有人回報再改成另選字型
        shutil.copytree(p.root / "font", font)
    return out


# ---- Entry.meta 立繪：字串，或 {"name", "x", "y"}（遊戲解析度像素，圖的左上角） ----

def sprite_name(s) -> str:
    return s if isinstance(s, str) else (s.get("name") or "")


def sprite_pos(s) -> QPoint | None:
    if isinstance(s, dict) and isinstance(s.get("x"), (int, float)) and isinstance(s.get("y"), (int, float)):
        return QPoint(int(s["x"]), int(s["y"]))
    return None


def preset_matches(label: str, data: dict, game: Path) -> bool:
    """遊戲資料夾路徑裡出現設定檔的作品名或代號，就預先選它（使用者仍可改）。"""
    path = str(game.resolve()).casefold()
    keys = [label.split("（")[0], *data.get("games", [])]
    return any(k and k.casefold() in path for k in keys)


# ---- 成品與輸出（原遊戲資料夾一律不動） ----


FONT_DIR = "漢化字型"
COMPAT_MULTI = "免轉區・繁簡雙語（不需 Locale Emulator；一次輸出 _CHT 與 _CHS 兩個啟動檔）"
COMPAT_SINGLE = "免轉區・單一語言（不需 Locale Emulator；雙擊原版執行檔就是這個語言）"
COMPAT_OFF = "一般（和以前一樣，要用 Locale Emulator 執行）"
COMPAT_HELP = "輸出方式：\n免轉區版會在遊戲資料夾放入相容元件與字型，原版檔案不覆蓋、可直接在中文 Windows 執行。"


def _files(root: Path, skip=()) -> list[Path]:
    return sorted(p.relative_to(root) for p in root.rglob("*")
                  if p.is_file() and p.relative_to(root).parts[0] not in skip)


def excluded(rel: str, patterns) -> bool:
    return any(fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(rel.split("/")[0], pat) for pat in patterns)


def game_outputs(out: Path, extras=()) -> list[Path]:
    """成品資料夾裡要放進遊戲的檔案（去掉引擎標示的 out_extras，如借字表）。"""
    return [r for r in (_files(out) if out.is_dir() else []) if not excluded(r.as_posix(), extras)]


# ---- 輸出完整遊戲資料夾（原遊戲不動；成品覆蓋同名檔） ----

CHARMAP_FILE = "galtl_charmap.json"  # 引擎打包時寫進 out/ 的借字表（原字 -> 借字），有它才需要借字字型
EXCLUDE_KEY = "export_exclude"  # project.options：輸出完整遊戲時略過的路徑樣式，如 ["savedata/*", "*.sav"]


class Cancelled(Exception):
    pass


def export_game(game: Path, out, dest: Path, exclude=(), step=_quiet, extras=(), compat=None) -> int:
    """把遊戲資料夾完整複製到 dest，再以成品覆蓋同名檔，得到可直接執行的漢化版。

    out 是成品資料夾，或 {語言: 成品資料夾}（免轉區時必須；繁簡雙語就給兩個）。成品旁邊的 font/ 是該語言的字型。
    一般版：font/ 複製到 dest/漢化字型/。
    compat = {"engine": 引擎類別, "mode": "multi"|"single", "fonts": {語言: 遊戲用字型名}}：免轉區版，
    原版檔案不覆蓋，成品放 dest/lang/<語言>/，並放入相容元件、ini、啟動檔與字型（見 galtl.tools.compat）。

    dest 裡既有的檔案只會被同名檔覆蓋，其他一律不動。回傳複製的位元組數。
    step 由 Task 提供；使用者按取消時它會丟 Cancelled。
    """
    outs = {k: Path(v).resolve() for k, v in (out.items() if isinstance(out, dict) else [("", out)])}
    game, dest = Path(game).resolve(), Path(dest).resolve()
    if not game.is_dir():
        raise ValueError(f"找不到遊戲資料夾：{game}")
    if compat and "" in outs or not compat and len(outs) != 1:
        raise ValueError("免轉區要指定每個成品的語言；一般版只能有一個成品。")
    if dest == game or game in dest.parents:
        raise ValueError("輸出位置不能是遊戲資料夾或它裡面的資料夾。")
    for o in outs.values():  # 專案資料夾（有 project.json 的上層，否則 out/ 的上一層）打包時會清掉成品
        proj = next((d for d in o.parents if (d / "project.json").is_file()), o.parent)
        if dest == proj or proj in dest.parents:
            raise ValueError("輸出位置不能在專案資料夾裡，請另選一個資料夾。")
    jobs = {r.as_posix(): game / r for r in _files(game) if not excluded(r.as_posix(), exclude)}
    for lang, o in outs.items():
        prefix = f"lang/{lang}/" if compat else ""
        jobs.update({prefix + r.as_posix(): o / r for r in game_outputs(o, extras)})  # 成品優先
    fonts = {lang: o.parent / "font" for lang, o in outs.items()}  # 借字字型、授權與安裝說明
    if compat:  # 免轉區：字型由元件私有載入，玩家不必安裝
        jobs.update(compat_tool.files(game, compat["engine"], list(outs), compat["mode"], fonts, compat.get("font_files")))
    elif (font := next(iter(fonts.values()))).is_dir():  # 一般版：玩家要先安裝，交付時跟著遊戲走
        jobs.update({f"{FONT_DIR}/{r.as_posix()}": font / r for r in _files(font)})
    total = sum(src.stat().st_size for src in jobs.values()) or 1
    done = 0
    for rel, src in sorted(jobs.items()):
        dst = dest / rel
        part = dst.with_name(dst.name + ".part")  # 寫完才換上：取消或出錯不會留下只寫一半的遊戲檔
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(src, "rb") as fi, open(part, "wb") as fo:
                while chunk := fi.read(4 << 20):
                    fo.write(chunk)
                    done += len(chunk)
                    step(f"複製中：{rel}", done / total)
        except BaseException:
            part.unlink(missing_ok=True)  # 只刪自己剛建立的暫存檔
            raise
        shutil.copystat(src, part)
        part.replace(dst)
        step(f"複製中：{rel}", done / total)
    if compat:
        compat_tool.write_ini(dest, game, compat["engine"], list(outs), compat["mode"], compat.get("fonts"))
        if compat["mode"] == "multi":  # 圖示改不成只提醒，不讓輸出失敗
            compat["icon_failed"] = compat_tool.copy_icons(dest, game, list(outs))
    return done


# ---- 表格 ----

COL_VOICE, COL_SPEAKER, COL_SOURCE, COL_TARGET, COL_STATUS = range(5)


class EntryModel(QAbstractTableModel):
    HEADERS = ["", "說話人", "原文", "譯文", "狀態"]
    edited = Signal()

    def __init__(self):
        super().__init__()
        self.all: list[Entry] = []
        self.rows: list[Entry] = []
        self.play_icon = theme.icon("play", theme.SAKURA)

    def set_entries(self, entries):
        self.all = entries
        self.filter()

    def filter(self, scene=None, text="", status=None, translator=None):
        self.beginResetModel()
        self.rows = [e for e in self.all
                     if (scene is None or e.scene == scene)
                     and (status is None or e.status == status
                          or status == mtui.ISSUES_FILTER and bool(e.meta.get(mtui.ISSUES)))
                     and (translator is None or e.translator == translator)
                     and (not text or text in e.source or text in e.target or text in e.speaker)]
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole:
            return self.HEADERS[section] if orientation == Qt.Horizontal else str(section + 1)

    def data(self, index, role=Qt.DisplayRole):
        e = self.rows[index.row()]
        col = index.column()
        if role in (Qt.DisplayRole, Qt.EditRole):
            return ["", e.speaker, e.source, e.target, status_text(e)][col]
        if role == Qt.DecorationRole and col == COL_VOICE and e.meta.get("voice"):
            return self.play_icon
        if role == Qt.ToolTipRole:
            if col == COL_VOICE and e.meta.get("voice"):
                return "播放語音"
            return entry_details(e) if col == COL_STATUS else f"{e.id}\n{e.note}".strip()
        if role == Qt.ForegroundRole and col == COL_STATUS:
            return QColor(theme.STATUS_COLOR[e.status])
        if role == Qt.ForegroundRole and col == COL_SPEAKER:
            return QColor(theme.SAKURA)

    # 表格本身唯讀：譯文在下方的譯文編輯框輸入（新手一眼看得到，也能選取複製原文）
    def setData(self, index, value, role=Qt.EditRole):
        if role != Qt.EditRole or index.column() != COL_TARGET:
            return False
        return self.set_target(self.rows[index.row()], value)

    def set_target(self, e: Entry, target: str, status: str | None = None) -> bool:
        if not e.set_target(target, settings.user_name(), status):  # 同時記下譯者與時間
            return False
        self.changed(e)
        return True

    def changed(self, e: Entry):
        """e 在模型外被改了（例如自動翻譯寫入）：重畫那一列並觸發自動儲存。"""
        r = next((i for i, x in enumerate(self.rows) if x is e), -1)  # 不用 index()：dataclass 會比內容
        if r >= 0:
            self.dataChanged.emit(self.index(r, 0), self.index(r, COL_STATUS))
        self.edited.emit()

    def set_status(self, rows, status):
        for r in rows:
            self.rows[r].status = status
        if rows:
            self.dataChanged.emit(self.index(min(rows), COL_STATUS), self.index(max(rows), COL_STATUS))
            self.edited.emit()


NAME_MAX = 12  # 狀態欄裡譯者名最多幾個字，再長以 … 截斷（提示顯示全名）


def status_text(e: Entry) -> str:
    """狀態欄：狀態、譯者、留言數。"""
    s = STATUS_TEXT[e.status]
    if e.meta.get(mtui.ISSUES):
        s = "⚠ " + s
    if e.translator and e.status != mtui.MACHINE:  # 機翻只顯示「機翻待校」，模型名在提示裡
        name = e.translator
        s += "\n" + (name if len(name) <= NAME_MAX else name[:NAME_MAX - 1] + "…")
    if e.comments:
        s += f"\n留言 {len(e.comments)}"
    return s


def entry_details(e: Entry) -> str:
    lines = [e.id]
    if e.translator or e.updated:
        lines.append(f"譯者：{e.translator or '（未署名）'}　{e.updated.replace('T', ' ').rstrip('Z')}")
    lines += [f"{c['author'] or '（未署名）'}：{c['text']}" for c in e.comments]
    lines += [f"⚠ {why}" for why in e.meta.get(mtui.ISSUES, [])]
    return "\n".join(lines)


# ---- 場景清單：名稱、已譯/總數、細進度條 ----

PROGRESS_ROLE = Qt.UserRole + 1


class SceneDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(option.rect.width(), 46)

    def paint(self, p: QPainter, option, index):
        p.save()
        r = option.rect.adjusted(4, 2, -4, -2)
        if option.state & QStyle.State_Selected:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.RAISED))
            p.drawRoundedRect(r, 6, 6)
            p.fillRect(QRect(r.x(), r.y() + 8, 3, r.height() - 16), QColor(theme.SAKURA))
        done, total = index.data(PROGRESS_ROLE) or (0, 0)
        text_r = r.adjusted(12, 6, -10, -16)
        p.setPen(QColor(theme.TEXT))
        p.drawText(text_r, Qt.AlignLeft | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(index.data(Qt.DisplayRole), Qt.ElideRight, text_r.width() - 60))
        p.setPen(QColor(theme.MUTED))
        p.drawText(text_r, Qt.AlignRight | Qt.AlignVCenter, f"{done}/{total}")
        bar = QRect(r.x() + 12, r.bottom() - 10, r.width() - 22, 4)
        p.fillRect(bar, QColor(theme.LINE))
        if total:
            p.fillRect(QRect(bar.x(), bar.y(), int(bar.width() * done / total), bar.height()),
                       QColor(theme.STATUS_COLOR["translated"] if done == total else theme.SAKURA))
        p.restore()


# ---- 空狀態 ----

class EmptyState(QWidget):
    def __init__(self, open_game, open_project):
        super().__init__()
        self.setObjectName("page")
        col = QVBoxLayout()
        col.setSpacing(12)
        col.addWidget(QLabel("開始一個漢化專案", objectName="h1"))
        hint = QLabel("選擇遊戲資料夾，工具會辨識引擎、解包並抽出所有台詞，建立一個專案資料夾。\n"
                      "已經有專案的話，直接開啟那個資料夾就能接著翻。", objectName="muted")
        hint.setWordWrap(True)
        col.addWidget(hint)
        row = QHBoxLayout()
        game = QPushButton(theme.icon("game", theme.INK), "開啟遊戲資料夾", objectName="primary")
        proj = QPushButton(theme.icon("project"), "開啟專案")
        game.clicked.connect(open_game)
        proj.clicked.connect(open_project)
        row.addWidget(game)
        row.addWidget(proj)
        row.addStretch()
        col.addSpacing(8)
        col.addLayout(row)
        names = "、".join(c.title or c.name for c in engine.engines().values() if not c.name.startswith("test"))
        col.addSpacing(16)
        col.addWidget(QLabel(f"可辨識的引擎：{names or '（尚無）'}", objectName="muted"))
        box = QWidget()
        box.setLayout(col)
        box.setMaximumWidth(560)
        outer = QVBoxLayout(self)
        outer.addStretch(2)
        outer.addWidget(box, 0, Qt.AlignHCenter)
        outer.addStretch(3)


# ---- 背景工作 ----

def engine_names() -> list[str]:
    """給打包後的冒煙測試在子行程裡呼叫。"""
    return sorted(engine.engines())


def _resolve(cls, options, work, name):
    """在子行程跑引擎的 resource()：引擎解碼多是純 Python，放在執行緒會因 GIL 卡住視窗。"""
    return cls(options).resource(work, name)


class ImageLoader(QObject):
    """背景解析並解碼預覽圖（引擎轉檔可能要 1 秒以上）。只留最新一次要求，舊的排隊工作取消。

    執行緒負責排隊與 QImage 解碼（Qt C++ 不占 GIL），引擎轉檔丟到單一子行程。
    """
    loaded = Signal(str, object)  # 資源名, QImage 或 None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pool = ThreadPoolExecutor(1)  # 單一工作者：引擎 resource() 寫快取檔不必考慮並行
        self.procs = None
        self.futures: dict[str, object] = {}

    def request(self, cls, options, work, names):
        for name, fut in list(self.futures.items()):
            if name not in names and fut.cancel():
                del self.futures[name]
        for name in names:
            if name not in self.futures:
                self.futures[name] = self.pool.submit(self._run, cls, options, work, name)

    def _run(self, cls, options, work, name):
        img = None
        try:
            try:
                if self.procs is None:
                    self.procs = ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"))
                path = self.procs.submit(_resolve, cls, options, work, name).result()
            except (BrokenProcessPool, pickle.PicklingError, AttributeError, TypeError):
                path = _resolve(cls, options, work, name)  # 子行程不可用（例如引擎不能 pickle）就在這裡跑
            img = QImage(str(path)) if path else None
        except Exception:  # 單張圖壞掉只影響預覽
            pass
        self.loaded.emit(name, img if img is not None and not img.isNull() else None)

    def done(self, name):
        self.futures.pop(name, None)

    def shutdown(self):
        self.pool.shutdown(wait=True, cancel_futures=True)
        if self.procs:
            self.procs.shutdown(cancel_futures=True)


class Task(QThread):
    """在背景執行 fn(step)；step(階段, 比例) 轉成 progress 訊號回到 UI 執行緒。"""
    progress = Signal(str, object)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn = fn
        self.cancellable = False  # 只有可以安全中斷的工作（輸出完整遊戲）才設
        self.cancelled = False    # 進度框按取消或關窗時設定；下一次回報進度就中止

    def step(self, stage, fraction=None):
        if self.cancelled:
            raise Cancelled
        self.progress.emit(stage, fraction)

    def run(self):
        try:
            self.done.emit(self.fn(self.step))
        except Cancelled:
            self.failed.emit("")
        except Exception as err:
            self.failed.emit(f"{type(err).__name__}: {err}")


# ---- 專案設定：目標語言 + 引擎 options（通用鍵值表單） ----

LANG_KEY = "target_lang"  # 存在 project.options，引擎與檢查工具都讀這個鍵
FONT_KEY = "font_name"    # 遊戲用字型名稱；支援的引擎打包時會改遊戲的字型設定，不支援就忽略
FONT_HELP = ("支援的引擎打包時會把遊戲字型設定換成這個名字，不支援的引擎忽略。\n"
             "用借字表的引擎（QLIE 等）：填「產生借字字型」時取的名字。\n"
             "KiriKiri：填玩家電腦已安裝的中文字型名（例如 Microsoft JhengHei），不是借字字型。")
LANGS = {"zh-Hant": "繁體中文", "zh-Hans": "簡體中文"}


FONT_SAMPLE = {"zh-Hant": "永和國語漢字，你好！", "zh-Hans": "永和国语汉字，你好！"}
OWN_FONT = "選擇自己的字型檔…"


class FontDialog(QDialog):
    """免轉區輸出的字型：每個語言一個下拉清單（每項用該字型畫預覽），可改用自己的字型檔。

    chosen() = {語言: (GDI 家族名, 字型檔或 None, 要放進成品的檔案)}。project_font 是專案的「遊戲用字型名稱」，有填就是預設。
    """

    def __init__(self, parent, langs, project_font: str = ""):
        super().__init__(parent)
        self.setWindowTitle("輸出字型")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("選擇遊戲裡顯示中文用的字型（字型會放進成品、私有載入，玩家不必安裝）："))
        self.boxes = {}
        for lang in langs:
            box = QComboBox()
            items = compat_tool.font_choices(lang)
            if project_font:
                items.insert(0, (f"專案設定：{project_font}", project_font, None, []))
            for label, family, path, files in items:
                self._add(box, lang, label, family, path, files)
            box.addItem(OWN_FONT)
            box.activated.connect(lambda i, b=box, lg=lang: self._own(b, lg) if b.itemText(i) == OWN_FONT else None)
            lay.addWidget(QLabel(LANGS.get(lang, lang)))
            lay.addWidget(box)
            self.boxes[lang] = box
        lay.addWidget(QLabel("自己的字型檔：授權由你自行確認（要允許隨遊戲散佈）。"))
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    @staticmethod
    def _add(box, lang, label, family, path, files, index=None):
        qt_family = None
        if path:
            fid = QFontDatabase.addApplicationFont(str(path))
            qt_family = (QFontDatabase.applicationFontFamilies(fid) or [None])[0] if fid >= 0 else None
        text = f"{label}　{FONT_SAMPLE.get(lang, '')}"
        i = box.count() if index is None else index
        box.insertItem(i, text, (family, path, files))
        if qt_family:
            box.setItemData(i, QFont(qt_family, 14), Qt.FontRole)
        return i

    def _own(self, box, lang):
        path, _ = QFileDialog.getOpenFileName(self, "選擇字型檔", "", "字型 (*.ttf *.otf *.ttc)")
        if path:
            try:
                family = compat_tool.font_family(Path(path))
            except Exception as e:  # 壞檔或不是字型
                QMessageBox.warning(self, "選擇字型檔", f"讀不到這個字型：{e}")
            else:
                box.setCurrentIndex(self._add(box, lang, f"自己的字型：{family}", family, Path(path), [Path(path)],
                                              box.count() - 1))
                return
        box.setCurrentIndex(0)

    def chosen(self) -> dict:
        return {lang: box.currentData() for lang, box in self.boxes.items()}


class OptionsDialog(QDialog):
    """值以 JSON 輸入（數字、true、清單、{"简": "簡"} 都行）；不是合法 JSON 就當字串。"""

    def __init__(self, options: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("專案設定")
        self.resize(600, 420)
        self.lang = QComboBox()
        for code, label in LANGS.items():
            self.lang.addItem(label, code)
        self.lang.setCurrentIndex(max(self.lang.findData(options.get(LANG_KEY, "zh-Hant")), 0))
        lang_row = QHBoxLayout()
        lang_row.addWidget(QLabel("譯文目標語言"))
        lang_row.addWidget(self.lang)
        lang_row.addSpacing(16)
        lang_row.addWidget(QLabel("遊戲用字型名稱"))
        self.font_name = QLineEdit(options.get(FONT_KEY, ""), placeholderText="不改遊戲字型", toolTip=FONT_HELP)
        lang_row.addWidget(self.font_name, 1)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["鍵", "值（JSON）"])
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        for k, v in options.items():
            if k not in (LANG_KEY, FONT_KEY):
                self.add_row(k, v if isinstance(v, str) else json.dumps(v, ensure_ascii=False))
        add, rm = QPushButton("新增"), QPushButton("刪除選取")
        add.clicked.connect(lambda: self.add_row("", ""))
        rm.clicked.connect(lambda: [self.table.removeRow(r) for r in
                                    sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)])
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("套用")
        bb.button(QDialogButtonBox.Cancel).setText("取消")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        row = QHBoxLayout()
        row.addWidget(add)
        row.addWidget(rm)
        row.addStretch()
        row.addWidget(bb)
        lay = QVBoxLayout(self)
        lay.addLayout(lang_row)
        lay.addSpacing(8)
        lay.addWidget(QLabel("引擎選項", objectName="h2"))
        lay.addWidget(QLabel("各引擎可用的鍵見該引擎 README。改完通常要「重新解包」才生效。", objectName="muted"))
        lay.addWidget(self.table)
        lay.addLayout(row)

    def add_row(self, key, value):
        r = self.table.rowCount()
        self.table.insertRow(r)
        self.table.setItem(r, 0, QTableWidgetItem(key))
        self.table.setItem(r, 1, QTableWidgetItem(value))

    def options(self) -> dict:
        out = {LANG_KEY: self.lang.currentData()}
        if self.font_name.text().strip():
            out[FONT_KEY] = self.font_name.text().strip()
        for r in range(self.table.rowCount()):
            key = (self.table.item(r, 0).text() if self.table.item(r, 0) else "").strip()
            raw = self.table.item(r, 1).text() if self.table.item(r, 1) else ""
            if key:
                try:
                    out[key] = json.loads(raw)
                except ValueError:
                    out[key] = raw
        return out




# ---- 譯文編輯框 ----

class TargetEdit(QPlainTextEdit):
    """Enter 存入並跳下一句，Shift+Enter 換行。輸入法選字中的 Enter 不會進到這裡。"""
    commit = Signal()

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key_Return, Qt.Key_Enter) and not ev.modifiers() & Qt.ShiftModifier:
            self.commit.emit()
            return
        super().keyPressEvent(ev)


class EditorPanel(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("page")
        self.info = QLabel(objectName="muted")
        self.source = QPlainTextEdit(readOnly=True, objectName="source")
        self.source.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.source.setPlaceholderText("在上方表格選一句")
        self.target = TargetEdit(objectName="target")
        self.target.setPlaceholderText("在此輸入譯文…（Enter 存入並跳下一句，Shift+Enter 換行）")
        self.next_btn = QPushButton("存入並下一句", objectName="primary", toolTip="Enter")
        self.confirm_btn = QPushButton("確認譯文", toolTip="機翻沒問題：標為已翻譯（Ctrl+Shift+R）")
        self.confirm_btn.hide()
        self.next_btn.clicked.connect(self.target.commit)
        # 前後文：同場景的上一句、下一句（原文 → 譯文），可選取複製
        self.prev_ctx, self.next_ctx, self.comments = (QLabel(objectName="context") for _ in range(3))
        for w in (self.prev_ctx, self.next_ctx, self.comments):
            w.setWordWrap(True)
            w.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.comment_edit = QLineEdit(placeholderText="留言給組員…（Enter 送出）")
        head = QHBoxLayout()
        head.addWidget(QLabel("原文", objectName="h2"))
        head.addWidget(self.info, 1)
        foot = QHBoxLayout()
        foot.addWidget(QLabel("譯文", objectName="h2"))
        foot.addStretch()
        foot.addWidget(self.confirm_btn)
        foot.addWidget(self.next_btn)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 12)
        lay.addLayout(head)
        lay.addWidget(self.prev_ctx)
        lay.addWidget(self.source, 2)
        lay.addWidget(self.next_ctx)
        lay.addLayout(foot)
        lay.addWidget(self.target, 3)
        lay.addWidget(self.comments)
        lay.addWidget(self.comment_edit)

    @staticmethod
    def context(label: str, e: Entry | None) -> str:
        if e is None:
            return f"{label}：（無）"
        who = f"{e.speaker}：" if e.speaker else ""
        return f"{label}　{who}{e.source}" + (f"\n　　→ {e.target}" if e.target else "")


# ---- 主視窗 ----

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.project: Project | None = None
        self.engine: engine.Engine | None = None
        self.task: Task | None = None
        self.task_dlg: QProgressDialog | None = None
        self.quit_pending = False  # 關窗時工作還在跑：做完自動關
        self.pixmaps: dict[str, QPixmap | None] = {}  # 已解碼的預覽圖；None = 引擎沒有這張
        self.loader = ImageLoader(self)
        self.loader.loaded.connect(self.on_image_loaded)
        self.player = None
        self.setWindowTitle("YumeTrans[*]")

        # 中間：搜尋列 + 表格
        self.search = QLineEdit(placeholderText="搜尋原文、譯文或說話人")
        self.search.addAction(theme.icon("search", theme.MUTED), QLineEdit.LeadingPosition)
        self.search.setClearButtonEnabled(True)
        self.status_filter = QComboBox()
        self.status_filter.addItem("全部狀態", None)
        for k, v in STATUS_TEXT.items():
            self.status_filter.addItem(v, k)
        self.status_filter.addItem("⚠ 檢查未過", mtui.ISSUES_FILTER)
        self.translator_filter = QComboBox(toolTip="依譯者篩選")
        self.model = EntryModel()
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(True)
        self.table.setTextElideMode(Qt.ElideNone)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableView.NoEditTriggers)
        self.table.setVerticalScrollMode(QTableView.ScrollPerPixel)
        hh = self.table.horizontalHeader()
        # 不用 ResizeToContents：數千列時每次篩選都要量全部列，切場景會卡一秒
        for col, mode in ((COL_VOICE, QHeaderView.Fixed), (COL_SPEAKER, QHeaderView.Interactive),
                          (COL_SOURCE, QHeaderView.Stretch), (COL_TARGET, QHeaderView.Stretch),
                          (COL_STATUS, QHeaderView.Interactive)):
            hh.setSectionResizeMode(col, mode)
        hh.resizeSection(COL_VOICE, 34)
        self.editor = EditorPanel()
        self.editing: Entry | None = None
        bar = QHBoxLayout()
        bar.addWidget(self.search, 1)
        bar.addWidget(self.status_filter)
        bar.addWidget(self.translator_filter)
        mid = QWidget(objectName="page")
        ml = QVBoxLayout(mid)
        ml.setContentsMargins(12, 12, 12, 0)
        ml.addLayout(bar)
        self.mid_split = QSplitter(Qt.Vertical)
        self.mid_split.addWidget(self.table)
        self.mid_split.addWidget(self.editor)
        self.mid_split.setStretchFactor(0, 1)
        ml.addWidget(self.mid_split)

        self.scenes = QListWidget()
        self.scenes.setItemDelegate(SceneDelegate(self.scenes))
        self.scenes.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.preview = PreviewPanel()
        self.split = split = QSplitter()
        for w in (self.scenes, mid, self.preview):
            split.addWidget(w)
        split.setStretchFactor(1, 1)
        split.setStretchFactor(2, 1)

        self.stack = QStackedWidget()
        self.stack.addWidget(EmptyState(self.ask_game, self.ask_project))
        self.stack.addWidget(split)
        self.setCentralWidget(self.stack)
        self.build_actions()

        self.save_timer = QTimer(self, singleShot=True, interval=AUTOSAVE_MS)
        self.save_timer.timeout.connect(self.save)
        self.model.edited.connect(self.on_edited)
        self.scenes.currentRowChanged.connect(self.apply_filter)
        self.search.textChanged.connect(self.apply_filter)
        self.status_filter.currentIndexChanged.connect(self.apply_filter)
        self.translator_filter.currentIndexChanged.connect(self.apply_filter)
        self.editor.comment_edit.returnPressed.connect(self.add_comment)
        self.table.selectionModel().currentRowChanged.connect(self.update_preview)
        self.table.clicked.connect(lambda i: i.column() == COL_VOICE and self.play_voice(i.row()))
        self.preview.play_requested.connect(lambda: self.play_voice())
        self.table.doubleClicked.connect(lambda _: self.editor.target.setFocus())
        self.editor.target.commit.connect(self.commit_and_next)
        self.editor.target.textChanged.connect(self.on_draft_changed)
        # 只量畫面上看得到的列高：數千列全部 ResizeToContents 要好幾秒
        self.fitted: set[int] = set()
        self.fit_timer = QTimer(self, singleShot=True, interval=0)
        self.fit_timer.timeout.connect(self.fit_visible_rows)
        self.table.verticalScrollBar().valueChanged.connect(lambda _: self.fit_timer.start())
        self.table.horizontalHeader().sectionResized.connect(lambda *_: self.refit())
        self.model.modelReset.connect(self.refit)
        for w in (self.table.viewport(), self.editor.source, self.editor.target):
            w.installEventFilter(self)  # Ctrl+滾輪調字級
        self.name_asked = False
        self.position: dict[int, int] = {}
        self.settings = QSettings("galtl", "gui")
        self.ui_scale = float(os.environ.get("QT_SCALE_FACTOR", 1))  # 這次啟動實際生效的介面縮放
        self.fitting = False
        self.user_cols = self.settings.contains("layout/header")
        hh.sectionResized.connect(self.on_section_resized)
        self.apply_layout(self.layout_preset(), set_ui=not self.settings.contains("ui_scale"))
        self.restore_user_layout()
        self.layout_group.actions()[LAYOUTS.index(self.layout)].setChecked(True)
        self.statusBar().showMessage("尚未開啟專案")
        self.mt = mt_backend
        self.mt_server = None
        self.mt_model = ""
        self.mt_worker: mtui.MtWorker | None = None
        self.mt_bar = mtui.MtBar()
        self.mt_bar.stop.clicked.connect(self.stop_translate)
        self.statusBar().addPermanentWidget(self.mt_bar)
        self.downloads: mtui.DownloadWindow | None = None
        self.dl_btn = QPushButton(toolTip="叫出下載視窗")
        self.dl_btn.clicked.connect(lambda: self.show_downloads())
        self.dl_btn.hide()
        self.statusBar().addPermanentWidget(self.dl_btn)
        self.editor.confirm_btn.clicked.connect(lambda: self.confirm_targets())

    def build_actions(self):
        tb = QToolBar("主要", movable=False)
        tb.setIconSize(QSize(18, 18))
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.addToolBar(tb)
        file_menu = self.menuBar().addMenu("檔案")
        edit_menu = self.menuBar().addMenu("編輯")
        self.project_actions = []

        def act(text, icon, slot, key=None, menu=file_menu, toolbar=True, needs_project=True, tip=None):
            a = QAction(theme.icon(icon), text, self)
            if key:
                a.setShortcut(key)
            a.setToolTip(tip or (f"{text}（{QKeySequence(key).toString()}）" if key else text))
            a.triggered.connect(slot)
            menu.addAction(a)
            if toolbar:
                tb.addAction(a)
            if needs_project:
                a.setEnabled(False)
                self.project_actions.append(a)
            return a

        act("開啟遊戲", "game", self.ask_game, QKeySequence.New, needs_project=False,
            tip="開啟遊戲資料夾，自動辨識引擎並建立專案")
        act("開啟專案", "project", self.ask_project, QKeySequence.Open, needs_project=False)
        tb.addSeparator()
        file_menu.addSeparator()
        self.save_act = act("儲存", "save", self.save, QKeySequence.Save)
        act("另存備份", "backup", self.save_backup, tip="把目前的專案文字另存一份到你選的資料夾")
        self.autosave_act = QAction("自動儲存", self, checkable=True, checked=True)
        file_menu.addAction(self.autosave_act)
        tb.addSeparator()
        file_menu.addSeparator()
        act("匯入 CSV", "import", self.import_csv, tip="依 id 匯入譯文表（UTF-8 CSV）")
        act("匯出 CSV", "export", self.export_csv, tip="匯出譯文表，Excel 可直接開啟")
        collab_menu = self.menuBar().addMenu("協作")
        act("合併譯文", "merge", self.open_merge, menu=collab_menu,
            tip="把組員的專案、譯文包或漢化版遊戲合併進本專案")
        act("匯出譯文包…", "export", lambda: self.export_translations(), menu=collab_menu, toolbar=False,
            tip="把你的譯文匯出成 .galtr 交給統整者")
        act("產生借字字型…", "pack", lambda: self.make_font(), toolbar=False,
            tip="打包用了借字表時，產生讓遊戲顯示中文的字型")
        act("設定我的名稱…", "options", self.ask_user_name, menu=collab_menu, toolbar=False, needs_project=False)
        tb.addSeparator()
        file_menu.addSeparator()
        act("專案設定", "options", self.edit_options, tip="目標語言與引擎選項")
        act("重新解包", "refresh", self.reextract, tip="重新解包與抽取，保留已翻的譯文")
        tb.addSeparator()
        file_menu.addSeparator()
        export_act = act("輸出完整遊戲", "apply", lambda: self.export_game(), toolbar=False,  # 放工具列最右側
                         tip="另選資料夾輸出可直接執行的漢化版遊戲（原遊戲資料夾不動）")
        file_menu.addSeparator()
        quit_act = file_menu.addAction("結束", self.close)
        quit_act.setShortcut("Ctrl+Q")
        quit_act.setMenuRole(QAction.QuitRole)
        tr_menu = self.menuBar().addMenu("翻譯")
        act("自動翻譯", "translate", self.auto_translate, menu=tr_menu,
            tip="用本機或外部模型翻譯未譯的句子，結果標為「機翻待校」")
        act("確認譯文", "review", lambda: self.confirm_targets(), "Ctrl+Shift+R", menu=tr_menu, toolbar=False,
            tip="把選取句子的機翻標為已翻譯，譯者改成你")
        act("術語與人名表…", "options", self.edit_glossary, menu=tr_menu, toolbar=False)
        act("自動翻譯設定", "options", self.mt_settings, menu=tr_menu, needs_project=False,
            tip="下載本機模型、啟動服務、外部服務位址與繁簡轉換")
        act("複製原文", "copy", self.copy_source, QKeySequence.Copy, menu=edit_menu, toolbar=False)
        act("標為已校對", "review", lambda: self.model.set_status(self.selected_rows(), "reviewed"),
            "Ctrl+R", menu=edit_menu, toolbar=False)
        act("播放語音", "play", lambda: self.play_voice(), "Ctrl+P", menu=edit_menu, toolbar=False)

        view = self.menuBar().addMenu("檢視")
        for text, key, step in (("放大文字", QKeySequence.ZoomIn, 1), ("縮小文字", QKeySequence.ZoomOut, -1),
                                ("文字還原預設大小", "Ctrl+0", 0)):
            a = QAction(text, self, shortcut=key)
            a.triggered.connect(lambda _=False, s=step: self.zoom_text(s))
            view.addAction(a)
        view.addSeparator()
        lang_menu = view.addMenu("介面語言（重新啟動後生效）")
        lang_group = QActionGroup(self)
        for code, name in i18n.LANGS.items():
            a = QAction(name, self, checkable=True, checked=code == i18n.current())
            a.triggered.connect(lambda _=False, c=code: self.set_ui_lang(c))
            lang_group.addAction(a)
            lang_menu.addAction(a)
        scale_menu = view.addMenu("介面縮放（重新啟動後生效）")
        group = QActionGroup(self)
        current = float(QSettings("galtl", "gui").value("ui_scale", 1.0))
        for k in UI_SCALES:
            a = QAction(f"{k:.0%}", self, checkable=True, checked=abs(k - current) < 0.01)
            a.triggered.connect(lambda _=False, k=k: self.set_ui_scale(k))
            group.addAction(a)
            scale_menu.addAction(a)
        layout_menu = view.addMenu("預設版面")
        self.layout_group = QActionGroup(self)
        for p in LAYOUTS:
            a = QAction(p[0], self, checkable=True)
            a.triggered.connect(lambda _=False, p=p: self.choose_layout(p))
            self.layout_group.addAction(a)
            layout_menu.addAction(a)
        layout_menu.addSeparator()
        layout_menu.addAction("還原預設版面", self.reset_layout)
        view.addSeparator()
        view.addAction(self.preview.pop_act)
        view.addAction(self.preview.fit_act)

        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)
        self.pack_act = QAction(theme.icon("pack", theme.INK), "打包輸出", self, enabled=False,
                                toolTip="寫回譯文、重新打包並做往返校驗")
        self.pack_act.triggered.connect(self.pack)
        tb.addAction(self.pack_act)
        tb.widgetForAction(self.pack_act).setObjectName("primary")
        self.project_actions.append(self.pack_act)
        tb.addSeparator()
        tb.addAction(export_act)

    # ---- 開專案 ----
    def ask_game(self):
        game = QFileDialog.getExistingDirectory(self, "選擇遊戲資料夾")
        if not game:
            return
        hits = engine.detect(Path(game))
        if not hits or hits[0][0] < 0.5:  # 沒見過的遊戲：先實際試跑，不行才給診斷
            return self.auto_project(Path(game))
        labels = [f"{c.title or c.name}（信心 {s:.0%}）" for s, c in hits]
        label, ok = QInputDialog.getItem(self, "選擇引擎", "偵測到的引擎：", labels, 0, False)
        if not ok:
            return
        cls = hits[labels.index(label)][1]
        options = None
        presets = cls.presets()
        if presets:
            none = "不使用（之後可在專案設定填）"
            names = [none, *presets]
            guess = next((i + 1 for i, (label, data) in enumerate(presets.items())
                          if preset_matches(label, data, Path(game))), 0)
            pick, ok = QInputDialog.getItem(
                self, "遊戲設定檔", "引擎內附這些作品的設定（預覽背景、語音等需要它）：", names, guess, False)
            if not ok:
                return
            options = None if pick == none else dict(presets[pick])
        root = self.ask_root(game)
        if root:
            self.new_project(game, root, cls, options)

    def ask_root(self, game) -> str | None:
        root = QFileDialog.getExistingDirectory(self, "選擇專案存放資料夾（空資料夾；已有專案會保留譯文）")
        if not root:
            return None
        problem = project_root_problem(Path(root), Path(game))
        if problem:
            QMessageBox.warning(self, "不能用這個資料夾", problem)
            return None
        return root

    def auto_project(self, game: Path, root=None):
        """沒有引擎高分認得：候選引擎（含封包簽章指向的）逐一實際解包、抽取，各內附設定檔也試，取最好的建立專案。

        全部失敗才顯示診斷（列出每次嘗試做到哪一步、為什麼失敗）。"""
        if not diagnose.candidates(game):
            show_report(self, diagnose.diagnose(game), intro="沒有任何引擎認得這個資料夾，也找不到可以試跑的引擎。")
            return None
        if root is None and not (root := self.ask_root(game)):
            return None
        if not self.confirm_discard():
            return None
        scratch = Path(root) / TRY_DIR

        def run(step):
            try:
                best, attempts = diagnose.try_engines(game, scratch, step, stop=(Cancelled,))
                if not best:
                    return diagnose.diagnose(game, "試跑", attempts=attempts)
                cls, opts, work, attempt = best
                return create_project(game, Path(root), cls, opts, step, unpacked=work), attempt, attempts
            finally:
                shutil.rmtree(scratch, ignore_errors=True)

        def done(result):
            if isinstance(result, diagnose.Report):
                show_report(self, result, intro="每個候選引擎都實際試過了，還是沒辦法抽出台詞。")
                return
            p, attempt, attempts = result
            self.set_project(p)
            QMessageBox.information(
                self, "已自動試出可用的設定",
                f"沒有引擎能直接認得這個遊戲，實際試跑 {len(attempts)} 種組合後，"
                f"用「{attempt.engine}」" + (f"＋設定檔「{attempt.preset}」" if attempt.preset else "（不用設定檔）")
                + f"抽出 {attempt.entries:,} 條。"
                + "".join(f"\n・{i}" for i in attempt.issues)
                + "\n\n試過的組合：\n" + "\n".join(a.line() for a in attempts))

        return self.run_task("嘗試解包", run, done, cancel_text="取消",
                             on_cancel=lambda: QMessageBox.information(self, "已取消", "已停止試跑，暫存檔已清掉。"))

    def ask_project(self):
        root = QFileDialog.getExistingDirectory(self, "選擇專案資料夾（含 project.json）")
        if root:
            self.open_project(root)

    def run_task(self, title, fn, on_done, cancel_text=None, on_cancel=None):
        """背景跑 fn(step)；期間以視窗模態進度框擋住編輯（打包讀的就是這些條目）。

        進度框可被 Esc 關掉，所以同時也停用專案操作，避免兩個工作同時清 work/、out/。"""
        # finished 訊號（重新啟用按鈕）比執行緒真正結束早一點點：等一下，免得剛啟用的按鈕按了沒反應
        if self.task and self.task.isRunning() and not self.task.wait(500):
            self.statusBar().showMessage("還有工作在背景進行，請等它完成", 4000)
            return None
        # 每個進度框都能關：可安全中斷的給「取消」；不能中斷的（寫到一半會留下不完整的檔案）說明原因，
        # 關掉視窗只是隱藏，工作照常在背景完成，進度改顯示在狀態列
        note = "" if cancel_text else "\n\n這個步驟不能中途停止（停在一半會留下不完整的檔案）。\n可以先關掉這個視窗，完成後會通知你。"
        dlg = QProgressDialog(title + note, cancel_text or "隱藏視窗", 0, 0, self)
        dlg.setWindowTitle(title)
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)

        def progress(stage, fraction):
            dlg.setLabelText(stage + note)
            if not dlg.isVisible():
                self.statusBar().showMessage(f"{title}：{stage}" + (f" {fraction:.0%}" if fraction is not None else ""))
            if fraction is None:
                dlg.setRange(0, 0)  # 比例未知：不定進度
            else:
                dlg.setRange(0, 1000)
                dlg.setValue(int(fraction * 1000))

        self.task = task = Task(fn, self)
        task.cancellable = bool(cancel_text)
        for a in self.project_actions:
            a.setEnabled(False)
        task.finished.connect(lambda: [a.setEnabled(self.project is not None) for a in self.project_actions])
        task.progress.connect(progress)
        task.done.connect(on_done)
        task.failed.connect(lambda msg: msg and QMessageBox.critical(self, f"{title}失敗", msg))
        if cancel_text:
            dlg.canceled.connect(lambda: setattr(task, "cancelled", True))
            task.failed.connect(lambda msg: msg or (on_cancel and on_cancel()))
        task.finished.connect(dlg.close)
        task.finished.connect(lambda: self.statusBar().clearMessage())
        task.finished.connect(self.close_after_task)
        task.start()
        dlg.show()
        self.task_dlg = dlg
        return task

    def close_after_task(self):
        if self.quit_pending:
            self.quit_pending = False
            QTimer.singleShot(0, self.close)

    def new_project(self, game, root, cls, options=None):
        if not self.confirm_discard():
            return None
        stage = ["解包"]

        def run(step):
            def track(s, f=None):
                stage[0] = "抽取" if "抽取" in s else stage[0]
                step(s, f)
            try:
                return create_project(Path(game), Path(root), cls, options, track)
            except Exception as err:  # 不只一句錯誤：附上診斷（卡在哪、白話原因、下一步）
                return diagnose.diagnose(game, stage[0], err, cls)

        def done(result):
            if isinstance(result, diagnose.Report):
                show_report(self, result, "建立專案失敗")
                return
            self.set_project(result)
            issues = diagnose.check_entries(result.entries, self.engine, result.root / "work")
            if issues:
                show_report(self, diagnose.Report(str(game), "檢查", "抽取結果可能不完整", notes=issues),
                            "抽取結果提示", intro="專案已建立，但抽取結果看起來可能沒對上：")

        return self.run_task("建立專案", run, done)

    def reextract(self):
        if not self.save():  # 存檔失敗還重抽，會用磁碟上的舊版換掉記憶體裡的譯文
            return None
        p = self.project
        return self.run_task("重新解包",
                             lambda step: create_project(Path(p.game_dir), p.root, engine.get(p.engine), step=step),
                             self.set_project)

    def open_project(self, root):
        if not self.confirm_discard():
            return
        try:
            p = Project.load(Path(root))
            engine.get(p.engine)
        except Exception as err:
            QMessageBox.critical(self, "開啟失敗", f"{type(err).__name__}: {err}")
            return
        self.set_project(p)

    def set_project(self, p: Project):
        self.project = p
        self.engine = engine.get(p.engine)(p.options)
        self.pixmaps.clear()
        self.loader.request(None, None, None, [])  # 取消上個專案排隊中的圖
        self.editing = None
        self.position = {id(e): i for i, e in enumerate(p.entries)}  # 找同場景前後句
        self.model.set_entries(p.entries)
        self.fit_speaker_column()
        self.preview.load_settings(p.root)
        self.preview.set_language(p.options.get(LANG_KEY, "zh-Hant"))
        for a in self.project_actions:
            a.setEnabled(True)
        self.stack.setCurrentIndex(1)
        self.setWindowTitle(f"{p.root.name}[*] — YumeTrans（{self.engine.title or p.engine}）")
        self.setWindowModified(False)
        self.refresh_scenes()
        self.scenes.setCurrentRow(0)
        if self.model.rowCount():
            self.table.selectRow(0)
        self.statusBar().showMessage(f"專案：{p.root}　共 {len(p.entries)} 句")
        if not settings.user_name() and not self.name_asked:
            self.name_asked = True
            QTimer.singleShot(0, self.ask_user_name)  # 譯文會記下譯者，第一次開專案先問名字

    def edit_options(self):
        dlg = OptionsDialog(self.project.options, self)
        if dlg.exec() == QDialog.Accepted:
            self.project.options = dlg.options()
            self.engine = engine.get(self.project.engine)(self.project.options)
            self.preview.set_language(self.project.options[LANG_KEY])
            self.mark_dirty()

    # ---- 場景與篩選 ----
    def refresh_scenes(self):
        row = max(self.scenes.currentRow(), 0)
        self.scenes.blockSignals(True)
        self.scenes.clear()
        stats: dict[str, list[int]] = {}
        for e in self.project.entries:
            s = stats.setdefault(e.scene, [0, 0])
            s[0] += e.status in ("translated", "reviewed")
            s[1] += 1
        all_item = QListWidgetItem(i18n.tr("全部場景"))
        all_item.setData(PROGRESS_ROLE, (sum(d for d, _ in stats.values()), len(self.project.entries)))
        self.scenes.addItem(all_item)
        for scene, (d, n) in stats.items():
            item = QListWidgetItem(scene or i18n.tr("（未分場景）"))
            item.setData(Qt.UserRole, scene)
            item.setData(PROGRESS_ROLE, (d, n))
            self.scenes.addItem(item)
        self.scenes.setCurrentRow(row)
        self.scenes.blockSignals(False)
        self.refresh_translators()

    def refresh_translators(self):
        f = self.translator_filter
        cur = f.currentData()
        names = sorted({e.translator for e in self.project.entries if e.status != "untranslated"})
        f.blockSignals(True)
        f.clear()
        f.addItem("全部譯者", None)
        for n in names:
            f.addItem(n or "（未署名）", "=" + n)  # 加前綴：和「全部」的 None 區分，空字串也能選
        f.setCurrentIndex(max(f.findData(cur), 0))
        f.blockSignals(False)
        if names != getattr(self, "translator_names", None):  # 多了新譯者（例如機翻）：狀態欄重新取寬
            self.translator_names = names
            self.fit_speaker_column()

    def apply_filter(self, *_):
        item = self.scenes.currentItem()
        scene = item.data(Qt.UserRole) if item and self.scenes.currentRow() > 0 else None
        who = self.translator_filter.currentData()
        self.model.filter(scene, self.search.text(), self.status_filter.currentData(),
                          None if who is None else who[1:])

    def selected_rows(self):
        return sorted({i.row() for i in self.table.selectionModel().selectedRows()})

    # ---- 預覽與語音（資源一律經 Engine.resource） ----
    def resource(self, name) -> Path | None:
        if not name or not self.engine:
            return None
        try:
            return self.engine.resource(self.project.root / "work", name)
        except Exception as err:  # 預覽資源壞掉不該影響翻譯
            self.statusBar().showMessage(f"讀取資源 {name} 失敗：{err}", 5000)
            return None

    def on_image_loaded(self, name, img):
        self.loader.done(name)
        self.pixmaps[name] = QPixmap.fromImage(img) if img is not None else None
        while len(self.pixmaps) > PIXMAP_CACHE:  # 最舊的先丟；要再用時引擎的磁碟快取很快
            del self.pixmaps[next(iter(self.pixmaps))]
        self.update_preview()

    def preview_images(self, e: Entry) -> list[str]:
        tb = e.meta.get("textbox") or {}
        return [n for n in (e.meta.get("bg"), *map(sprite_name, e.meta.get("sprites") or []), tb.get("image")) if n]

    def update_preview(self, cur=None, _=None):
        cur = cur if cur is not None else self.table.currentIndex()
        if not cur.isValid():
            return
        e = self.model.rows[cur.row()]
        if e is not self.editing:
            self.commit_draft()
            self.load_editor(e)
        m = e.meta
        tb = m.get("textbox") or {}
        rect = tb.get("rect")
        missing = [n for n in self.preview_images(e) if n not in self.pixmaps]
        # 這句的圖優先，再預載前 1 句、後 PREFETCH 句會用到的圖（翻譯多半往下走）
        r, rows = cur.row(), self.model.rows
        ahead = [n for i in (*range(r + 1, min(r + 1 + PREFETCH, len(rows))), r - 1) if i >= 0
                 for n in self.preview_images(rows[i]) if n not in self.pixmaps]
        want = list(dict.fromkeys(missing + ahead))
        if want and self.engine:
            self.loader.request(type(self.engine), self.project.options, self.project.root / "work", want)
        get = self.pixmaps.get  # 還沒載好的先不畫，載好會再呼叫一次
        self.preview.set_scene(
            e.source, self.editor.target.toPlainText(), e.speaker,
            bg=get(m.get("bg")),
            sprites=[(get(sprite_name(s)), sprite_pos(s)) for s in m.get("sprites") or [] if get(sprite_name(s))],
            box_image=get(tb.get("image")),
            box_rect=QRect(*rect) if rect and len(rect) == 4 else None,
            has_voice=bool(m.get("voice")), loading=bool(missing),
            screen=m["screen"] if len(m.get("screen") or ()) == 2 else None)

    # ---- 譯文編輯框 ----
    def load_editor(self, e: Entry):
        self.editing = e
        ed = self.editor
        who = f"　·　{e.translator}" if e.translator else ""
        ed.info.setText(f"{e.speaker or '旁白'}　·　{STATUS_TEXT[e.status]}{who}　·　{e.id}")
        ed.source.setPlainText(e.source)
        prev, nxt = self.neighbors(e)
        ed.prev_ctx.setText(ed.context("上一句", prev))
        ed.next_ctx.setText(ed.context("下一句", nxt))
        self.show_comments(e)
        ed.target.blockSignals(True)
        ed.target.setPlainText(e.target)
        ed.target.blockSignals(False)
        ed.target.document().setModified(False)
        ed.confirm_btn.setVisible(e.status == mtui.MACHINE)

    def show_comments(self, e: Entry):
        box = self.editor.comments
        box.setText("\n".join(f"{c['author'] or '（未署名）'}：{c['text']}" for c in e.comments))
        box.setVisible(bool(e.comments))

    def neighbors(self, e: Entry) -> tuple[Entry | None, Entry | None]:
        es, i = self.project.entries, self.position.get(id(e))
        if i is None:
            return None, None
        prev = es[i - 1] if i > 0 and es[i - 1].scene == e.scene else None
        nxt = es[i + 1] if i + 1 < len(es) and es[i + 1].scene == e.scene else None
        return prev, nxt

    def add_comment(self):
        text = self.editor.comment_edit.text().strip()
        if not text or self.editing is None:
            return
        self.editing.add_comment(settings.user_name(), text)
        self.editor.comment_edit.clear()
        self.model.layoutChanged.emit()  # 狀態欄的留言數
        self.show_comments(self.editing)
        self.mark_dirty()

    # ---- 協作 ----
    def ask_user_name(self) -> bool:
        name, ok = QInputDialog.getText(
            self, "你的名稱", "譯文會記下譯者，方便組員合併。\n請輸入你在組裡的名稱（只存在這台電腦）：",
            text=settings.user_name())
        if ok and name.strip():
            settings.set_user_name(name)
            self.statusBar().showMessage(f"譯者名稱：{name.strip()}", 4000)
            return True
        return False

    def export_translations(self, path=None):
        if not self.save():
            return None
        if not settings.user_name() and not self.ask_user_name():
            return None
        user = settings.user_name()
        if path is None:
            path, _ = QFileDialog.getSaveFileName(
                self, "匯出譯文包", str(Path.home() / f"{self.project.root.name}_{user}.galtr"), "譯文包 (*.galtr)")
            if not path:
                return None
        n = self.project.export_translations(Path(path), user)
        QMessageBox.information(self, "匯出譯文包", f"已匯出 {n} 句到：\n{path}\n\n把這個檔案交給統整者合併即可。"
                                "\n譯文屬機密，請勿上傳到公開空間。")
        return n

    def open_merge(self):
        from .merge import MergeDialog
        if not self.save():
            return None
        dlg = MergeDialog(self.project, self)
        dlg.exec()
        if dlg.changed:  # 合併直接改了 project.entries，重新整理畫面
            self.editing = None
            self.model.set_entries(self.project.entries)
            self.refresh_scenes()
            self.apply_filter()
        return dlg

    # ---- 自動翻譯（後端 galtl.tools.mt；檢查、寫入規則都在後端） ----
    def mt_ready(self) -> bool:
        if self.mt is None:
            QMessageBox.information(self, "自動翻譯", "這個版本還沒有自動翻譯元件。")
            return False
        if self.mt_server is None or (self.mt_server.status().get("state") not in ("running", "starting")
                                      and self.mt_server.cfg != self.mt.Config.load()):
            self.mt_server = self.mt.Server(self.mt.Config.load())  # 設定改過就照新設定建（例如換顯示卡後端）
        return True

    def show_mt_state(self, extra=""):
        cfg = self.mt.Config.load()
        state = mtui.state_text(self.mt_server.status()) if self.mt.is_local(cfg) else "外部服務"
        self.mt_bar.label.setText(f"機翻：{state}{extra}")

    def mt_settings(self):
        if not self.mt_ready():
            return None
        dlg = mtui.MtSettingsDialog(self.mt, self.mt_server, self.run_task, self.show_downloads, self)
        dlg.exec()
        self.mt_ready()
        self.show_mt_state()
        return dlg

    def show_downloads(self, gpu=None, on_done=None):
        """叫出下載視窗；沒有進行中的下載就依 gpu 建一個並開始下載。關掉視窗下載照常在背景進行。"""
        w = self.downloads
        if gpu and (w is None or not w.running() and (w.complete() or w.gpu != gpu)):
            cfg = self.mt.Config.load()
            items = [f for f in self.mt.downloads(gpu) if not (cfg.model_path and f["kind"] == "model")]
            w = self.downloads = mtui.DownloadWindow(self.mt, gpu, items, self)
            w.changed.connect(self.show_download_state)
            w.on_done.append(lambda: self.mt_ready() and self.show_mt_state())
            w.resume()
        if w is None:
            return None
        if on_done:
            w.on_done.append(on_done)
        w.show()
        w.raise_()
        return w

    def show_download_state(self):
        w = self.downloads
        self.dl_btn.setText(w.status_text())
        self.dl_btn.setVisible(not w.complete())

    def edit_glossary(self):
        speakers = Counter(e.speaker for e in self.project.entries if e.speaker)
        dlg = mtui.GlossaryDialog(self.project.glossary, speakers, self)
        if dlg.exec() == QDialog.Accepted and dlg.glossary() != self.project.glossary:
            self.project.glossary = dlg.glossary()
            self.mark_dirty()
        return dlg

    def auto_translate(self):
        if not self.mt_ready():
            return None
        if self.mt_worker and self.mt_worker.isRunning():
            self.statusBar().showMessage("自動翻譯進行中，可以先按右下角的「停止翻譯」", 4000)
            return None
        cfg = self.mt.Config.load()
        item = self.scenes.currentItem()
        scene = item.data(Qt.UserRole) if item and self.scenes.currentRow() > 0 else None
        rows = self.selected_rows()
        dlg = mtui.TranslateDialog(scene, len(rows), cfg.context, self)
        if dlg.exec() != QDialog.Accepted:
            return None
        self.commit_draft()
        es = self.project.entries
        pool = (es, [e for e in es if e.scene == scene], [self.model.rows[r] for r in rows])[dlg.scope()]
        todo = [e for e in pool if dlg.wanted(e)]
        if not todo:
            self.statusBar().showMessage("這個範圍沒有需要翻譯的句子", 4000)
            return None
        cfg = replace(cfg, context=dlg.context.value())
        if not self.mt.is_local(cfg) and QMessageBox.question(
                self, "原文會送出", f"劇本原文會送到外部服務：\n{cfg.url()}\n\n確定要繼續嗎？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return None
        if self.mt.is_local(cfg) and self.mt_server.status().get("state") == "not_installed":
            QMessageBox.information(self, "自動翻譯", "還沒下載本機模型，請先到「翻譯 → 自動翻譯設定」下載。")
            return None
        self.mt_model = cfg.model
        w = self.mt_worker = mtui.MtWorker(self.mt, self.mt_server, self.project, todo, cfg,
                                           dlg.redo.isChecked(), self)
        w.result.connect(self.on_mt_result)
        w.progress.connect(lambda done, total: self.show_mt_state(f"　翻譯中 {done}/{total}"))
        w.failed.connect(lambda msg: QMessageBox.critical(self, "自動翻譯失敗", msg))
        w.finished.connect(self.on_mt_finished)
        self.mt_bar.stop.show()
        self.show_mt_state(f"　翻譯中 0/{len(todo)}")
        w.start()
        return w

    def on_mt_result(self, e: Entry, text: str, issues: list):
        if e is self.editing and self.editor.target.document().isModified():
            return  # 使用者正在打這句：不蓋掉，之後再翻一次即可
        if text and self.preview.canvas.overflows(text):
            issues = [*issues, "超出對話框行數"]
        if self.mt.apply(e, text, issues, self.mt_model):  # 已有人工譯文時後端回 False、不寫入
            self.model.changed(e)

    def on_mt_finished(self):
        self.mt_bar.stop.hide()
        stopped = self.mt_worker.cancel.is_set()
        self.show_mt_state("　已停止" if stopped else "　翻譯完成")
        self.refresh_translators()

    def stop_translate(self, wait=False):
        w = self.mt_worker
        if w and w.isRunning():
            w.cancel.set()
            if wait:
                w.wait()

    def confirm_targets(self, rows=None):
        """把機翻待校標為已翻譯，譯者改成自己，meta 留一筆原本是哪個模型翻的。"""
        self.commit_draft()
        rows = self.selected_rows() if rows is None else rows
        for e in [self.model.rows[r] for r in rows]:
            if e.status == mtui.MACHINE:
                e.meta[mtui.WAS_MACHINE] = e.translator
                e.meta.pop(mtui.ISSUES, None)
                self.model.set_target(e, e.target, "translated")

    def mt_check(self, entries):
        for e in entries:
            issues = list(self.mt.check(e, e.target, self.project.glossary, None)) if self.mt else []
            if self.preview.canvas.overflows(e.target):
                issues.append("超出對話框行數")
            if issues:
                e.meta[mtui.ISSUES] = issues
            else:
                e.meta.pop(mtui.ISSUES, None)

    def commit_draft(self) -> bool:
        """把編輯框內容寫回目前這句；換句、存檔、打包、關窗前都會呼叫，打到一半的字不會丟。"""
        doc = self.editor.target.document()
        if self.editing is None or not doc.isModified():  # 沒打字就不寫回，免得蓋掉 CSV 匯入等外部修改
            return False
        doc.setModified(False)
        e = self.editing
        machine = e.translator if e.status == mtui.MACHINE else None
        if not self.model.set_target(e, self.editor.target.toPlainText()):
            return False
        if machine is not None:  # 人改過機翻：變已翻譯、譯者是本人，留一筆原本是機翻
            e.meta[mtui.WAS_MACHINE] = machine
        if e.meta.get(mtui.ISSUES):
            self.mt_check([e])  # 人改過就重新檢查
        return True

    def commit_and_next(self):
        self.commit_draft()
        r = self.table.currentIndex().row()
        if r + 1 < self.model.rowCount():
            self.table.selectRow(r + 1)
            self.table.scrollTo(self.model.index(r + 1, 0))
        self.editor.target.setFocus()

    def on_draft_changed(self):
        self.preview.target = self.editor.target.toPlainText()  # 邊打邊看超不超框
        self.preview.refresh()

    def copy_source(self):
        if self.editor.source.textCursor().hasSelection() or self.editor.target.hasFocus():
            (self.editor.target if self.editor.target.hasFocus() else self.editor.source).copy()
            return
        rows = self.selected_rows()
        QApplication.clipboard().setText("\n".join(self.model.rows[r].source for r in rows))

    # ---- 字級與列高 ----
    def apply_text_size(self):
        pt = self.text_pt
        css = f"font-size: {pt}pt;"  # 用 QSS：全域樣式表在時 setFont 會被蓋掉
        for w in (self.table, self.editor.source, self.editor.target):
            w.setStyleSheet(css)
        f = QFont(self.table.font())
        f.setPointSize(pt)
        for w in (self.editor.source, self.editor.target):  # 原文、譯文框至少看得到兩行
            w.setMinimumHeight(2 * QFontMetrics(f).lineSpacing() + 2 * w.document().documentMargin() + 14)
        self.fit_speaker_column()
        self.refit()

    def zoom_text(self, step: int):
        if step == 0:
            self.settings.remove("text_pt")
            self.text_pt = self.layout_pt
        else:
            self.text_pt = max(8, min(36, self.text_pt + step))
            self.settings.setValue("text_pt", self.text_pt)
        self.apply_text_size()
        self.statusBar().showMessage(f"文字大小 {self.text_pt} pt（Ctrl+滾輪或 Ctrl +/- 調整，Ctrl+0 還原）", 3000)

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Wheel and ev.modifiers() & Qt.ControlModifier:
            self.zoom_text(1 if ev.angleDelta().y() > 0 else -1)
            return True
        return super().eventFilter(obj, ev)

    def fit_speaker_column(self):
        """說話人欄取窄：涵蓋九成五台詞的名字長度，2–6 個字寬，空間留給原文與譯文。使用者拖過就不動。"""
        if self.user_cols:
            return
        f = QFont(self.table.font())
        f.setPointSize(self.text_pt)  # 表格字級由 QSS 設定，font() 拿不到，自己算
        em = QFontMetrics(f).horizontalAdvance("漢")
        lens = sorted(len(e.speaker) for e in (self.project.entries if self.project else []) if e.speaker)
        widest = lens[int(len(lens) * 0.95)] if lens else 2  # 少數長名字換行即可，不撐寬整欄
        self.fitting = True
        self.table.horizontalHeader().resizeSection(COL_SPEAKER, min(max(widest, 2), 6) * em + 24)
        # 狀態欄依內容（狀態、譯者名、「機翻：模型名」）取寬；譯者名已截在 NAME_MAX 字，不會無限撐寬
        fm = QFontMetrics(f)
        lines = {ln for e in (self.project.entries if self.project else []) for ln in status_text(e).split("\n")}
        widest = max((fm.horizontalAdvance(ln) for ln in lines), default=0)
        self.table.horizontalHeader().resizeSection(COL_STATUS, max(widest + 28, 5 * em))  # 28：儲存格左右留白
        self.fitting = False

    # ---- 預設版面：使用者拖過的分隔、欄寬、字級存在 QSettings，優先於預設 ----
    def layout_preset(self) -> tuple:
        name = self.settings.value("layout/preset")
        chosen = [p for p in LAYOUTS if p[0] == name]
        return chosen[0] if chosen else pick_layout(self.screen().availableGeometry().width())

    def apply_layout(self, p: tuple, set_ui: bool = False):
        """套用預設；set_ui 時連介面縮放一起換（重開生效），這次先把尺寸按比例放大頂著用。"""
        self.layout = p
        _, _, (w, h), scene, (mid, pre), editor, pt, ui = p
        k = 1.0
        if set_ui:
            if ui != self.ui_scale:
                k = ui / self.ui_scale
                self.statusBar().showMessage(f"介面縮放已設為 {ui:.0%}，重新啟動後生效", 8000)
            self.settings.setValue("ui_scale", ui)
        avail = self.screen().availableGeometry()
        w, h = min(int(w * k), avail.width()), min(int(h * k), avail.height())
        self.resize(w, h)
        self.move(avail.center() - self.rect().center())
        rest = w - int(scene * k)
        self.split.setSizes([int(scene * k), rest * mid // 100, rest * pre // 100])
        editor = int(editor * k)
        self.mid_split.setSizes([max(h - int(170 * k) - editor, 100), editor])  # 170：選單、工具列、搜尋列、狀態列
        self.layout_pt = round(pt * k)
        self.text_pt = int(self.settings.value("text_pt", self.layout_pt))
        self.apply_text_size()

    def restore_user_layout(self):
        s = self.settings
        if s.contains("layout/geometry"):
            self.restoreGeometry(s.value("layout/geometry"))
        for key, w in (("layout/split", self.split), ("layout/mid", self.mid_split),
                       ("layout/header", self.table.horizontalHeader())):
            if s.contains(key):
                w.restoreState(s.value(key))

    def save_user_layout(self):
        if float(self.settings.value("ui_scale", 1.0)) != self.ui_scale:
            return  # 介面縮放下次才生效，這次的像素尺寸到時不準
        s = self.settings
        s.setValue("layout/geometry", self.saveGeometry())
        s.setValue("layout/split", self.split.saveState())
        s.setValue("layout/mid", self.mid_split.saveState())
        if self.user_cols:
            s.setValue("layout/header", self.table.horizontalHeader().saveState())

    def on_section_resized(self, col, _old, _new):
        if col in (COL_SPEAKER, COL_STATUS) and not self.fitting and self.isVisible():
            self.user_cols = True

    def choose_layout(self, p: tuple):
        for key in LAYOUT_KEYS:
            self.settings.remove(key)
        self.settings.setValue("layout/preset", p[0])
        self.user_cols = False
        self.apply_layout(p, set_ui=True)

    def reset_layout(self):
        for key in LAYOUT_KEYS:
            self.settings.remove(key)
        self.user_cols = False
        self.apply_layout(self.layout_preset())
        self.layout_group.actions()[LAYOUTS.index(self.layout)].setChecked(True)
        self.statusBar().showMessage("已還原預設版面：" + self.layout[0], 5000)

    def refit(self):
        self.fitted.clear()
        self.fit_timer.start()

    def fit_visible_rows(self):
        t = self.table
        first = t.rowAt(0)
        if first < 0:
            return
        bottom, r, y = t.viewport().height() + 200, first, t.rowViewportPosition(first)
        while r < self.model.rowCount() and y < bottom:
            if r not in self.fitted:
                t.resizeRowToContents(r)
                self.fitted.add(r)
            y += t.rowHeight(r)
            r += 1

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if hasattr(self, "fit_timer"):
            self.refit()

    def set_ui_lang(self, code: str):
        QSettings("galtl", "gui").setValue(i18n.KEY, code)
        QMessageBox.information(self, "介面語言", f"已設為{i18n.LANGS[code]}，重新啟動程式後生效。")

    def set_ui_scale(self, k: float):
        QSettings("galtl", "gui").setValue("ui_scale", k)
        QMessageBox.information(self, "介面縮放", f"已設為 {k:.0%}，重新啟動程式後生效。")

    def play_voice(self, row=None):
        row = self.table.currentIndex().row() if row is None else row
        if not 0 <= row < len(self.model.rows):
            return
        e = self.model.rows[row]
        path = self.resource(e.meta.get("voice"))
        if not path:
            self.statusBar().showMessage("這句沒有可播放的語音", 3000)
            return
        self.play_file(Path(path))

    def play_file(self, path: Path):
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer  # 延遲載入：沒有音效裝置也能開視窗
        if self.player is None:
            self.player = QMediaPlayer(self)
            self.player.setAudioOutput(QAudioOutput(self.player))
            self.player.errorOccurred.connect(
                lambda _e, msg: self.statusBar().showMessage(f"語音播放失敗：{msg}", 5000))
        self.player.stop()
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self.player.play()
        self.statusBar().showMessage(f"播放 {path.name}", 3000)

    # ---- 儲存 ----
    def mark_dirty(self):
        self.setWindowModified(True)
        if self.autosave_act.isChecked():
            self.save_timer.start()

    def on_edited(self):
        if self.editing is not None and not self.editor.target.document().isModified():
            self.load_editor(self.editing)  # 表格或匯入改了這句：編輯框跟著更新
        self.mark_dirty()
        self.update_preview()
        self.refresh_scenes()

    def save(self):
        self.save_timer.stop()
        self.commit_draft()
        if self.project and self.isWindowModified():
            try:
                self.project.save()
            except OSError as err:
                QMessageBox.critical(self, "儲存失敗", f"{err}\n譯文還在視窗裡，請換個位置另存備份。")
                return False
            self.setWindowModified(False)
            self.statusBar().showMessage(f"已儲存 {time.strftime('%H:%M:%S')}", 4000)
        return True

    def confirm_discard(self) -> bool:
        """有未儲存的修改時問一次；回傳 False 表示使用者取消。"""
        self.commit_draft()  # 編輯框裡還沒按 Enter 的字也算修改
        if not (self.project and self.isWindowModified()):
            return True
        ans = QMessageBox.question(self, "尚未儲存", "譯文有修改還沒儲存，要先儲存嗎？",
                                   QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if ans == QMessageBox.Save:
            return self.save()
        return ans == QMessageBox.Discard

    def save_backup(self, dest=None):
        dest = dest or QFileDialog.getExistingDirectory(self, "選擇備份存放位置")
        if not dest:
            return None
        if not self.save():
            return None
        p = self.project
        target = Path(dest) / f"{p.root.name}-備份-{time.strftime('%Y%m%d-%H%M%S')}"
        target.mkdir(parents=True)
        shutil.copy2(p.root / "project.json", target)
        shutil.copytree(p.root / "text", target / "text")
        if (p.root / "preview.json").exists():
            shutil.copy2(p.root / "preview.json", target)
        self.statusBar().showMessage(f"已另存備份到 {target}", 6000)
        return target

    def export_csv(self, path=None):
        path = path or QFileDialog.getSaveFileName(self, "匯出譯文表", f"{self.project.root.name}.csv",
                                                   "CSV (*.csv)")[0]
        if path:
            self.project.export_csv(Path(path))
            self.statusBar().showMessage(f"已匯出 {path}", 5000)

    def import_csv(self, path=None):
        path = path or QFileDialog.getOpenFileName(self, "匯入譯文表", "", "CSV (*.csv)")[0]
        if not path:
            return
        try:
            unknown = self.project.import_csv(Path(path))
        except (OSError, ValueError) as err:
            QMessageBox.critical(self, "匯入失敗", str(err))
            return
        self.model.set_entries(self.project.entries)
        self.apply_filter()
        self.refresh_scenes()
        self.mark_dirty()
        self.save()
        msg = f"已匯入 {path}"
        if unknown:
            QMessageBox.warning(self, "部分列沒有對應",
                                f"{len(unknown)} 列的 id 在專案裡找不到，已略過：\n" + "\n".join(unknown[:30]))
        self.statusBar().showMessage(msg, 5000)

    # ---- 打包 ----
    def pack(self):
        if not self.save():
            return None
        return self.run_task("打包輸出", lambda step: build(self.project, step), self.show_build_result)

    def show_build_result(self, result):
        out, problems = result
        box = QMessageBox(QMessageBox.Warning if problems else QMessageBox.Information,
                          "打包完成，但校驗有問題" if problems else "打包完成",
                          (f"成品：{out}\n\n" + "\n".join(problems[:50])) if problems
                          else f"校驗通過。\n成品：{out}\n\n按「輸出完整遊戲」可另存一份可直接執行的漢化版（原遊戲不動）。", parent=self)
        font_btn = box.addButton("產生借字字型…", QMessageBox.ActionRole) if (out / CHARMAP_FILE).exists() else None
        if font_btn:
            box.setInformativeText("這次的譯文用了借字表：遊戲要搭配借字字型才會顯示正確的中文，請按「產生借字字型」。")
        export_btn = box.addButton("輸出完整遊戲…", QMessageBox.AcceptRole)
        box.addButton("只要補丁檔", QMessageBox.RejectRole)
        box.setDefaultButton(export_btn)
        box.exec()
        if font_btn and box.clickedButton() is font_btn:
            self.make_font()
        elif box.clickedButton() is export_btn:
            self.export_game()

    FONT_INSTALL = "\n".join([  # 隨借字字型附給玩家的安裝說明
        "漢化字型安裝說明", "",
        "這個漢化版要用專用字型「{family}」才能正確顯示中文，請在第一次開遊戲前安裝：", "",
        "1. 對「{file}」按右鍵選「安裝」（或雙擊開啟後按「安裝」），不需要系統管理員權限。",
        "   想讓這台電腦所有帳號都能用，選「為所有使用者安裝」。",
        "2. 安裝後再開遊戲；遊戲已開著的話請關掉重開。", "",
        "不想用時，到「設定 → 個人化 → 字型」找到「{family}」解除安裝即可。",
        "字型授權見同資料夾的 OFL.txt（若有附）。", ""])

    def make_font(self, src=None, family=None, index=0):
        """借字字型：把中文字形放到借字表的借用碼位，存在專案的 font/（不放進遊戲封包，玩家要另外安裝）。

        底字型預設用內建的 Noto Sans CJK（思源黑體，SIL OFL，可交付），依譯文語言選繁 / 簡；
        也可以自己選字型檔，不是開放授權的會提醒不能交付。
        """
        from galtl.tools import fontgen
        p = self.project
        cmap_path = p.root / "out" / CHARMAP_FILE
        if not cmap_path.exists():
            QMessageBox.information(self, "產生借字字型", "這次打包沒有用到借字表，不需要借字字型。")
            return None
        base = fontgen.bundled_font(p.options.get(LANG_KEY, "zh-Hant"))
        if src is None:
            pick = None
            if base:
                box = QMessageBox(QMessageBox.Question, "產生借字字型",
                                  "用哪個字型當底？\n\n建議用內建的思源黑體（Noto Sans CJK，SIL OFL 開放授權），"
                                  "可以放進交付的成品；會依專案的譯文語言用繁體或簡體字形。", parent=self)
                builtin = box.addButton("用內建思源黑體（建議）", QMessageBox.AcceptRole)
                pick = box.addButton("自行選擇字型檔…", QMessageBox.ActionRole)
                box.addButton("取消", QMessageBox.RejectRole)
                box.setDefaultButton(builtin)
                box.exec()
                if box.clickedButton() is builtin:
                    src, index = base
                elif box.clickedButton() is not pick:
                    return None
            if src is None:
                src, _ = QFileDialog.getOpenFileName(
                    self, "選擇中文字型檔（要有譯文用到的字）" + ("" if base else "：這個版本沒有內附底字型"), "",
                    "字型 (*.ttf *.otf *.ttc);;所有檔案 (*)")
                if not src:
                    return None
                warn = fontgen.license_warning(src)
                if warn and QMessageBox.question(self, "字型授權", warn + "\n\n仍要用這個字型嗎？") != QMessageBox.Yes:
                    return None
        if family is None:
            family, ok = QInputDialog.getText(
                self, "遊戲用字型名稱", "產生的字型要叫什麼名字（遊戲設定裡選的字型名，請只用英數字）：",
                text=p.options.get(FONT_KEY) or "GalTL Gothic")  # 只用英數：非日文 Windows 才對得到字型名
            if not ok or not family.strip():
                return None
        family = family.strip()
        bundled = base is not None and Path(src) == base[0]

        def run(step):
            step("產生借字字型中…", None)
            dest, missing = make_borrow_font(cmap_path, p.root / "font", family, src, index, bundled)
            (dest.parent / "安裝說明.txt").write_text(self.FONT_INSTALL.format(file=dest.name, family=family),
                                                   encoding="utf-8-sig")
            return dest, missing

        def done(result):
            dest, missing = result
            renamed = p.options.get(FONT_KEY) != family
            p.options[FONT_KEY] = family  # 專案設定的「遊戲用字型名稱」，打包時交給引擎
            self.engine = engine.get(p.engine)(p.options)
            self.mark_dirty()
            self.save()
            msg = (f"已產生「{family}」：\n{dest}\n\n玩家需要先安裝這個字型（雙擊字型檔 →「安裝」）才會正確顯示中文。"
                   "交付時請把這個 font 資料夾（字型、OFL.txt、安裝說明.txt）一起附上。"
                   f"\n已把專案設定的「遊戲用字型名稱」設為「{family}」：支援的引擎打包時會把遊戲字型換成它"
                   + ("，請再按一次「打包輸出」。" if renamed else "。"))
            if missing:
                msg += f"\n\n這個字型缺少 {len(missing)} 個字，遊戲裡會顯示成借用字：\n" + "".join(missing[:200])
            box = QMessageBox(QMessageBox.Warning if missing else QMessageBox.Information, "借字字型", msg, parent=self)
            open_btn = box.addButton("開啟資料夾", QMessageBox.AcceptRole)
            box.addButton("關閉", QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() is open_btn:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(dest.parent)))

        return self.run_task("產生借字字型", run, done)

    def ask_fonts(self, compat, langs, src, idiom) -> bool:
        """選每個語言的字型，並用字型檔檢查該語言（含自動轉換的另一種中文）全部譯文有沒有缺字。取消回傳 False。"""
        texts = [e.target for e in self.project.entries if e.target]
        while True:
            dlg = FontDialog(self, langs, self.project.options.get(FONT_KEY, ""))
            if dlg.exec() != QDialog.Accepted:
                return False
            chosen = dlg.chosen()
            gaps = []
            for lang, (family, path, _files) in chosen.items():
                if path is None:  # 只有名稱（系統字型）：查不了
                    continue
                lines = texts if lang == src else [zhconv.convert(t, src, lang, idiom) for t in texts]
                try:
                    miss = compat_tool.missing_chars(path, lines)
                except Exception:  # shortcut: 字型檔讀不了就不檢查，元件載入時照樣會試；有人回報再改成擋下
                    continue
                if miss:
                    top = sorted(miss.items(), key=lambda kv: -kv[1])
                    gaps.append(f"{LANGS.get(lang, lang)}（{family}）缺 {len(miss)} 個字："
                                + "、".join(f"{c}（{n} 句）" for c, n in top[:20]) + ("…" if len(top) > 20 else ""))
            if gaps and QMessageBox.question(
                    self, "字型缺字", "\n\n".join(gaps) + "\n\n缺的字在遊戲裡會顯示成空白方框。\n"
                    "選「是」照樣輸出，選「否」回去換字型。") != QMessageBox.Yes:
                continue
            compat["fonts"] = {lang: family for lang, (family, _p, _f) in chosen.items()}
            compat["font_files"] = {lang: files for lang, (_fam, _p, files) in chosen.items() if files}
            return True

    @staticmethod
    def _multi_note(compat) -> str:
        """繁簡雙語輸出的完成說明：兩個啟動檔、另一種中文是自動轉換的、圖示有沒有換成。"""
        suf = compat_tool.SUFFIX
        note = ("雙擊「*_" + suf["zh-Hant"] + "」是繁體中文、「*_" + suf["zh-Hans"] + "」是簡體中文，原版執行檔照舊是日文。"
                f"\n{LANGS[compat['converted']]}是由{LANGS[compat['src']]}譯文自動轉換的，交付前請抽查。")
        if compat.get("icon_failed"):
            note += f"\n\n提醒：沒能把遊戲圖示套到 {', '.join(compat['icon_failed'])}（遊戲主程式沒有圖示或讀不到），啟動檔照常可用。"
        return note

    def ask_text_lang(self) -> str | None:
        """問「這份譯文是繁體還是簡體」，預設值依譯文用字自動偵測；選定後同步到專案的 target_lang。"""
        p = self.project
        guess, hant, hans = zhconv.detect(e.target for e in p.entries if e.target)
        current = p.options.get(LANG_KEY, zhconv.HANT)
        default = guess or current
        found = (f"自動偵測：只屬繁體的字 {hant:,} 個、只屬簡體的字 {hans:,} 個，判斷是{LANGS[guess]}。"
                 if guess else "自動偵測：分不出繁簡（譯文太少或兩邊一樣多），先用專案設定。")
        items = [LANGS[zhconv.HANT], LANGS[zhconv.HANS]]
        choice, ok = QInputDialog.getItem(self, "譯文語言", f"這份譯文是繁體還是簡體？\n{found}",
                                          items, items.index(LANGS[default]), False)
        if not ok:
            return None
        lang = next(k for k, v in LANGS.items() if v == choice)
        if lang != p.options.get(LANG_KEY):  # 沒設過也寫入
            p.options[LANG_KEY] = lang
            self.engine = engine.get(p.engine)(p.options)
            self.preview.set_language(lang)
            self.mark_dirty()
        return lang

    def ask_idiom(self, src: str, dst: str) -> bool | None:
        """另一種中文要不要連用語一起換（軟體↔软件），或只換字形。"""
        ans = QMessageBox.question(
            self, "簡繁轉換",
            f"{LANGS[dst]}會由{LANGS[src]}譯文自動轉換（OpenCC，只轉文字、不動控制碼，專案裡的譯文不變）。\n\n"
            "要連用語一起換嗎？例如「軟體 ↔ 软件」、「滑鼠 ↔ 鼠标」。\n"
            "按「是」連用語一起換（建議），按「否」只換字形、用詞維持原樣。",
            QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel, QMessageBox.Yes)
        return None if ans == QMessageBox.Cancel else ans == QMessageBox.Yes

    def export_game(self, dest=None):
        """另選資料夾輸出一份可直接執行的漢化版遊戲；原遊戲資料夾完全不動。

        免轉區・繁簡雙語一次輸出繁體與簡體（另一種由譯文自動轉換）；其他方式選一個輸出語言。
        """
        p = self.project
        cls = engine.get(p.engine)
        ex = p.options.get(EXCLUDE_KEY, cls.export_exclude)
        exclude = [ex] if isinstance(ex, str) else list(ex)  # 表單裡沒加 [""] 時會存成字串
        if not self.save():
            return None
        outs = [p.root / "out" / r for r in game_outputs(p.root / "out", cls.out_extras)]
        if not outs:
            QMessageBox.warning(self, "輸出完整遊戲", "還沒有打包成品（或上次打包失敗），請先按「打包輸出」。")
            return None
        compat = None
        if compat_tool.available(cls):  # Windows 版且引擎支援：可輸出不需 Locale Emulator 的版本
            modes = [COMPAT_MULTI, COMPAT_SINGLE, COMPAT_OFF]
            choice, ok = QInputDialog.getItem(self, "輸出完整遊戲", COMPAT_HELP, modes, 0, False)
            if not ok:
                return None
            if choice != COMPAT_OFF:
                compat = {"engine": cls, "mode": "multi" if choice == COMPAT_MULTI else "single",
                          "fonts": dict.fromkeys(LANGS, p.options.get(FONT_KEY, ""))}
        # 在寫入 target_lang 之前取：只是補寫語言設定不算譯文有改
        edited = max(f.stat().st_mtime for f in [p.root / "project.json", *(p.root / "text").glob("*")])
        old_lang = p.options.get(LANG_KEY, zhconv.HANT)
        src = self.ask_text_lang()
        if src is None:
            return None
        if compat and compat["mode"] == "multi":
            langs = list(LANGS)
        else:
            items = list(LANGS.values())
            choice, ok = QInputDialog.getItem(self, "輸出語言", "要輸出哪一種中文？和譯文不同時會自動轉換。",
                                              items, items.index(LANGS[src]), False)
            if not ok:
                return None
            langs = [next(k for k, v in LANGS.items() if v == choice)]
        other = next((lang for lang in langs if lang != src), None)
        idiom = True
        if other and (idiom := self.ask_idiom(src, other)) is None:
            return None
        if compat and not self.ask_fonts(compat, langs, src, idiom):
            return None
        # 免轉區需要的引擎選項（例如 KiriKiri 的 locale_free）：成品不是這樣打包的就代為開啟、輸出前重新打包
        need = {k: v for k, v in (getattr(cls, "compat_options", {}) if compat else {}).items()
                if str(p.options.get(k)).lower() != str(v).lower()}
        if need:
            if QMessageBox.question(
                    self, "免轉區需要重新打包",
                    "免轉區輸出需要開啟引擎選項：" + "、".join(f"{k} = {v}" for k, v in need.items())
                    + "\n\n要現在開啟，並在輸出前自動重新打包嗎？") != QMessageBox.Yes:
                return None
            p.options.update(need)
        if not self.save():
            return None
        rebuild = bool(need) or src != old_lang  # 譯文語言改了：成品要用新的語言設定重打
        if src in langs and not rebuild and edited > max(f.stat().st_mtime for f in outs) and QMessageBox.question(
                self, "譯文比成品新", "上次打包後譯文或專案設定有修改，成品不是最新的。\n\n仍要用舊的成品輸出嗎？"
                "（選「否」後請先按「打包輸出」）") != QMessageBox.Yes:
            return None
        if dest is None:
            dest = QFileDialog.getExistingDirectory(self, "選擇輸出位置（建議空資料夾）")
            if not dest:
                return None
        dest = Path(dest)
        if dest.is_dir() and any(dest.iterdir()) and QMessageBox.question(
                self, "輸出位置不是空的",
                f"{dest}\n裡面已經有檔案。同名檔案會被覆蓋，其他檔案保留不動（不會刪除任何檔案）。\n\n"
                "建議改選一個空資料夾。仍要輸出到這裡嗎？") != QMessageBox.Yes:
            return None
        if compat:
            compat.update(src=src, converted=other)

        def run(step):
            if rebuild and src in langs:
                build(p, step)
            built = {lang: build_lang(p, lang, step, idiom) for lang in langs if lang != src}
            out = {lang: built.get(lang, p.root / "out") for lang in langs}
            return export_game(Path(p.game_dir), out if compat else out[langs[0]], dest, exclude, step,
                               cls.out_extras, compat)

        def done(nbytes):
            if compat and compat["mode"] == "multi":
                note = "\n\n免轉區：繁體在 lang/zh-Hant/、簡體在 lang/zh-Hans/。" + self._multi_note(compat)
            elif compat:
                note = f"\n\n免轉區：成品在 lang/{langs[0]}/，雙擊原版執行檔就是{LANGS[langs[0]]}。"
            else:
                note = ""
            if other and not (compat and compat["mode"] == "multi"):
                note += f"\n\n{LANGS[other]}是由{LANGS[src]}譯文自動轉換的，交付前請抽查。"
            box = QMessageBox(QMessageBox.Information, "輸出完成",
                              f"已輸出可直接執行的遊戲（{nbytes / 2**20:,.0f} MB）到：\n{dest}" + note
                              + (f"\n\n略過：{', '.join(exclude)}（專案設定 {EXCLUDE_KEY}）" if exclude else ""),
                              parent=self)
            open_btn = box.addButton("開啟資料夾", QMessageBox.AcceptRole)
            box.addButton("關閉", QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() is open_btn:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(dest)))

        return self.run_task(
            "輸出完整遊戲", run, done,
            cancel_text="取消",
            on_cancel=lambda: QMessageBox.information(
                self, "已取消", f"已停止輸出。{dest} 裡已複製的檔案保留著，可以手動處理或重新輸出覆蓋。"))

    def closeEvent(self, ev):
        if self.task and self.task.isRunning():
            if self.task.cancellable:
                self.task.cancelled = True  # 輸出完整遊戲、試跑：下一個區塊就停
                self.task.wait()
            else:  # 解包/打包寫到一半就關會留下半套檔案：不卡住視窗，問要不要等它做完再關
                title = self.task_dlg.windowTitle() if self.task_dlg else "背景工作"
                ans = QMessageBox.question(
                    self, "工作還沒完成",
                    f"「{title}」還在進行，這個步驟不能中途停止（停在一半會留下不完整的檔案）。\n\n"
                    "要等它完成後自動關閉 YumeTrans 嗎？",
                    QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Yes)
                if ans == QMessageBox.Yes:
                    self.quit_pending = True
                    if self.task_dlg:
                        self.task_dlg.show()
                ev.ignore()
                return
        self.stop_translate(wait=True)
        if not self.confirm_discard():
            ev.ignore()
            return
        self.preview.pop_act.setChecked(False)  # 獨立預覽視窗沒有父視窗，不收掉的話程式不會結束
        if self.downloads and self.downloads.running():  # 停下載；.part 留著，下次續傳
            self.downloads.worker.cancel.set()
            self.downloads.worker.wait()
        self.loader.shutdown()
        self.save_user_layout()
        super().closeEvent(ev)
