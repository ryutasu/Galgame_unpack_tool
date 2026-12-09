"""主視窗：工具列、左場景清單、中原文/譯文對照表、右遊戲畫面預覽。

GUI 只透過 galtl.engine 的 Engine 介面與引擎溝通，不含任何引擎專屬邏輯。
專案資料夾除了 galtl.project 格式（project.json、text/、.backup/）外，GUI 另用：
    work/          引擎的 work_dir（unpack 產物，inject 寫回處）
    out/           引擎的 out_dir（repack 成品，每次打包清空重建）
    preview.json   畫面預覽設定
"""
from __future__ import annotations

import json
import shutil
import time
import multiprocessing
import pickle
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path

from PySide6.QtCore import (
    QAbstractTableModel, QModelIndex, QObject, QPoint, QRect, QSize, Qt, QThread, QTimer, Signal,
)
from PySide6.QtGui import QAction, QColor, QImage, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QHeaderView, QInputDialog,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QProgressDialog, QPushButton,
    QSplitter, QStackedWidget, QStyle, QStyledItemDelegate, QTableView, QTableWidget, QTableWidgetItem,
    QToolBar, QVBoxLayout, QWidget, QSizePolicy,
)

from galtl import engine
from galtl.project import Entry, Project, merge

from . import theme
from .preview import PreviewPanel

STATUS_TEXT = {"untranslated": "未翻譯", "translated": "已翻譯", "reviewed": "已校對", "stale": "原文已變"}
NL = "↵"  # 表格單行編輯，換行以 ↵ 顯示/輸入
AUTOSAVE_MS = 3000
PREFETCH = 5  # 預覽圖預載往後幾句
PIXMAP_CACHE = 120  # 記憶體裡最多留幾張解碼好的預覽圖（800×600 約 2 MB 一張）


# ---- 與引擎往返（不碰 Qt，方便測試）；step(階段, 比例或 None) 同 Engine 的 progress ----

def _quiet(_stage: str, _fraction=None) -> None:
    pass


def create_project(game_dir: Path, root: Path, cls: type[engine.Engine], options=None, step=_quiet) -> Project:
    """unpack + extract；資料夾已有專案時保留舊譯文（merge）。options=None 沿用舊專案的選項。"""
    game_dir, root = Path(game_dir), Path(root)
    old = Project.load(root) if (root / "project.json").exists() else None
    if options is None:
        options = old.options if old and old.engine == cls.name else {}
    work = root / "work"
    shutil.rmtree(work, ignore_errors=True)  # work/ 是本工具自己的中間產物，重來比殘留安全
    work.mkdir(parents=True)
    eng = cls(options, progress=step)
    step("解包中…", None)
    eng.unpack(game_dir, work)
    step("抽取文本中…", None)
    entries = eng.extract(work)
    if old:
        entries = merge(old.entries, entries)
    step("儲存專案中…", None)
    p = Project(root, cls.name, str(game_dir), options, entries)
    p.save()
    return p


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
    return out, eng.verify(work)


# ---- Entry.meta 立繪：字串，或 {"name", "x", "y"}（遊戲解析度像素，圖的左上角） ----

def sprite_name(s) -> str:
    return s if isinstance(s, str) else (s.get("name") or "")


def sprite_pos(s) -> QPoint | None:
    if isinstance(s, dict) and isinstance(s.get("x"), (int, float)) and isinstance(s.get("y"), (int, float)):
        return QPoint(int(s["x"]), int(s["y"]))
    return None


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

    def filter(self, scene=None, text="", status=None):
        self.beginResetModel()
        self.rows = [e for e in self.all
                     if (scene is None or e.scene == scene)
                     and (status is None or e.status == status)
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
            return ["", e.speaker, e.source.replace("\n", NL), e.target.replace("\n", NL),
                    STATUS_TEXT[e.status]][col]
        if role == Qt.DecorationRole and col == COL_VOICE and e.meta.get("voice"):
            return self.play_icon
        if role == Qt.ToolTipRole:
            return "播放語音" if col == COL_VOICE and e.meta.get("voice") else f"{e.id}\n{e.note}".strip()
        if role == Qt.ForegroundRole and col == COL_STATUS:
            return QColor(theme.STATUS_COLOR[e.status])
        if role == Qt.ForegroundRole and col == COL_SPEAKER:
            return QColor(theme.SAKURA)

    def flags(self, index):
        f = super().flags(index)
        return f | Qt.ItemIsEditable if index.column() == COL_TARGET else f

    def setData(self, index, value, role=Qt.EditRole):
        if role != Qt.EditRole or index.column() != COL_TARGET:
            return False
        e = self.rows[index.row()]
        target = value.replace(NL, "\n")
        if target == e.target:
            return False
        e.target = target
        e.status = "translated" if target else "untranslated"
        self.dataChanged.emit(self.index(index.row(), 0), self.index(index.row(), COL_STATUS))
        self.edited.emit()
        return True

    def set_status(self, rows, status):
        for r in rows:
            self.rows[r].status = status
        if rows:
            self.dataChanged.emit(self.index(min(rows), COL_STATUS), self.index(max(rows), COL_STATUS))
            self.edited.emit()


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

    def busy(self) -> bool:
        return any(not f.done() for f in self.futures.values())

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

    def run(self):
        try:
            self.done.emit(self.fn(lambda stage, fraction=None: self.progress.emit(stage, fraction)))
        except Exception as err:
            self.failed.emit(f"{type(err).__name__}: {err}")


# ---- 專案設定：目標語言 + 引擎 options（通用鍵值表單） ----

LANG_KEY = "target_lang"  # 存在 project.options，引擎與檢查工具都讀這個鍵
LANGS = {"zh-Hant": "繁體中文", "zh-Hans": "簡體中文"}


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
        lang_row.addStretch()
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["鍵", "值（JSON）"])
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        for k, v in options.items():
            if k != LANG_KEY:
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
        for r in range(self.table.rowCount()):
            key = (self.table.item(r, 0).text() if self.table.item(r, 0) else "").strip()
            raw = self.table.item(r, 1).text() if self.table.item(r, 1) else ""
            if key:
                try:
                    out[key] = json.loads(raw)
                except ValueError:
                    out[key] = raw
        return out




# ---- 主視窗 ----

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.project: Project | None = None
        self.engine: engine.Engine | None = None
        self.task: Task | None = None
        self.pixmaps: dict[str, QPixmap | None] = {}  # 已解碼的預覽圖；None = 引擎沒有這張
        self.loader = ImageLoader(self)
        self.loader.loaded.connect(self.on_image_loaded)
        self.player = None
        self.setWindowTitle("Galgame 漢化工作站[*]")
        self.resize(1440, 860)

        # 中間：搜尋列 + 表格
        self.search = QLineEdit(placeholderText="搜尋原文、譯文或說話人")
        self.search.addAction(theme.icon("search", theme.MUTED), QLineEdit.LeadingPosition)
        self.search.setClearButtonEnabled(True)
        self.status_filter = QComboBox()
        self.status_filter.addItem("全部狀態", None)
        for k, v in STATUS_TEXT.items():
            self.status_filter.addItem(v, k)
        self.model = EntryModel()
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableView.DoubleClicked | QTableView.EditKeyPressed | QTableView.AnyKeyPressed)
        hh = self.table.horizontalHeader()
        # 不用 ResizeToContents：數千列時每次篩選都要量全部列，切場景會卡一秒
        for col, mode in ((COL_VOICE, QHeaderView.Fixed), (COL_SPEAKER, QHeaderView.Interactive),
                          (COL_SOURCE, QHeaderView.Stretch), (COL_TARGET, QHeaderView.Stretch),
                          (COL_STATUS, QHeaderView.Interactive)):
            hh.setSectionResizeMode(col, mode)
        hh.resizeSection(COL_SPEAKER, 110)
        hh.resizeSection(COL_STATUS, 90)
        hh.resizeSection(COL_VOICE, 34)
        bar = QHBoxLayout()
        bar.addWidget(self.search, 1)
        bar.addWidget(self.status_filter)
        mid = QWidget(objectName="page")
        ml = QVBoxLayout(mid)
        ml.setContentsMargins(12, 12, 12, 0)
        ml.addLayout(bar)
        ml.addWidget(self.table)

        self.scenes = QListWidget()
        self.scenes.setItemDelegate(SceneDelegate(self.scenes))
        self.scenes.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.preview = PreviewPanel()
        split = QSplitter()
        for w in (self.scenes, mid, self.preview):
            split.addWidget(w)
        split.setSizes([230, 760, 450])
        split.setStretchFactor(1, 1)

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
        self.table.selectionModel().currentRowChanged.connect(self.update_preview)
        self.table.clicked.connect(lambda i: i.column() == COL_VOICE and self.play_voice(i.row()))
        self.preview.play_requested.connect(lambda: self.play_voice())
        self.statusBar().showMessage("尚未開啟專案")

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
        tb.addSeparator()
        file_menu.addSeparator()
        act("專案設定", "options", self.edit_options, tip="目標語言與引擎選項")
        act("重新解包", "refresh", self.reextract, tip="重新解包與抽取，保留已翻的譯文")
        act("標為已校對", "review", lambda: self.model.set_status(self.selected_rows(), "reviewed"),
            "Ctrl+R", menu=edit_menu, toolbar=False)
        act("播放語音", "play", lambda: self.play_voice(), "Ctrl+P", menu=edit_menu, toolbar=False)

        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)
        self.pack_act = QAction(theme.icon("pack", theme.INK), "打包輸出", self, enabled=False,
                                toolTip="寫回譯文、重新打包並做往返校驗")
        self.pack_act.triggered.connect(self.pack)
        tb.addAction(self.pack_act)
        tb.widgetForAction(self.pack_act).setObjectName("primary")
        self.project_actions.append(self.pack_act)

    # ---- 開專案 ----
    def ask_game(self):
        game = QFileDialog.getExistingDirectory(self, "選擇遊戲資料夾")
        if not game:
            return
        hits = engine.detect(Path(game))
        if not hits:
            QMessageBox.warning(self, "無法辨識", "沒有任何引擎認得這個資料夾。請確認選的是遊戲本體所在的資料夾。")
            return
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
            pick, ok = QInputDialog.getItem(
                self, "遊戲設定檔", "引擎內附這些作品的設定（預覽背景、語音等需要它）：", names, 0, False)
            if not ok:
                return
            options = None if pick == none else dict(presets[pick])
        root = QFileDialog.getExistingDirectory(self, "選擇專案存放資料夾（建議空資料夾；已有專案會保留譯文）")
        if root:
            self.new_project(game, root, cls, options)

    def ask_project(self):
        root = QFileDialog.getExistingDirectory(self, "選擇專案資料夾（含 project.json）")
        if root:
            self.open_project(root)

    def run_task(self, title, fn, on_done):
        """背景跑 fn(step)；期間以視窗模態進度框擋住編輯（打包讀的就是這些條目）。"""
        dlg = QProgressDialog(title, None, 0, 0, self)
        dlg.setWindowTitle(title)
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)

        def progress(stage, fraction):
            dlg.setLabelText(stage)
            if fraction is None:
                dlg.setRange(0, 0)  # 比例未知：不定進度
            else:
                dlg.setRange(0, 1000)
                dlg.setValue(int(fraction * 1000))

        self.task = task = Task(fn, self)
        task.progress.connect(progress)
        task.done.connect(on_done)
        task.failed.connect(lambda msg: QMessageBox.critical(self, f"{title}失敗", msg))
        task.finished.connect(dlg.close)
        task.start()
        dlg.show()
        return task

    def new_project(self, game, root, cls, options=None):
        if not self.confirm_discard():
            return None
        return self.run_task("建立專案", lambda step: create_project(Path(game), Path(root), cls, options, step),
                             self.set_project)

    def reextract(self):
        self.save()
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
        self.model.set_entries(p.entries)
        self.preview.load_settings(p.root)
        self.preview.set_language(p.options.get(LANG_KEY, "zh-Hant"))
        for a in self.project_actions:
            a.setEnabled(True)
        self.stack.setCurrentIndex(1)
        self.setWindowTitle(f"{p.root.name}[*] — Galgame 漢化工作站（{self.engine.title or p.engine}）")
        self.setWindowModified(False)
        self.refresh_scenes()
        self.scenes.setCurrentRow(0)
        if self.model.rowCount():
            self.table.selectRow(0)
        self.statusBar().showMessage(f"專案：{p.root}　共 {len(p.entries)} 句")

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
        all_item = QListWidgetItem("全部場景")
        all_item.setData(PROGRESS_ROLE, (sum(d for d, _ in stats.values()), len(self.project.entries)))
        self.scenes.addItem(all_item)
        for scene, (d, n) in stats.items():
            item = QListWidgetItem(scene or "（未分場景）")
            item.setData(Qt.UserRole, scene)
            item.setData(PROGRESS_ROLE, (d, n))
            self.scenes.addItem(item)
        self.scenes.setCurrentRow(row)
        self.scenes.blockSignals(False)

    def apply_filter(self, *_):
        item = self.scenes.currentItem()
        scene = item.data(Qt.UserRole) if item and self.scenes.currentRow() > 0 else None
        self.model.filter(scene, self.search.text(), self.status_filter.currentData())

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
            e.source, e.target, e.speaker,
            bg=get(m.get("bg")),
            sprites=[(get(sprite_name(s)), sprite_pos(s)) for s in m.get("sprites") or [] if get(sprite_name(s))],
            box_image=get(tb.get("image")),
            box_rect=QRect(*rect) if rect and len(rect) == 4 else None,
            has_voice=bool(m.get("voice")), loading=bool(missing),
            screen=m["screen"] if len(m.get("screen") or ()) == 2 else None)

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
        from PySide6.QtCore import QUrl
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
        self.mark_dirty()
        self.update_preview()
        self.refresh_scenes()

    def save(self):
        self.save_timer.stop()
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
        if problems:
            QMessageBox.warning(self, "打包完成，但校驗有問題",
                                f"成品：{out}\n\n" + "\n".join(problems[:50]))
        else:
            QMessageBox.information(self, "打包完成", f"校驗通過。\n成品：{out}")

    def closeEvent(self, ev):
        if self.task and self.task.isRunning():
            self.task.wait()  # 解包/打包寫到一半就關會留下半套檔案
        if not self.confirm_discard():
            ev.ignore()
            return
        self.loader.shutdown()
        super().closeEvent(ev)
